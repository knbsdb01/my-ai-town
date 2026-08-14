from engine.agents.agent import Agent
from engine.agents.demo import build_demo_world
from engine.agents.loop import agent_tick
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.core.replay import iter_events
from engine.llm.client import MockLLMClient


def test_perceive_reports_self():
    world, agents = build_demo_world(2)
    obs = agents[0].perceive(world)
    assert any("I am" in o for o in obs)


def test_decide_uses_llm():
    world, agents = build_demo_world(1)
    a = agents[0]
    decision, resp = a.decide(MockLLMClient(reply="greet Lucky"), ["I am Bob at (2.0, 2.0)."], [])
    assert decision == "greet Lucky"
    assert resp.content == "greet Lucky"


def test_agent_tick_emits_four_events(tmp_path):
    path = str(tmp_path / "e.jsonl")
    world, agents = build_demo_world(1)
    clock = Clock()
    clock.advance()
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        agent_tick(agents[0], world, bus, MockLLMClient(reply="walk"), clock, k=3)
    types = [e.type for e in iter_events(path)]
    assert types == ["agent.perceive", "agent.retrieve", "agent.decide", "agent.act"]


def test_retrieve_event_has_scoring_detail(tmp_path):
    path = str(tmp_path / "e.jsonl")
    world, agents = build_demo_world(1)
    clock = Clock()
    clock.advance()
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        agent_tick(agents[0], world, bus, MockLLMClient(reply="walk"), clock, k=3)
    ret = [e for e in iter_events(path) if e.type == "agent.retrieve"][0]
    assert "candidates" in ret.payload
    for c in ret.payload["candidates"]:
        assert {"description", "recency", "importance", "relevance", "total"} <= set(c)
