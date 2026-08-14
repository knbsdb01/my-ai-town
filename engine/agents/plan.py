"""规划：日计划生成（论文 §4.2）。Phase 3 实现日计划 + 子目标列表。"""
from __future__ import annotations

import json
from typing import Any

from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.memory.memory import Memory

from .agent import Agent
from .persona import build_persona_prompt


# 世界上下文缺省句：plan 未注入内容驱动的 world_context 时，用这段乡村设定防幻觉。
DEFAULT_WORLD_CONTEXT = (
    "a small rural village with a cafe, library, clinic, workshop and houses; "
    "no phones, email, cars or buses exist here."
)


def _parse_goals(raw: str) -> list[str]:
    """健壮解析 LLM 返回的日计划：去掉 markdown 代码块围栏，支持 JSON 数组、
    含 list 字段的 JSON 对象，以及纯文本行；失败时按行拆分原文而非空泛占位。
    """
    # 去掉围栏行（```json / ```）与空行，再清理残留反引号
    lines = [ln for ln in raw.splitlines() if ln.strip() and not ln.strip().startswith("```")]
    text = "\n".join(lines).strip().replace("```", "").strip()

    goals: list[str] = []

    # 1) 整段 JSON：数组或含 list 字段的对象
    parsed: Any = None
    try:
        parsed = json.loads(text)
    except Exception:
        parsed = None
    if isinstance(parsed, list):
        goals = [str(g).strip() for g in parsed if str(g).strip()]
    elif isinstance(parsed, dict):
        inner = parsed.get("list") or parsed.get("goals")
        if isinstance(inner, list):
            goals = [str(g).strip() for g in inner if str(g).strip()]

    # 2) 退而求其次：JSON 被散文包裹时提取 [...] 窗口
    if not goals:
        start = text.find("[")
        end = text.rfind("]") + 1
        if start != -1 and end > start:
            try:
                sub = json.loads(text[start:end])
                if isinstance(sub, list):
                    goals = [str(g).strip() for g in sub if str(g).strip()]
            except Exception:
                goals = []

    # 3) 兜底：按行拆分原文，保留原始意图（绝不回退为 "go about the day"）
    if not goals:
        goals = [ln.strip() for ln in lines if ln.strip()]
    return goals


def plan_daily(agent: Agent, llm: Any, bus: EventBus, clock, world_context: str = "") -> list[str]:
    """为 agent 生成日计划（目标列表），存为 plan 记忆，emit agent.plan，写入 agent.daily_goals。"""
    prompt = (
        build_persona_prompt(agent) + "\n"
        f"Your long-term goal: {agent.plan}\n"
        f"World context: {world_context or DEFAULT_WORLD_CONTEXT}\n"
        f"Write a concise daily plan with 3-5 concrete goals for today. "
        f"Return a JSON array of strings, e.g. [\"have breakfast\", \"chat with a neighbor\"]. "
        f"JSON only."
    )
    resp = llm.chat([{"role": "user", "content": prompt}], max_tokens=300, temperature=0.4,
                    _event_context={"tick": clock.tick, "game_seconds": clock.game_seconds,
                                    "ts_game": clock.ts_game, "agent_id": agent.agent_id})
    goals = _parse_goals(resp.content)

    agent.daily_goals = goals
    # 游玩 agent 反馈修复：短时间内重复计划只更新不新增记忆——
    # 防止高频触发把记忆流塞满 plan（把具体事件 observation 挤掉）。
    recent_plan = next(
        (m for m in agent.memory.memories
         if m.memory_type == "plan" and clock.tick - m.created_tick <= 12),
        None,
    )
    if recent_plan is not None:
        recent_plan.description = "Daily plan: " + "; ".join(goals)
        recent_plan.created_tick = clock.tick
        recent_plan.metadata = {"goals": goals, "raw": resp.content}
    else:
        agent.memory.add(Memory(
            description="Daily plan: " + "; ".join(goals),
            created_tick=clock.tick,
            last_access_tick=clock.tick,
            importance=6.0,
            memory_type="plan",
            metadata={"goals": goals, "raw": resp.content},
        ))
    bus.emit(Event(type=EventType.AGENT_PLAN, agent_id=agent.agent_id,
                   tick=clock.tick, game_seconds=clock.game_seconds, ts_game=clock.ts_game,
                   payload={"goals": goals, "day": clock.ts_game.split(" ")[1] if " " in clock.ts_game else clock.ts_game}))
    return goals
