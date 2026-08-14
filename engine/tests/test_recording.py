from engine.llm.client import MockLLMClient
from engine.llm.recording import RecordingClient, ReplayClient, prompt_hash


def test_recording_and_replay():
    rec = RecordingClient(MockLLMClient(reply="hi"))
    resp1 = rec.chat([{"role": "user", "content": "hello"}])
    assert resp1.content == "hi"
    replay = ReplayClient(rec.records)
    resp2 = replay.chat([{"role": "user", "content": "hello"}])
    assert resp2.content == "hi"


def test_replay_miss_raises():
    replay = ReplayClient({})
    try:
        replay.chat([{"role": "user", "content": "unknown"}])
        assert False, "should raise"
    except KeyError:
        pass


def test_prompt_hash_differs_by_params():
    h1 = prompt_hash([{"role": "user", "content": "a"}], {"max_tokens": 10})
    h2 = prompt_hash([{"role": "user", "content": "a"}], {"max_tokens": 20})
    assert h1 != h2
