"""关系系统：NPC 之间的定向好感度（有向），随互动涌现。

设计目标（用户需求）：
- 没交互过 = 不认识（relations 里没有条目）；
- 交互过 = 认识（affinity 从 0 开始，随交流次数增长）；
- 好感度低 = 冷淡/不理人/说难听的话（prompt 层面引导，行为层面由 LLM 表达）；
- 无 LLM 打分、纯确定性规则，可观测可回放。

规则（全部发生在「对话」相关路径，见 interaction.py / runtime.py）：
- A 主动找 B 说话（addressed）：A→B +1（人会找喜欢的人说话）；B 因此「认识」A（条目 0 建立）。
- B 在 3 tick 内回复了 A：A→B +1、B→A +2（愿意接话是好感来源）。
- A 搭话后 3 tick 内 B 不回应：A→B -4（感到被冷落）。
- B 被 A 点名后却 move_away：B→A -3（躲着对方）。
- 收到对方带脏话/侮辱词的台词：收话方对说话方 -8。
- 玩家定向聊天：NPC→玩家 +1/次（NPC 对玩家的单向好感）。

阈值语义（relation_label）：
- 无条目 → 不认识；affinity < -20 → 厌恶；< 0 → 冷淡；
- >= 0 且 exchanges == 0 → 见过；>= 40 → 朋友；其余 → 认识。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# 好感度上下限
AFFINITY_MIN = -100.0
AFFINITY_MAX = 100.0

# 被搭话后等待回复的 tick 窗口；超时视为「被无视」。
REPLY_WINDOW = 3

# 脏话/侮辱词表（中英）：收到即大幅降低对说话方的好感。
RUDE_WORDS = (
    "滚开", "闭嘴", "白痴", "笨蛋", "蠢货", "傻", "蠢", "讨厌鬼", "烦人", "滚",
    "骗子", "混蛋", "垃圾", "废物", "去死", "恶心", "滚蛋", "神经病", "弱智",
    "stupid", "idiot", "shut up", "shutup", "hate you", "go away", "useless",
)

# 有向关系：A 对 B 的看法。
@dataclass
class Relation:
    affinity: float = 0.0
    exchanges: int = 0        # 直接交流次数（被搭话/回复都算）
    first_met_tick: int = 0
    last_tick: int = 0


def relation_label(affinity: float | None, exchanges: int = 0) -> str:
    """好感度 → 中文关系标签；affinity 为 None 表示不认识。"""
    if affinity is None:
        return "不认识"
    if affinity < -20:
        return "厌恶"
    if affinity < 0:
        return "冷淡"
    if affinity >= 40:
        return "朋友"
    if exchanges == 0:
        return "见过"
    return "认识"


def ensure_relation(agent, other_id: str, tick: int) -> Relation:
    """取（或建立）A→other 的关系条目：新条目 affinity=0、exchanges=0。"""
    rel = agent.relations.get(other_id)
    if rel is None:
        rel = Relation(first_met_tick=tick)
        agent.relations[other_id] = rel
    return rel


def bump_affinity(agent, other_id: str, delta: float, tick: int, exchange: bool = False) -> Relation:
    """调整 A→other 的好感度（clamp 到 [-100, 100]），exchange=True 时交流次数 +1。"""
    rel = ensure_relation(agent, other_id, tick)
    rel.affinity = max(AFFINITY_MIN, min(AFFINITY_MAX, rel.affinity + delta))
    if exchange:
        rel.exchanges += 1
    rel.last_tick = tick
    return rel


def contains_rude_word(text: str) -> bool:
    """台词是否含脏话/侮辱词。"""
    t = (text or "").lower()
    return any(w.lower() in t for w in RUDE_WORDS)


# obs 条目中出现的他人 id（I see <id> / I heard: <id> said ... / I overheard <id> said ...）
_SEE_RE = re.compile(r"^I see (\S+) at distance")
_HEARD_RE = re.compile(r"^I heard: (\S+) said")
_OVERHEARD_RE = re.compile(r"^I overheard (\S+) said")


def _normalize_id(raw: str) -> str:
    # 世界实体 id 带 player: 前缀（player:player-1），关系键用裸 source_id。
    return raw.split(":", 1)[1] if raw.startswith("player:") else raw


def involved_others(obs: list[str], name2id: dict[str, str] | None = None) -> list[str]:
    """从 obs 提取本 tick 与 agent 有接触的他人 id（保序去重）。

    name2id 用于把 heard 里的人名映射回 agent id（agent 间言语以名字呈现）。
    """
    ids: list[str] = []
    name2id = name2id or {}
    for o in obs:
        m = _SEE_RE.match(o) or _HEARD_RE.match(o) or _OVERHEARD_RE.match(o)
        if m:
            raw = _normalize_id(m.group(1))
            # 名字可能以 'said' 结尾（中文名后跟 ' said'），映射失败时原样保留
            rid = name2id.get(raw, raw)
            if rid not in ids:
                ids.append(rid)
    return ids


def relation_context_lines(agent, obs: list[str], name2id: dict[str, str] | None = None,
                           tick: int = 0) -> list[str]:
    """生成关系提示行（注入决策 prompt）：只描述本 tick 有接触的人。"""
    lines: list[str] = []
    rev = {v: k for k, v in (name2id or {}).items()}
    for other in involved_others(obs, name2id):
        if other == agent.agent_id:
            continue
        rel = agent.relations.get(other)
        name = rev.get(other, other)
        if rel is None:
            lines.append(
                f"你和{name}不熟，才刚遇见（或者根本不认识）。像对陌生人一样：礼貌、简短、保持距离，不要过度热情。"
            )
            continue
        aff = round(rel.affinity)
        label = relation_label(rel.affinity, rel.exchanges)
        if aff < -20:
            lines.append(
                f"你讨厌{name}（好感度{aff}）。对方跟你说话时，你可以不理会、没好气地回应，甚至说难听的话。"
            )
        elif aff < 0:
            lines.append(
                f"你和{name}关系不太好（好感度{aff}）。你可以对{name}冷淡：少搭理、语气生硬，不必勉强热情。"
            )
        elif aff >= 40:
            lines.append(
                f"你和{name}是朋友（好感度{aff}，聊过{rel.exchanges}次）。像朋友一样自然、热络地相处。"
            )
        else:
            lines.append(
                f"你和{name}认识（好感度{aff}，聊过{rel.exchanges}次），关系一般。正常寒暄即可。"
            )
    return lines
