"""记忆流 + 三要素打分（recency / importance / relevance）。

- recency：指数衰减 decay ** (当前 tick - 上次访问 tick)
- importance：LLM 打 1-10 分（Phase 1 默认 5，Phase 3 接 LLM）
- relevance：词法 bigram 余弦相似度（Phase 1 无 embedding 端点的回退实现，后续可换 embedding 余弦）
三要素各归一化到 [0,1] 后加权求和取 top-k。检索打分明细全量进日志（agent.retrieve）。
"""
from __future__ import annotations

import math
import re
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


_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")


def _tokenize(text: str) -> list[str]:
    """切词：装了 jieba 则词级切分（中文检索更准）；否则纯 Python 回退——
    CJK 按单字展开、非 CJK 按字母数字词切分（零外部依赖）。"""
    try:
        import jieba  # noqa: PLC0415 - 可选依赖
    except ImportError:
        jieba = None
    if jieba is not None:
        return [w for w in (t.strip() for t in jieba.cut(text, cut_all=False)) if w]
    tokens: list[str] = []
    buf = ""
    for ch in text:
        if _CJK_CHAR_RE.match(ch):
            if buf:
                tokens.append(buf.lower())
                buf = ""
            tokens.append(ch)
        elif ch.isalnum() or ch == "_":
            buf += ch
        else:
            if buf:
                tokens.append(buf.lower())
                buf = ""
    if buf:
        tokens.append(buf.lower())
    return tokens


def _counts(tokens: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for t in tokens:
        counts[t] = counts.get(t, 0) + 1
    return counts


def _cos(va: dict[str, int], vb: dict[str, int]) -> float:
    if not va or not vb:
        return 0.0
    dot = sum(c * vb.get(g, 0) for g, c in va.items())
    na = math.sqrt(sum(c * c for c in va.values()))
    nb = math.sqrt(sum(c * c for c in vb.values()))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _pair_bigrams(tokens: list[str]) -> list[str]:
    return [tokens[i] + "\u0001" + tokens[i + 1] for i in range(len(tokens) - 1)]


def lexical_relevance(a: str, b: str) -> float:
    """词法相关性（修复：中文检索相关性恒为 0）。

    此前按整串字符 bigram 余弦计算：中文例句「昨晚下了一场大雨」vs
    「雨水打湿了地面」无任何共享二字串 → 0.0000，检索池对中文几乎失效。
    现在混合三种信号取最大：
      1) token unigram 余弦（jieba 词级 / CJK 单字 / 英文单词）；
      2) 相邻 token bigram 余弦（词序信息）；
      3) CJK 字符集 Jaccard（语义兜底：共享汉字即相关）。
    共享任意一个字/词即非零；完全无关仍为 0。
    """
    if not a or not b:
        return 0.0
    ta, tb = _tokenize(a), _tokenize(b)
    s1 = _cos(_counts(ta), _counts(tb))
    s2 = _cos(_counts(_pair_bigrams(ta)), _counts(_pair_bigrams(tb)))
    ca = {c for c in a if _CJK_CHAR_RE.match(c)}
    cb = {c for c in b if _CJK_CHAR_RE.match(c)}
    inter = len(ca & cb)
    union = len(ca | cb)
    s3 = inter / union if union else 0.0
    return max(s1, s2, s3)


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
        self._next_id = 0  # 记忆 id 单调递增（容量修剪后不复用旧 id，反思证据指针不失效）

    def to_list(self) -> list[dict[str, Any]]:
        """序列化为 dict 列表（每角色独立存储用）。"""
        return [
            {
                "id": m.id,
                "description": m.description,
                "created_tick": m.created_tick,
                "last_access_tick": m.last_access_tick,
                "importance": m.importance,
                "memory_type": m.memory_type,
                "metadata": dict(m.metadata),
            }
            for m in self.memories
        ]

    @classmethod
    def from_list(cls, items: list[dict[str, Any]], decay: float = 0.995,
                  weights: tuple[float, float, float] = (1.0, 1.0, 1.0)) -> "MemoryStream":
        """从 dict 列表恢复记忆流（每角色独立存储用）；坏条目跳过。"""
        stream = cls(decay=decay, weights=weights)
        max_id = -1
        for item in items:
            if not isinstance(item, dict) or not item.get("description"):
                continue
            mid = str(item.get("id") or "")
            if mid.startswith("m") and mid[1:].isdigit():
                max_id = max(max_id, int(mid[1:]))
            stream.memories.append(Memory(
                description=str(item["description"]),
                created_tick=int(item.get("created_tick", 0)),
                last_access_tick=int(item.get("last_access_tick", 0)),
                importance=float(item.get("importance", 5.0)),
                memory_type=str(item.get("memory_type", "observation")),
                metadata=dict(item.get("metadata") or {}),
                id=mid,
            ))
        # 恢复后新记忆从最大 id + 1 继续（防 id 复用）
        stream._next_id = max_id + 1
        # 恢复后立即修剪到上限（文件可能因历史原因略超上限），保持类型多样性
        stream._trim()
        return stream

    def add(self, memory: Memory) -> None:
        # R14-4：与最近一条记忆完全重复时跳过（只去连续完全重复，控制线性膨胀，
        # 不做语义去重、不改检索；调用方不接收返回值，跳过是安全的）
        if self.memories and self.memories[-1].description == memory.description:
            return
        if not memory.id:
            memory.id = f"m{self._next_id}"
        self._next_id += 1
        self.memories.append(memory)
        if len(self.memories) > self.MAX_MEMORIES:
            self._trim()

    # 类型配额（总量 MAX_MEMORIES=80）：保证具体事件（observation）与长期洞察（reflection）
    # 都能留在检索池里，防止反思/计划高 importance 记忆把「谁说了什么/偷听印象」全部挤掉。
    PLAN_QUOTA = 10
    REFLECTION_QUOTA = 40

    def _trim(self) -> None:
        """容量修剪（游玩 agent 反馈修复）：按类型配额保持多样性。

        1) plan 超配额 → 丢最旧最低分 plan（日计划由 daily_goals 字段驱动，记忆副本只留最近几份）；
        2) reflection 超配额 → 丢最旧最低分 reflection；
        3) 否则 observation 内部竞争 → 丢最低 importance 的 observation（新近的 overheard/addressed
           印象 importance 2.5-6 高于 moved/idled 1-2，得以保留）；
        4) 兜底 → 丢最低 importance 的最旧记忆。
        """
        while len(self.memories) > self.MAX_MEMORIES:
            plans = [m for m in self.memories if m.memory_type == "plan"]
            refls = [m for m in self.memories if m.memory_type == "reflection"]
            obs = [m for m in self.memories if m.memory_type == "observation"]
            if len(plans) > self.PLAN_QUOTA:
                victim = min(plans, key=lambda m: (m.importance, m.created_tick))
            elif len(refls) > self.REFLECTION_QUOTA:
                victim = min(refls, key=lambda m: (m.importance, m.created_tick))
            elif obs:
                victim = min(obs, key=lambda m: (m.importance, m.created_tick))
            else:
                victim = min(self.memories, key=lambda m: (m.importance, m.created_tick))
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
