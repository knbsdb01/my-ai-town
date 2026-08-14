"""tick 循环：serial 与 LLM 并发两个版本（agent 间并发、单 agent 内串行）。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

from engine.core.clock import Clock
from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.world import World
from engine.llm.budget import TokenBudget
from engine.memory.memory import Memory

from .agent import Agent


def _context(clock: Clock, agent: Agent) -> dict[str, Any]:
    return {
        "tick": clock.tick,
        "game_seconds": clock.game_seconds,
        "ts_game": clock.ts_game,
        "agent_id": agent.agent_id,
    }


def _perceive_retrieve(agent: Agent, world: World, bus: EventBus, clock: Clock, k: int, world_facts: dict | None = None):
    obs = agent.perceive(world)
    # W2-5：天气注入感知——perceive 之后若 world_facts 含 weather，把天气追加进 obs，
    # 使其进入 agent.perceive 事件 payload（可观测）并参与后续检索 query。
    if world_facts and "weather" in world_facts:
        obs.append(f"It is {world_facts['weather']} outside.")
    bus.emit(Event(
        type=EventType.AGENT_PERCEIVE,
        severity="debug",
        payload={"observations": obs, "position": [agent.x, agent.y]},
        **_context(clock, agent),
    ))
    query = " ".join(obs)
    scored = agent.retrieve(query, k, clock.tick)
    bus.emit(Event(
        type=EventType.AGENT_RETRIEVE,
        severity="debug",
        payload={
            "query": query,
            "candidates": [
                {
                    "description": s.memory.description,
                    "memory_type": s.memory.memory_type,
                    "recency": round(s.recency, 4),
                    "importance": round(s.importance, 4),
                    "relevance": round(s.relevance, 4),
                    "total": round(s.total, 4),
                }
                for s in scored
            ],
        },
        **_context(clock, agent),
    ))
    return obs, scored


def _apply_decision(agent: Agent, obs: list[str], scored, decision: str, bus: EventBus, clock: Clock):
    bus.emit(Event(
        type=EventType.AGENT_DECIDE,
        payload={"decision": decision, "memories_used": [s.memory.description for s in scored]},
        **_context(clock, agent),
    ))
    bus.emit(Event(
        type=EventType.AGENT_ACT,
        payload={"action": decision},
        **_context(clock, agent),
    ))
    agent.memory.add(Memory(
        description=f"{agent.name} acted: {decision}",
        created_tick=clock.tick,
        last_access_tick=clock.tick,
        importance=5.0,
        memory_type="observation",
    ))


def agent_tick(agent: Agent, world: World, bus: EventBus, llm: Any, clock: Clock, k: int = 3, budget: TokenBudget | None = None) -> str:
    obs, scored = _perceive_retrieve(agent, world, bus, clock, k)
    if agent.directive is not None:
        # 神视角直接注入动作（Q6.3 direct_agent）
        decision = agent.directive
        agent.directive = None
    elif budget is not None and budget.exhausted:
        decision = "idle (token budget exhausted)"
    else:
        decision, resp = agent.decide(llm, obs, scored, event_context=_context(clock, agent))
        if budget is not None:
            budget.record(resp.total_tokens)
    _apply_decision(agent, obs, scored, decision, bus, clock)
    return decision


def world_tick(agents: list[Agent], world: World, bus: EventBus, llm: Any, clock: Clock, k: int = 3, budget: TokenBudget | None = None) -> None:
    """串行推进所有 agent（确定性，Phase 1 默认）。"""
    for a in agents:
        agent_tick(a, world, bus, llm, clock, k, budget)


def world_tick_concurrent(agents: list[Agent], world: World, bus: EventBus, llm: Any, clock: Clock, k: int = 3, budget: TokenBudget | None = None, max_workers: int = 8) -> None:
    """LLM 并发推进：perceive/retrieve 串行确定，decide 并发，apply 按 agent 顺序确定。"""
    prepared = []
    for a in agents:
        obs, scored = _perceive_retrieve(a, world, bus, clock, k)
        prepared.append((a, obs, scored))

    def _call(item):
        a, obs, scored = item
        if budget is not None and budget.exhausted:
            return "idle (token budget exhausted)", 0
        decision, resp = a.decide(llm, obs, scored, event_context=_context(clock, a))
        return decision, resp.total_tokens

    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        results = list(ex.map(_call, prepared))

    for (a, obs, scored), (decision, tokens) in zip(prepared, results):
        if budget is not None:
            budget.record(tokens)
        _apply_decision(a, obs, scored, decision, bus, clock)
