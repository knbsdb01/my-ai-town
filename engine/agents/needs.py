"""三维需求系统：体力/饱腹/压力（0-100），参考 my_ai_town 的五维需求简化版。"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Needs:
    energy: float = 50.0
    satiety: float = 50.0
    stress: float = 50.0

    def clamp(self, max_energy: float = 100.0) -> None:
        self.energy = max(0.0, min(max_energy, self.energy))
        self.satiety = max(0.0, min(100.0, self.satiety))
        self.stress = max(0.0, min(100.0, self.stress))


def tier(value: float, low: float = 20.0, mid: float = 35.0) -> str:
    """三档：>=mid 不X；mid>x>=low 有点X；<low 很X。返回 'ok'/'low'/'critical'。"""
    if value >= mid:
        return "ok"
    if value >= low:
        return "low"
    return "critical"


def body_state_text(needs: Needs) -> str:
    """身体三档中文描述，注入 prompt 用：
    如：精力 42/100（不困）、饱腹 28/100（有点饿）、压力 71/100（有点累）。"""
    tired = {"ok": "不困", "low": "有点困", "critical": "很困"}[tier(needs.energy)]
    hungry = {"ok": "不饿", "low": "有点饿", "critical": "很饿"}[tier(needs.satiety)]
    stressed = {"ok": "不累", "low": "有点累", "critical": "很累"}[tier(100.0 - needs.stress)]
    return (f"精力 {needs.energy:.0f}/100（{tired}）、饱腹 {needs.satiety:.0f}/100（{hungry}）、"
            f"压力 {needs.stress:.0f}/100（{stressed}）")


def apply_passive_decay(agent, clock) -> None:
    """每游戏小时被动衰减：体力-2、饱腹-3；睡觉则体力+8、压力-2、饱腹-1。
    每游戏小时触发一次，tick 数按 tick_duration 推导。
    tick=0 时 0 % hour_ticks == 0 会在首个 tick 立即触发一次（与旧 HOUR_TICKS 语义一致）。"""
    hour_ticks = max(1, round(3600 / clock.tick_duration))
    if clock.tick % hour_ticks != 0:
        return
    n = agent.needs
    if agent.sleeping:
        n.energy += 8.0
        n.stress -= 2.0
        n.satiety -= 1.0
    else:
        n.energy -= 2.0
        n.satiety -= 3.0
    n.clamp(agent.max_energy)
