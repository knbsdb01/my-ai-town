from engine.agents.agent import Agent
from engine.agents.plan import plan_daily
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.core.replay import iter_events
from engine.llm.client import MockLLMClient


def test_plan_daily(tmp_path):
    path = str(tmp_path / "e.jsonl")
    a = Agent(agent_id="x", name="X", identity="", plan="", x=0, y=0)
    clock = Clock()
    clock.advance()
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = MockLLMClient(reply='["have breakfast","chat"]')
        goals = plan_daily(a, llm, bus, clock)
    assert goals == ["have breakfast", "chat"]
    assert any(m.memory_type == "plan" for m in a.memory.memories)
    types = [e.type for e in iter_events(path)]
    assert "agent.plan" in types


def _plan_once(tmp_path, reply):
    path = str(tmp_path / "e.jsonl")
    a = Agent(agent_id="x", name="X", identity="", plan="", x=0, y=0)
    clock = Clock()
    clock.advance()
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = MockLLMClient(reply=reply)
        goals = plan_daily(a, llm, bus, clock)
    plan_mem = next(m for m in a.memory.memories if m.memory_type == "plan")
    return goals, plan_mem


def test_plan_daily_parses_markdown_fenced_json_array(tmp_path):
    raw = '```json\n["have breakfast","chat"]\n```'
    goals, mem = _plan_once(tmp_path, raw)
    assert goals == ["have breakfast", "chat"]
    assert mem.metadata["raw"] == raw


def test_plan_daily_parses_json_object_with_list_field(tmp_path):
    raw = '{"list": ["have breakfast", "chat", "walk"]}'
    goals, mem = _plan_once(tmp_path, raw)
    assert goals == ["have breakfast", "chat", "walk"]
    assert mem.metadata["raw"] == raw


def test_plan_daily_falls_back_to_raw_lines_not_placeholder(tmp_path):
    raw = "have breakfast\nchat with a neighbor\nwalk the dog"
    goals, mem = _plan_once(tmp_path, raw)
    assert goals == ["have breakfast", "chat with a neighbor", "walk the dog"]
    assert "go about the day" not in goals
    assert mem.metadata["raw"] == raw
