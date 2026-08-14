"""主 agent 补测（R13 追逐/回避疲劳 + 边界感知）。"""
from engine.agents.agent import Agent
from engine.agents.interaction import Action, apply_interaction_rules, build_action_prompt, world_tick_interactive
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.core.replay import iter_events
from engine.core.world import World
from engine.llm.client import LLMResponse


class _PerAgentMock:
    """按 agent 名返回不同动作的 mock LLM（记录调用）。"""

    def __init__(self, reply_by_name: dict[str, str]):
        self.reply_by_name = reply_by_name
        self.calls: list[str] = []

    def chat(self, messages, **params):
        content = messages[0]["content"]
        self.calls.append(content)
        for name, reply in self.reply_by_name.items():
            # 语言阶段 1 后 persona 前缀随 language 变化：zh 用「你是{name}」、en 用「You are {name}」
            if f"你是{name}" in content or f"You are {name}" in content:
                return LLMResponse(content=reply, model="mock")
        return LLMResponse(content='{"action":"idle"}', model="mock")


def _world_with(chaser_pos, target_pos):
    world = World(20, 20)
    c = Agent(agent_id="c", name="Chaser", identity="", plan="gossip", x=chaser_pos[0], y=chaser_pos[1])
    t = Agent(agent_id="t", name="Target", identity="", plan="chat", x=target_pos[0], y=target_pos[1])
    for a in (c, t):
        world.add_entity(a.agent_id, a.x, a.y)
    return world, c, t, [c, t]


# ---------- R13-1 追逐疲劳 ----------

def test_chase_fatigue_forces_idle_after_six_ticks(tmp_path):
    world, c, t, agents = _world_with((1.0, 1.0), (9.0, 9.0))
    bus = EventBus(JsonlWriter(str(tmp_path / "e.jsonl")))
    clock = Clock()
    llm = _PerAgentMock({"Chaser": '{"action":"move","target":"t"}',
                         "Target": '{"action":"idle"}'})
    for _ in range(7):
        clock.advance()
        world_tick_interactive(agents, world, bus, llm, clock)

    decides = [e for e in iter_events(str(tmp_path / "e.jsonl"))
               if e.type == "agent.decide" and e.agent_id == "c"]
    kinds = [d.payload.get("action_kind") for d in decides]
    # 前 6 tick 允许 move（计数 1..6），第 7 tick 强制 idle
    assert kinds[:6] == ["move"] * 6
    assert kinds[6] == "idle"
    assert decides[6].payload.get("chase_fatigue") is True
    assert decides[6].payload.get("target") == "t"
    # 强制 idle 后计数清零
    assert c.consecutive_same_target == 0


def test_chase_prompt_hint_between_three_and_six():
    c = Agent(agent_id="c", name="C", identity="", plan="", x=1, y=1)
    c.last_move_target = "t"
    c.consecutive_same_target = 3
    assert "moving toward t for 3 ticks" in build_action_prompt(c, ["I see t."], [])
    c.consecutive_same_target = 2
    assert "moving toward t" not in build_action_prompt(c, ["I see t."], [])


def test_target_speaking_resets_chase_counter(tmp_path):
    world, c, t, agents = _world_with((1.0, 1.0), (5.0, 5.0))
    bus = EventBus(JsonlWriter(str(tmp_path / "e.jsonl")))
    clock = Clock()
    # 前 3 tick：追逐者追目标、目标沉默；第 4 tick 目标开口
    llm = _PerAgentMock({"Chaser": '{"action":"move","target":"t"}',
                         "Target": '{"action":"idle"}'})
    for _ in range(3):
        clock.advance()
        world_tick_interactive(agents, world, bus, llm, clock)
    assert c.consecutive_same_target == 3
    llm2 = _PerAgentMock({"Chaser": '{"action":"move","target":"t"}',
                          "Target": '{"action":"speak","target":"c","text":"stop chasing me"}'})
    clock.advance()
    world_tick_interactive(agents, world, bus, llm2, clock)
    # 目标开口 → 追逐者计数被清零（phase 3 广播重置）
    assert c.consecutive_same_target == 0


# ---------- R13-2 卡死强制 idle ----------

def test_stuck_in_corner_forces_idle(tmp_path):
    # 角落 (0,0) + 邻居 (1.0, 0)（≤ AVOID_CLOSE → 规则强制 move_away；向左逃被边界钳制 → 零位移）
    world, avoid, other, agents = _world_with((0.0, 0.0), (1.0, 0.0))
    avoid.plan = "avoid people"
    bus = EventBus(JsonlWriter(str(tmp_path / "e.jsonl")))
    clock = Clock()
    llm = _PerAgentMock({"Chaser": '{"action":"idle"}', "Target": '{"action":"idle"}'})
    for _ in range(3):
        clock.advance()
        world_tick_interactive(agents, world, bus, llm, clock)

    acts = [e for e in iter_events(str(tmp_path / "e.jsonl"))
            if e.type == "agent.act" and e.agent_id == "c"]
    kinds = [a.payload.get("kind") for a in acts]
    # 前 2 tick 撞墙 move_away（零位移，stuck 1→2），第 3 tick 强制 idle
    assert kinds[:2] == ["move_away", "move_away"]
    assert kinds[2] == "idle"
    decides = [e for e in iter_events(str(tmp_path / "e.jsonl"))
               if e.type == "agent.decide" and e.agent_id == "c"]
    assert decides[2].payload.get("stuck_forced_idle") is True
    assert avoid.stuck_ticks == 0


def test_stuck_prompt_hint():
    c = Agent(agent_id="c", name="C", identity="", plan="", x=0, y=0)
    c.stuck_ticks = 1
    assert "You are stuck" in build_action_prompt(c, ["I see t."], [])
    c.stuck_ticks = 0
    assert "You are stuck" not in build_action_prompt(c, ["I see t."], [])


# ---------- R13-3 边界感知 ----------

def test_perceive_reports_town_size_and_edges():
    world = World(20, 20)
    a = Agent(agent_id="a", name="A", identity="", plan="", x=0.3, y=5.0)
    world.add_entity(a.agent_id, a.x, a.y)
    obs = a.perceive(world)
    assert any("The town is 20x20" in o for o in obs)
    assert any("western edge" in o for o in obs)

    b = Agent(agent_id="b", name="B", identity="", plan="", x=10.0, y=19.5)
    world.add_entity(b.agent_id, b.x, b.y)
    obs2 = b.perceive(world)
    assert any("southern edge" in o for o in obs2)
    assert not any("western edge" in o for o in obs2)
