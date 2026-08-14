"""修复问题 1/2 的新契约测试：生活行为调度 + 发言冷却 + 定向/偷听对话。"""
import json
import math

from engine.agents.agent import Agent
from engine.agents.interaction import (
    EAT_SATIETY_LOW, EAT_SATIETY_FULL, SPEAK_COOLDOWN_TICKS,
    Action, lifecycle_forced_action, parse_action, world_tick_interactive,
)
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.core.places import load_places
from engine.core.replay import iter_events
from engine.core.world import World
from engine.llm.client import LLMResponse

PLACES = load_places({
    "buildings": [
        {"id": "cafe", "name": "咖啡馆", "rect": [0.6, 0.6, 3.6, 2.8]},     # 中心 (2.4, 2.0)
        {"id": "home_01", "name": "小屋", "rect": [13.4, 0.8, 3.4, 2.6]},  # 中心 (15.1, 2.1)
        {"id": "plaza", "name": "广场", "rect": [8.0, 8.0, 4.0, 4.0]},     # 中心 (10.0, 10.0)
        {"id": "library", "name": "图书馆", "rect": [5.2, 0.8, 3.2, 2.6]}, # 中心 (6.8, 2.1)
    ]
})


def _agent(**kw):
    base = dict(agent_id="x", name="测试", identity="背景", plan="", x=1.0, y=1.0)
    base.update(kw)
    return Agent(**base)


class _FixedLLM:
    def __init__(self, reply):
        self.reply = reply

    def chat(self, messages, **params):
        return LLMResponse(content=self.reply, model="mock", total_tokens=10)


class _SeqLLM:
    """按调用顺序吐不同台词（冷却测试用，避免逐字重复拦截干扰）。"""

    def __init__(self, n):
        self.n = n
        self.i = 0

    def chat(self, messages, **params):
        self.i += 1
        return LLMResponse(content=f'{{"action":"speak","target":null,"text":"第{self.i}句台词，内容各不相同哦"}}',
                           model="mock", total_tokens=10)


def _world_of(*agents, w=20, h=20):
    world = World(w, h)
    for a in agents:
        world.add_entity(a.agent_id, a.x, a.y)
    return world


# ---------- 问题 1：吃饭 ----------

def test_hungry_agent_goes_to_eat_place_and_eats(tmp_path):
    world = World(20, 20)
    a = _agent(home="home_01", x=2.0, y=2.0)
    a.needs.satiety = 20.0  # < EAT_SATIETY_LOW
    a.needs.energy = 80.0
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock(tick_duration=300.0)
    clock.seek(game_seconds=10 * 3600)
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"speak","target":null,"text":"hello"}')
        for _ in range(15):  # ~9 tick 走到家 + ~6 tick 吃完
            clock.advance()
            world_tick_interactive([a], world, bus, llm, clock, places=PLACES)
    events = list(iter_events(path))
    kinds = [e.payload.get("kind") for e in events if e.type == "agent.act"]
    assert "go_place" in kinds      # 先走向吃饭地点（家）
    assert "eat" in kinds           # 到家后开吃
    assert a.needs.satiety >= EAT_SATIETY_LOW  # 吃饱（>=85 或 6 tick 后停）
    # 吃饭期间不应说话（调度器压制 LLM）：speak 事件的 tick 不与 eat 的 tick 重叠
    eat_ticks = {e.tick for e in events if e.type == "agent.act" and e.payload.get("kind") == "eat"}
    speak_ticks = [e.tick for e in events if e.type == "agent.speak"]
    assert not (set(speak_ticks) & eat_ticks)


def test_eating_recovers_satiety_and_stops(tmp_path):
    world = World(20, 20)
    a = _agent(home="home_01", x=15.1, y=2.1)  # 已在家
    a.needs.satiety = 30.0
    a.needs.energy = 80.0
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock(tick_duration=300.0)
    clock.seek(game_seconds=10 * 3600)
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"speak","target":null,"text":"hello"}')
        for _ in range(8):
            clock.advance()
            world_tick_interactive([a], world, bus, llm, clock, places=PLACES)
    assert a.eating is False          # 吃完
    assert a.needs.satiety >= EAT_SATIETY_FULL  # 吃到 85 停
    assert a.needs.satiety >= 85.0


def test_lifecycle_returns_none_when_not_hungry():
    a = _agent()
    a.needs.satiety = 60.0
    world = _world_of(a)
    clock = Clock(tick_duration=300.0)
    clock.seek(game_seconds=10 * 3600)
    assert lifecycle_forced_action(a, world, clock, PLACES) is None


# ---------- 问题 1：工作调度 ----------

def test_work_hours_force_go_to_workplace_immediately(tmp_path):
    world = World(20, 20)
    a = _agent(profession="图书馆员", workplace="library", x=1.0, y=1.0)
    a.needs.energy = 90.0
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock(tick_duration=300.0)
    clock.seek(game_seconds=8 * 3600)  # 8 点工作时段
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"idle"}')  # LLM 摸鱼，调度器第 1 tick 即强制上班
        clock.advance()
        world_tick_interactive([a], world, bus, llm, clock, places=PLACES)
    events = list(iter_events(path))
    acts = [e for e in events if e.type == "agent.act"]
    assert acts and acts[0].payload.get("kind") == "go_place"
    assert "library" in acts[0].payload.get("action", "")


# ---------- 问题 1：发言冷却 ----------

def test_proactive_speak_cooldown_blocks_rapid_chat(tmp_path):
    world = World(20, 20)
    a = _agent(x=5.0, y=5.0)
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock()
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _SeqLLM(12)
        for _ in range(12):
            clock.advance()
            world_tick_interactive([a], world, bus, llm, clock)
    events = list(iter_events(path))
    speaks = [e for e in events if e.type == "agent.speak"]
    assert len(speaks) == 2  # 12 tick / 冷却 6 → 第 1、7 tick 开口，其余被压
    decides = [e for e in events if e.type == "agent.decide"]
    blocked = [d for d in decides if d.payload.get("speak_cooldown_blocked")]
    assert len(blocked) == 10


def test_addressed_reply_not_blocked_by_cooldown(tmp_path):
    """被点名（obs 含 said to you）→ 即使刚说过话也必须回应（修复问题 2 的必达）。"""
    world = World(20, 20)
    a = _agent(agent_id="x", x=5.0, y=5.0)
    b = _agent(agent_id="y", name="乙", x=6.0, y=5.0)
    world.add_entity(a.agent_id, a.x, a.y)
    world.add_entity(b.agent_id, b.x, b.y)
    a.last_speak_tick = 1  # 刚说过
    clock = Clock()
    clock.advance()
    clock.advance()
    b_obs = []  # b 本 tick 被 a 点名（模拟 phase 3 已注入 heard，下一 tick perceive 消费）
    b.heard.append("测试 said to you: '在吗？'")
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"speak","target":"x","text":"我在，怎么了？"}')
        clock.advance()
        world_tick_interactive([a, b], world, bus, llm, clock)
    events = list(iter_events(path))
    speaks = [e for e in events if e.type == "agent.speak"]
    assert any("我在" in str(e.payload.get("text")) for e in speaks)


# ---------- 问题 2：多对象 + 偷听 ----------

def test_speak_to_multiple_targets_delivered_to_each(tmp_path):
    world = World(20, 20)
    s = _agent(agent_id="s", name="甲", x=5.0, y=5.0)
    t1 = _agent(agent_id="t1", name="乙", x=6.0, y=5.0)
    t2 = _agent(agent_id="t2", name="丙", x=5.0, y=6.0)
    world.add_entity(s.agent_id, s.x, s.y)
    world.add_entity(t1.agent_id, t1.x, t1.y)
    world.add_entity(t2.agent_id, t2.x, t2.y)
    clock = Clock()
    clock.advance()
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"speak","target":"t1,t2","text":"大家好"}')
        world_tick_interactive([s, t1, t2], world, bus, llm, clock)
    events = list(iter_events(path))
    speaks = [e for e in events if e.type == "agent.speak"]
    assert speaks and speaks[0].payload.get("targets") == ["t1", "t2"]
    # 指定对象一定收到且知情是谁说的
    assert any("甲 said to you: '大家好'" in h for h in t1.heard)
    assert any("甲 said to you: '大家好'" in h for h in t2.heard)
    # 指定对象收到较高重要性对话记忆
    assert any("甲 said to me" in m.description for m in t1.memory.memories)


def test_overhearer_gets_impression_not_obligation(tmp_path):
    """偷听者：不是指定对象但在半径内 → 留下「谁对谁说了什么」的印象（heard 前缀 + 低重要性记忆）。"""
    world = World(20, 20)
    s = _agent(agent_id="s", name="甲", x=5.0, y=5.0)
    t = _agent(agent_id="t", name="乙", x=6.0, y=5.0)
    o = _agent(agent_id="o", name="丙", x=8.0, y=5.0)  # 距 s 3.0：在 speak_radius(6) 内、非 targets
    for a in (s, t, o):
        world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock()
    clock.advance()
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"speak","target":"t","text":"秘密"}')
        world_tick_interactive([s, t, o], world, bus, llm, clock)
    # 偷听印象：谁对谁说了什么
    assert any("I overheard 甲 said to 乙" in h for h in o.heard)
    assert any("I overheard 甲 say to 乙" in m.description for m in o.memory.memories)
    # 偷听记忆是低重要性印象（不是对话义务）
    mem = next(m for m in o.memory.memories if "overheard" in m.metadata)
    assert mem.importance <= 3.0
    # 指定对象收到的与偷听者不同（知情）
    assert any("said to you" in h for h in t.heard)


def test_parse_action_multi_targets():
    a = parse_action('{"action":"speak","targets":["a1","a2"],"text":"hi"}')
    assert a.targets == ["a1", "a2"]
    b = parse_action('{"action":"speak","target":"a1","text":"hi"}')
    assert b.targets == ["a1"]
    c = parse_action('{"action":"speak","target":"a1, a2；a3","text":"hi"}')
    assert c.targets == ["a1", "a2", "a3"]


# ---------- 问题 1：娱乐 ----------

def test_evening_leisure_goes_to_interest_place(tmp_path):
    world = World(20, 20)
    a = _agent(interests=["旧书"], x=1.0, y=1.0)  # 旧书 → library
    a.needs.energy = 90.0
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock(tick_duration=300.0)
    clock.seek(game_seconds=17 * 3600)  # 傍晚 17 点
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"idle"}')
        clock.advance()
        world_tick_interactive([a], world, bus, llm, clock, places=PLACES)
    events = list(iter_events(str(tmp_path / "e.jsonl")))
    acts = [e for e in events if e.type == "agent.act"]
    assert acts and acts[0].payload.get("kind") == "go_place"
    assert "library" in acts[0].payload.get("action", "")


def test_high_stress_goes_to_leisure_place(tmp_path):
    world = World(20, 20)
    a = _agent(interests=["旧书"], x=1.0, y=1.0)
    a.needs.stress = 85.0
    a.needs.energy = 90.0
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock(tick_duration=300.0)
    clock.seek(game_seconds=11 * 3600)  # 非傍晚，但压力高
    act = lifecycle_forced_action(a, world, clock, PLACES)
    assert act is not None and act.kind == "go_place" and act.target == "library"
