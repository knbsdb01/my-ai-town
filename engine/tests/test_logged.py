from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.core.replay import iter_events
from engine.llm.client import MockLLMClient
from engine.llm.logged import LoggedLLMClient


def test_logged_emits_request_response(tmp_path):
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = LoggedLLMClient(MockLLMClient(reply="hi"), bus, model="mock")
        resp = llm.chat([{"role": "user", "content": "hello"}])
        assert resp.content == "hi"
    events = list(iter_events(path))
    assert [e.type for e in events] == ["llm.request", "llm.response"]
    req = events[0]
    assert req.payload["messages"][0]["content"] == "hello"
    assert req.correlation_id == events[1].correlation_id


def test_logged_full_prompt_and_tokens(tmp_path):
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = LoggedLLMClient(MockLLMClient(reply="hi"), bus, model="mock")
        llm.chat([{"role": "user", "content": "how are you"}])
    resp = list(iter_events(path))[1]
    assert resp.payload["content"] == "hi"
    assert resp.payload["total_tokens"] > 0
