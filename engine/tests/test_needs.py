"""阶段 B：三维需求系统（体力/饱腹/压力）+ 睡觉机制 + 个体差异。"""
import json
import math
from pathlib import Path

import pytest

from engine.agents.agent import Agent
from engine.agents.demo import PERSONAS, build_demo_world
from engine.agents.interaction import build_action_prompt, sleep_cycle, world_tick_interactive
from engine.agents.needs import Needs, apply_passive_decay, body_state_text, tier
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.core.places import load_places
from engine.core.replay import iter_events
from engine.core.world import World
from engine.llm.client import LLMResponse

ROOT = Path(__file__).resolve().parents[2]
TOWN_JSON = ROOT / "data" / "town.json"


def _agent(**kw):
    base = dict(agent_id="x", name="测试", identity="背景", plan="", x=1.0, y=1.0)
    base.update(kw)
    return Agent(**base)


# ---------- tier / body_state_text ----------

def test_tier_boundaries():
    assert tier(35.0) == "ok"
    assert tier(100.0) == "ok"
    assert tier(34.9) == "low"
    assert tier(20.0) == "low"
    assert tier(19.9) == "critical"
    assert tier(0.0) == "critical"


def test_body_state_text_ok():
    n = Needs(energy=42.0, satiety=50.0, stress=30.0)
    t = body_state_text(n)
    assert "精力 42/100（不困）" in t
    assert "饱腹 50/100（不饿）" in t
    assert "压力 30/100（不累）" in t


def test_body_state_text_low_and_critical():
    # 饱腹 28 → 有点饿；压力 71 → 100-71=29 → 有点累
    t = body_state_text(Needs(energy=42.0, satiety=28.0, stress=71.0))
    assert "有点饿" in t and "有点累" in t
    # 精力 10 → 很困；饱腹 5 → 很饿；压力 95 → 100-95=5 → 很累
    t2 = body_state_text(Needs(energy=10.0, satiety=5.0, stress=95.0))
    assert "很困" in t2 and "很饿" in t2 and "很累" in t2


# ---------- apply_passive_decay ----------

def test_passive_decay_not_sleeping_on_hour():
    a = _agent()
    clock = Clock(tick_duration=300.0)
    clock.seek(tick=12)
    apply_passive_decay(a, clock)
    assert a.needs.energy == pytest.approx(48.0)  # -2
    assert a.needs.satiety == pytest.approx(47.0)  # -3


def test_passive_decay_skips_non_hour_tick():
    a = _agent()
    clock = Clock(tick_duration=300.0)
    clock.seek(tick=11)
    apply_passive_decay(a, clock)
    assert a.needs.energy == pytest.approx(50.0)


def test_passive_decay_sleeping_recovers():
    a = _agent()
    a.sleeping = True
    clock = Clock(tick_duration=300.0)
    clock.seek(tick=12)
    apply_passive_decay(a, clock)
    assert a.needs.energy == pytest.approx(58.0)  # +8
    assert a.needs.stress == pytest.approx(48.0)  # -2
    assert a.needs.satiety == pytest.approx(49.0)  # -1


def test_passive_decay_clamps_to_max_energy():
    a = _agent(max_energy=80.0)
    a.needs.energy = 78.0
    a.sleeping = True
    clock = Clock(tick_duration=300.0)
    clock.seek(tick=12)
    apply_passive_decay(a, clock)
    assert a.needs.energy == pytest.approx(80.0)  # 78+8=86 → clamp 80


def test_passive_decay_default_duration_triggers_every_3600_ticks():
    """tick_duration=1.0（默认）→ 每游戏小时 = 3600 tick 触发一次。"""
    a = _agent()
    clock = Clock()  # tick_duration 默认 1.0
    clock.seek(tick=3599)
    apply_passive_decay(a, clock)
    assert a.needs.energy == pytest.approx(50.0)  # 未触发
    clock.seek(tick=3600)
    apply_passive_decay(a, clock)
    assert a.needs.energy == pytest.approx(48.0)  # -2
    assert a.needs.satiety == pytest.approx(47.0)  # -3


# ---------- sleep_cycle ----------

def test_sleep_cycle_no_trigger_when_energetic():
    a = _agent()
    a.needs.energy = 50.0
    assert sleep_cycle(a, World(20, 20), Clock()) is None
    assert not a.sleeping


def test_sleep_cycle_forced_move_home():
    a = _agent(home="home_01", x=10.0, y=10.0)
    a.needs.energy = 10.0
    places = load_places({"buildings": [{"id": "home_01", "name": "小屋", "rect": [1.0, 1.0, 3.0, 2.0]}]})
    world = World(20, 20)
    world.add_entity(a.agent_id, a.x, a.y)
    act = sleep_cycle(a, world, Clock(), places)
    # 缺陷 1 修复：返回 move_place（home 建筑不在 world 实体表，普通 move 会被丢弃）
    assert act is not None and act.kind == "move_place" and act.target == "home_01"
    assert not a.sleeping


def test_sleep_cycle_falls_asleep_at_home():
    a = _agent(home="home_01", x=2.5, y=2.0)  # home_01 中心 (2.5, 2.0)
    a.needs.energy = 10.0
    places = load_places({"buildings": [{"id": "home_01", "name": "小屋", "rect": [1.0, 1.0, 3.0, 2.0]}]})
    world = World(20, 20)
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock()
    clock.seek(tick=30)
    act = sleep_cycle(a, world, clock, places)
    assert act is not None and act.kind == "idle"
    assert a.sleeping is True
    assert a.sleep_start_tick == 30


def test_sleep_cycle_no_places_falls_asleep_in_place():
    """无 places（home 坐标不可用）→ energy<=15 原地睡，不要求到家。"""
    a = _agent(home="home_01", x=10.0, y=10.0)
    a.needs.energy = 5.0
    act = sleep_cycle(a, World(20, 20), Clock())
    assert act is not None and act.kind == "idle"
    assert a.sleeping is True


def test_sleep_cycle_sleeping_returns_idle():
    a = _agent()
    a.sleeping = True
    a.needs.energy = 40.0
    act = sleep_cycle(a, World(20, 20), Clock())
    assert act is not None and act.kind == "idle"
    assert a.sleeping is True  # 未醒


def test_sleep_cycle_wakes_after_18_ticks():
    a = _agent()
    a.sleeping = True
    a.sleep_start_tick = 0
    a.needs.energy = 30.0
    clock = Clock()
    clock.seek(tick=18)
    assert sleep_cycle(a, World(20, 20), clock) is None
    assert a.sleeping is False


def test_sleep_cycle_wakes_when_energy_high():
    a = _agent()
    a.sleeping = True
    a.sleep_start_tick = 0
    a.needs.energy = 95.0
    clock = Clock()
    clock.seek(tick=5)
    assert sleep_cycle(a, World(20, 20), clock) is None
    assert a.sleeping is False


# ---------- sleep_cycle · 夜间节律（night_rhythm） ----------

def test_sleep_cycle_night_rhythm_sleeps_at_23_full_satiety():
    """夜间节律：23:00 起无论饱腹/体力都强制入睡（饱腹充足也睡）。"""
    a = _agent(home="home_01", x=2.5, y=2.0)  # 已在家
    a.needs.energy = 90.0
    a.needs.satiety = 90.0  # 饱腹充足
    places = load_places({"buildings": [{"id": "home_01", "name": "小屋", "rect": [1.0, 1.0, 3.0, 2.0]}]})
    clock = Clock()
    clock.seek(game_seconds=23 * 3600)
    act = sleep_cycle(a, World(20, 20), clock, places, night_rhythm=True)
    assert act is not None and act.kind == "idle"
    assert a.sleeping is True
    assert a.night_sleep is True


def test_sleep_cycle_night_rhythm_forced_move_home_at_23():
    """夜间节律：23:00 不在家 → 强制走向家（不饿也回家）。"""
    a = _agent(home="home_01", x=10.0, y=10.0)
    a.needs.energy = 90.0
    a.needs.satiety = 90.0
    places = load_places({"buildings": [{"id": "home_01", "name": "小屋", "rect": [1.0, 1.0, 3.0, 2.0]}]})
    clock = Clock()
    clock.seek(game_seconds=23 * 3600)
    act = sleep_cycle(a, World(20, 20), clock, places, night_rhythm=True)
    assert act is not None and act.kind == "move_place" and act.target == "home_01"
    assert not a.sleeping


def test_sleep_cycle_night_rhythm_no_sleep_at_22():
    """夜间节律：22:00 不在窗口 → 不强制入睡（饱腹充足不睡）。"""
    a = _agent()
    a.needs.energy = 90.0
    a.needs.satiety = 90.0
    clock = Clock()
    clock.seek(game_seconds=22 * 3600)
    assert sleep_cycle(a, World(20, 20), clock, night_rhythm=True) is None
    assert not a.sleeping


def test_sleep_cycle_night_rhythm_off_at_23_no_sleep():
    """默认 night_rhythm=False：23:00 饱腹充足不入睡（窗口外/关闭恢复现状）。"""
    a = _agent()
    a.needs.energy = 90.0
    a.needs.satiety = 90.0
    clock = Clock()
    clock.seek(game_seconds=23 * 3600)
    assert sleep_cycle(a, World(20, 20), clock) is None
    assert not a.sleeping


def test_sleep_cycle_night_rhythm_stays_asleep_before_6():
    """夜间节律：05:59 前保持睡（体力已恢复也不醒）。"""
    a = _agent()
    a.sleeping = True
    a.sleep_start_tick = 0
    a.night_sleep = True  # 夜间窗口入睡者
    a.needs.energy = 95.0
    clock = Clock()
    clock.seek(game_seconds=5 * 3600 + 3599)  # 05:59
    act = sleep_cycle(a, World(20, 20), clock, night_rhythm=True)
    assert act is not None and act.kind == "idle"
    assert a.sleeping is True


def test_sleep_cycle_night_rhythm_wakes_at_6():
    """夜间节律：06:00 醒（体力未恢复也强制醒）。"""
    a = _agent()
    a.sleeping = True
    a.sleep_start_tick = 0
    a.night_sleep = True  # 夜间窗口入睡者
    a.needs.energy = 40.0
    clock = Clock()
    clock.seek(game_seconds=6 * 3600)
    assert sleep_cycle(a, World(20, 20), clock, night_rhythm=True) is None
    assert a.sleeping is False


def test_night_rhythm_daytime_emergency_sleep_not_woken():
    """回归：白天应急入睡（energy<=15、night_sleep=False）在 night_rhythm=True 下不被 6 点逻辑唤醒。"""
    a = _agent()
    a.needs.energy = 10.0  # ≤15 应急入睡
    a.sleeping = True
    a.night_sleep = False
    clock = Clock()
    clock.seek(game_seconds=14 * 3600)  # 14:00 白天
    a.sleep_start_tick = clock.tick
    act = sleep_cycle(a, World(20, 20), clock, night_rhythm=True)
    assert a.sleeping is True       # 仍睡着，未被 hour>=6 逻辑唤醒
    assert a.night_sleep is False
    assert act is not None and act.kind == "idle"


def test_sleep_events_emitted_on_transitions(tmp_path):
    """入睡/醒来 emit agent.sleep（payload.sleeping True/False）。"""
    world = World(20, 20)
    a = _agent(home="home_01", x=2.5, y=2.0)
    a.needs.energy = 5.0
    world.add_entity(a.agent_id, a.x, a.y)
    places = load_places({"buildings": [{"id": "home_01", "name": "小屋", "rect": [1.0, 1.0, 3.0, 2.0]}]})
    clock = Clock()
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _IdleLLM()
        # tick 1：energy<=15 → 入睡
        clock.advance()
        world_tick_interactive([a], world, bus, llm, clock, places=places)
        assert a.sleeping is True
        # 睡 18 tick 后醒来（sleep_start_tick=1，tick=19 时差 18）
        for _ in range(18):
            clock.advance()
            world_tick_interactive([a], world, bus, llm, clock, places=places)
        assert a.sleeping is False
    sleeps = [e for e in iter_events(path) if e.type == "agent.sleep"]
    assert [e.payload["sleeping"] for e in sleeps] == [True, False]


class _IdleLLM:
    """固定回 idle（睡眠测试不需要真实决策）。"""

    def chat(self, messages, **params):
        return LLMResponse(content='{"action":"idle"}', model="mock", total_tokens=5)


# ---------- 动作消耗 ----------

def test_action_energy_costs(tmp_path):
    world = World(20, 20)
    a = _agent(x=1.0, y=1.0)
    a.needs.energy = 50.0
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock()
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"speak","target":null,"text":"你好呀朋友"}')
        clock.advance()
        world_tick_interactive([a], world, bus, llm, clock)
    assert a.needs.energy == pytest.approx(49.8)  # speak -0.2（缺陷 2：300s/tick 缩放）

    a2 = _agent(agent_id="y", x=1.0, y=1.0)
    a2.needs.energy = 50.0
    world2 = World(20, 20)
    world2.add_entity(a2.agent_id, a2.x, a2.y)
    b = _agent(agent_id="z", name="目标", x=10.0, y=10.0)
    world2.add_entity(b.agent_id, b.x, b.y)
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"move","target":"z"}')
        world_tick_interactive([a2, b], world2, bus, llm, clock)
    assert a2.needs.energy == pytest.approx(49.6)  # move -0.4

    a3 = _agent(agent_id="w", x=1.0, y=1.0)
    a3.needs.energy = 50.0
    world3 = World(20, 20)
    world3.add_entity(a3.agent_id, a3.x, a3.y)
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"idle"}')
        world_tick_interactive([a3], world3, bus, llm, clock)
    assert a3.needs.energy == pytest.approx(50.1)  # idle +0.1


class _FixedLLM:
    def __init__(self, reply):
        self.reply = reply

    def chat(self, messages, **params):
        return LLMResponse(content=self.reply, model="mock", total_tokens=10)


# ---------- build_action_prompt 身体状态 / 提示 ----------

def test_action_prompt_has_body_state_and_hints():
    a = _agent()
    a.needs.energy = 20.0  # 低体力 + low 档
    a.needs.satiety = 15.0  # 很饿
    p = build_action_prompt(a, ["I see y."], [])
    assert "身体：" in p
    assert "精力 20/100" in p
    assert "你精力偏低，应优先考虑回家休息。" in p
    assert "你饿得厉害，想找点吃的。" in p


def test_action_prompt_time_of_day_hints():
    a = _agent()
    p = build_action_prompt(a, ["I see y."], [], game_seconds=2 * 3600)  # 凌晨 2 点
    assert "现在是深夜" in p
    p2 = build_action_prompt(a, ["I see y."], [], game_seconds=21.5 * 3600)  # 21:30
    assert "夜深了，是时候回家了。" in p2
    p3 = build_action_prompt(a, ["I see y."], [], game_seconds=6 * 3600)  # 清晨 6 点
    assert "清晨了，可以起床开始新的一天。" in p3
    p4 = build_action_prompt(a, ["I see y."], [], game_seconds=9 * 3600)  # 上午 9 点
    assert "现在是白天的工作时段。" in p4
    # 无 game_seconds → 无时段提示
    p5 = build_action_prompt(a, ["I see y."], [])
    assert "现在是深夜" not in p5


# ---------- demo 加载 / 个体差异 ----------

def test_demo_loads_max_energy_home_and_needs():
    world, agents = build_demo_world()
    by_id = {a.agent_id: a for a in agents}
    assert by_id["lucky"].max_energy == 100.0 and by_id["lucky"].home == "home_01"
    assert by_id["bob"].max_energy == 115.0 and by_id["bob"].home == "home_02"
    assert by_id["alice"].max_energy == 85.0 and by_id["alice"].home == "home_04"
    # 初始 energy = max_energy / 2
    assert by_id["alice"].needs.energy == pytest.approx(42.5)
    assert by_id["bob"].needs.energy == pytest.approx(57.5)
    # 初始 satiety/stress 为 50
    assert by_id["lucky"].needs.satiety == 50.0 and by_id["lucky"].needs.stress == 50.0


def test_town_json_matches_personas_needs_config():
    with open(TOWN_JSON, encoding="utf-8") as f:
        data = json.load(f)
    assert len(data["agents"]) == len(PERSONAS)
    for entry, p in zip(data["agents"], PERSONAS):
        assert entry["id"] == p["id"]
        assert entry.get("max_energy", 100) == int(p.get("max_energy", 100.0))
        assert entry.get("home", "") == p.get("home", "")


def test_load_content_reads_max_energy_and_home(tmp_path):
    old = tmp_path / "c.json"
    old.write_text(json.dumps({
        "world": {"width": 20, "height": 20},
        "agents": [{"id": "a", "name": "甲", "identity": "i", "plan": "p",
                    "x": 1, "y": 1, "max_energy": 90, "home": "home_09"}],
    }), encoding="utf-8")
    world, agents = build_demo_world(content_path=str(old))
    assert agents[0].max_energy == 90.0
    assert agents[0].home == "home_09"
    assert agents[0].needs.energy == pytest.approx(45.0)


def test_load_old_schema_defaults_max_energy_home(tmp_path):
    old = tmp_path / "old.json"
    old.write_text(json.dumps({
        "world": {"width": 20, "height": 20},
        "agents": [{"id": "a", "name": "旧", "identity": "i", "plan": "p", "x": 1, "y": 1}],
    }), encoding="utf-8")
    world, agents = build_demo_world(content_path=str(old))
    assert agents[0].max_energy == 100.0
    assert agents[0].home == ""
    assert agents[0].needs.energy == pytest.approx(50.0)


# ---------- places ----------

def test_load_places_from_map_content():
    places = load_places({
        "buildings": [
            {"id": "home_01", "name": "小屋", "rect": [13.4, 0.8, 3.4, 2.6]},
            {"id": "cafe", "name": "咖啡馆", "rect": [0.6, 0.6, 3.6, 2.8]},
            {"id": "bad", "name": "无 rect", "rect": [1.0]},
        ]
    })
    assert places["home_01"].x == pytest.approx(15.1)  # (13.4+3.4)/2 + ... rect [x,y,w,h] → 中心 (13.4+3.4/2, 0.8+2.6/2)
    assert places["home_01"].y == pytest.approx(2.1)
    assert places["cafe"].name == "咖啡馆"
    assert "bad" not in places


# ---------- update_agent：max_energy / home / clear_memory ----------

def _make_runtime(tmp_path, content_path):
    from engine.llm.client import MockLLMClient
    from engine.server import TownRuntime

    world, agents = build_demo_world(content_path=str(content_path))
    clock = Clock()
    writer = JsonlWriter(str(tmp_path / "events.jsonl"))
    bus = EventBus(writer)
    llm = MockLLMClient()
    return TownRuntime(agents=agents, world=world, clock=clock, llm=llm, bus=bus,
                       content_path=str(content_path))


def test_update_agent_max_energy_validation(tmp_path):
    p = tmp_path / "town.json"
    p.write_text(json.dumps({
        "world": {"width": 20, "height": 20},
        "agents": [{"id": "lucky", "name": "拉奇", "identity": "i", "language": "zh",
                    "plan": "p", "x": 2, "y": 2}],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    runtime = _make_runtime(tmp_path, p)
    with pytest.raises(ValueError):
        runtime.update_agent("lucky", fields={"max_energy": 50})
    with pytest.raises(ValueError):
        runtime.update_agent("lucky", fields={"max_energy": 200})
    detail = runtime.update_agent("lucky", fields={"max_energy": 90, "home": "home_05"}, clear_memory=False)
    assert detail["needs"]["max_energy"] == 90.0
    assert detail["needs"]["home"] == "home_05"


def test_update_agent_clear_memory_false_keeps_memory(tmp_path):
    p = tmp_path / "town.json"
    p.write_text(json.dumps({
        "world": {"width": 20, "height": 20},
        "agents": [{"id": "lucky", "name": "拉奇", "identity": "i", "language": "zh",
                    "plan": "p", "x": 2, "y": 2}],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    runtime = _make_runtime(tmp_path, p)
    a = runtime.town.agents["lucky"]
    from engine.memory.memory import Memory
    a.memory.add(Memory("旧记忆", 1, 1, importance=5.0))
    # 默认 clear_memory=True → 清空
    runtime.update_agent("lucky", fields={"max_energy": 90})
    assert a.memory.memories == []
    a.memory.add(Memory("新记忆", 2, 2, importance=5.0))
    # clear_memory=False → 保留
    runtime.update_agent("lucky", fields={"home": "home_02"}, clear_memory=False)
    assert len(a.memory.memories) == 1
    assert a.memory.memories[0].description == "新记忆"
    # needs 保持当前值不变（不重置）
    a.needs.energy = 33.0
    runtime.update_agent("lucky", fields={"name": "改名"}, clear_memory=False)
    assert a.needs.energy == pytest.approx(33.0)


def test_agent_detail_includes_needs(tmp_path):
    p = tmp_path / "town.json"
    p.write_text(json.dumps({
        "world": {"width": 20, "height": 20},
        "agents": [{"id": "lucky", "name": "拉奇", "identity": "i", "language": "zh",
                    "plan": "p", "x": 2, "y": 2, "max_energy": 100, "home": "home_01"}],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    runtime = _make_runtime(tmp_path, p)
    d = runtime.agent_detail("lucky")
    assert d["needs"]["energy"] == pytest.approx(50.0)
    assert d["needs"]["max_energy"] == 100.0
    assert d["needs"]["home"] == "home_01"
    assert d["needs"]["sleeping"] is False


# ---------- 缺陷 1 修复：move_place（向地点移动） ----------

def test_move_toward_place_moves_toward_center():
    from engine.agents.interaction import move_toward_place

    a = _agent(x=1.0, y=1.0)
    world = World(20, 20)
    world.add_entity(a.agent_id, a.x, a.y)
    places = load_places({"buildings": [{"id": "home_01", "name": "小屋", "rect": [13.4, 0.8, 3.4, 2.6]}]})
    # home_01 中心 (15.1, 2.1)，距 (1,1) 很远 → 未到达，且距离缩短
    arrived = move_toward_place(a, "home_01", places, world, step=1.5)
    assert arrived is False
    assert math.hypot(15.1 - a.x, 2.1 - a.y) < math.hypot(15.1 - 1.0, 2.1 - 1.0)
    assert world.position(a.agent_id).x == a.x


def test_move_toward_place_arrives_when_close():
    from engine.agents.interaction import move_toward_place

    a = _agent(x=15.4, y=2.0)  # 距中心 (15.1, 2.1) 0.32 < 0.8
    world = World(20, 20)
    world.add_entity(a.agent_id, a.x, a.y)
    places = load_places({"buildings": [{"id": "home_01", "name": "小屋", "rect": [13.4, 0.8, 3.4, 2.6]}]})
    assert move_toward_place(a, "home_01", places, world) is True
    assert (a.x, a.y) == (15.4, 2.0)  # 已到达不移动


def test_move_toward_place_unknown_place_returns_true():
    from engine.agents.interaction import move_toward_place

    a = _agent(x=5.0, y=5.0)
    world = World(20, 20)
    world.add_entity(a.agent_id, a.x, a.y)
    assert move_toward_place(a, "ghost", {}, world) is True
    assert move_toward_place(a, "home_01", None, world) is True


def test_exhausted_agent_goes_home_sleeps_and_wakes(tmp_path):
    """全流程：能量耗尽 → move_place 走向家 → 到家入睡 → 睡足 18 tick 醒来（用 fake places）。"""
    world = World(20, 20)
    a = _agent(home="home_01", x=2.0, y=2.0)  # home_01 中心 (15.1, 2.1)，很远
    a.needs.energy = 5.0
    world.add_entity(a.agent_id, a.x, a.y)
    places = load_places({"buildings": [{"id": "home_01", "name": "小屋", "rect": [13.4, 0.8, 3.4, 2.6]}]})
    clock = Clock()
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _IdleLLM()
        # 阶段 1：energy<=15 且不在家（距家中心 >=2.0）→ 每 tick move_place 走向家，
        # 直到进入「在家」范围（<2.0）→ sleep_cycle 入睡
        guard = 0
        while not a.sleeping and guard < 100:
            clock.advance()
            world_tick_interactive([a], world, bus, llm, clock, places=places)
            guard += 1
        assert a.sleeping is True  # 到家范围内入睡
        assert guard < 100
        assert math.hypot(a.x - 15.1, a.y - 2.1) < 2.0  # 已在家
        sleep_start = a.sleep_start_tick
        # 阶段 2：睡 18 tick 后醒来
        for _ in range(18):
            clock.advance()
            world_tick_interactive([a], world, bus, llm, clock, places=places)
        assert a.sleeping is False
        assert clock.tick - sleep_start >= 18
    events = list(iter_events(path))
    acts = [e for e in events if e.type == "agent.act"]
    assert any(e.payload.get("kind") == "move_place" for e in acts)
    sleeps = [e for e in events if e.type == "agent.sleep"]
    assert [e.payload["sleeping"] for e in sleeps] == [True, False]
