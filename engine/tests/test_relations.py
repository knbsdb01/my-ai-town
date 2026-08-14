"""关系系统测试：定向好感度（未交互=不认识）、定向玩家发言、NPC-NPC 好感流转、持久化。"""
from __future__ import annotations

import json

from engine.agents.agent import Agent
from engine.agents.demo import build_demo_world
from engine.agents.interaction import build_action_prompt, world_tick_interactive
from engine.agents.relations import (
    AFFINITY_MAX,
    Relation,
    bump_affinity,
    contains_rude_word,
    ensure_relation,
    relation_context_lines,
    relation_label,
)
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.core.world import World
from engine.llm.client import LLMResponse, MockLLMClient
from engine.memory.store import MemoryStore
from engine.server.runtime import TownRuntime


def _mk(agent_id="a", x=0.0, y=0.0, name=None, plan="chat"):
    return Agent(agent_id=agent_id, name=name or agent_id, identity="", plan=plan, x=x, y=y)


class _SeqLLM:
    """按 agent 决策顺序返回固定回复。"""

    def __init__(self, replies: list[str]):
        self.replies = list(replies)
        self.calls = 0

    def chat(self, messages, **params):
        r = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        return LLMResponse(content=r, model="mock", total_tokens=10)


def _run_tick(agents, world, llm, clock, tmp_path, name="e", world_facts=None):
    bus = EventBus(JsonlWriter(str(tmp_path / f"{name}.jsonl")))
    clock.advance()
    world_tick_interactive(agents, world, bus, llm, clock, world_facts=world_facts)
    return bus


# ---------- 基础原语 ----------

def test_relation_primitives():
    a = _mk()
    # 未交互过 = 不认识（relations 无条目）
    assert relation_label(None) == "不认识"
    assert "b" not in a.relations
    rel = ensure_relation(a, "b", 10)
    assert rel.affinity == 0.0 and rel.exchanges == 0 and rel.first_met_tick == 10
    assert relation_label(0.0, 1) == "认识"
    assert relation_label(50.0, 5) == "朋友"
    assert relation_label(-5.0, 3) == "冷淡"
    assert relation_label(-30.0, 3) == "厌恶"
    bump_affinity(a, "b", 999.0, 11, exchange=True)
    assert a.relations["b"].affinity == AFFINITY_MAX
    assert a.relations["b"].exchanges == 1


def test_contains_rude_word():
    assert contains_rude_word("你这个白痴，快滚开")
    assert contains_rude_word("You are stupid")
    assert not contains_rude_word("你好，今天天气不错")


# ---------- 定向玩家发言 ----------

def test_directed_player_speak_target_hears_addressed(tmp_path):
    world, agents = build_demo_world(3)
    clock = Clock()
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        runtime = TownRuntime(agents=agents, world=world, clock=clock,
                              llm=MockLLMClient(), bus=bus)
        runtime.submit_input("player", "p1", "move", x=2.0, y=2.0)
        runtime.submit_input("player", "p1", "speak", text="你好呀", target_id="lucky")
        # 目标必达：措辞明确「你是在跟我说话」（命中 addressed_me 强提示）
        assert "p1 said to you in Chinese: '你好呀'" in runtime.town.agents["lucky"].heard
        # 偷听者（bob 距离 5.0 ≤ 6）只偷听、无回应义务
        assert any("I overheard p1 said to 拉奇" in h for h in runtime.town.agents["bob"].heard)
        assert not any("p1 said" in h for h in runtime.town.agents["stella"].heard)
        # 事件带 target_id
        events = runtime.recent_events()
        speak = next(e for e in events if e["type"] == "player.speak")
        assert speak["payload"]["target_id"] == "lucky"
        # NPC 对玩家的单向好感 +1（定向聊天产生关系）
        assert runtime.town.agents["lucky"].relations["p1"].affinity == 1.0
        assert runtime.town.agents["lucky"].relations["p1"].exchanges == 1
        # 偷听不产生关系
        assert "p1" not in runtime.town.agents["bob"].relations


def test_directed_player_speak_unknown_target_falls_back_to_broadcast(tmp_path):
    world, agents = build_demo_world(2)
    clock = Clock()
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        runtime = TownRuntime(agents=agents, world=world, clock=clock,
                              llm=MockLLMClient(), bus=bus)
        runtime.submit_input("player", "p1", "speak", text="where am I?", target_id="nobody")
        assert "p1 said in English: 'where am I?'" in runtime.town.agents["lucky"].heard
        assert "p1 said in English: 'where am I?'" in runtime.town.agents["bob"].heard


def test_directed_player_speak_triggers_addressed_prompt():
    a = _mk()
    obs = ["I heard: p1 said to you in Chinese: '你好'"]
    prompt = build_action_prompt(a, obs, [])
    assert "You should reply to that person this turn" in prompt


def test_agent_detail_and_state_expose_relations(tmp_path):
    world, agents = build_demo_world(1)
    clock = Clock()
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        runtime = TownRuntime(agents=agents, world=world, clock=clock,
                              llm=MockLLMClient(), bus=bus)
        runtime.submit_input("player", "p1", "speak", text="你好", target_id="lucky")
        detail = runtime.agent_detail("lucky")
        assert detail["relations"]["p1"]["affinity"] == 1.0
        assert detail["relations"]["p1"]["name"] == "p1"
        state = runtime.state()
        assert state["agents"]["lucky"]["relations"]["p1"]["affinity"] == 1.0


def test_update_agent_reset_clears_relations(tmp_path):
    world, agents = build_demo_world(1)
    clock = Clock()
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        runtime = TownRuntime(agents=agents, world=world, clock=clock,
                              llm=MockLLMClient(), bus=bus)
        runtime.submit_input("player", "p1", "speak", text="你好", target_id="lucky")
        assert "p1" in runtime.town.agents["lucky"].relations
        runtime.update_agent("lucky", fields={"identity": "全新人格"}, clear_memory=True)
        assert "p1" not in runtime.town.agents["lucky"].relations


# ---------- NPC 间好感流转 ----------

def _pair_world(tmp_path):
    world = World(20, 20)
    a = _mk("a", 0.0, 0.0, name="甲")
    b = _mk("b", 2.0, 0.0, name="乙")
    world.add_entity(a.agent_id, a.x, a.y)
    world.add_entity(b.agent_id, b.x, b.y)
    clock = Clock()
    clock.advance()
    return a, b, world, clock


def test_addressed_exchange_grows_affinity(tmp_path):
    a, b, world, clock = _pair_world(tmp_path)
    llm = _SeqLLM([
        '{"action":"speak","target":"b","text":"你好呀"}',  # tick1: a 搭话 b
        '{"action":"idle"}',
        '{"action":"idle"}',                                # tick2: a 休息
        '{"action":"speak","target":"a","text":"你好"}',    # tick2: b 回复
    ])
    _run_tick([a, b], world, llm, clock, tmp_path, "t1")
    # 搭话：a→b +1；b 认识 a（affinity 0）
    assert a.relations["b"].affinity == 1.0
    assert b.relations["a"].affinity == 0.0
    _run_tick([a, b], world, llm, clock, tmp_path, "t2")
    # 回复：a→b +1（被接住）；b→a +2（愿意接话）+ 本轮 b 搭话 a 的 +1
    assert a.relations["b"].affinity == 2.0
    assert b.relations["a"].affinity == 3.0
    # 等待登记已清（不再触发超时扣分）
    assert "b" not in a.addressed_waiting


def test_no_reply_snubs_speaker(tmp_path):
    a, b, world, clock = _pair_world(tmp_path)
    llm = _SeqLLM(['{"action":"speak","target":"b","text":"在吗"}'] + ['{"action":"idle"}'] * 20)
    _run_tick([a, b], world, llm, clock, tmp_path, "t1")
    assert a.relations["b"].affinity == 1.0
    # 再跑 4 tick：超 REPLY_WINDOW → a 感到被冷落，-4
    for _ in range(4):
        _run_tick([a, b], world, llm, clock, tmp_path, "tn")
    assert a.relations["b"].affinity == -3.0


def test_rude_words_lower_recipient_affinity(tmp_path):
    a, b, world, clock = _pair_world(tmp_path)
    llm = _SeqLLM([
        '{"action":"speak","target":"b","text":"你这个白痴，滚开"}',
        '{"action":"idle"}',
    ])
    _run_tick([a, b], world, llm, clock, tmp_path, "t1")
    # b 收到脏话 → b 对 a -8（同时 a 搭话 +1）
    assert b.relations["a"].affinity == -8.0


def test_move_away_after_addressed_lowers_affinity(tmp_path):
    a, b, world, clock = _pair_world(tmp_path)
    llm = _SeqLLM([
        '{"action":"speak","target":"b","text":"你好"}',   # tick1: a 搭话
        '{"action":"idle"}',
        '{"action":"idle"}',                                # tick2: a 休息
        '{"action":"move_away"}',                           # tick2: b 躲开
    ])
    _run_tick([a, b], world, llm, clock, tmp_path, "t1")
    _run_tick([a, b], world, llm, clock, tmp_path, "t2")
    # b 刚被搭话却躲开 → b 对 a -3
    assert b.relations["a"].affinity == -3.0


def test_relation_context_in_prompt():
    a = _mk(name="甲")
    a.relations["p1"] = Relation(affinity=-30.0, exchanges=5)
    a.relations["b"] = Relation(affinity=45.0, exchanges=9)
    obs = ["I heard: p1 said in Chinese: '你好'", "I heard: 乙 said to you: '嗨'"]
    name2id = {"乙": "b"}
    lines = relation_context_lines(a, obs, name2id, tick=5)
    text = "\n".join(lines)
    assert "你讨厌p1" in text and "好感度-30" in text
    assert "你和乙是朋友" in text
    # 不认识的人
    a2 = _mk(name="甲")
    lines2 = relation_context_lines(a2, ["I see lucky at distance 2.0."], {}, tick=5)
    assert any("不熟" in l for l in lines2)


# ---------- 持久化 ----------

def test_memory_store_roundtrip_relations(tmp_path):
    a = _mk("a")
    bump_affinity(a, "b", 12.5, tick=7, exchange=True)
    bump_affinity(a, "b", 1.0, tick=8, exchange=True)
    store = MemoryStore(str(tmp_path / "mem"))
    store.save(a, tick=9)

    a2 = _mk("a")
    assert store.restore(a2)
    assert a2.relations["b"].affinity == 13.5
    assert a2.relations["b"].exchanges == 2
    assert a2.relations["b"].first_met_tick == 7
