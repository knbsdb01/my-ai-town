"""触发调度 TriggerScheduler（Q23）的单元测试。

覆盖：
- tick 到 interval 整数倍时 maybe_trigger 返回 True 且 emit system.trigger
- 非整数倍返回 False 且不 emit
- tick=0 不触发（clock.tick > 0 门槛）
- interval_ticks <= 0 抛 ValueError
"""
import pytest

from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.jsonl_writer import JsonlWriter
from engine.triggers import TriggerScheduler


def _clock_at(tick):
    clock = Clock()
    clock.seek(tick=tick)
    return clock


def test_maybe_trigger_emits_at_interval_multiple(tmp_path):
    collected = []
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        bus.subscribe(collected.append)
        sched = TriggerScheduler(bus, interval_ticks=100)
        assert sched.maybe_trigger(_clock_at(200)) is True
    triggers = [e for e in collected if e.type == EventType.SYSTEM_TRIGGER]
    assert len(triggers) == 1
    e = triggers[0]
    assert e.payload["tick"] == 200
    assert e.payload["kind"] == "external_ai"
    assert e.tick == 200


def test_maybe_trigger_false_and_no_emit_on_non_multiple(tmp_path):
    collected = []
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        bus.subscribe(collected.append)
        sched = TriggerScheduler(bus, interval_ticks=100)
        assert sched.maybe_trigger(_clock_at(150)) is False
    assert [e for e in collected if e.type == EventType.SYSTEM_TRIGGER] == []


def test_maybe_trigger_false_at_tick_zero(tmp_path):
    collected = []
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        bus.subscribe(collected.append)
        sched = TriggerScheduler(bus, interval_ticks=100)
        assert sched.maybe_trigger(_clock_at(0)) is False
    assert [e for e in collected if e.type == EventType.SYSTEM_TRIGGER] == []


def test_invalid_interval_raises(tmp_path):
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        with pytest.raises(ValueError):
            TriggerScheduler(bus, interval_ticks=0)


def test_consecutive_ticks_trigger_exactly_once_per_interval(tmp_path):
    collected = []
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        bus.subscribe(collected.append)
        sched = TriggerScheduler(bus, interval_ticks=10)
        clock = Clock()
        for _ in range(25):
            clock.advance()
            sched.maybe_trigger(clock)
    triggers = [e for e in collected if e.type == EventType.SYSTEM_TRIGGER]
    assert [e.tick for e in triggers] == [10, 20]
    assert len(triggers) == 2
