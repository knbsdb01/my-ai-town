from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.core.replay import rebuild_state, iter_events


def test_replay_rebuilds_same_state(tmp_path):
    path = str(tmp_path / "events.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        for i in range(1, 6):
            bus.emit(Event(type="world.tick", tick=i, game_seconds=float(i)))
        runtime = bus.state.to_dict()
    replayed = rebuild_state(path).to_dict()
    assert replayed == runtime


def test_replay_iterates_events(tmp_path):
    path = str(tmp_path / "events.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        bus.emit(Event(type="a"))
        bus.emit(Event(type="b"))
    types = [e.type for e in iter_events(path)]
    assert types == ["a", "b"]
