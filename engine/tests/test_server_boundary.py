"""engine.server 边界用例（测试 agent 补充）。

覆盖：
  - POST /command：非法 JSON / 未知命令 / 缺 name 的合理错误
  - POST /input：未知 action / 缺 source_id 的合理错误
  - GET /state：mock 模式下 tick 线程确实推进
  - GET /events(SSE)：回放后能继续推新事件（user.command）
  - stop() 后再次 start() 能重启
"""
import http.client
import json
import threading
import time

from engine.agents.demo import build_demo_world
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.llm.client import MockLLMClient
from engine.llm.logged import LoggedLLMClient
from engine.server import TownRuntime, serve


def _start(tmp_path, n_agents=2, tick_interval=0.05):
    path = str(tmp_path / "events.jsonl")
    world, agents = build_demo_world(n_agents)
    clock = Clock()
    writer = JsonlWriter(path)
    bus = EventBus(writer)
    llm = LoggedLLMClient(MockLLMClient(reply="walk around the town"), bus, model="mock")
    runtime = TownRuntime(agents=agents, world=world, clock=clock, llm=llm, bus=bus,
                          tick_interval=tick_interval)
    server = serve(runtime, host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return runtime, server, thread, port, writer


def _stop(server, runtime, writer):
    server.shutdown()
    server.server_close()
    runtime.stop()
    writer.close()


def _request(port, method, path, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        headers = {"Content-Type": "application/json"} if body is not None else {}
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, raw
    finally:
        conn.close()


def _request_with_headers(port, method, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, resp.getheaders(), raw
    finally:
        conn.close()


# ---- POST /command 边界 ----

def test_command_invalid_json_returns_error(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        status, _ = _request(port, "POST", "/command", "not-json{{{")
        assert status == 400
    finally:
        _stop(server, runtime, writer)


def test_command_unknown_command_returns_error(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        status, _ = _request(port, "POST", "/command",
                             json.dumps({"name": "no_such_command", "args": {}}))
        assert status == 400
    finally:
        _stop(server, runtime, writer)


def test_command_missing_name_returns_error(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        status, _ = _request(port, "POST", "/command", json.dumps({"args": {}}))
        assert status == 400
    finally:
        _stop(server, runtime, writer)


# ---- POST /input 边界 ----

def test_input_unknown_action_returns_error(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        status, _ = _request(port, "POST", "/input",
                             json.dumps({"kind": "ai", "source_id": "tester",
                                         "action": "fly", "text": "hi"}))
        assert status != 200
    finally:
        _stop(server, runtime, writer)


def test_input_missing_source_id_returns_error(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        status, _ = _request(port, "POST", "/input",
                             json.dumps({"kind": "ai", "action": "speak", "text": "hi"}))
        assert status == 400
    finally:
        _stop(server, runtime, writer)


# ---- GET /state：tick 推进 ----

def test_state_tick_advances_while_running(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path, tick_interval=0.02)
    try:
        runtime.start()
        time.sleep(0.3)
        _, raw1 = _request(port, "GET", "/state")
        t1 = json.loads(raw1.decode("utf-8"))["clock"]["tick"]
        time.sleep(0.2)
        _, raw2 = _request(port, "GET", "/state")
        t2 = json.loads(raw2.decode("utf-8"))["clock"]["tick"]
        assert t2 > t1
    finally:
        runtime.stop()
        _stop(server, runtime, writer)


# ---- GET /events：回放后继续推新事件 ----

def test_events_sse_replays_then_streams_new_command(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        # 先注入一条命令，确保回放缓冲非空
        _request(port, "POST", "/command",
                 json.dumps({"name": "set_world_state",
                             "args": {"key": "weather", "value": "sunny"}}))

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("GET", "/events")
        resp = conn.getresponse()
        assert resp.status == 200
        assert resp.getheader("Content-Type").startswith("text/event-stream")

        # 读到第一个心跳 ping，说明回放结束、进入流式循环
        buf = b""
        deadline = time.time() + 5
        while b": ping" not in buf and time.time() < deadline:
            line = resp.fp.readline()
            if not line:
                break
            buf += line
        assert b": ping" in buf, "replay finished with heartbeat"

        # 回放结束后提交一条新命令，应在 SSE 流里看到对应的 user.command
        _request(port, "POST", "/command",
                 json.dumps({"name": "set_world_state",
                             "args": {"key": "season", "value": "winter"}}))

        buf2 = b""
        deadline = time.time() + 5
        while b"user.command" not in buf2 and time.time() < deadline:
            line = resp.fp.readline()
            if not line:
                break
            buf2 += line
        assert b"user.command" in buf2, "new command appears in live SSE stream"
        conn.close()
    finally:
        _stop(server, runtime, writer)


# ---- stop() 后再次 start() 重启 ----

def test_runtime_restart_after_stop(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path, tick_interval=0.02)
    try:
        runtime.start()
        time.sleep(0.2)
        runtime.stop()
        assert not runtime.running
        tick_before = runtime.clock.tick

        runtime.start()
        time.sleep(0.2)
        assert runtime.running
        assert runtime.clock.tick > tick_before
    finally:
        runtime.stop()
        _stop(server, runtime, writer)


# ---- CORS 头：浏览器跨域与预检 ----

def test_cors_headers_on_state_and_options(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        status, headers, _ = _request_with_headers(port, "GET", "/state")
        assert status == 200
        assert ("Access-Control-Allow-Origin", "*") in headers

        status, headers, _ = _request_with_headers(port, "OPTIONS", "/command")
        assert status == 204
        assert ("Access-Control-Allow-Origin", "*") in headers
        # 阶段 2：PUT /agent/<id> 加入后，Allow-Methods 包含 PUT
        assert ("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS") in headers
    finally:
        _stop(server, runtime, writer)
