"""快照 + 旧事件压缩归档（compaction）。"""
from __future__ import annotations

import gzip
import json
import os
from dataclasses import dataclass
from typing import Any

from .replay import iter_events


@dataclass
class Snapshot:
    tick: int
    game_seconds: float
    state: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"tick": self.tick, "game_seconds": self.game_seconds, "state": self.state}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Snapshot":
        return cls(tick=d["tick"], game_seconds=d["game_seconds"], state=d["state"])


def save_snapshot(snapshot: Snapshot, path: str) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(snapshot.to_dict(), f, ensure_ascii=False)


def load_snapshot(path: str) -> Snapshot:
    with open(path, "r", encoding="utf-8") as f:
        return Snapshot.from_dict(json.load(f))


def compact_events(events_path: str, up_to_tick: int, archive_path: str) -> tuple[int, int]:
    """把 tick <= up_to_tick 的事件归档到 gzip jsonl，events_path 只保留剩余事件。

    返回 (归档条数, 剩余条数)。
    """
    events = list(iter_events(events_path))
    archive = [e for e in events if e.tick <= up_to_tick]
    remaining = [e for e in events if e.tick > up_to_tick]

    parent = os.path.dirname(archive_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with gzip.open(archive_path, "wt", encoding="utf-8") as f:
        for e in archive:
            f.write(json.dumps(e.to_dict(), ensure_ascii=False, separators=(",", ":")) + "\n")

    tmp = events_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for e in remaining:
            f.write(json.dumps(e.to_dict(), ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(tmp, events_path)
    return len(archive), len(remaining)
