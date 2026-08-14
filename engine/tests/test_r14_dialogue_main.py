"""主 agent 补测（R14 对话活性三件套）。"""
from engine.agents.agent import Agent
from engine.agents.interaction import Action, apply_interaction_rules, build_action_prompt
from engine.core.world import World
from engine.memory.memory import Memory, MemoryStream


def _avoid_scene(distance):
    world = World(20, 20)
    avoid = Agent(agent_id="avoid", name="Avoid", identity="", plan="avoid people", x=1.0, y=1.0)
    other = Agent(agent_id="other", name="Other", identity="", plan="chat", x=1.0 + distance, y=1.0)
    world.add_entity(avoid.agent_id, avoid.x, avoid.y)
    world.add_entity(other.agent_id, other.x, other.y)
    return world, avoid, [avoid, other]


# ---------- R14-1：近距离允许发言 ----------

def test_speak_survives_close_distance():
    world, avoid, agents = _avoid_scene(1.0)  # ≤ AVOID_CLOSE
    speak = apply_interaction_rules(Action(kind="speak", target="other", text="grr"), avoid, world, agents)
    assert speak.kind == "speak"
    assert apply_interaction_rules(Action(kind="move", target="other"), avoid, world, agents).kind == "move_away"
    assert apply_interaction_rules(Action(kind="idle"), avoid, world, agents).kind == "move_away"


# ---------- R14-2：话题锁死硬提示 ----------

def test_hard_topic_switch_when_lines_similar():
    a = Agent(agent_id="x", name="X", identity="", plan="", x=0, y=0)
    a.recent_speech = ["The moon cheese is great.", "The moon cheese is amazing."]
    prompt = build_action_prompt(a, ["I see y."], [])
    assert "You MUST change the subject" in prompt


def test_no_hard_topic_switch_when_lines_differ():
    a = Agent(agent_id="x", name="X", identity="", plan="", x=0, y=0)
    a.recent_speech = ["The moon cheese is great.", "My garden needs watering today."]
    prompt = build_action_prompt(a, ["I see y."], [])
    assert "You MUST change the subject" not in prompt


# ---------- R14-3：回避人设发言引导 ----------

def test_avoid_persona_gets_grumble_hint():
    a = Agent(agent_id="x", name="X", identity="", plan="avoid people", x=0, y=0)
    assert "grumble" in build_action_prompt(a, ["I see y."], [])
    b = Agent(agent_id="y", name="Y", identity="", plan="chat", x=0, y=0)
    assert "grumble" not in build_action_prompt(b, ["I see y."], [])


# ---------- R14-4：记忆连续去重 ----------

def test_memory_dedups_consecutive_duplicates():
    s = MemoryStream()
    s.add(Memory(description="A moved toward B.", created_tick=1, last_access_tick=1))
    s.add(Memory(description="A moved toward B.", created_tick=2, last_access_tick=2))
    assert len(s.memories) == 1
    s.add(Memory(description="A said hi.", created_tick=3, last_access_tick=3))
    assert len(s.memories) == 2
    # 非连续重复仍保留（只去连续重复）
    s.add(Memory(description="A moved toward B.", created_tick=4, last_access_tick=4))
    assert len(s.memories) == 3
