"""tick 循环：serial 与 LLM 并发两个版本（agent 间并发、单 agent 内串行）。"""
from __future__ import annotations

import math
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


# 天气事实值 → 中文描述（zh agent 的感知用；en agent 保留英文原文）。
_WEATHER_ZH = {
    "sunny": "晴天", "clear": "晴", "cloudy": "多云", "rainy": "下雨",
    "snowy": "下雪", "thunderstorm": "雷雨", "storm": "暴风雨",
}


def _time_observation(game_seconds: float, language: str) -> str:
    """游戏内时间感知条目：zh 用时段+时分，en 用 HH:MM。"""
    hour = int(game_seconds % 86400) // 3600
    minute = int(game_seconds % 3600) // 60
    if language == "en":
        return f"It is {hour:02d}:{minute:02d}."
    if hour >= 23 or hour < 5:
        period = "深夜"
    elif hour < 8:
        period = "早晨"
    elif hour < 12:
        period = "上午"
    elif hour < 14:
        period = "中午"
    elif hour < 18:
        period = "下午"
    else:
        period = "傍晚"
    return f"现在是{period}{hour}点{minute:02d}分。"


def _weather_observation(weather: Any, language: str) -> str | None:
    """天气感知条目：zh 翻译成中文描述；未知值原样英文。"""
    if not isinstance(weather, str) or not weather.strip():
        return None
    if language == "zh":
        return f"外面的天气是{_WEATHER_ZH.get(weather.lower(), weather)}。"
    return f"It is {weather} outside."


def _perceive_retrieve(agent: Agent, world: World, bus: EventBus, clock: Clock, k: int,
                       world_facts: dict | None = None, places: dict | None = None):
    obs = agent.perceive(world)
    # 环境感知（时间/天气/附近地点）：让 NPC 对时间、天气等外在信息有真实感知。
    # 时间始终注入；天气取 world_facts（神视角/注入台设置）；附近地点在 2.0 格内提示。
    obs.append(_time_observation(clock.game_seconds, agent.language))
    if world_facts and "weather" in world_facts:
        weather_obs = _weather_observation(world_facts["weather"], agent.language)
        if weather_obs:
            obs.append(weather_obs)
    if places:
        for pid, p in places.items():
            d = math.hypot(agent.x - p.x, agent.y - p.y)
            if d <= 2.0:
                obs.append(f"我在{p.name}附近（约{d:.0f}步）。" if agent.language == "zh"
                           else f"I am near {p.name} (about {d:.0f} steps away).")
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
    agent.tick_regression()
    # 六欲/马斯洛：tier 1-2 需求 critical → 情绪冲击（每游戏小时结算一次，与衰减同频）
    from engine.agents.needs import critical_emotion_shocks
    _hour_ticks = max(1, round(3600 / clock.tick_duration))
    if clock.tick % _hour_ticks == 0:
        agent.apply_shocks(critical_emotion_shocks(agent.needs), clock.tick, bus)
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
