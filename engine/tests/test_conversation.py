"""第 1 批（对话状态机）测试：due_responder 轮替/冷却/条数单测 + 运行时集成。

此前「说话有回应」只是概率，状态机落盘后必须有运行时证据——
本文件通过启动真实 TownRuntime（手动推 tick，与 runtime._run 同体）+ MockLLM
验证：玩家 speak 后 3 tick 内必有带 conversation_id 的 NPC 回应；
远距玩家实体能被 NPC 走近（补丁 B 的实体 id 修复）。
"""
from __future__ import annotations

from engine.agents.conversation import (
    MESSAGE_COOLDOWN_TICKS,
    Conversation,
    ConversationMember,
    ConversationRegistry,
)
from engine.agents.demo import build_demo_world
from engine.agents.phase3 import run_phase3_tick
from engine.core.clock import Clock
from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.jsonl_writer import JsonlWriter
from engine.llm.client import MockLLMClient
from engine.llm.logged import LoggedLLMClient
from engine.server.runtime import TownRuntime


# ---------- 单测：due_responder / should_end / registry ----------

def _conv(a: str = "a", b: str = "b", created: int = 10) -> Conversation:
    return Conversation(
        id="c1",
        creator_id=a,
        created_tick=created,
        invited_tick=created,
        members={
            a: ConversationMember(a, "walking_over"),
            b: ConversationMember(b, "invited"),
        },
    )


def _participating(conv: Conversation) -> Conversation:
    # 真实流程：invited 先接受为 walking_over，距离够近才 promote 为 participating
    for mid, m in list(conv.members.items()):
        if m.status == "invited":
            m.status = "walking_over"
    conv.promote_to_participating(conv.created_tick)
    return conv


def test_due_responder_rotation_and_cooldown():
    """双方 participating 后：冷却内无人必须回应；过冷却轮到对方；轮替交替。"""
    conv = _participating(_conv())
    conv.add_message("a", "甲", "你好", 10)
    assert conv.due_responder(11) is None           # 冷却中
    assert conv.due_responder(12) == "b"            # 过冷却：b 必须接话
    conv.add_message("b", "乙", "嗨", 12)
    assert conv.due_responder(13) is None           # 冷却中
    assert conv.due_responder(14) == "a"            # 轮替回 a
    conv.add_message("a", "甲", "吃了吗", 14)
    assert conv.due_responder(16) == "b"            # 持续轮替


def test_due_responder_requires_both_participating():
    """未全员 participating（如受邀者还在走近）时不得强制回应。"""
    conv = _conv()
    conv.add_message("a", "甲", "你好", 10)
    assert conv.due_responder(20) is None
    _participating(conv)
    assert conv.due_responder(20) == "b"


def test_due_responder_creator_opens_when_silent():
    """双方就位但没人开过口 → creator 先开口（awkward 兜底）。"""
    conv = _participating(_conv())
    assert conv.due_responder(11) == "a"


def test_should_end_max_messages_and_duration():
    """超条数/超时长结束判定。"""
    conv = _participating(_conv())
    for i in range(8):
        conv.add_message("a" if i % 2 == 0 else "b", "x", f"m{i}", conv.created_tick + i)
    assert conv.should_end(conv.created_tick + 9) == "max_messages"

    conv2 = _participating(_conv())
    assert conv2.should_end(conv2.created_tick + 300) == "duration"
    assert conv2.should_end(conv2.created_tick + 299) == ""


def test_registry_active_of_messages_of_finish():
    """registry：start→active_of→messages_of→finish→active_of=None。"""
    reg = ConversationRegistry()
    conv = reg.start("player-1", "lucky", 0, creator_is_player=True)
    conv.add_message("player-1", "player-1", "你好", 0)
    conv.add_message("lucky", "拉奇", "你好呀", 2)
    assert reg.active_of("lucky") is conv
    msgs = reg.messages_of("lucky")
    assert [m["speaker"] for m in msgs] == ["player-1", "拉奇"]
    assert all(m["conversation_id"] == conv.id for m in msgs)
    reg.finish(conv)
    assert reg.active_of("lucky") is None
    assert reg.messages_of("lucky") == []


def test_registry_ended_conversation_not_active():
    """结束但未 finish 的对话不应算活跃（active_of 判 ended）。"""
    reg = ConversationRegistry()
    conv = reg.start("a", "b", 0)
    conv.end(5, "duration")
    assert reg.active_of("a") is None
    assert reg.active_list() == []


# ---------- 运行时集成测试 ----------

def _make_runtime(tmp_path, reply: str = "好的", n: int = 5) -> tuple[TownRuntime, JsonlWriter]:
    world, agents = build_demo_world(n)
    clock = Clock(tick_duration=300.0)
    writer = JsonlWriter(str(tmp_path / "events.jsonl"))
    bus = EventBus(writer)
    llm = LoggedLLMClient(MockLLMClient(reply=reply), bus, model="mock")
    rt = TownRuntime(agents=agents, world=world, clock=clock, llm=llm, bus=bus,
                     tick_interval=0.05)
    return rt, writer


def _tick(rt: TownRuntime) -> None:
    """手动推一拍：与 runtime._run 的 tick 体一致（验证真实运行时接线）。"""
    rt.clock.advance()
    rt.bus.emit(Event(
        type=EventType.WORLD_TICK,
        tick=rt.clock.tick,
        game_seconds=rt.clock.game_seconds,
        ts_game=rt.clock.ts_game,
        payload={},
    ))
    run_phase3_tick(rt.agents, rt.world, rt.bus, rt._active_llm(), rt.clock, k=3,
                    world_facts=rt.town.facts, world_context=rt.world_context or "",
                    places=rt.places, conversations=rt.conversations)


def _events(rt: TownRuntime, type_: str) -> list[dict]:
    return [e for e in rt.recent_events() if e.get("type") == type_]


def test_player_speak_starts_conversation_and_npc_replies_in_3_ticks(tmp_path):
    """核心验收：玩家 speak 后 3 tick 内必有带 conversation_id 的 NPC 回应（补丁 A）。"""
    rt, writer = _make_runtime(tmp_path)
    try:
        lucky = rt.town.agents["lucky"]
        # 玩家走到 lucky 身边再搭话
        rt.submit_input("player", "player-1", "move", x=lucky.x, y=lucky.y)
        rt.submit_input("player", "player-1", "speak", text="你好")

        speaks = _events(rt, "player.speak")
        assert speaks, "未产生 player.speak 事件"
        conv_id = speaks[-1]["payload"].get("conversation_id")
        assert conv_id, "PLAYER_SPEAK 事件必须携带 conversation_id（补丁 A1）"
        assert _events(rt, "agent.conversation"), "应产生对话 started 事件"

        # 推 3 拍：必有 NPC 回应且事件带同一 conversation_id
        replies: list[dict] = []
        for _ in range(3):
            _tick(rt)
            replies += [
                e for e in _events(rt, "agent.speak")
                if e.get("conversation_id") == conv_id
            ]
        assert replies, "玩家 speak 后 3 tick 内没有带 conversation_id 的 NPC 回应"
        assert replies[0]["payload"]["text"], "回应台词不能为空"
    finally:
        writer.close()


def test_player_speak_without_position_creates_conversation(tmp_path):
    """补丁 A2：玩家尚无位置时，自动与第一个空闲居民建对话并广播。"""
    rt, writer = _make_runtime(tmp_path)
    try:
        rt.submit_input("player", "player-2", "speak", text="有人在吗")
        speaks = _events(rt, "player.speak")
        assert speaks[-1]["payload"].get("conversation_id"), "无位置发言也应带 conversation_id"
        started = [
            e for e in _events(rt, "agent.conversation")
            if e.get("payload", {}).get("status") == "started"
        ]
        assert started, "无位置发言应自动与空闲居民建立对话"
    finally:
        writer.close()


def test_targeted_speak_to_busy_target_keeps_broadcast(tmp_path):
    """点名已在对话中的居民：不劫持其对话，conversation_id 为 None（保持纯广播）。"""
    rt, writer = _make_runtime(tmp_path)
    try:
        lucky = rt.town.agents["lucky"]
        rt.submit_input("player", "player-1", "move", x=lucky.x, y=lucky.y)
        rt.submit_input("player", "player-1", "speak", text="你好", target_id="lucky")
        first_conv = _events(rt, "player.speak")[-1]["payload"]["conversation_id"]
        assert first_conv, "首次点名空闲居民应建对话"
        # 第二个玩家点名同一个 lucky（已在对话中）→ 无对话可建
        rt.submit_input("player", "player-2", "speak", text="你好", target_id="lucky")
        second = _events(rt, "player.speak")[-1]
        assert second["payload"]["target_id"] == "lucky"
        assert second["payload"]["conversation_id"] is None
    finally:
        writer.close()


def test_npc_walks_to_player_entity_then_replies(tmp_path):
    """补丁 B：远距对话对象必须走向玩家实体（player:前缀），而非原地卡死。"""
    rt, writer = _make_runtime(tmp_path)
    try:
        lucky = rt.town.agents["lucky"]
        # 玩家站在 lucky 正右方 4 格（> CONVERSATION_DISTANCE 3.5，< 说话半径 6）
        rt.submit_input("player", "player-1", "move", x=lucky.x + 4.0, y=lucky.y)
        rt.submit_input("player", "player-1", "speak", text="过来聊聊", target_id="lucky")
        x0 = lucky.x
        moved = False
        replies: list[dict] = []
        for _ in range(5):
            _tick(rt)
            if abs(lucky.x - x0) > 0.01:
                moved = True
            replies += [
                e for e in _events(rt, "agent.speak")
                if e.get("agent_id") == "lucky" and e.get("conversation_id")
            ]
        assert moved, "补丁 B：NPC 必须走向玩家实体（此前 target 用裸 id 导致原地不动）"
        assert replies, "走近后对话应升级为 participating 并产生回应"
    finally:
        writer.close()


def test_conversation_reply_registered_into_detail(tmp_path):
    """补丁 C：agent_detail 暴露活跃对话消息。"""
    rt, writer = _make_runtime(tmp_path)
    try:
        lucky = rt.town.agents["lucky"]
        rt.submit_input("player", "player-1", "move", x=lucky.x, y=lucky.y)
        rt.submit_input("player", "player-1", "speak", text="你好")
        detail = rt.agent_detail("lucky")
        msgs = detail.get("conversation_messages")
        assert msgs is not None and len(msgs) >= 1
        assert msgs[0]["speaker"] == "player-1"
        assert msgs[0]["text"] == "你好"
    finally:
        writer.close()
