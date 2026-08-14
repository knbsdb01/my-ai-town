"""对话状态机（第 1 批修复：把「说话有回应」从概率变成义务）。

借鉴 ai-town convex/aiTown/conversation.ts 的状态机语义：
- invited → walking_over → participating 三态推进（人类/玩家邀请必接受）
- walking_over：双方走近（move_toward），距离足够近才转 participating
- participating：轮替 + 冷却，过了 MESSAGE_COOLDOWN 且轮到自己时「强制回应」——
  由 conversation_tick 预先计算本 tick 的回应者，_decide 里对该 agent 直接生成回应
  （绕过 decide 的自由裁量），回应从 prompt 提示升级成代码义务。
- AWKWARD_TIMEOUT：创建后若只有一方说过话，强制另一方开口（防止单方面沉默）。
- MAX_CONVERSATION_DURATION / MAX_MESSAGES：超限结束；结束时把对话原文写入
  双方高 importance 记忆（LLM 总结留作后续升级，当前存原文摘要）。

时间单位：tick（serve 下 1 tick ≈ 1 墙钟秒，常量对齐 ai-town 的秒级语义）。
"""
from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from typing import Any

from .agent import Agent

# 对齐 ai-town convex/constants.ts 的对话节奏（其单位为秒；serve 下 1 tick ≈ 1 墙钟秒）。
MESSAGE_COOLDOWN_TICKS = 2          # ai-town MESSAGE_COOLDOWN=2s
AWKWARD_TIMEOUT_TICKS = 20          # ai-town AWKWARD_CONVERSATION_TIMEOUT=20s（本地值）
MAX_CONVERSATION_DURATION_TICKS = 300   # ai-town 本地 10min；此处 5 墙钟分钟（=25 游戏小时语义上的上限）
MAX_MESSAGES = 8                    # ai-town MAX_CONVERSATION_MESSAGES=8
INVITE_TIMEOUT_TICKS = 20           # 受邀者多久未响应则取消对话
CONVERSATION_DISTANCE = 3.5         # 与 interaction.SPEAK_DISTANCE 对齐：够近才谈
# 结束记忆：拼接最近若干轮对话原文，截断长度
SUMMARY_MAX_MESSAGES = 6
SUMMARY_MAX_CHARS = 400


@dataclass
class ConversationMember:
    agent_id: str
    status: str  # invited | walking_over | participating
    is_player: bool = False


@dataclass
class Conversation:
    """一段正在进行或已结束的对话。members 恰好两人（玩家视作特殊 member）。"""

    id: str
    creator_id: str
    members: dict[str, ConversationMember]
    created_tick: int
    messages: list[tuple[str, str, str]] = field(default_factory=list)  # (speaker_id, speaker_name, text)
    last_message_tick: int = 0
    num_messages: int = 0
    invited_tick: int = 0
    ended: bool = False
    end_tick: int = 0
    end_reason: str = ""
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    # ---------- 查询 ----------
    def other_of(self, agent_id: str) -> str | None:
        for mid in self.members:
            if mid != agent_id:
                return mid
        return None

    def member(self, agent_id: str) -> ConversationMember | None:
        return self.members.get(agent_id)

    def status_of(self, agent_id: str) -> str:
        m = self.members.get(agent_id)
        return m.status if m else ""

    def has(self, agent_id: str) -> bool:
        return agent_id in self.members

    def is_active(self) -> bool:
        return not self.ended

    # ---------- 状态推进 ----------
    def accept_invite(self, agent_id: str, tick: int) -> None:
        m = self.members.get(agent_id)
        if m and m.status == "invited":
            m.status = "walking_over"

    def promote_to_participating(self, tick: int) -> None:
        for m in self.members.values():
            if m.status == "walking_over":
                m.status = "participating"

    def add_message(self, speaker_id: str, speaker_name: str, text: str, tick: int) -> None:
        # 玩家消息在 HTTP 线程登记、NPC 消息在 tick 线程登记：持锁保证列表一致
        with self._lock:
            self.messages.append((speaker_id, speaker_name, text))
            self.last_message_tick = tick
            self.num_messages += 1
            # 上限保护：历史只留最近若干条（prompt 用）
            if len(self.messages) > 40:
                self.messages = self.messages[-40:]

    def last_speaker(self) -> str | None:
        return self.messages[-1][0] if self.messages else None

    # ---------- 决策：本 tick 谁必须回应 ----------
    def due_responder(self, tick: int) -> str | None:
        """返回本 tick 必须回应的一方（None=无需强制）。

        规则（对齐 ai-town agent.tick）：
        - 双方 participating 且过冷却且上一条不是自己 → 轮到自己说；
        - 创建后 AWKWARD_TIMEOUT 内没人接话 → 强制另一方（非 creator）开口；
        - creator（发起者）先开口：若 creator 是玩家（玩家建对话必带首发消息），
          则责任落在 NPC 身上（玩家已说过）。
        """
        if self.ended:
            return None
        parts = [m for m in self.members.values() if m.status == "participating"]
        if len(parts) != 2:
            return None
        if tick - self.last_message_tick < MESSAGE_COOLDOWN_TICKS:
            return None
        if self.num_messages == 0:
            # 双方已就位但没人开过口：creator 先说（除非 creator 是玩家——玩家建对话必已带首发消息，
            # 走到这里说明消息登记缺失，兜底让 creator 开口）
            return self.creator_id
        last = self.last_speaker()
        if last is None:
            return self.creator_id
        other = self.other_of(last)
        return other

    def should_end(self, tick: int) -> str:
        """返回结束原因（空串=不结束）。"""
        if self.num_messages >= MAX_MESSAGES:
            return "max_messages"
        if tick - self.created_tick >= MAX_CONVERSATION_DURATION_TICKS:
            return "duration"
        return ""

    def end(self, tick: int, reason: str) -> None:
        self.ended = True
        self.end_tick = tick
        self.end_reason = reason

    def summary_text(self) -> str:
        """把对话原文压缩成一段可入记忆的摘要（LLM 总结留作后续升级）。"""
        parts = [f"{name}: {text}" for _sid, name, text in self.messages[-SUMMARY_MAX_MESSAGES:]]
        joined = " | ".join(parts)
        if len(joined) > SUMMARY_MAX_CHARS:
            joined = joined[:SUMMARY_MAX_CHARS] + "…"
        return f"[conversation {self.id[:8]}] {joined}"


class ConversationRegistry:
    """活跃/历史对话登记表（runtime 持有）。

    线程安全：tick 线程推进状态机，HTTP 线程（玩家发言）可能并发 start/add_message，
    所有写方法持锁；tick 侧的读方法（active_of/due 判定）在 GIL 下字典读原子、可接受。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._conversations: dict[str, Conversation] = {}
        self._active: dict[str, str] = {}  # agent_id -> conversation_id（一人同时只在一段对话）

    def start(self, creator_id: str, invitee_id: str, tick: int,
              creator_is_player: bool = False) -> Conversation:
        """创建对话：creator 直接 walking_over（已开口/已就位），invitee 为 invited。"""
        cid = uuid.uuid4().hex[:12]
        conv = Conversation(
            id=cid,
            creator_id=creator_id,
            created_tick=tick,
            invited_tick=tick,
            members={
                creator_id: ConversationMember(creator_id, "walking_over", is_player=creator_is_player),
                invitee_id: ConversationMember(invitee_id, "invited"),
            },
        )
        with self._lock:
            self._conversations[cid] = conv
            self._active[creator_id] = cid
            self._active[invitee_id] = cid
        return conv

    def get(self, cid: str) -> Conversation | None:
        with self._lock:
            return self._conversations.get(cid)

    def active_of(self, agent_id: str) -> Conversation | None:
        with self._lock:
            cid = self._active.get(agent_id)
            if cid is None:
                return None
            conv = self._conversations.get(cid)
        if conv is None or conv.ended:
            return None
        return conv

    def add_player_message(self, player_id: str, text: str, tick: int) -> Conversation | None:
        """玩家发言：若玩家有活跃对话则登记消息；无对话时若指定 invitee 可建对话（见 runtime）。

        返回玩家当前活跃对话（无则 None）。
        """
        conv = self.active_of(player_id)
        if conv is not None and not conv.ended:
            with self._lock:
                conv.add_message(player_id, player_id, text, tick)
            return conv
        return None

    def finish(self, conv: Conversation) -> None:
        """结束时解除双方活跃登记（对话本体保留供查询）。"""
        with self._lock:
            for mid in conv.members:
                if self._active.get(mid) == conv.id:
                    del self._active[mid]

    def active_list(self) -> list[Conversation]:
        """去重后的活跃对话列表（tick 用）。"""
        with self._lock:
            seen: set[str] = set()
            out: list[Conversation] = []
            for cid in self._active.values():
                if cid in seen:
                    continue
                seen.add(cid)
                conv = self._conversations.get(cid)
                if conv is not None and not conv.ended:
                    out.append(conv)
            return out

    def messages_of(self, agent_id: str) -> list[dict[str, Any]]:
        """某角色活跃对话的消息记录（前端 /agent 详情用）。"""
        conv = self.active_of(agent_id)
        if conv is None:
            return []
        return [
            {"speaker": name, "text": text, "conversation_id": conv.id}
            for _sid, name, text in conv.messages
        ]


def messages_to_dicts(messages: list[tuple[str, str, str]]) -> list[dict[str, Any]]:
    return [{"speaker_id": sid, "speaker": name, "text": text} for sid, name, text in messages]


def player_entity_id(player_id: str) -> str:
    """玩家 source_id → 世界实体 id（runtime._player_move 使用 "player:"+source_id）。"""
    return "player:" + player_id if not player_id.startswith("player:") else player_id


def generate_reply(
    agent: Agent,
    conv: Conversation,
    id2agent: dict[str, Agent],
    llm: Any,
    clock: Any,
    max_tokens: int = 120,
) -> str | None:
    """为 agent 生成对当前对话的回应（LLM，带完整对话历史）。

    失败（LLM 异常/空输出）返回 None，调用方回退到正常 decide——对话义务不因一次
    LLM 故障而让世界崩溃。这对应 ai-town「LLM 生成失败只是超时清掉操作，状态机再试」。
    """
    from .persona import build_persona_prompt

    other_id = conv.other_of(agent.agent_id)
    if other_id is None:
        return None
    other = id2agent.get(other_id)
    lines = [build_persona_prompt(agent)]
    if other is not None:
        lines.append(f"You are talking to {other.name}. About them: {other.identity}")
    else:
        lines.append(
            "You are talking to a human player. Reply naturally in one or two short sentences "
            "in the player's language."
        )
    lines.append(
        "This is an ongoing conversation. Continue it naturally; keep it under 120 characters. "
        "Do NOT repeat your previous line. Do NOT greet again if you already greeted."
    )
    lines.append("Conversation so far:")
    for _sid, name, text in conv.messages[-8:]:
        lines.append(f"{name}: {text}")
    lines.append(f"{agent.name}:")
    prompt = "\n".join(lines)
    try:
        resp = llm.chat(
            [{"role": "user", "content": prompt}],
            max_tokens=max_tokens,
            temperature=0.8,
            _event_context={
                "tick": clock.tick,
                "game_seconds": clock.game_seconds,
                "ts_game": clock.ts_game,
                "agent_id": agent.agent_id,
            },
        )
    except Exception:
        return None
    text = resp.content.strip() if resp else ""
    return text or None
