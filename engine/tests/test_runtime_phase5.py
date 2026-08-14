"""Phase 5 最小接线测试：TriggerScheduler 接入运行时 + metrics_payload 四 gate 指标。

此前 TriggerScheduler / compute_metrics 只有库级单测，从未在运行时被实例化/暴露，
本文件通过手动推 tick（与 runtime._run 同体）+ MockLLM 验证运行时接线。
"""
from __future__ import annotations

import time

from engine.agents.demo import build_demo_world
from engine.agents.phase3 import run_phase3_tick
from engine.core.clock import Clock
from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.jsonl_writer import JsonlWriter
from engine.llm.client import MockLLMClient
from engine.llm.logged import LoggedLLMClient
from engine.server.runtime import TownRuntime
from engine.triggers.triggers import TriggerScheduler


def _make_runtime(tmp_path, reply='{"action":"idle"}', n: int = 5):
    world, agents = build_demo_world(n)
    clock = Clock(tick_duration=300.0)
    writer = JsonlWriter(str(tmp_path / "events.jsonl"))
    bus = EventBus(writer)
    llm = LoggedLLMClient(MockLLMClient(reply=reply), bus, model="mock")
    rt = TownRuntime(agents=agents, world=world, clock=clock, llm=llm, bus=bus,
                     tick_interval=0.05)
    return rt, writer


def _tick(rt: TownRuntime) -> None:
    """手动推一拍：与 runtime._run 的 tick 体一致（含 Phase 5 trigger 接线）。"""
    rt.clock.advance()
    rt.triggers.maybe_trigger(rt.clock)
    rt.bus.emit(Event(
        type=EventType.WORLD_TICK,
        tick=rt.clock.tick,
        game_seconds=rt.clock.game_seconds,
        ts_game=rt.clock.ts_game,
        payload={},
    ))
    run_phase3_tick(rt.agents, rt.world, rt.bus, rt._active_llm(), rt.clock, k=3,
                    world_facts=rt.town.facts, world_context=rt.world_context or "",
                    places=rt.places, conversations=rt.conversations,
                    night_rhythm=rt.night_rhythm)


def test_trigger_scheduler_wired_into_runtime(tmp_path):
    rt, writer = _make_runtime(tmp_path)
    try:
        # 接线检查：__init__ 里已实例化，且 interval_ticks=100
        assert isinstance(rt.triggers, TriggerScheduler)
        assert rt.triggers.interval_ticks == 100

        for _ in range(99):
            _tick(rt)
        triggers = [e for e in rt.recent_events() if e.get("type") == "system.trigger"]
        assert triggers == [], "第 99 tick 前不应有 system.trigger 事件"

        _tick(rt)  # 第 100 tick
        triggers = [e for e in rt.recent_events() if e.get("type") == "system.trigger"]
        assert len(triggers) == 1, "第 100 tick 应恰好 emit 1 条 system.trigger"
        assert triggers[0]["payload"]["kind"] == "external_ai"
        assert triggers[0]["tick"] == 100
    finally:
        writer.close()


def test_trigger_fires_in_real_tick_thread(tmp_path):
    """_run 线程级接线：真实 daemon tick 线程每 100 tick emit system.trigger。

    此前只手动推 tick 验证 TriggerScheduler 接线，未验证 runtime.start() 的真实线程
    会按节奏触发；本测试启动真实线程跑 100+ tick，确认第一条 system.trigger 落在
    tick % 100 == 0 且 payload.kind == external_ai。时间边界放宽（3s）+ 条件等待兜底。
    """
    world, agents = build_demo_world(3)
    clock = Clock(tick_duration=300.0)
    writer = JsonlWriter(str(tmp_path / "events.jsonl"))
    bus = EventBus(writer)
    # 直接用 MockLLMClient（无网络，决策恒 idle）：线程只验证 trigger 接线，不依赖 LLM 内容。
    llm = MockLLMClient(reply='{"action":"idle"}')
    rt = TownRuntime(agents=agents, world=world, clock=clock, llm=llm, bus=bus,
                     tick_interval=0.01)
    try:
        rt.start()
        try:
            deadline = time.monotonic() + 3.0
            triggers: list[dict] = []
            while time.monotonic() < deadline:
                triggers = [e for e in rt.recent_events() if e.get("type") == "system.trigger"]
                if triggers:
                    break
                time.sleep(0.1)
            # 3 秒内无 trigger 再等 2 秒兜底（CI 慢机）
            if not triggers:
                time.sleep(2.0)
        finally:
            rt.stop()
        triggers = [e for e in rt.recent_events() if e.get("type") == "system.trigger"]
        assert triggers, "真实 tick 线程应在 100 tick 后 emit system.trigger"
        first = triggers[0]
        assert first["tick"] % 100 == 0, f"首条 trigger 应落在 100 的整数倍 tick，实为 {first['tick']}"
        assert first["payload"]["kind"] == "external_ai"
    finally:
        writer.close()


def test_metrics_payload_returns_four_gate_metrics(tmp_path):
    rt, writer = _make_runtime(tmp_path, reply="walk around the town")
    try:
        for _ in range(5):
            _tick(rt)
        m = rt.metrics_payload()
        gate_keys = {"relation_density", "diffusion_rate",
                     "dialogue_relevance", "behavior_consistency"}
        assert set(m) >= gate_keys, f"缺 gate 指标键: {gate_keys - set(m)}"
        for key in gate_keys:
            assert 0.0 <= m[key] <= 1.0, f"{key} 越界: {m[key]!r}"
        assert m["n_agents"] > 0
    finally:
        writer.close()
