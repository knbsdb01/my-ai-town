"""触发调度：按固定 tick 间隔 emit system.trigger（Q23 外部 AI 介入节奏）。"""
from __future__ import annotations

from engine.core.clock import Clock
from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType


class TriggerScheduler:
    """每隔 interval_ticks 个 tick 触发一次 system.trigger 事件。

    maybe_trigger(clock)：当 clock.tick > 0 且 clock.tick % interval_ticks == 0 时，
    emit 一条 system.trigger（payload 含 tick 与 kind="external_ai"），返回 True；
    否则不 emit、返回 False。
    """

    def __init__(self, bus: EventBus, interval_ticks: int = 100):
        if interval_ticks <= 0:
            raise ValueError("interval_ticks must be > 0")
        self.bus = bus
        self.interval_ticks = interval_ticks

    def maybe_trigger(self, clock: Clock) -> bool:
        if clock.tick > 0 and clock.tick % self.interval_ticks == 0:
            self.bus.emit(Event(
                type=EventType.SYSTEM_TRIGGER,
                tick=clock.tick,
                game_seconds=clock.game_seconds,
                ts_game=clock.ts_game,
                payload={"tick": clock.tick, "kind": "external_ai"},
            ))
            return True
        return False
