"""主 agent 兜底补测（wave2 行为修复 + wave3 时间/规划）。

与测试 agent 独立（若其也产出同类文件可共存，语义相同）。
"""
import json

from engine.agents.agent import Agent
from engine.agents.interaction import (
    AVOID_CLOSE,
    AVOID_RADIUS,
    Action,
    apply_interaction_rules,
    build_action_prompt,
)
from engine.agents.phase3 import run_phase3_tick
from engine.agents.plan import DEFAULT_WORLD_CONTEXT, plan_daily
from engine.cli.main import build_parser
from engine.commands.commands import CommandHandler
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.core.replay import iter_events
from engine.core.world import World
from engine.llm.client import MockLLMClient
from engine.town import Town


def _avoid_world(distance):
    """avoid agent 在 (1,1)，邻居在 (1+distance, 1)。"""
    world = World(20, 20)
    avoid = Agent(agent_id="avoid", name="Avoid", identity="", plan="avoid people", x=1.0, y=1.0)
    other = Agent(agent_id="other", name="Other", identity="", plan="chat", x=1.0 + distance, y=1.0)
    world.add_entity(avoid.agent_id, avoid.x, avoid.y)
    world.add_entity(other.agent_id, other.x, other.y)
    return world, avoid, [avoid, other]


# ---------- W2-1：分层门控 ----------

def test_avoid_close_distance_forces_move_away_for_all_actions():
    world, avoid, agents = _avoid_world(1.0)  # ≤ AVOID_CLOSE
    assert apply_interaction_rules(Action(kind="move", target="other"), avoid, world, agents).kind == "move_away"
    assert apply_interaction_rules(Action(kind="speak", target="other", text="hi"), avoid, world, agents).kind == "move_away"
    assert apply_interaction_rules(Action(kind="idle"), avoid, world, agents).kind == "move_away"


def test_avoid_mid_distance_only_rewrites_move():
    world, avoid, agents = _avoid_world(3.0)  # (AVOID_CLOSE, AVOID_RADIUS]
    assert apply_interaction_rules(Action(kind="move", target="other"), avoid, world, agents).kind == "move_away"
    speak = apply_interaction_rules(Action(kind="speak", target="other", text="hi"), avoid, world, agents)
    assert speak.kind == "speak"  # 允许远距离说话
    assert apply_interaction_rules(Action(kind="idle"), avoid, world, agents).kind == "idle"  # 允许歇脚


def test_avoid_no_neighbors_keeps_action():
    world, avoid, agents = _avoid_world(10.0)  # > AVOID_RADIUS
    assert apply_interaction_rules(Action(kind="move", target="other"), avoid, world, agents).kind == "move"


def test_avoid_fatigue_skips_force_after_six():
    world, avoid, agents = _avoid_world(1.0)
    avoid.consecutive_move_away = 6
    assert apply_interaction_rules(Action(kind="idle"), avoid, world, agents).kind == "idle"
    avoid.consecutive_move_away = 5
    assert apply_interaction_rules(Action(kind="idle"), avoid, world, agents).kind == "move_away"


def test_fatigue_counter_resets_on_other_actions(tmp_path):
    world, agents = _avoid_world(1.0)[0], None
    agents_list = [Agent(agent_id="avoid", name="Avoid", identity="", plan="avoid people", x=1.0, y=1.0),
                   Agent(agent_id="other", name="Other", identity="", plan="chat", x=2.0, y=1.0)]
    world = World(20, 20)
    for a in agents_list:
        world.add_entity(a.agent_id, a.x, a.y)
    avoid = agents_list[0]
    # 无 LLM 路径验证：直接驱动计数逻辑太内部，改验证 apply 后行为路径
    # 用 mock LLM 让 avoid 每次被迫 move_away，验证 6 次后疲惫（跳过强制）发生
    from engine.agents.interaction import world_tick_interactive
    bus = EventBus(JsonlWriter(str(tmp_path / "e.jsonl")))
    clock = Clock()
    llm = MockLLMClient(reply='{"action":"idle"}')
    for _ in range(6):
        clock.advance()
        world_tick_interactive(agents_list, world, bus, llm, clock)
    assert avoid.consecutive_move_away == 6
    # 第 7 tick：疲惫生效 → idle（而不是 move_away）
    clock.advance()
    world_tick_interactive(agents_list, world, bus, llm, clock)
    kinds = [e.payload.get("kind") for e in iter_events(str(tmp_path / "e.jsonl"))
             if e.type == "agent.act" and e.agent_id == "avoid"]
    assert kinds[-1] == "idle"
    assert avoid.consecutive_move_away == 0


# ---------- W2-2：话题多样化 ----------

def test_prompt_contains_topic_switch_instruction():
    a = Agent(agent_id="x", name="X", identity="", plan="", x=0, y=0)
    prompt = build_action_prompt(a, ["I see y."], [])
    assert "switch to a different one" in prompt


# ---------- W2-3：direct_agent 持久化 ----------

def test_direct_agent_writes_high_importance_memory(tmp_path):
    world = World(20, 20)
    a = Agent(agent_id="x", name="X", identity="", plan="", x=1, y=1)
    world.add_entity(a.agent_id, a.x, a.y)
    town = Town(world=world, clock=Clock())
    town.add_agent(a)
    bus = EventBus(JsonlWriter(str(tmp_path / "e.jsonl")))
    cmds = CommandHandler(town, bus)
    cmds.handle("direct_agent", {"agent_id": "x", "action": "go explore the cafe"})
    assert a.directive == "go explore the cafe"
    mems = [m for m in a.memory.memories if "unseen guide" in m.description]
    assert len(mems) == 1
    assert mems[0].importance == 8.0


# ---------- W2-4：移动记忆降权 ----------

def test_move_memories_have_low_importance(tmp_path):
    world = World(20, 20)
    a = Agent(agent_id="a", name="A", identity="", plan="chat", x=1.0, y=1.0)
    b = Agent(agent_id="b", name="B", identity="", plan="chat", x=3.0, y=1.0)
    for ag in (a, b):
        world.add_entity(ag.agent_id, ag.x, ag.y)
    from engine.agents.interaction import world_tick_interactive
    bus = EventBus(JsonlWriter(str(tmp_path / "e.jsonl")))
    clock = Clock()
    clock.advance()
    llm = MockLLMClient(reply='{"action":"move","target":"b"}')
    world_tick_interactive([a, b], world, bus, llm, clock)
    move_mem = next(m for m in a.memory.memories if "moved toward" in m.description)
    assert move_mem.importance == 1.0


# ---------- W2-5：天气注入感知 ----------

def test_weather_injected_into_perception(tmp_path):
    world = World(20, 20)
    a = Agent(agent_id="a", name="A", identity="", plan="chat", x=1.0, y=1.0)
    world.add_entity(a.agent_id, a.x, a.y)
    bus = EventBus(JsonlWriter(str(tmp_path / "e.jsonl")))
    clock = Clock()
    clock.advance()
    llm = MockLLMClient(reply='{"action":"idle"}')
    run_phase3_tick([a], world, bus, llm, clock, world_facts={"weather": "rainy"})
    perceive = [e for e in iter_events(str(tmp_path / "e.jsonl")) if e.type == "agent.perceive"]
    assert perceive and any("It is rainy outside." in o for o in perceive[0].payload["observations"])

    # 无 world_facts 时不注入
    bus2 = EventBus(JsonlWriter(str(tmp_path / "e2.jsonl")))
    clock2 = Clock()
    clock2.advance()
    run_phase3_tick([a], world, bus2, llm, clock2)
    perceive2 = [e for e in iter_events(str(tmp_path / "e2.jsonl")) if e.type == "agent.perceive"]
    assert perceive2 and not any("outside." in o for o in perceive2[0].payload["observations"])


# ---------- W3-1：时间刻度 ----------

def test_serve_default_tick_duration_is_300():
    args = build_parser().parse_args(["serve"])
    assert args.tick_duration == 300.0


# ---------- W3-2：plan 世界上下文 ----------

def test_plan_prompt_contains_world_context(tmp_path):
    a = Agent(agent_id="x", name="X", identity="", plan="", x=0, y=0)
    clock = Clock()
    clock.advance()
    bus = EventBus(JsonlWriter(str(tmp_path / "e.jsonl")))
    llm = MockLLMClient(reply='["have breakfast"]')
    plan_daily(a, llm, bus, clock, world_context="Places: cafe(咖啡馆)")
    prompt = llm.calls[0][0]["content"]
    assert "World context: Places: cafe(咖啡馆)" in prompt


def test_plan_prompt_uses_default_context_when_empty(tmp_path):
    a = Agent(agent_id="x", name="X", identity="", plan="", x=0, y=0)
    clock = Clock()
    clock.advance()
    bus = EventBus(JsonlWriter(str(tmp_path / "e.jsonl")))
    llm = MockLLMClient(reply='["have breakfast"]')
    plan_daily(a, llm, bus, clock)
    prompt = llm.calls[0][0]["content"]
    assert f"World context: {DEFAULT_WORLD_CONTEXT}" in prompt


# ---------- W3-3：当日计划接入决策 ----------

def test_daily_goals_written_and_injected(tmp_path):
    a = Agent(agent_id="x", name="X", identity="", plan="", x=0, y=0)
    clock = Clock()
    clock.advance()
    bus = EventBus(JsonlWriter(str(tmp_path / "e.jsonl")))
    llm = MockLLMClient(reply='["have breakfast","chat"]')
    goals = plan_daily(a, llm, bus, clock)
    assert a.daily_goals == goals == ["have breakfast", "chat"]
    prompt = build_action_prompt(a, ["I see y."], [])
    assert "Today's plan: 1) have breakfast 2) chat" in prompt


def test_prompt_omits_today_plan_when_empty():
    a = Agent(agent_id="x", name="X", identity="", plan="", x=0, y=0)
    prompt = build_action_prompt(a, ["I see y."], [])
    assert "Today's plan" not in prompt
