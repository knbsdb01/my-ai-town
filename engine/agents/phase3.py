"""Phase 3 编排：交互式循环（移动+言语传播）+ 反思 + 规划。"""
from __future__ import annotations

from typing import Any

from engine.core.clock import Clock
from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.world import World
from engine.llm.budget import TokenBudget

from .agent import Agent
from .interaction import world_tick_interactive
from .plan import plan_daily
from .reflect import reflect


def run_phase3_tick(
    agents: list[Agent],
    world: World,
    bus: EventBus,
    llm: Any,
    clock: Clock,
    k: int = 3,
    budget: TokenBudget | None = None,
    reflect_threshold: float = 20.0,
    plan_every: int = 6,
    move_step: float = 1.5,
    speak_radius: float = 6.0,
    world_facts: dict | None = None,
    world_context: str = "",
) -> None:
    # 1) 交互式 perceive→retrieve→decide→act（结构化动作 + 移动 + 言语传播）
    world_tick_interactive(
        agents, world, bus, llm, clock, k, budget,
        move_step=move_step, speak_radius=speak_radius, world_facts=world_facts,
    )

    # 2) 反思（阈值触发 + R15 冷却：两次反思间隔 ≥ 6 tick，防高频 LLM 开销）
    for a in agents:
        if clock.tick - a.last_reflect_tick < 6:
            continue
        reflect(a, llm, bus, clock, threshold=reflect_threshold)

    # 3) 规划（节奏触发，日界简化）
    if clock.tick > 0 and clock.tick % plan_every == 0:
        for a in agents:
            plan_daily(a, llm, bus, clock, world_context=world_context)
