from engine.agents.agent import Agent
from engine.agents.dialogue import converse
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.core.replay import iter_events
from engine.llm.client import MockLLMClient


def test_converse(tmp_path):
    path = str(tmp_path / "e.jsonl")
    a = Agent(agent_id="a", name="A", identity="friendly", plan="", x=0, y=0)
    b = Agent(agent_id="b", name="B", identity="grumpy", plan="", x=1, y=1)
    clock = Clock()
    clock.advance()
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = MockLLMClient(reply="hello there")
        history = converse(a, b, llm, bus, clock, max_turns=4)
    assert len(history) == 4
    speaks = [e for e in iter_events(path) if e.type == "agent.speak"]
    assert len(speaks) == 4
    assert speaks[0].payload["speaker"] == "A"
