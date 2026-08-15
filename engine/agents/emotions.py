"""情绪系统（七情/PAD）：L0 确定性 工具模块。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


# ── 情绪冲击事件 ──────────────────────────────────────────────────
# Others: (delta_valence, delta_arousal, delta_dominance, label_cn, source_event_id)
# 标签为工程性投射（学术无直接同构），见 pad_to_emotion() 文档。


class EmotionShock(NamedTuple):
    """一次情绪冲击的描述。"""
    delta_v: float  # valence 增量
    delta_a: float  # arousal 增量
    delta_d: float  # dominance 增量
    label: str      # 七情标签（工程性投射）
    source: str     # 触发事件 id / 描述（如 insult-human、need-low）


# 七情 → PAD 象限投影表（工程性投射 —— 学术无直接同构，仅工程可用）
# 喜=高v高a；怒=低v高a高d；忧=低v中a；思=中v低a高d（认知向）；
# 悲=低v低a；恐=低v高a低d；惊=中v极高a。
EMOTION_PAD_MAP: dict[str, tuple[float, float, float]] = {
    "喜": ( 0.7,  0.6,  0.3),
    "怒": (-0.7,  0.7,  0.7),
    "忧": (-0.5, -0.1, -0.2),
    "思": ( 0.2, -0.3,  0.7),
    "悲": (-0.6, -0.5, -0.3),
    "恐": (-0.6,  0.7, -0.5),
    "惊": ( 0.0,  0.9, -0.2),
}

# 主观对照基准（工程性投射注释见 EMOTION_PAD_MAP 上方）
_EMOTION_ORDER = ("喜", "怒", "忧", "思", "悲", "恐", "惊")


@dataclass(frozen=True)
class Emotions:
    """PAD 三维情绪状态（每维度 ∈ [-1, +1]，基线各 0）。

    所有 shock 应用后 clamp 到 [-1, +1]；回归用指数 decay pad *= 0.95^tick_rate。
    """
    valence: float = 0.0
    arousal: float = 0.0
    dominance: float = 0.0

    def apply_shock(self, shock: EmotionShock) -> Emotions:
        """施加一次冲击并 clamp 到 [-1, +1]区间。"""
        return Emotions(
            valence=_clamp(self.valence + shock.delta_v, -1.0, 1.0),
            arousal=_clamp(self.arousal + shock.delta_a, -1.0, 1.0),
            dominance=_clamp(self.dominance + shock.delta_d, -1.0, 1.0),
        )

    def regression(self, rate: float = 0.95) -> Emotions:
        """按指数 decay 回归基线（0,0,0），rate ∈ (0,1]，越小衰减越快。"""
        return Emotions(
            valence=self.valence * rate,
            arousal=self.arousal * rate,
            dominance=self.dominance * rate,
        )

    def to_dict(self) -> dict:
        return {
            "valence": round(self.valence, 4),
            "arousal": round(self.arousal, 4),
            "dominance": round(self.dominance, 4),
        }


def pad_to_emotion(valence: float, arousal: float, dominance: float) -> str:
    """PAD 三维 → 七情标签投射（工程性投射，学术无直接同构）。

    投射规则：将 PAD 空间按 valence 与 arousal 的象限粗分，再按
    dominance 的极性微调。冲突时以 arousal 为主导（情绪唤醒度最高）。
    """
    if valence >= 0.3 and arousal >= 0.4:
        return "喜"
    if valence < -0.3 and arousal >= 0.4 and dominance >= 0.0:
        return "怒"
    if valence < -0.3 and arousal < -0.2:
        return "悲"
    if valence < -0.2 and arousal >= 0.3 and dominance < 0.0:
        return "恐"
    if arousal >= 0.7 and abs(valence) < 0.4:
        return "惊"
    if valence < 0.0 and abs(arousal) < 0.3 and dominance >= 0.4:
        return "思"
    if arousal < 0.0 or (abs(arousal) < 0.2 and valence < -0.1):
        return "忧"
    # fallback：按 arousal 极性
    return "怒" if arousal >= 0 else "悲"


def emotion_label(valence: float, arousal: float, dominance: float) -> str:
    """带 PAD 强约束的七情标签（高唤醒覆盖低唤醒象限，避免歧义）。

    近零区（三维 |pad| 均 < 0.2）返回「平静」——这是工程性补充的展示标签
    （七情无「平静」，但中性状态硬投射成「怒/悲」会误导前端展示）。
    """
    if max(abs(valence), abs(arousal), abs(dominance)) < 0.2:
        return "平静"
    if arousal > 0.8 and abs(valence) < 0.5:
        return "惊"
    return pad_to_emotion(valence, arousal, dominance)
