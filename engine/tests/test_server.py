import http.client
import json
import threading
import time

import pytest

from engine.agents.demo import build_demo_world
from engine.cli.main import resolve_serve_llm
from engine.core.clock import Clock
from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.jsonl_writer import JsonlWriter
from engine.llm.client import LLMResponse, MockLLMClient
from engine.llm.logged import LoggedLLMClient
from engine.server import TownRuntime, serve


def _start(tmp_path, n_agents=2, tick_interval=0.05, map_content=None):
    path = str(tmp_path / "events.jsonl")
    world, agents = build_demo_world(n_agents)
    clock = Clock()
    writer = JsonlWriter(path)
    bus = EventBus(writer)
    llm = LoggedLLMClient(MockLLMClient(reply="walk around the town"), bus, model="mock")
    runtime = TownRuntime(agents=agents, world=world, clock=clock, llm=llm, bus=bus,
                          tick_interval=tick_interval, map_content=map_content)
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


def test_state_endpoint(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        status, raw = _request(port, "GET", "/state")
        assert status == 200
        body = json.loads(raw.decode("utf-8"))
        assert "agents" in body
        assert "clock" in body
        assert body["clock"]["tick"] == 0
    finally:
        _stop(server, runtime, writer)


def test_summary_endpoint_includes_llm_responses(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        # 触发一次 LLM 调用，产出 llm.request / llm.response 事件
        runtime.llm.chat(
            [{"role": "user", "content": "hello"}],
            _event_context={"tick": 1, "game_seconds": 1.0, "ts_game": "t1", "agent_id": "lucky"},
        )

        status, raw = _request(port, "GET", "/summary")
        assert status == 200
        body = json.loads(raw.decode("utf-8"))
        assert "llm_responses" in body
        items = body["llm_responses"]
        assert isinstance(items, list)
        assert items, "llm_responses 应至少包含一条 llm.response"
        item = items[0]
        assert {"tick", "agent", "content", "total_tokens"} <= set(item.keys())
        assert item["tick"] == 1
        assert item["agent"] == "lucky"
        assert item["content"] == "walk around the town"
        assert item["total_tokens"] == len("hello") + len("walk around the town")
    finally:
        _stop(server, runtime, writer)


def _seed_summary_events(runtime, agent_id, n=1):
    """直接注入 actions/decisions/speaks/llm_responses 各 n 条，归属 agent_id。"""
    for i in range(n):
        runtime.bus.emit(Event(
            type=EventType.AGENT_ACT, agent_id=agent_id,
            payload={"action": f"walk-{i}"},
        ))
        runtime.bus.emit(Event(
            type=EventType.AGENT_DECIDE, agent_id=agent_id,
            payload={"decision": f"idle-{i}", "memories_used": [1, 2]},
        ))
        runtime.bus.emit(Event(
            type=EventType.AGENT_SPEAK, agent_id=agent_id,
            payload={"text": f"hello-{i}"},
        ))
        runtime.bus.emit(Event(
            type=EventType.LLM_RESPONSE, agent_id=agent_id,
            payload={"content": f"reply-{i}", "total_tokens": 1},
        ))


def test_summary_agent_filter(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        _seed_summary_events(runtime, "lucky")
        _seed_summary_events(runtime, "bob")

        status, raw = _request(port, "GET", "/summary?agent=lucky")
        assert status == 200
        body = json.loads(raw.decode("utf-8"))
        assert body["agent"] == "lucky"
        # 统计字段保持全量：bob 的条目仍在总体 agents 里
        assert "bob" in body["agents"]
        for key in ("actions", "decisions", "speaks", "llm_responses"):
            items = body[key]
            assert items, f"{key} 应至少保留一条 lucky 条目"
            assert all(item.get("agent") == "lucky" for item in items), \
                f"{key} 混入了非 lucky 的条目: {items}"
    finally:
        _stop(server, runtime, writer)


def test_summary_limit_truncates(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        _seed_summary_events(runtime, "lucky", n=3)

        status, raw = _request(port, "GET", "/summary?limit=2")
        assert status == 200
        body = json.loads(raw.decode("utf-8"))
        assert body["limit"] == 2
        for key in ("actions", "decisions", "speaks", "llm_responses"):
            assert len(body[key]) <= 2, f"{key} 长度应 ≤2，实际 {len(body[key])}"
        # 截取的是「最后 limit 条」：留 walk-1、walk-2，丢 walk-0
        assert [item["action"] for item in body["actions"]] == ["walk-1", "walk-2"]
    finally:
        _stop(server, runtime, writer)


def test_summary_invalid_limit_ignored(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        _seed_summary_events(runtime, "lucky", n=3)

        status, raw = _request(port, "GET", "/summary?limit=abc")
        assert status == 200
        body = json.loads(raw.decode("utf-8"))
        assert body["limit"] is None
        # limit 无效 → 列表不被截断
        assert len(body["actions"]) == 3
        assert len(body["speaks"]) == 3
    finally:
        _stop(server, runtime, writer)


def test_metrics_endpoint_returns_four_gate_metrics(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        status, raw = _request(port, "GET", "/metrics")
        assert status == 200
        body = json.loads(raw.decode("utf-8"))
        for key in ("relation_density", "diffusion_rate",
                    "dialogue_relevance", "behavior_consistency"):
            assert key in body, f"/metrics 缺 gate 指标键: {key}"
            assert 0.0 <= body[key] <= 1.0
    finally:
        _stop(server, runtime, writer)


def test_command_endpoint_sets_world_state(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        status, raw = _request(port, "POST", "/command",
                               json.dumps({"name": "set_world_state",
                                           "args": {"key": "weather", "value": "sunny"}}))
        assert status == 200
        assert json.loads(raw.decode("utf-8")) == {"ok": True}

        status, raw = _request(port, "GET", "/state")
        body = json.loads(raw.decode("utf-8"))
        assert body["facts"]["weather"] == "sunny"
    finally:
        _stop(server, runtime, writer)


def test_agent_detail_endpoint(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        status, raw = _request(port, "GET", "/agent/lucky")
        assert status == 200
        body = json.loads(raw.decode("utf-8"))
        assert body["id"] == "lucky"
        assert body["name"] == "拉奇"
        assert "identity" in body and "plan" in body
        assert body["language"] == "zh"
        assert isinstance(body["x"], (int, float)) and isinstance(body["y"], (int, float))
        assert isinstance(body["recent_speech"], list)
        assert isinstance(body["memories"], list)
        # memories 按 created_tick 降序
        ticks = [m["created_tick"] for m in body["memories"]]
        assert ticks == sorted(ticks, reverse=True)
        for m in body["memories"]:
            assert {"id", "description", "type", "importance",
                    "created_tick", "last_access_tick", "metadata"} <= set(m.keys())

        # 不存在的 agent → 404
        status, raw = _request(port, "GET", "/agent/does_not_exist")
        assert status == 404
        assert json.loads(raw.decode("utf-8"))["error"]
    finally:
        _stop(server, runtime, writer)


def test_agent_detail_empty_id_returns_400(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        # 空路径段
        status, raw = _request(port, "GET", "/agent/")
        assert status == 400
        assert json.loads(raw.decode("utf-8"))["error"]

        # URL 编码空格 → 解码后仍是空白 → 空 id
        status, raw = _request(port, "GET", "/agent/%20")
        assert status == 400
        assert json.loads(raw.decode("utf-8"))["error"]
    finally:
        _stop(server, runtime, writer)


def test_agent_detail_url_encoded_id_is_decoded(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        # URL 编码空格被 unquote + strip：%20lucky%20 → "lucky"
        status, raw = _request(port, "GET", "/agent/%20lucky%20")
        assert status == 200
        body = json.loads(raw.decode("utf-8"))
        assert body["id"] == "lucky"

        # 解码后仍不存在的 id → 404，错误信息含解码后的 id
        status, raw = _request(port, "GET", "/agent/lucky%20smith")
        assert status == 404
        assert "lucky smith" in json.loads(raw.decode("utf-8"))["error"]
    finally:
        _stop(server, runtime, writer)


def test_input_endpoint_emits_ai_speak(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        status, raw = _request(port, "POST", "/input",
                               json.dumps({"kind": "ai", "source_id": "tester",
                                           "action": "speak", "text": "hi"}))
        assert status == 200
        assert json.loads(raw.decode("utf-8")) == {"ok": True}
        types = [e["type"] for e in runtime.recent_events()]
        assert "ai.speak" in types
    finally:
        _stop(server, runtime, writer)


def test_events_endpoint_streams_sse(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        # 先注入一条命令，确保缓冲里有事件可回放
        _request(port, "POST", "/command",
                 json.dumps({"name": "set_world_state",
                             "args": {"key": "weather", "value": "sunny"}}))

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/events")
        resp = conn.getresponse()
        assert resp.status == 200
        assert resp.getheader("Content-Type").startswith("text/event-stream")

        buf = b""
        deadline = time.time() + 5
        while b"data:" not in buf and time.time() < deadline:
            line = resp.fp.readline()
            if not line:
                break
            buf += line
        assert b"data:" in buf
        conn.close()
    finally:
        _stop(server, runtime, writer)


def test_stream_events_heartbeats_viewer_while_events_flow():
    """回归：新事件持续流动（无安静分支）时，note_viewer 仍每轮刷新观众心跳。

    修复前 note_viewer 只在 `if not new` 的安静秒分支调用，世界运行时每秒都有
    WORLD_TICK 等事件 → 该分支长期不执行 → 活跃观众 last_viewed 永不刷新，
    300 秒后被误判 idle 停服。此测试用桩 handler 直跑 _stream_events 防回归。
    """
    from engine.server.http import TownHTTPHandler

    counts = {"note_viewer": 0, "write_sse": 0}

    class _StubRuntime:
        def recent_events(self):
            return []

        def wait_for_events(self, after_seq, timeout):
            # 每次调用都返回一条新事件 → 安静分支长期不执行
            return [{"seq": 1, "type": "world.tick", "payload": {}}]

        def note_viewer(self):
            counts["note_viewer"] += 1

    class _StubServer:
        runtime = _StubRuntime()

    handler = TownHTTPHandler.__new__(TownHTTPHandler)
    handler.server = _StubServer()

    def _write_sse(text):
        counts["write_sse"] += 1
        if counts["write_sse"] >= 5:
            raise SystemExit()  # 在 daemon 线程里终止循环

    # 实例属性直接注入为普通函数：属性查找优先于类方法，且不自绑 self，
    # 故桩函数签名不含 self（send_response(status)、send_header(name, value)）。
    handler.send_response = lambda status: None
    handler.send_header = lambda name, value: None
    handler.end_headers = lambda: None
    handler._send_cors_headers = lambda: None
    handler._write_sse = _write_sse

    def _run():
        try:
            handler._stream_events()
        except SystemExit:
            pass  # 捕获桩注入的 SystemExit，让线程干净退出（避免 threading 异常钩子告警）

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    thread.join(timeout=5)
    assert not thread.is_alive(), "_stream_events 循环未在预期轮数后退出"

    # 事件持续流动时心跳仍每轮刷新；循环确实跑了多轮
    assert counts["note_viewer"] >= 2
    assert counts["write_sse"] >= 5


def test_runtime_stop_joins_tick_thread(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path, tick_interval=0.02)
    try:
        runtime.start()
        time.sleep(0.25)
        assert runtime.clock.tick >= 1
        assert runtime.running
        runtime.stop()
        assert not runtime.running
    finally:
        runtime.stop()
        _stop(server, runtime, writer)


# ---- R7：扮演角色闭环 + tick 线程稳定性 + 默认真实 LLM 配置判断 ----


class _FlakyLLM:
    """前 fail_times 次 chat 抛异常，之后正常返回（模拟真实 LLM 抖动）。"""

    def __init__(self, fail_times: int = 1):
        self.fail_times = fail_times
        self.calls = 0

    def chat(self, messages, **params):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise RuntimeError("injected tick failure")
        return LLMResponse(content="walk around the town", model="mock", total_tokens=1)


def test_player_move_creates_entity_and_state(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        status, raw = _request(port, "POST", "/input",
                               json.dumps({"kind": "player", "source_id": "p1",
                                           "action": "move", "x": 2, "y": 2}))
        assert status == 200
        assert json.loads(raw.decode("utf-8")) == {"ok": True}

        # 玩家落成世界实体，且 state() 含 players[source_id]
        assert runtime.world.contains("player:p1")
        state = json.loads(_request(port, "GET", "/state")[1].decode("utf-8"))
        assert state["players"]["p1"] == {"name": "p1", "x": 2.0, "y": 2.0, "kind": "player"}

        # 玩家是世界实体 → agent.perceive 经 world.neighbors 能看到
        obs = runtime.town.agents["lucky"].perceive(runtime.world)
        assert any("player:p1" in o for o in obs)

        # 再次 move 走 move_entity（不重复 add）
        _request(port, "POST", "/input",
                 json.dumps({"kind": "player", "source_id": "p1",
                             "action": "move", "x": 3, "y": 4}))
        assert runtime.world.position("player:p1").x == 3.0
        assert runtime.world.position("player:p1").y == 4.0
    finally:
        _stop(server, runtime, writer)


def test_player_speak_reaches_only_nearby_agents(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path, n_agents=3)
    try:
        runtime.submit_input("player", "p1", "move", x=2.0, y=2.0)
        runtime.submit_input("player", "p1", "speak", text="hello")

        # lucky(2,2) d=0、bob(5,6) d=5.0 在半径 6.0 内；stella(8,10) d=10 在半径外
        # F1：英文玩家发言带 "said in English" 语言标记
        assert "p1 said in English: 'hello'" in runtime.town.agents["lucky"].heard
        assert "p1 said in English: 'hello'" in runtime.town.agents["bob"].heard
        assert not any("p1 said" in h for h in runtime.town.agents["stella"].heard)

        types = [e["type"] for e in runtime.recent_events()]
        assert "player.speak" in types
    finally:
        _stop(server, runtime, writer)


def test_player_speak_without_position_broadcasts_to_all(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path, n_agents=2)
    try:
        runtime.submit_input("player", "p1", "speak", text="where am I?")
        assert "p1 said in English: 'where am I?'" in runtime.town.agents["lucky"].heard
        assert "p1 said in English: 'where am I?'" in runtime.town.agents["bob"].heard
    finally:
        _stop(server, runtime, writer)


def test_tick_thread_survives_llm_exception(tmp_path):
    world, agents = build_demo_world(1)
    clock = Clock()
    writer = JsonlWriter(str(tmp_path / "events.jsonl"))
    bus = EventBus(writer)
    runtime = TownRuntime(agents=agents, world=world, clock=clock, llm=_FlakyLLM(),
                          bus=bus, tick_interval=0.02)
    try:
        runtime.start()
        time.sleep(0.5)
        assert runtime.running  # 异常未杀死 daemon 线程
        assert runtime.clock.tick >= 2  # tick 继续推进
        runtime.stop()
        assert not runtime.running

        types = [e["type"] for e in runtime.recent_events()]
        assert "system.error" in types
        assert types.count("world.tick") >= 2
    finally:
        runtime.stop()
        writer.close()


def test_resolve_serve_llm_mock():
    raw, model = resolve_serve_llm(mock=True)
    assert model == "mock"
    assert raw.__class__.__name__ == "RotatingMockLLMClient"


def test_resolve_serve_llm_requires_key(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        resolve_serve_llm(mock=False)


def test_resolve_serve_llm_real_with_key(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    raw, model = resolve_serve_llm(mock=False)
    assert raw.__class__.__name__ == "OpenAICompatibleClient"
    assert model == raw.config.model


def test_player_speak_perceive_consumes_heard_in_radius(tmp_path):
    """player.speak 注入的 heard 与 agent 间言语同构，能被 perceive 的 'I heard' 消费。"""
    runtime, server, thread, port, writer = _start(tmp_path, n_agents=3)
    try:
        runtime.submit_input("player", "p1", "move", x=2.0, y=2.0)
        runtime.submit_input("player", "p1", "speak", text="hello")

        # 半径内 lucky(2,2) d=0 → perceive 以 'I heard: <name> said in English: <text>' 消费
        obs = runtime.town.agents["lucky"].perceive(runtime.world)
        assert "I heard: p1 said in English: 'hello'" in obs
        # 听一次后清空，避免下 tick 重复消费
        assert runtime.town.agents["lucky"].heard == []

        # 半径外 stella(8,10) d=10 → 未注入，perceive 看不到
        obs_stella = runtime.town.agents["stella"].perceive(runtime.world)
        assert not any("p1 said" in o for o in obs_stella)
    finally:
        _stop(server, runtime, writer)


def test_cmd_serve_defaults_real_and_exits_without_key(monkeypatch):
    """cmd_serve 默认真实 LLM（--mock=False），无 key 时 sys.exit(1)，不静默降级。"""
    import engine.cli.main as cli_main
    import engine.llm.config as llm_config

    # cmd_serve 内部 load_dotenv() 会读 .env；禁用之，模拟“无 key”环境
    monkeypatch.setattr(llm_config, "load_dotenv", lambda *a, **k: None)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    args = cli_main.build_parser().parse_args(["serve"])
    assert args.mock is False  # 默认真实 LLM
    with pytest.raises(SystemExit) as exc:
        cli_main.cmd_serve(args)
    assert exc.value.code == 1


def test_tick_error_event_contains_error_text(tmp_path):
    """tick 内异常 emit 的 system.error 必须带 error 文本，且 tick 线程未停止。"""
    world, agents = build_demo_world(1)
    clock = Clock()
    writer = JsonlWriter(str(tmp_path / "events.jsonl"))
    bus = EventBus(writer)
    runtime = TownRuntime(agents=agents, world=world, clock=clock, llm=_FlakyLLM(),
                          bus=bus, tick_interval=0.02)
    try:
        runtime.start()
        time.sleep(0.5)
        runtime.stop()
        errors = [e for e in runtime.recent_events() if e.get("type") == "system.error"]
        assert errors, "tick 异常应 emit system.error"
        assert any("injected tick failure" in e.get("payload", {}).get("error", "")
                   for e in errors)
        assert runtime.clock.tick >= 2  # 异常后 tick 继续推进
    finally:
        runtime.stop()
        writer.close()


def test_player_move_out_of_bounds_keeps_state_consistent(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        status, raw = _request(port, "POST", "/input",
                               json.dumps({"kind": "player", "source_id": "p1",
                                           "action": "move", "x": 25, "y": 25}))
        assert status == 400
        # 期望：拒绝后不残留 player 注册表条目（当前实现会残留 → xfail）
        assert "p1" not in runtime.state()["players"]
        assert not runtime.world.contains("player:p1")
    finally:
        _stop(server, runtime, writer)

# ---- Phase 6 静态托管 ----


def _start_static(tmp_path, static_dir):
    path = str(tmp_path / "events.jsonl")
    world, agents = build_demo_world(2)
    clock = Clock()
    writer = JsonlWriter(path)
    bus = EventBus(writer)
    llm = LoggedLLMClient(MockLLMClient(reply="walk around the town"), bus, model="mock")
    runtime = TownRuntime(agents=agents, world=world, clock=clock, llm=llm, bus=bus,
                          tick_interval=0.05)
    server = serve(runtime, host="127.0.0.1", port=0, static_dir=static_dir)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return runtime, server, thread, port, writer


def test_static_serves_index_html(tmp_path):
    static_dir = tmp_path / "dist"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<html><body>town</body></html>", encoding="utf-8")

    runtime, server, thread, port, writer = _start_static(tmp_path, str(static_dir))
    try:
        status, raw = _request(port, "GET", "/")
        assert status == 200
        assert b"<html" in raw
        assert b"town" in raw

        # /index.html 同样命中
        status2, raw2 = _request(port, "GET", "/index.html")
        assert status2 == 200
        assert raw2 == raw
    finally:
        _stop(server, runtime, writer)


def test_static_unknown_path_returns_404(tmp_path):
    static_dir = tmp_path / "dist"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<html></html>", encoding="utf-8")

    runtime, server, thread, port, writer = _start_static(tmp_path, str(static_dir))
    try:
        status, raw = _request(port, "GET", "/does-not-exist")
        assert status == 404
        assert json.loads(raw.decode("utf-8"))["error"]
    finally:
        _stop(server, runtime, writer)


def test_static_skipped_when_dir_missing(tmp_path):
    runtime, server, thread, port, writer = _start_static(tmp_path, str(tmp_path / "no-such-dir"))
    try:
        status, _ = _request(port, "GET", "/")
        assert status == 404
    finally:
        _stop(server, runtime, writer)


def test_static_blocks_path_traversal(tmp_path):
    static_dir = tmp_path / "dist"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<html></html>", encoding="utf-8")
    secret = tmp_path / "secret.txt"
    secret.write_text("SECRET-SENTINEL", encoding="utf-8")

    runtime, server, thread, port, writer = _start_static(tmp_path, str(static_dir))
    try:
        for path in ["/../secret.txt", "/..%2fsecret.txt", "/%2e%2e/secret.txt",
                     "/../engine/server/http.py", "/..\\secret.txt",
                     "/../../../../etc/passwd"]:
            status, raw = _request(port, "GET", path)
            assert status == 404, f"{path} 应被拒绝（目录穿越），实际 {status}"
            assert b"SECRET-SENTINEL" not in raw, f"{path} 泄漏了目录外文件内容"
            assert b"def _serve_static" not in raw, f"{path} 泄漏了引擎源码"
    finally:
        _stop(server, runtime, writer)


def test_static_serves_correct_mime(tmp_path):
    static_dir = tmp_path / "dist"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<html></html>", encoding="utf-8")
    (static_dir / "app.js").write_text("console.log(1)", encoding="utf-8")
    (static_dir / "style.css").write_text("body{}", encoding="utf-8")

    runtime, server, thread, port, writer = _start_static(tmp_path, str(static_dir))
    try:
        for path, expected in [("/", "text/html"), ("/index.html", "text/html"),
                               ("/app.js", "text/javascript"), ("/style.css", "text/css")]:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", path)
                resp = conn.getresponse()
                ct = resp.getheader("Content-Type") or ""
                assert ct.startswith(expected), f"{path} MIME={ct!r} 应前缀 {expected}"
                resp.read()
            finally:
                conn.close()
    finally:
        _stop(server, runtime, writer)


def test_map_endpoint_defaults_empty(tmp_path):
    runtime, server, thread, port, writer = _start(tmp_path)
    try:
        status, raw = _request(port, "GET", "/map")
        assert status == 200
        body = json.loads(raw.decode("utf-8"))
        # 未提供 map_content → 回退空地图，世界尺寸与运行时一致（build_demo_world 默认 20x20）
        assert body["world"] == {"width": 20, "height": 20}
        assert body["buildings"] == []
        assert body["roads"] == [] and body["decor"] == []
    finally:
        _stop(server, runtime, writer)


def test_map_endpoint_serves_content(tmp_path):
    content = {
        "schema_version": 1,
        "world": {"width": 20, "height": 20},
        "palette": {"grass": "#7cae6a"},
        "roads": [{"rect": [0.0, 9.0, 20.0, 2.0], "kind": "main"}],
        "plaza": {"center": [10.0, 10.0], "radius": 3.2},
        "ponds": [],
        "buildings": [
            {"id": "cafe", "name": "咖啡馆", "rect": [0.6, 0.6, 3.6, 2.8],
             "roof": "#c24f45", "wall": "#f4e3c1", "sign": "☕"},
        ],
        "lamps": [{"id": "l1", "pos": [7.4, 7.4]}],
        "decor": [{"kind": "tree", "pos": [4.4, 3.8]}],
    }
    runtime, server, thread, port, writer = _start(tmp_path, map_content=content)
    try:
        status, raw = _request(port, "GET", "/map")
        assert status == 200
        body = json.loads(raw.decode("utf-8"))
        assert body["buildings"][0]["id"] == "cafe"
        assert body["buildings"][0]["name"] == "咖啡馆"
        assert body["plaza"]["radius"] == 3.2
        assert body["decor"][0]["kind"] == "tree"
    finally:
        _stop(server, runtime, writer)

