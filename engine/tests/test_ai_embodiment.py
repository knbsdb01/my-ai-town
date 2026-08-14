"""AI 化身真实化测试：kind=ai 的外部输入复用玩家投递路径。

验证：ai.move 落成世界实体（统一 "player:" 前缀）+ 注册表 kind 字段 + AI_MOVE 事件；
ai.speak 注入 NPC heard + AI_SPEAK 事件（带 conversation_id）+ 建对话；
AI 化身远距定向发言后 NPC 能走近并回应（player_entity_id 前缀对 ai 实体有效）；
player kind 事件类型不回退（防回归）。
"""
from __future__ import annotations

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
    """手动推一拍：与 runtime._run 的 tick 体一致。"""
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


def test_ai_move_embodies_world_entity(tmp_path):
    """ai.move 落成世界实体（player: 前缀）+ 注册表 kind + AI_MOVE 事件。"""
    rt, writer = _make_runtime(tmp_path)
    try:
        rt.submit_input("ai", "ai-1", "move", x=3, y=4)

        assert rt.world.contains("player:ai-1"), "ai.move 必须落成 player:ai-1 世界实体"
        pos = rt.world.position("player:ai-1")
        assert (pos.x, pos.y) == (3.0, 4.0)

        entry = rt.state()["players"]["ai-1"]
        assert entry["kind"] == "ai"
        assert entry["x"] == 3.0 and entry["y"] == 4.0

        moves = _events(rt, "ai.move")
        assert moves, "未产生 ai.move 事件"
        assert moves[-1]["payload"]["source_id"] == "ai-1"
    finally:
        writer.close()


def test_ai_speak_injects_heard_and_events(tmp_path):
    """ai.speak 注入 NPC heard + AI_SPEAK 事件（带 conversation_id）+ 建对话。"""
    rt, writer = _make_runtime(tmp_path)
    try:
        lucky = rt.town.agents["lucky"]
        rt.submit_input("ai", "ai-1", "move", x=lucky.x, y=lucky.y)
        rt.submit_input("ai", "ai-1", "speak", text="你好")

        assert any("你好" in h for h in lucky.heard), "lucky.heard 必须含 AI 话语"

        speaks = _events(rt, "ai.speak")
        assert speaks, "未产生 ai.speak 事件"
        assert speaks[-1]["payload"].get("conversation_id"), "AI_SPEAK 事件必须带 conversation_id"
        assert speaks[-1]["payload"]["source_id"] == "ai-1"

        started = [
            e for e in _events(rt, "agent.conversation")
            if e.get("payload", {}).get("status") == "started"
        ]
        assert started, "应产生对话 started 事件"
        assert "ai-1" in started[-1]["payload"]["members"]
    finally:
        writer.close()


def test_ai_npc_reply_walks_and_responds(tmp_path):
    """AI 化身 4 格外定向发言 → NPC 走近并回应（player: 前缀对 ai 实体有效）。"""
    rt, writer = _make_runtime(tmp_path)
    try:
        lucky = rt.town.agents["lucky"]
        rt.submit_input("ai", "ai-1", "move", x=lucky.x + 4.0, y=lucky.y)
        rt.submit_input("ai", "ai-1", "speak", text="过来聊聊", target_id="lucky")

        speaks = _events(rt, "ai.speak")
        conv_id = speaks[-1]["payload"].get("conversation_id")
        assert conv_id, "定向 AI 发言必须建对话并带 conversation_id"

        x0 = lucky.x
        moved = False
        replies: list[dict] = []
        for _ in range(5):
            _tick(rt)
            if abs(lucky.x - x0) > 0.01:
                moved = True
            replies += [
                e for e in _events(rt, "agent.speak")
                if e.get("agent_id") == "lucky" and e.get("conversation_id") == conv_id
            ]
        assert moved, "NPC 必须走向 AI 化身实体（player: 前缀生效，否则原地卡死）"
        assert replies, "走近后 NPC 应产生带 conversation_id 的回应"
    finally:
        writer.close()


def test_player_events_unchanged(tmp_path):
    """player kind 仍发 PLAYER_MOVE / PLAYER_SPEAK（防回归）。"""
    rt, writer = _make_runtime(tmp_path)
    try:
        rt.submit_input("player", "player-1", "move", x=3.0, y=3.0)
        rt.submit_input("player", "player-1", "speak", text="你好")

        assert _events(rt, "player.move"), "player.move 事件不应丢失"
        assert _events(rt, "player.speak"), "player.speak 事件不应丢失"
        assert not _events(rt, "ai.move"), "player move 不得误发 ai.move"
        assert not _events(rt, "ai.speak"), "player speak 不得误发 ai.speak"
        assert rt.state()["players"]["player-1"]["kind"] == "player"
    finally:
        writer.close()
