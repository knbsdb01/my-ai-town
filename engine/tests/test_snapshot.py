import gzip
import json

from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.core.replay import iter_events
from engine.core.snapshot import Snapshot, compact_events, load_snapshot, save_snapshot


def test_snapshot_roundtrip(tmp_path):
    p = str(tmp_path / "snap.json")
    snap = Snapshot(tick=10, game_seconds=100.0, state={"facts": {"weather": "sunny"}})
    save_snapshot(snap, p)
    loaded = load_snapshot(p)
    assert loaded.tick == 10
    assert loaded.state["facts"]["weather"] == "sunny"


def test_compact_events(tmp_path):
    path = str(tmp_path / "e.jsonl")
    archive = str(tmp_path / "a.jsonl.gz")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        for t in range(5):
            bus.emit(Event(type="world.tick", tick=t))
    archived, remaining = compact_events(path, up_to_tick=2, archive_path=archive)
    assert archived == 3
    assert remaining == 2
    with gzip.open(archive, "rt", encoding="utf-8") as f:
        lines = [json.loads(l) for l in f if l.strip()]
    assert len(lines) == 3
    assert [e.tick for e in iter_events(path)] == [3, 4]
