from engine.agents.agent import Agent
from engine.agents.reflect import reflect, should_reflect
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.core.replay import iter_events
from engine.llm.client import MockLLMClient
from engine.memory.memory import Memory


def test_should_reflect_threshold():
    a = Agent(agent_id="x", name="X", identity="", plan="", x=0, y=0)
    a.memory.add(Memory("a", 1, 1, importance=9.0))
    a.memory.add(Memory("b", 2, 2, importance=9.0))
    assert should_reflect(a, 15.0)
    assert not should_reflect(a, 20.0)


def test_reflect_generates_insights(tmp_path):
    path = str(tmp_path / "e.jsonl")
    a = Agent(agent_id="x", name="X", identity="", plan="", x=0, y=0)
    a.memory.add(Memory("X likes cheese", 1, 1, importance=9.0))
    a.memory.add(Memory("X is lonely", 2, 2, importance=9.0))
    clock = Clock()
    clock.advance()
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = MockLLMClient(reply='[{"insight":"X seeks company","statementIds":[0,1]}]')
        refs = reflect(a, llm, bus, clock, threshold=10.0)
    assert len(refs) == 1
    assert refs[0].insight == "X seeks company"
    assert any(m.memory_type == "reflection" for m in a.memory.memories)
    types = [e.type for e in iter_events(path)]
    assert "agent.reflect" in types
