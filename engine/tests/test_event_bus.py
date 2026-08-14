from engine.core.event import Event
from engine.core.event_bus import EventBus, State, fold_state
from engine.core.jsonl_writer import JsonlWriter


def test_emit_assigns_seq_and_folds(tmp_path):
    path = str(tmp_path / "events.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        bus.emit(Event(type="world.tick", tick=1, game_seconds=1.0))
        bus.emit(Event(type="world.tick", tick=2, game_seconds=2.0))
        assert bus.state.tick == 2
        assert bus.state.seq == 1
        assert bus.state.counts["world.tick"] == 2
        assert bus.seq == 2


def test_subscriber(tmp_path):
    path = str(tmp_path / "events.jsonl")
    seen = []
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        bus.subscribe(lambda e: seen.append(e.type))
        bus.emit(Event(type="world.tick"))
        assert seen == ["world.tick"]


def test_fold_state_pure():
    s = State()
    fold_state(s, Event(type="a", seq=0, tick=0))
    fold_state(s, Event(type="b", seq=1, tick=1))
    assert s.seq == 1
    assert s.counts == {"a": 1, "b": 1}
    assert s.last_type == "b"
