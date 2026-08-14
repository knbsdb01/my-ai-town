"""EventBus：emit(event) → (a) 折叠状态 (b) 推订阅者 (c) 写 JSONL。"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field, asdict
from typing import Any, Callable

from .event import Event
from .jsonl_writer import JsonlWriter


@dataclass
class State:
    """投影状态：由事件流折叠而来（Phase 0 最小实现）。

    回放重建的状态与此一致即证明事件流可回放。
    """

    tick: int = 0
    game_seconds: float = 0.0
    seq: int = -1
    counts: dict[str, int] = field(default_factory=dict)
    last_type: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def fold_state(state: State, event: Event) -> State:
    """把一条事件折叠进状态（纯函数，运行态与回放共用）。"""
    state.seq = event.seq
    state.tick = event.tick
    state.game_seconds = event.game_seconds
    state.last_type = event.type
    state.counts[event.type] = state.counts.get(event.type, 0) + 1
    return state


Subscriber = Callable[[Event], None]


class EventBus:
    def __init__(self, writer: JsonlWriter, state: State | None = None):
        self.writer = writer
        self.state = state if state is not None else State()
        self._seq = 0
        self._subscribers: list[Subscriber] = []
        # 并发 emit（phase3 决策并发化后，llm.request/llm.response 等多线程写事件）：
        # 锁住 seq 分配 + fold + 订阅者 + 写盘整段，保证 seq 单调唯一、状态折叠与
        # 订阅者看到的顺序一致、JSONL 每行原子。
        self._lock = threading.Lock()

    @property
    def seq(self) -> int:
        return self._seq

    def subscribe(self, fn: Subscriber) -> None:
        self._subscribers.append(fn)

    def emit(self, event: Event) -> Event:
        with self._lock:
            # 写入端分配单调递增 seq
            event.seq = self._seq
            self._seq += 1
            # (a) 折叠进内存状态
            fold_state(self.state, event)
            # (b) 推给订阅者
            for fn in self._subscribers:
                fn(event)
            # (c) 写 JSONL（写入端 100% 落盘）
            self.writer.write(event.to_dict())
        return event
