"""阶段 2：update_agent（改属性 + 清空记忆 + 原子写回 town.json + reset 还原）+ PUT /agent/<id> 端点。"""
import http.client
import json
import threading

import pytest

from engine.agents.demo import PERSONAS, build_demo_world
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.llm.client import MockLLMClient
from engine.memory.memory import Memory
from engine.server import TownRuntime, serve


def _make_content(tmp_path):
    """造一个带 2 个 agent 的 content JSON（2 空格缩进 + 末尾换行）。"""
    p = tmp_path / "town.json"
    data = {
        "world": {"width": 20, "height": 20},
        "agents": [
            {"id": "lucky", "name": "拉奇", "identity": "总是快乐又好奇，热爱奶酪和太空旅行",
             "language": "zh", "plan": "hear all the gossip", "x": 2, "y": 2,
             "seed_memories": [{"description": "拉奇刚从一趟前往奶酪星球的太空冒险中归来。", "importance": 7}]},
            {"id": "bob", "name": "鲍勃", "identity": "脾气暴躁，热爱树木和园艺", "language": "zh",
             "plan": "avoid people", "x": 5, "y": 6,
             "seed_memories": [{"description": "鲍勃暗自遗憾自己从没上过大学。", "importance": 8}]},
        ],
    }
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p


def _make_runtime(tmp_path, content_path):
    world, agents = build_demo_world(content_path=str(content_path))
    clock = Clock()
    writer = JsonlWriter(str(tmp_path / "events.jsonl"))
    bus = EventBus(writer)
    llm = MockLLMClient()
    runtime = TownRuntime(agents=agents, world=world, clock=clock, llm=llm, bus=bus,
                          content_path=str(content_path))
    return runtime


# ---------- update_agent：字段修改 / 校验 ----------

def test_update_agent_changes_fields_and_returns_detail(tmp_path):
    p = _make_content(tmp_path)
    runtime = _make_runtime(tmp_path, p)
    detail = runtime.update_agent("lucky", fields={"name": "幸运儿", "identity": "新的身份", "language": "en"})
    assert detail["name"] == "幸运儿"
    assert detail["identity"] == "新的身份"
    assert detail["language"] == "en"
    a = runtime.town.agents["lucky"]
    assert a.name == "幸运儿" and a.identity == "新的身份" and a.language == "en"


def test_update_agent_invalid_language_raises(tmp_path):
    p = _make_content(tmp_path)
    runtime = _make_runtime(tmp_path, p)
    with pytest.raises(ValueError, match="zh.*en"):
        runtime.update_agent("lucky", fields={"language": "fr"})
    # 校验失败不落盘：文件里 language 仍为 zh
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["agents"][0]["language"] == "zh"


def test_update_agent_empty_fields_raises(tmp_path):
    p = _make_content(tmp_path)
    runtime = _make_runtime(tmp_path, p)
    with pytest.raises(ValueError):
        runtime.update_agent("lucky", fields={})
    with pytest.raises(ValueError):
        runtime.update_agent("lucky")


def test_update_agent_missing_agent_raises_keyerror(tmp_path):
    p = _make_content(tmp_path)
    runtime = _make_runtime(tmp_path, p)
    with pytest.raises(KeyError):
        runtime.update_agent("ghost", fields={"name": "x"})


# ---------- update_agent：清空记忆及关联状态 ----------

def test_update_agent_clears_memory_and_related_state(tmp_path):
    p = _make_content(tmp_path)
    runtime = _make_runtime(tmp_path, p)
    a = runtime.town.agents["lucky"]
    # 先塞入记忆 + 关联状态（含 seed_memories 与运行时累积）
    a.memory.add(Memory("旧记忆", 1, 1, importance=5.0))
    a.daily_goals = ["旧目标"]
    a.recent_speech = ["旧发言"]
    a.directive = "go to fountain"
    a.stuck_ticks = 2
    detail = runtime.update_agent("lucky", fields={"name": "新名字"})
    assert detail["memories"] == []          # 记忆全部清空（含 seed_memories）
    assert a.memory.memories == []
    assert a.daily_goals == []
    assert a.recent_speech == []
    assert a.heard == []
    assert a.directive is None
    assert a.last_reflect_tick == 0
    assert a.stuck_ticks == 0
    assert a.consecutive_move_away == 0
    assert a.last_move_target is None
    assert a.consecutive_same_target == 0
    assert a.chase_fatigue is False


# ---------- update_agent：持久化写回 town.json ----------

def test_update_agent_persists_to_town_json(tmp_path):
    p = _make_content(tmp_path)
    runtime = _make_runtime(tmp_path, p)
    runtime.update_agent("lucky", fields={"name": "幸运儿", "identity": "新的身份", "language": "en"})

    data = json.loads(p.read_text(encoding="utf-8"))
    entry = data["agents"][0]
    assert entry["id"] == "lucky"
    assert entry["name"] == "幸运儿"
    assert entry["identity"] == "新的身份"
    assert entry["language"] == "en"
    # 其余字段原样：plan / x / y / seed_memories
    assert entry["plan"] == "hear all the gossip"
    assert entry["x"] == 2 and entry["y"] == 2
    assert entry["seed_memories"] == [{"description": "拉奇刚从一趟前往奶酪星球的太空冒险中归来。", "importance": 7}]
    # world 与其他 agent 原样（阶段 B：写回同时同步 max_energy/home）
    assert data["world"] == {"width": 20, "height": 20}
    assert data["agents"][1] == {"id": "bob", "name": "鲍勃", "identity": "脾气暴躁，热爱树木和园艺",
                                 "language": "zh", "plan": "avoid people", "x": 5, "y": 6,
                                 "max_energy": 100.0, "home": "", "profession": "", "workplace": "",
                                 "interests": [],
                                 "seed_memories": [{"description": "鲍勃暗自遗憾自己从没上过大学。", "importance": 8}]}
    # 保持 2 空格缩进
    raw = p.read_text(encoding="utf-8")
    assert '  "world": {' in raw
    assert '    "name": "幸运儿"' in raw


def test_update_agent_reset_restores_persona(tmp_path):
    p = _make_content(tmp_path)
    runtime = _make_runtime(tmp_path, p)
    runtime.update_agent("lucky", fields={"name": "改过的", "identity": "改过的身份", "language": "en"})
    detail = runtime.update_agent("lucky", reset=True)
    persona = next(x for x in PERSONAS if x["id"] == "lucky")
    assert detail["name"] == persona["name"] == "拉奇"
    assert detail["identity"] == persona["identity"]
    assert detail["language"] == persona.get("language", "zh") == "zh"
    # reset 也写回文件
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["agents"][0]["name"] == "拉奇"
    assert data["agents"][0]["language"] == "zh"


def test_update_agent_without_content_path_works(tmp_path):
    """未提供 content_path（内置人设模式）→ 正常修改但不写文件、不抛异常。"""
    world, agents = build_demo_world(1)
    clock = Clock()
    writer = JsonlWriter(str(tmp_path / "e.jsonl"))
    bus = EventBus(writer)
    llm = MockLLMClient()
    runtime = TownRuntime(agents=agents, world=world, clock=clock, llm=llm, bus=bus)
    detail = runtime.update_agent("lucky", fields={"name": "无文件模式"})
    assert detail["name"] == "无文件模式"
    assert detail["language"] == "zh"


# ---------- HTTP：PUT /agent/<id> ----------

def _start_server(tmp_path, content_path):
    world, agents = build_demo_world(content_path=str(content_path))
    clock = Clock()
    writer = JsonlWriter(str(tmp_path / "events.jsonl"))
    bus = EventBus(writer)
    llm = MockLLMClient()
    runtime = TownRuntime(agents=agents, world=world, clock=clock, llm=llm, bus=bus,
                          content_path=str(content_path))
    server = serve(runtime, host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return runtime, server, thread, port, writer


def _stop(server, thread, writer):
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)
    writer.close()


def _request(port, method, path, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        headers = {"Content-Type": "application/json"} if body is not None else {}
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        parsed = json.loads(raw.decode("utf-8")) if raw else None
        return resp.status, parsed, dict(resp.getheaders())
    finally:
        conn.close()


def test_put_agent_endpoint_ok(tmp_path):
    p = _make_content(tmp_path)
    runtime, server, thread, port, writer = _start_server(tmp_path, p)
    try:
        status, body, _ = _request(port, "PUT", "/agent/lucky",
                                   json.dumps({"fields": {"language": "en"}}))
        assert status == 200
        assert body["ok"] is True
        assert body["agent"]["language"] == "en"
        assert runtime.town.agents["lucky"].language == "en"
        # 已写回文件
        data = json.loads(p.read_text(encoding="utf-8"))
        assert data["agents"][0]["language"] == "en"
    finally:
        _stop(server, thread, writer)


def test_put_agent_reset_via_http(tmp_path):
    p = _make_content(tmp_path)
    runtime, server, thread, port, writer = _start_server(tmp_path, p)
    try:
        status, body, _ = _request(port, "PUT", "/agent/lucky",
                                   json.dumps({"fields": {"name": "临时名"}, "reset": True}))
        assert status == 200
        assert body["agent"]["name"] == "拉奇"
        assert body["agent"]["language"] == "zh"
    finally:
        _stop(server, thread, writer)


def test_put_agent_invalid_language_400(tmp_path):
    p = _make_content(tmp_path)
    runtime, server, thread, port, writer = _start_server(tmp_path, p)
    try:
        status, body, _ = _request(port, "PUT", "/agent/lucky",
                                   json.dumps({"fields": {"language": "fr"}}))
        assert status == 400
        assert body["ok"] is False
        assert "zh" in body["error"]
    finally:
        _stop(server, thread, writer)


def test_put_agent_missing_404(tmp_path):
    p = _make_content(tmp_path)
    runtime, server, thread, port, writer = _start_server(tmp_path, p)
    try:
        status, body, _ = _request(port, "PUT", "/agent/ghost",
                                   json.dumps({"fields": {"name": "x"}}))
        assert status == 404
        assert body["error"]
    finally:
        _stop(server, thread, writer)


def test_put_agent_wrong_path_404(tmp_path):
    p = _make_content(tmp_path)
    runtime, server, thread, port, writer = _start_server(tmp_path, p)
    try:
        status, body, _ = _request(port, "PUT", "/command",
                                   json.dumps({"fields": {"name": "x"}}))
        assert status == 404
        assert body["error"]
    finally:
        _stop(server, thread, writer)


def test_put_agent_options_preflight_allow_put(tmp_path):
    p = _make_content(tmp_path)
    runtime, server, thread, port, writer = _start_server(tmp_path, p)
    try:
        status, _, headers = _request(port, "OPTIONS", "/agent/lucky")
        assert status == 204
        assert "PUT" in headers.get("Access-Control-Allow-Methods", "")
    finally:
        _stop(server, thread, writer)
