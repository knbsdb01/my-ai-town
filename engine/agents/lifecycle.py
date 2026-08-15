"""生命周期日结算（L0 确定性）：年龄增长、健康衰减、阶段变化、死亡、情绪冲击。

每日历日（world.tick 跨天）对全体存活居民结算一次：
- age += 1/days_per_year（衰老）；
- 健康按 Gompertz 衰减（营养/财富修正）；
- 跨阶段发 lifecycle.stage_change；
- 健康 ≤0 发 lifecycle.death + 对亲友情绪冲击；
- 每年生日发 lifecycle.age_up。
"""
from __future__ import annotations

from typing import Any

from engine.agents.body import check_death, life_stage_of, settle_body_daily
from engine.agents.emotions import EmotionShock, emotion_label
from engine.core.event import Event
from engine.core.event_types import EventType


def _emit(bus: Any, etype: str, agent_id: str, payload: dict, tick: int) -> None:
    bus.emit(Event(type=etype, agent_id=agent_id, payload=payload, tick=tick))


def settle_lifecycle_daily(agents: list[Any], bus: Any, clock: Any, days_per_year: int = 36) -> None:
    """每日历日生命周期结算（L0 确定性，零 LLM）。

    在 world.tick 跨天时调用一次。agents 为全体居民（含死亡标记的，跳过）。
    """
    for a in agents:
        if not getattr(a, "body", None) or not a.body.alive:
            continue
        body = a.body
        old_stage = body.life_stage
        old_age = body.age
        # 1) 衰老：每日 age += 1/days_per_year
        body.age += 1.0 / days_per_year
        # 2) 健康衰减（Gompertz + 营养/财富修正；营养用饱腹/100，财富暂用 0.5 中性）
        nutrition = max(0.0, min(1.0, a.needs.satiety / 100.0)) if getattr(a, "needs", None) else 1.0
        settle_body_daily(body, nutrition=nutrition, wealth=0.5)
        # 3) 生日（整年跨越）→ lifecycle.age_up
        if int(body.age) > int(old_age):
            _emit(bus, EventType.LIFECYCLE_AGE_UP, a.agent_id,
                  {"age": int(body.age), "life_stage": body.life_stage}, clock.tick)
        # 4) 阶段变化 → lifecycle.stage_change
        if body.life_stage != old_stage:
            _emit(bus, EventType.LIFECYCLE_STAGE_CHANGE, a.agent_id,
                  {"from_stage": old_stage, "to_stage": body.life_stage, "age": round(body.age, 2)}, clock.tick)
        # 5) 死亡判定 → lifecycle.death + 亲友情绪冲击
        if check_death(body):
            _emit(bus, EventType.LIFECYCLE_DEATH, a.agent_id,
                  {"age": round(body.age, 2), "cause": "health", "life_stage": body.life_stage}, clock.tick)
            _apply_death_effects(a, agents, bus, clock)


def _apply_death_effects(dead: Any, agents: list[Any], bus: Any, clock: Any) -> None:
    """死亡影响（L0）：对认识死者的居民施加丧亲情绪冲击（valence↓↓ dominance↓）。

    theory-foundations §4：亲友死亡 → 愉悦↓↓ 支配↓（丧亲期，食欲/社交欲下降）。
    简化：所有与死者有关系（relations 有条目）的居民受冲击，强度随好感度。
    """
    for a in agents:
        if a.agent_id == dead.agent_id or not a.body.alive:
            continue
        rel = a.relations.get(dead.agent_id)
        if rel is None:
            continue
        # 好感越深冲击越大（affinity 0-100 → 冲击 -0.4~-0.8）
        intensity = min(1.0, max(0.3, rel.affinity / 100.0))
        dv = -0.4 - 0.4 * intensity
        a.apply_shocks([EmotionShock(
            delta_v=dv, delta_a=-0.1, delta_d=-0.3,
            label=emotion_label(dv, -0.1, -0.3),
            source=f"bereavement-{dead.agent_id}",
        )], clock.tick, bus)
