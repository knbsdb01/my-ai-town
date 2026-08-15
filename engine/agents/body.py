"""生命周期（生老病死）：Body 组件 + 健康衰减 + 生命阶段。

理论依据（docs/theory-foundations.md §5）：
- Erikson 心理社会发展阶段（1950）+ 发展心理学年龄阶段：婴儿/儿童/青年/中年/老年。
- Gompertz 死亡率定律（1825）：死亡率随年龄指数增长 μ(x) ∝ e^(αx)，作为健康衰减依据。

架构（docs/adr/0001）：生命周期结算属 L0（确定性、零 LLM、可回放）。
时间尺度参数化（society-evolution §3.2）：life_stage_thresholds / expected_lifespan 可调。
"""
from __future__ import annotations

from dataclasses import dataclass


# 生命阶段枚举（Erikson/发展心理学折中，society-evolution §3.2 默认阈值）
LIFE_STAGES = ("infant", "child", "youth", "adult", "elderly")
LIFE_STAGE_NAMES = {
    "infant": "婴儿",
    "child": "儿童",
    "youth": "青年",
    "adult": "中年",
    "elderly": "老年",
}
# 各阶段年龄界（游戏年）：婴儿 0-2 / 儿童 3-12 / 青年 13-30 / 中年 31-60 / 老年 61+
LIFE_STAGE_THRESHOLDS: list[tuple[float, str]] = [
    (2.0, "infant"),
    (12.0, "child"),
    (30.0, "youth"),
    (60.0, "adult"),
    (float("inf"), "elderly"),
]


def life_stage_of(age: float) -> str:
    """年龄（游戏年）→ 生命阶段。"""
    for upper, stage in LIFE_STAGE_THRESHOLDS:
        if age <= upper:
            return stage
    return "elderly"


@dataclass
class Body:
    """居民的生理载体（L0 确定性）：年龄、生日、健康、生命阶段、是否存活。

    - age: 游戏年（float），随日历时钟增长。
    - health: 0-100 生理状态；随年龄衰老（Gompertz 加速）+ 营养/财富修正；≤0 触发死亡。
    - life_stage: 由 age 经 life_stage_of 推导（婴儿/儿童/青年/中年/老年）。
    - alive: 死亡后 False，事件流终结（记忆封存为人生记录）。
    """
    age: float = 25.0          # 游戏年
    health: float = 100.0      # 0-100
    alive: bool = True
    birth_day: int = 0         # 出生时的 game_days（用于精确 age 推算，可选）

    @property
    def life_stage(self) -> str:
        return life_stage_of(self.age)

    @property
    def life_stage_cn(self) -> str:
        return LIFE_STAGE_NAMES[self.life_stage]

    def clamp(self) -> None:
        self.age = max(0.0, self.age)
        self.health = max(0.0, min(100.0, self.health))


# Gompertz 衰老参数（society-evolution §3.2：expected_lifespan 默认 72 游戏年）。
EXPECTED_LIFESPAN: float = 72.0


def health_decay_per_year(age: float, expected_lifespan: float = EXPECTED_LIFESPAN) -> float:
    """Gompertz 启发的健康年衰减率（0-100 健康/游戏年）：青年缓慢、老年指数加速。

    形式：decay = base * exp(age / expected_lifespan * gompertz_alpha)。
    - 青年（age<30）：约 base（每年 ~0.5 健康），几乎不衰老；
    - 中年（age 30-60）：缓增；
    - 老年（age>60）：指数加速，逼近寿命时急剧下降。
    确定性、零 LLM。
    """
    import math
    base = 0.5
    gompertz_alpha = 4.0  # 指数陡峭度（越大老年衰减越猛）
    return base * math.exp(gompertz_alpha * age / expected_lifespan)


def settle_body_daily(body: Body, nutrition: float = 1.0, wealth: float = 0.5) -> float:
    """每日生命周期结算（L0 确定性）：衰老 + 健康衰减 + 死亡判定。

    参数：
    - nutrition: 营养修正（0-1，饱腹均值/100；营养差加速健康下降）；
    - wealth: 财富修正（0-1；贫困加速健康下降）。
    返回本日健康变化量（负值）。调用方据此发 lifecycle 事件。
    """
    if not body.alive:
        return 0.0
    # 衰老：每游戏年 +1（按日历日推进，每日 age += 1/days_per_year 由调用方处理年龄增长）
    decay = health_decay_per_year(body.age)
    # 营养/财富修正：营养差或贫困时健康下降加速（最多 2 倍）
    modifier = 1.0 + (1.0 - nutrition) * 0.5 + (1.0 - wealth) * 0.5
    delta = -decay * modifier / 36.0  # 每日衰减 = 年衰减 / 36 日（days_per_year 默认 36）
    body.health += delta
    body.clamp()
    return delta


def check_death(body: Body, expected_lifespan: float = EXPECTED_LIFESPAN) -> bool:
    """死亡判定（L0 确定性）：健康 ≤0 死亡；或超高龄（>1.2 倍预期寿命）概率化自然死亡。

    简化：健康 ≤0 → 死亡（健康随年龄 Gompertz 衰减至 0 即自然死亡）。
    返回是否本日死亡。
    """
    if not body.alive:
        return False
    if body.health <= 0.0:
        body.alive = False
        return True
    return False
