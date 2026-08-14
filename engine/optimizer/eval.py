"""平行评估：对多套参数各自 fork 一个独立世界跑 ticks，返回确定性 gate 指标（Phase 5c）。

每个 param_set 独立构造 world + EventBus（临时 JSONL）+ MockLLMClient（确定性）+ Clock，
订阅收集全部事件后经 compute_metrics 得到 4 个客观 gate 指标。
mock 无随机，同一 param_set 跑两次结果（params/metrics/n_events）完全一致。
"""
from __future__ import annotations

import os
import tempfile
from typing import Any

from engine.agents.demo import build_demo_world
from engine.agents.phase3 import run_phase3_tick
from engine.core.clock import Clock
from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.jsonl_writer import JsonlWriter
from engine.llm.client import MockLLMClient
from engine.metrics import compute_metrics


def _evaluate_one(param_set: dict[str, Any], ticks: int, n_agents: int) -> dict[str, Any]:
    """对单套参数独立 fork 世界，跑 ticks 个 tick 后返回 {params, metrics, n_events}。"""
    world, agents = build_demo_world(n_agents)
    clock = Clock()
    llm = MockLLMClient()  # 固定 reply，无随机 → 确定性
    events: list[Event] = []

    # 临时文件落盘事件流（满足 EventBus 写入端 100% 落盘契约），结束后自动清理。
    with tempfile.TemporaryDirectory() as tmp:
        with JsonlWriter(os.path.join(tmp, "events.jsonl")) as writer:
            bus = EventBus(writer)
            bus.subscribe(events.append)
            for _ in range(ticks):
                clock.advance()
                bus.emit(Event(
                    type=EventType.WORLD_TICK,
                    tick=clock.tick,
                    game_seconds=clock.game_seconds,
                    ts_game=clock.ts_game,
                ))
                run_phase3_tick(
                    agents,
                    world,
                    bus,
                    llm,
                    clock,
                    k=param_set.get("k", 3),
                    reflect_threshold=param_set.get("reflect_threshold", 20.0),
                    move_step=param_set.get("move_step", 1.5),
                    speak_radius=param_set.get("speak_radius", 6.0),
                )

    metrics = compute_metrics(events)
    return {
        "params": dict(param_set),
        "metrics": metrics,
        "n_events": len(events),
    }


def parallel_evaluate(
    param_sets: list[dict],
    *,
    ticks: int = 5,
    agents: int = 4,
) -> list[dict]:
    """对每套参数独立评估，返回与 param_sets 顺序一致的 [{params, metrics, n_events}]。

    param_set 可含 k / reflect_threshold / move_step / speak_radius，未指定用默认值；
    其余键原样保留在返回的 params 中（不影响本次评估）。
    """
    return [_evaluate_one(ps, ticks, agents) for ps in param_sets]
