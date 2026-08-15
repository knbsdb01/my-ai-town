"""需求系统（六欲/马斯洛需求层次）：数据驱动需求注册表。

理论依据（docs/theory-foundations.md §3§4）：
- 马斯洛需求层次（Maslow 1943）：1 生理 / 2 安全 / 3 归属 / 4 尊重 / 5 自我实现。
- 六欲（《吕氏春秋》）与马斯洛的对应是工程性投射（学术无严格层次模型，已诚实标注）。

架构（docs/adr/0001 + society-evolution.md §5）：
- tier 1-2（生理/安全）：L1 效用选择器确定性硬结算（零 LLM）。
- tier 3-5（归属/尊重/自我实现）：L3/L4 动机输入（prompt 注入，LLM 决定行动）。

设计：Need 注册表数据驱动（新增欲望不动代码）；Needs 容器保留 energy/satiety/stress
属性访问以兼容现有代码，新需求经 get(key)/set(key) 访问。
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Need:
    """一条需求的定义（数据驱动注册表条目）。"""
    key: str             # 唯一键，如 "energy" / "social"
    name_cn: str         # 中文名，如 "体力" / "社交"
    tier: int            # 马斯洛层：1 生理 / 2 安全 / 3 归属 / 4 尊重 / 5 自我实现
    decay_per_hour: float  # 每游戏小时衰减量（正值=随时间降低，需要被满足）
    critical: float      # 低于此值进入 critical 档（驱动 L1 行动 / 情绪冲击）
    satisfied_by: str    # 满足方式（行动 kind 或描述，供 L1 选择器与 prompt 用）
    inverse: bool = False  # True=反向需求（值越高越差，如压力）；衰减语义反之


# 马斯洛五层中文名（前端分组展示用）
TIER_NAMES: dict[int, str] = {
    1: "生理",
    2: "安全",
    3: "归属",
    4: "尊重",
    5: "自我实现",
}

# 需求注册表（六欲/马斯洛）：现有三维迁移 + 新增归属/尊重/自我实现。
# 工程性投射说明：energy/satiety 属生理（口之欲/生欲），stress 属安全（死欲/趋利避害），
# social 属归属、esteem 属尊重、meaning 属自我实现（六欲高层与马斯洛的工程对应）。
NEED_REGISTRY: dict[str, Need] = {
    "energy":  Need("energy",  "体力",   1, decay_per_hour=2.0, critical=20.0, satisfied_by="sleep"),
    "satiety": Need("satiety", "饱腹",   1, decay_per_hour=3.0, critical=20.0, satisfied_by="eat"),
    "stress":  Need("stress",  "压力",   2, decay_per_hour=-1.0, critical=70.0, satisfied_by="leisure", inverse=True),
    "social":  Need("social",  "社交",   3, decay_per_hour=1.0, critical=25.0, satisfied_by="talk"),
    "esteem":  Need("esteem",  "尊重",   4, decay_per_hour=0.5, critical=25.0, satisfied_by="achievement"),
    "meaning": Need("meaning", "自我实现", 5, decay_per_hour=0.3, critical=25.0, satisfied_by="aspiration"),
}

# 兼容：前三条是既有字段（energy/satiety/stress 作为 Needs 的属性保留）。
_CORE_KEYS = ("energy", "satiety", "stress")


@dataclass
class Needs:
    """需求值容器：核心三维（energy/satiety/stress）作属性兼容，扩展需求（social/esteem/meaning）
    存 extra 字典，经 get(key)/set(key) 访问。所有值 0-100（inverse 需求语义相反）。
    """
    energy: float = 50.0
    satiety: float = 50.0
    stress: float = 50.0
    extra: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # 扩展需求默认 50（中性），若注册表有该 key 且 extra 未给则补默认值。
        for key, need in NEED_REGISTRY.items():
            if key not in _CORE_KEYS and key not in self.extra:
                self.extra[key] = 50.0

    def get(self, key: str) -> float:
        """按 key 读需求值（核心三维走属性，扩展走 extra）。"""
        if key in _CORE_KEYS:
            return float(getattr(self, key))
        return float(self.extra.get(key, 50.0))

    def set(self, key: str, value: float) -> None:
        """按 key 写需求值（核心三维走属性，扩展走 extra）。"""
        if key in _CORE_KEYS:
            setattr(self, key, value)
        else:
            self.extra[key] = value

    def clamp(self, max_energy: float = 100.0) -> None:
        """所有需求值钳到 [0,100]（energy 上限个体差异 max_energy）。"""
        self.energy = max(0.0, min(max_energy, self.energy))
        self.satiety = max(0.0, min(100.0, self.satiety))
        self.stress = max(0.0, min(100.0, self.stress))
        for key in self.extra:
            self.extra[key] = max(0.0, min(100.0, self.extra[key]))

    def all_values(self) -> dict[str, float]:
        """按注册表顺序返回全部需求值（序列化/前端展示用）。"""
        return {key: self.get(key) for key in NEED_REGISTRY}


def tier(value: float, low: float = 20.0, mid: float = 35.0) -> str:
    """三档：>=mid 不X；mid>x>=low 有点X；<low 很X。返回 'ok'/'low'/'critical'。"""
    if value >= mid:
        return "ok"
    if value >= low:
        return "low"
    return "critical"


def urgency(needs: Needs, key: str) -> float:
    """需求紧迫度（L1 效用选择器用）：值越低越紧迫；inverse 需求（压力）值越高越紧迫。
    返回 [0,1]：1 = 极度紧迫（值远低于 critical），0 = 已满足。
    """
    need = NEED_REGISTRY[key]
    value = needs.get(key)
    if need.inverse:
        # 反向需求（压力）：值越高越紧迫。critical 是「过高」阈值。
        if value <= need.critical:
            return 0.0
        return min(1.0, (value - need.critical) / max(1.0, 100.0 - need.critical))
    # 正向需求：值越低越紧迫。
    if value >= need.critical:
        return 0.0
    return min(1.0, (need.critical - value) / max(1.0, need.critical))


def most_urgent(needs: Needs, tiers: tuple[int, ...] = (1, 2)) -> str | None:
    """L1 效用选择器：在指定马斯洛层（默认 tier 1-2 生理/安全）里选最紧迫的需求 key。
    全部不紧迫返回 None（交给 LLM 自由决策）。确定性、零 LLM。
    """
    best_key: str | None = None
    best_urgency = 0.0
    for key, need in NEED_REGISTRY.items():
        if need.tier not in tiers:
            continue
        u = urgency(needs, key)
        if u > best_urgency:
            best_urgency = u
            best_key = key
    return best_key if best_urgency > 0.0 else None


def body_state_text(needs: Needs) -> str:
    """身体三档中文描述，注入 prompt 用（保持原有格式兼容）。
    如：精力 42/100（不困）、饱腹 28/100（有点饿）、压力 71/100（有点累）。
    """
    tired = {"ok": "不困", "low": "有点困", "critical": "很困"}[tier(needs.energy)]
    hungry = {"ok": "不饿", "low": "有点饿", "critical": "很饿"}[tier(needs.satiety)]
    stressed = {"ok": "不累", "low": "有点累", "critical": "很累"}[tier(100.0 - needs.stress)]
    return (f"精力 {needs.energy:.0f}/100（{tired}）、饱腹 {needs.satiety:.0f}/100（{hungry}）、"
            f"压力 {needs.stress:.0f}/100（{stressed}）")


def motivation_text(needs: Needs) -> str:
    """tier 3-5（归属/尊重/自我实现）动机文本，注入 prompt 引导 LLM 高层行为。
    只在这些高层需求紧迫（urgency>0）时产出，否则空串（不干扰）。
    """
    parts: list[str] = []
    if urgency(needs, "social") > 0:
        parts.append("你最近很孤独，渴望找人聊聊、维系关系")
    if urgency(needs, "esteem") > 0:
        parts.append("你渴望被认可和尊重，想做出点成绩")
    if urgency(needs, "meaning") > 0:
        parts.append("你在思考人生的意义，想朝自己的志向努力")
    return "；".join(parts)


def critical_emotion_shocks(needs: Needs) -> list:
    """tier 1-2（生理/安全）需求 critical 时的情绪冲击列表（valence↓dominance↓）。

    需求长期无法满足是情绪冲击源（theory-foundations §4：饿/穷/孤独 → 愉悦↓支配↓）。
    返回 EmotionShock 列表（无 critical 需求时为空）。延迟 import 避免循环依赖。
    """
    from engine.agents.emotions import EmotionShock, emotion_label
    shocks: list = []
    for key, need in NEED_REGISTRY.items():
        if need.tier not in (1, 2):
            continue
        if urgency(needs, key) >= 0.5:  # 明显 critical 才冲击
            shocks.append(EmotionShock(
                delta_v=-0.15, delta_a=0.05, delta_d=-0.1,
                label=emotion_label(-0.15, 0.05, -0.1),
                source=f"need-critical-{key}",
            ))
    return shocks


def apply_passive_decay(agent, clock) -> None:
    """每游戏小时被动衰减（数据驱动，按注册表 decay_per_hour 逐条结算）。
    睡觉特殊：体力+8、压力-2、饱腹-1（恢复而非衰减）。
    每游戏小时触发一次，tick 数按 tick_duration 推导。
    """
    hour_ticks = max(1, round(3600 / clock.tick_duration))
    if clock.tick % hour_ticks != 0:
        return
    n = agent.needs
    if agent.sleeping:
        # 睡觉恢复：体力+8、压力-2、饱腹-1（保持原有语义）
        n.energy += 8.0
        n.stress -= 2.0
        n.satiety -= 1.0
    else:
        # 按注册表逐条衰减（decay_per_hour 正值=降低，负值=升高如压力累积）。
        for key, need in NEED_REGISTRY.items():
            if key in _CORE_KEYS:
                # 核心三维保持原有衰减速率（体力-2、饱腹-3、压力不被动变）。
                if key == "energy":
                    n.energy -= 2.0
                elif key == "satiety":
                    n.satiety -= 3.0
                # stress 不被动衰减（由原语义，仅睡觉/休闲调节）
            else:
                # 扩展需求按注册表衰减。
                n.set(key, n.get(key) - need.decay_per_hour)
    n.clamp(agent.max_energy)
