"""回放：从 JSONL 读回事件序列，重建状态。"""
from __future__ import annotations

import json
from typing import Iterator

from .event import Event
from .event_bus import State, fold_state


def iter_events(path: str) -> Iterator[Event]:
    """逐行读回事件（懒加载，跳过空行）。"""
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            yield Event.from_dict(json.loads(line))


def rebuild_state(path: str) -> State:
    """从 JSONL 重建投影状态（空态 + fold）。"""
    state = State()
    for event in iter_events(path):
        fold_state(state, event)
    return state
