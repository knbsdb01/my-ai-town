"""阶段 C：职业 + 工作地点 + 软节律 + go_place 地点移动 + F4 home_retreat。"""
import json
import math

import pytest

from engine.agents.agent import Agent
from engine.agents.demo import PERSONAS, build_demo_world
from engine.agents.interaction import WORK_MISSED_LIMIT, build_action_prompt, parse_action, world_tick_interactive
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.core.places import load_places
from engine.core.replay import iter_events
from engine.core.world import World
from engine.llm.client import LLMResponse

PLACES = load_places({
    "buildings": [
        {"id": "cafe", "name": "咖啡馆", "rect": [0.6, 0.6, 3.6, 2.8]},
        {"id": "library", "name": "图书馆", "rect": [5.2, 0.8, 3.2, 2.6]},
        {"id": "home_01", "name": "小屋", "rect": [13.4, 0.8, 3.4, 2.6]},
        {"id": "workshop", "name": "工坊", "rect": [16.0, 12.4, 3.4, 2.8]},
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


# ---------- parse_action：go_place ----------

def test_parse_action_go_place_place_key():
    a = parse_action('{"action":"go_place","place":"cafe"}')
    assert a.kind == "go_place" and a.target == "cafe"


def test_parse_action_go_place_target_key():
    a = parse_action('{"action":"go_place","target":"library"}')
    assert a.kind == "go_place" and a.target == "library"


# ---------- go_place 应用 ----------

def test_go_place_moves_and_emits(tmp_path):
    world = World(20, 20)
    a = _agent(x=1.0, y=1.0)  # cafe 中心 (2.4, 2.0)
    a.needs.energy = 50.0
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock()
    clock.advance()
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"go_place","place":"cafe"}')
        world_tick_interactive([a], world, bus, llm, clock, places=PLACES)
    # 移动且距离缩短
    d0 = ((2.4 - 1.0) ** 2 + (2.0 - 1.0) ** 2) ** 0.5
    d1 = ((2.4 - a.x) ** 2 + (2.0 - a.y) ** 2) ** 0.5
    assert d1 < d0
    assert a.needs.energy == pytest.approx(49.6)  # go_place -0.4
    events = list(iter_events(path))
    acts = [e for e in events if e.type == "agent.act"]
    assert acts and acts[0].payload.get("kind") == "go_place"


def test_go_place_arrives_writes_arrival_memory(tmp_path):
    world = World(20, 20)
    a = _agent(x=1.5, y=2.0)  # 距 cafe 中心 (2.4, 2.0) = 0.9 ≥ 0.8 → 移动后到达
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock()
    clock.advance()
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"go_place","place":"cafe"}')
        world_tick_interactive([a], world, bus, llm, clock, places=PLACES)
    assert any("arrived at cafe" in m.description for m in a.memory.memories)
    events = list(iter_events(path))
    acts = [e for e in events if e.type == "agent.act"]
    assert acts[0].payload.get("kind") == "go_place"


def test_go_place_already_there_works_in_place(tmp_path):
    """① 到岗后原地重选同一地点：不扣体力（+0.1），act 事件 kind='work'，不重复写 arrived 记忆。"""
    world = World(20, 20)
    a = _agent(x=2.4, y=2.0)  # 已在 cafe 中心
    a.needs.energy = 50.0
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock()
    clock.advance()
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"go_place","place":"cafe"}')
        world_tick_interactive([a], world, bus, llm, clock, places=PLACES)
    assert a.needs.energy == pytest.approx(50.1)  # +0.1 歇息，不扣 0.4
    events = list(iter_events(path))
    acts = [e for e in events if e.type == "agent.act"]
    assert acts and acts[0].payload.get("kind") == "work"
    # ② 无业者文案：visiting
    assert "visiting cafe" in acts[0].payload.get("action", "")
    assert not any("arrived at cafe" in m.description for m in a.memory.memories)


def test_go_place_working_text_with_profession(tmp_path):
    """② 有职业 → already_there act 文案为 "working at {place}"。"""
    world = World(20, 20)
    a = _agent(profession="咖啡馆招待", workplace="cafe", x=2.4, y=2.0)  # 已在 cafe
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock()
    clock.advance()
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"go_place","place":"cafe"}')
        world_tick_interactive([a], world, bus, llm, clock, places=PLACES)
    events = list(iter_events(path))
    acts = [e for e in events if e.type == "agent.act"]
    assert acts and acts[0].payload.get("kind") == "work"
    assert "working at cafe" in acts[0].payload.get("action", "")


def test_go_place_chinese_name_reverse_lookup(tmp_path):
    """② go_place target 为中文地点名 → 按 name 反查（"图书馆"→library）正常移动。"""
    world = World(20, 20)
    a = _agent(x=1.0, y=1.0)
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock()
    clock.advance()
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"go_place","place":"图书馆"}')
        world_tick_interactive([a], world, bus, llm, clock, places=PLACES)
    # library 中心 (6.8, 2.1)，从 (1,1) 移动且距离缩短
    d1 = math.hypot(6.8 - a.x, 2.1 - a.y)
    assert d1 < math.hypot(6.8 - 1.0, 2.1 - 1.0)
    events = list(iter_events(path))
    acts = [e for e in events if e.type == "agent.act"]
    assert acts[0].payload.get("kind") == "go_place"
    assert "library" in acts[0].payload.get("action", "")


def test_go_place_unrelated_chinese_name_idles(tmp_path):
    """② 无关中文名（非任何地点名）→ 未知地点 idle。"""
    world = World(20, 20)
    a = _agent(x=5.0, y=5.0)
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock()
    clock.advance()
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"go_place","place":"不存在的地方"}')
        world_tick_interactive([a], world, bus, llm, clock, places=PLACES)
    events = list(iter_events(path))
    acts = [e for e in events if e.type == "agent.act"]
    assert acts and acts[0].payload.get("kind") == "idle"
    assert "不存在的地方" in acts[0].payload.get("action", "")


def test_go_place_unknown_place_idles(tmp_path):
    world = World(20, 20)
    a = _agent(x=5.0, y=5.0)
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock()
    clock.advance()
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"go_place","place":"ghost_place"}')
        world_tick_interactive([a], world, bus, llm, clock, places=PLACES)
    events = list(iter_events(path))
    acts = [e for e in events if e.type == "agent.act"]
    assert acts and acts[0].payload.get("kind") == "idle"
    assert "ghost_place" in acts[0].payload.get("action", "")


# ---------- 工作时段提示 / 职业行 ----------

def test_action_prompt_profession_line_and_work_hour():
    a = _agent(profession="咖啡馆招待", workplace="cafe")
    p = build_action_prompt(a, ["I see y."], [], game_seconds=9 * 3600, places=PLACES)
    assert "你的职业是咖啡馆招待，工作地点是咖啡馆。" in p
    assert "现在是工作时段，你应该去咖啡馆上班" in p
    # ① 到岗后引导留在工作地点，不要反复 go_place
    assert "若你已经在工作地点，就留在那里工作" in p
    assert "不要再次选择 go_place" in p


def test_action_prompt_no_profession_no_work_hint():
    a = _agent()  # 无职业
    p = build_action_prompt(a, ["I see y."], [], game_seconds=9 * 3600, places=PLACES)
    assert "你的职业是" not in p
    assert "去咖啡馆上班" not in p
    assert "现在是白天的工作时段。" in p  # 通用工作时段提示仍在


def test_action_prompt_lunch_hint():
    a = _agent(profession="工坊木匠", workplace="workshop")
    p = build_action_prompt(a, ["I see y."], [], game_seconds=12.5 * 3600, places=PLACES)
    assert "中午了，可以午休或吃午饭。" in p


def test_action_prompt_places_list():
    a = _agent(home="home_01")
    p = build_action_prompt(a, ["I see y."], [], places=PLACES)
    assert "Places you can go to: " in p
    assert "cafe（咖啡馆）" in p
    assert "你的家" in p
    # 无 places → 无地点清单
    p2 = build_action_prompt(a, ["I see y."], [])
    assert "Places you can go to" not in p2


# ---------- F4：home_retreat ----------

def test_home_retreat_forces_move_place_on_stuck(tmp_path):
    """stuck_ticks>=2 → 强制 move_place 回家；连续 3 tick 持续；到家清零。"""
    world = World(20, 20)
    a = _agent(home="home_01", x=5.0, y=5.0)  # home_01 中心 (15.1, 2.1)
    a.stuck_ticks = 2
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock()
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"move_away"}')  # LLM 想 move_away，但被 F4 覆盖
        for _ in range(4):
            clock.advance()
            world_tick_interactive([a], world, bus, llm, clock, places=PLACES)
    events = list(iter_events(path))
    acts = [e for e in events if e.type == "agent.act"]
    move_place_acts = [e for e in acts if e.payload.get("kind") == "move_place"]
    assert len(move_place_acts) == 4  # 触发 tick + 3 tick 冷却，共 4 次强制回家
    assert a.x > 5.0  # 已向家移动
    assert a.home_retreat == 0  # 冷却结束


def test_home_retreat_clears_when_arriving_home(tmp_path):
    """强制回家途中到家 → home_retreat 清零（不再强制）。"""
    world = World(20, 20)
    a = _agent(home="home_01", x=14.8, y=2.1)  # 距 home_01 中心 (15.1, 2.1) ≈ 0.36 < 2.0 在家
    a.home_retreat = 3
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock()
    clock.advance()
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"idle"}')
        world_tick_interactive([a], world, bus, llm, clock, places=PLACES)
    assert a.home_retreat == 0  # 在家 → 清零，未强制
    events = list(iter_events(path))
    assert not any(e.type == "agent.act" and e.payload.get("kind") == "move_place" for e in events)


# ---------- profession/workplace 加载与序列化 ----------

def test_demo_loads_profession_workplace():
    world, agents = build_demo_world()
    by_id = {a.agent_id: a for a in agents}
    assert by_id["stella"].profession == "咖啡馆招待" and by_id["stella"].workplace == "cafe"
    assert by_id["alice"].profession == "图书馆员" and by_id["alice"].workplace == "library"
    assert by_id["pete"].profession == "诊所义工" and by_id["pete"].workplace == "clinic"
    assert by_id["bob"].profession == "工坊木匠" and by_id["bob"].workplace == "workshop"
    assert by_id["lucky"].profession == "" and by_id["lucky"].workplace == ""


def test_town_json_matches_personas_profession():
    import json as _json
    from pathlib import Path

    town = _json.loads(Path(__file__).resolve().parents[2].joinpath("data", "town.json").read_text(encoding="utf-8"))
    assert len(town["agents"]) == len(PERSONAS)
    for entry, p in zip(town["agents"], PERSONAS):
        assert entry["id"] == p["id"]
        assert entry.get("profession", "") == p.get("profession", "")
        assert entry.get("workplace", "") == p.get("workplace", "")


def test_load_old_schema_defaults_profession(tmp_path):
    old = tmp_path / "old.json"
    old.write_text(json.dumps({
        "world": {"width": 20, "height": 20},
        "agents": [{"id": "a", "name": "旧", "identity": "i", "plan": "p", "x": 1, "y": 1}],
    }), encoding="utf-8")
    world, agents = build_demo_world(content_path=str(old))
    assert agents[0].profession == "" and agents[0].workplace == ""


def test_agent_detail_includes_profession_and_update(tmp_path):
    from engine.llm.client import MockLLMClient
    from engine.server import TownRuntime

    p = tmp_path / "town.json"
    p.write_text(json.dumps({
        "world": {"width": 20, "height": 20},
        "agents": [{"id": "stella", "name": "斯特拉", "identity": "i", "language": "zh",
                    "plan": "p", "x": 2, "y": 2, "max_energy": 95, "home": "home_03",
                    "profession": "咖啡馆招待", "workplace": "cafe"}],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    world, agents = build_demo_world(content_path=str(p))
    clock = Clock()
    writer = JsonlWriter(str(tmp_path / "events.jsonl"))
    bus = EventBus(writer)
    runtime = TownRuntime(agents=agents, world=world, clock=clock, llm=MockLLMClient(), bus=bus,
                          content_path=str(p))
    d = runtime.agent_detail("stella")
    assert d["profession"] == "咖啡馆招待" and d["workplace"] == "cafe"
    # 改职业（clear_memory=False 保留记忆）
    from engine.memory.memory import Memory
    a = runtime.town.agents["stella"]
    a.memory.add(Memory("旧记忆", 1, 1, importance=5.0))
    d2 = runtime.update_agent("stella", fields={"profession": "流浪诗人", "workplace": ""}, clear_memory=False)
    assert d2["profession"] == "流浪诗人" and d2["workplace"] == ""
    assert len(a.memory.memories) == 1  # 未清空
    # 写回文件
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["agents"][0]["profession"] == "流浪诗人"
    assert data["agents"][0]["workplace"] == ""


# ---------- 阶段 D：兴趣（interests） ----------

def test_demo_loads_interests():
    world, agents = build_demo_world()
    by_id = {a.agent_id: a for a in agents}
    assert by_id["lucky"].interests == ["八卦消息", "奶酪", "太空旅行"]
    assert by_id["alice"].interests == ["谜题", "科学研究", "旧书"]
    assert by_id["pete"].interests == ["布道", "祷告", "帮助病人"]


def test_town_json_matches_personas_interests():
    from pathlib import Path

    town = json.loads(Path(__file__).resolve().parents[2].joinpath("data", "town.json").read_text(encoding="utf-8"))
    assert len(town["agents"]) == len(PERSONAS)
    for entry, p in zip(town["agents"], PERSONAS):
        assert entry["id"] == p["id"]
        assert entry.get("interests", []) == p.get("interests", [])
        assert len(entry.get("interests", [])) <= 3


def test_load_old_schema_defaults_interests(tmp_path):
    old = tmp_path / "old.json"
    old.write_text(json.dumps({
        "world": {"width": 20, "height": 20},
        "agents": [{"id": "a", "name": "旧", "identity": "i", "plan": "p", "x": 1, "y": 1}],
    }), encoding="utf-8")
    world, agents = build_demo_world(content_path=str(old))
    assert agents[0].interests == []


def test_action_prompt_interests_line():
    a = _agent(interests=["谜题", "旧书"])
    p = build_action_prompt(a, ["I see y."], [])
    assert "你的兴趣：谜题、旧书。" in p
    a2 = _agent()  # 无兴趣
    assert "你的兴趣：" not in build_action_prompt(a2, ["I see y."], [])


def test_action_prompt_places_sorted_by_interest():
    """interests 含"旧书" → library 排前且标注（符合你的兴趣）。"""
    a = _agent(interests=["旧书"])
    p = build_action_prompt(a, ["I see y."], [], places=PLACES)
    lib_idx = p.index("library（图书馆）")
    cafe_idx = p.index("cafe（咖啡馆）")
    assert lib_idx < cafe_idx  # library 在 cafe 前
    assert "library（图书馆）（符合你的兴趣）" in p
    assert "cafe（咖啡馆）（符合你的兴趣）" not in p


def test_action_prompt_places_original_order_without_interests():
    a = _agent()  # 无兴趣
    p = build_action_prompt(a, ["I see y."], [], places=PLACES)
    # PLACES 原顺序：cafe, library, home_01, workshop
    assert p.index("cafe（咖啡馆）") < p.index("library（图书馆）")
    assert "（符合你的兴趣）" not in p


def test_action_prompt_places_interest_cheese_matches_cafe():
    a = _agent(interests=["奶酪"])
    p = build_action_prompt(a, ["I see y."], [], places=PLACES)
    assert p.index("cafe（咖啡馆）") < p.index("library（图书馆）")
    assert "cafe（咖啡馆）（符合你的兴趣）" in p


def test_agent_detail_update_persist_interests(tmp_path):
    from engine.llm.client import MockLLMClient
    from engine.server import TownRuntime

    p = tmp_path / "town.json"
    p.write_text(json.dumps({
        "world": {"width": 20, "height": 20},
        "agents": [{"id": "lucky", "name": "拉奇", "identity": "i", "language": "zh",
                    "plan": "p", "x": 2, "y": 2, "max_energy": 100, "home": "home_01",
                    "profession": "", "workplace": "", "interests": ["八卦消息", "奶酪"]}],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    world, agents = build_demo_world(content_path=str(p))
    clock = Clock()
    writer = JsonlWriter(str(tmp_path / "events.jsonl"))
    bus = EventBus(writer)
    runtime = TownRuntime(agents=agents, world=world, clock=clock, llm=MockLLMClient(), bus=bus,
                          content_path=str(p))
    d = runtime.agent_detail("lucky")
    assert d["interests"] == ["八卦消息", "奶酪"]
    # 改兴趣（clear_memory=False 保留记忆）
    from engine.memory.memory import Memory
    a = runtime.town.agents["lucky"]
    a.memory.add(Memory("旧记忆", 1, 1, importance=5.0))
    d2 = runtime.update_agent("lucky", fields={"interests": ["太空旅行", "聊天"]}, clear_memory=False)
    assert d2["interests"] == ["太空旅行", "聊天"]
    assert len(a.memory.memories) == 1  # 未清空
    # 非法类型 → ValueError
    with pytest.raises(ValueError):
        runtime.update_agent("lucky", fields={"interests": "not-a-list"})
    # 写回文件
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["agents"][0]["interests"] == ["太空旅行", "聊天"]


def test_state_includes_profession_workplace_interests(tmp_path):
    """③ /state 的 agents 摘要含 profession/workplace/interests。"""
    from engine.llm.client import MockLLMClient
    from engine.server import TownRuntime

    p = tmp_path / "town.json"
    p.write_text(json.dumps({
        "world": {"width": 20, "height": 20},
        "agents": [{"id": "pete", "name": "皮特", "identity": "i", "language": "zh",
                    "plan": "p", "x": 2, "y": 2, "max_energy": 105, "home": "home_05",
                    "profession": "诊所义工", "workplace": "clinic",
                    "interests": ["布道", "祷告", "帮助病人"]}],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    world, agents = build_demo_world(content_path=str(p))
    clock = Clock()
    writer = JsonlWriter(str(tmp_path / "events.jsonl"))
    bus = EventBus(writer)
    runtime = TownRuntime(agents=agents, world=world, clock=clock, llm=MockLLMClient(), bus=bus,
                          content_path=str(p))
    s = runtime.state()
    entry = s["agents"]["pete"]
    assert entry["profession"] == "诊所义工"
    assert entry["workplace"] == "clinic"
    assert entry["interests"] == ["布道", "祷告", "帮助病人"]


# ---------- ① 工作到岗硬兜底 ----------

def test_work_missed_forces_go_place_after_24_ticks(tmp_path):
    """工作时段连续 24 tick 未到岗（摸鱼 idle）→ 强制 go_place 到 workplace。"""
    world = World(20, 20)
    a = _agent(profession="图书馆员", workplace="library", x=1.0, y=1.0)  # library 中心 (6.8, 2.1)，远
    a.needs.energy = 80.0  # 避免中途触发睡觉
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock(tick_duration=300.0)
    clock.seek(game_seconds=8 * 3600)  # 上午 8 点（工作时段起点，24 tick 后仍为 10 点在窗内）
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"idle"}')  # 摸鱼
        for _ in range(25):
            clock.advance()
            world_tick_interactive([a], world, bus, llm, clock, places=PLACES)
    events = list(iter_events(path))
    go_place_acts = [e for e in events if e.type == "agent.act" and e.payload.get("kind") == "go_place"]
    assert go_place_acts  # 至少一次强制上班
    assert any("library" in e.payload.get("action", "") for e in go_place_acts)
    assert a.work_missed_ticks < WORK_MISSED_LIMIT  # 强制后计数已清零


def test_work_missed_not_counted_outside_work_hours(tmp_path):
    """非工作时段（清晨 6 点）→ 不计数、不强制。"""
    world = World(20, 20)
    a = _agent(profession="图书馆员", workplace="library", x=1.0, y=1.0)
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock(tick_duration=300.0)
    clock.seek(game_seconds=6 * 3600)  # 清晨 6 点
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"idle"}')
        for _ in range(10):  # 6:00-6:50，全程非工作时段
            clock.advance()
            world_tick_interactive([a], world, bus, llm, clock, places=PLACES)
    assert a.work_missed_ticks == 0
    events = list(iter_events(path))
    assert not any(e.type == "agent.act" and e.payload.get("kind") == "go_place" for e in events)


def test_work_missed_clears_when_at_workplace(tmp_path):
    """已在工作地点 → 不计数（清零）。"""
    world = World(20, 20)
    a = _agent(profession="图书馆员", workplace="library", x=6.8, y=2.1)  # library 中心
    a.work_missed_ticks = 10
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock(tick_duration=300.0)
    clock.seek(game_seconds=9 * 3600)  # 工作时段
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _FixedLLM('{"action":"idle"}')
        clock.advance()
        world_tick_interactive([a], world, bus, llm, clock, places=PLACES)
    assert a.work_missed_ticks == 0
    events = list(iter_events(path))
    assert not any(e.type == "agent.act" and e.payload.get("kind") == "go_place" for e in events)


class _CountingLLM:
    """固定回复 + 记录调用次数。"""

    def __init__(self, reply):
        self.reply = reply
        self.calls = 0

    def chat(self, messages, **params):
        self.calls += 1
        return LLMResponse(content=self.reply, model="mock", total_tokens=10)


def test_work_forced_skips_llm_and_persists(tmp_path):
    """① work_forced 模式：每 tick 强制 go_place（LLM 不调用、无 speak），未到岗持续。"""
    world = World(20, 20)
    a = _agent(profession="图书馆员", workplace="library", x=1.0, y=1.0)  # 距 library (6.8,2.1) 远
    a.work_forced = True
    a.needs.energy = 90.0
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock(tick_duration=300.0)
    clock.seek(game_seconds=9 * 3600)
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _CountingLLM('{"action":"idle"}')
        for _ in range(3):
            clock.advance()
            world_tick_interactive([a], world, bus, llm, clock, places=PLACES)
    events = list(iter_events(path))
    go_place_acts = [e for e in events if e.type == "agent.act" and e.payload.get("kind") == "go_place"]
    assert len(go_place_acts) == 3  # 每 tick 强制
    assert llm.calls == 0  # 强制期间 LLM 不参与
    assert not any(e.type == "agent.speak" for e in events)  # 强制期间不发言
    assert a.work_forced is True  # 未到岗持续强制


def test_work_forced_releases_at_workplace(tmp_path):
    """① 到达工作地点 → 解除强制、LLM 恢复决策。"""
    world = World(20, 20)
    a = _agent(profession="图书馆员", workplace="library", x=6.7, y=2.1)  # 距 library (6.8,2.1) < 2.0 已到岗
    a.work_forced = True
    a.needs.energy = 90.0
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock(tick_duration=300.0)
    clock.seek(game_seconds=9 * 3600)
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _CountingLLM('{"action":"idle"}')
        clock.advance()
        world_tick_interactive([a], world, bus, llm, clock, places=PLACES)
    assert a.work_forced is False  # 到岗解除
    assert a.work_missed_ticks == 0
    assert llm.calls == 1  # 解除后 LLM 恢复决策
    events = list(iter_events(path))
    assert not any(e.type == "agent.act" and e.payload.get("kind") == "go_place" for e in events)


def test_work_forced_full_loop_until_arrival(tmp_path):
    """① 完整闭环：24 tick 摸鱼 → 进入强制模式持续 go_place → 到达解除。"""
    world = World(20, 20)
    a = _agent(profession="图书馆员", workplace="library", x=1.0, y=1.0)
    a.needs.energy = 90.0
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock(tick_duration=300.0)
    clock.seek(game_seconds=8 * 3600)  # 工作时段起点
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = _CountingLLM('{"action":"idle"}')
        for _ in range(35):
            clock.advance()
            world_tick_interactive([a], world, bus, llm, clock, places=PLACES)
    events = list(iter_events(path))
    go_place_acts = [e for e in events if e.type == "agent.act" and e.payload.get("kind") == "go_place"]
    assert len(go_place_acts) >= 2  # 持续强制多 tick（距 5.9 需多 tick）
    assert a.work_forced is False  # 最终到岗解除
    assert llm.calls < 35  # 强制期间省了 LLM 调用
    # 到岗：距工作地点 < 2.0（强制模式按此阈值解除；arrived 记忆需 <0.8，强制不会走到那么近）
    assert math.hypot(a.x - 6.8, a.y - 2.1) < 2.0
