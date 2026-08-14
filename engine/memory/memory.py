"""记忆流 + 三要素打分（recency / importance / relevance）。

- recency：指数衰减 decay ** (当前 tick - 上次访问 tick)
- importance：LLM 打 1-10 分（Phase 1 默认 5，Phase 3 接 LLM）
- relevance：词法 bigram 余弦相似度（Phase 1 无 embedding 端点的回退实现，后续可换 embedding 余弦）
三要素各归一化到 [0,1] 后加权求和取 top-k。检索打分明细全量进日志（agent.retrieve）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Memory:
    description: str
    created_tick: int
    last_access_tick: int
    importance: float = 5.0  # 1-10
    memory_type: str = "observation"  # observation / reflection / plan
    metadata: dict[str, Any] = field(default_factory=dict)
    id: str = ""  # MemoryStream.add 自动分配


@dataclass
class ScoredMemory:
    memory: Memory
    recency: float
    importance: float
    relevance: float
    total: float


def _bigrams(text: str) -> dict[str, int]:
    text = text.lower()
    grams: dict[str, int] = {}
    for i in range(len(text) - 1):
        g = text[i : i + 2]
        grams[g] = grams.get(g, 0) + 1
    return grams


def lexical_relevance(a: str, b: str) -> float:
    """词法相关性：字符 bigram 的余弦相似度（Phase 1 回退实现）。"""
    va, vb = _bigrams(a), _bigrams(b)
    if not va or not vb:
        return 0.0
    dot = sum(c * vb.get(g, 0) for g, c in va.items())
    na = math.sqrt(sum(c * c for c in va.values()))
    nb = math.sqrt(sum(c * c for c in vb.values()))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _minmax_normalize(values: list[float]) -> list[float]:
    if not values:
        return values
    lo, hi = min(values), max(values)
    if hi == lo:
        return [1.0 for _ in values]
    return [(v - lo) / (hi - lo) for v in values]


class MemoryStream:
    """agent 完整记忆序列。"""

    MAX_MEMORIES = 80  # R15：记忆容量上限——超限时丢弃最低重要性的 observation 类记忆

    def __init__(self, decay: float = 0.995, weights: tuple[float, float, float] = (1.0, 1.0, 1.0)):
        self.decay = decay
        self.w_recency, self.w_importance, self.w_relevance = weights
        self.memories: list[Memory] = []

    def add(self, memory: Memory) -> None:
        # R14-4：与最近一条记忆完全重复时跳过（只去连续完全重复，控制线性膨胀，
        # 不做语义去重、不改检索；调用方不接收返回值，跳过是安全的）
        if self.memories and self.memories[-1].description == memory.description:
            return
        if not memory.id:
            memory.id = f"m{len(self.memories)}"
        self.memories.append(memory)
        # R15：容量修剪——只丢最低重要性的 observation（保留 reflection/plan 与高分记忆），
        # 长期运行下反思 prompt 不再随 tick 线性膨胀
        if len(self.memories) > self.MAX_MEMORIES:
            droppable = [m for m in self.memories if m.memory_type == "observation"]
            if droppable:
                victim = min(droppable, key=lambda m: m.importance)
                self.memories.remove(victim)

    def retrieve(self, query: str, k: int = 3, current_tick: int = 0) -> list[ScoredMemory]:
        if not self.memories:
            return []
        raw = [
            (
                m,
                self.decay ** (current_tick - m.last_access_tick),
                m.importance / 10.0,
                lexical_relevance(query, m.description),
            )
            for m in self.memories
        ]
        # 三要素各自 min-max 归一化（论文做法）
        rec = _minmax_normalize([x[1] for x in raw])
        imp = _minmax_normalize([x[2] for x in raw])
        rel = _minmax_normalize([x[3] for x in raw])
        wsum = self.w_recency + self.w_importance + self.w_relevance
        scored = [
            ScoredMemory(
                memory=raw[i][0],
                recency=rec[i],
                importance=imp[i],
                relevance=rel[i],
                total=(self.w_recency * rec[i] + self.w_importance * imp[i] + self.w_relevance * rel[i]) / wsum,
            )
            for i in range(len(raw))
        ]
        scored.sort(key=lambda s: s.total, reverse=True)
        top = scored[:k]
        for s in top:
            s.memory.last_access_tick = current_tick
        return top
