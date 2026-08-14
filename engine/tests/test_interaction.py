import math

from engine.agents.agent import Agent
from engine.agents.demo import build_demo_world
from engine.agents.interaction import build_action_prompt, move_toward, parse_action, world_tick_interactive
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.core.replay import iter_events
from engine.core.world import World
from engine.llm.client import LLMResponse, MockLLMClient


def test_parse_action_json():
    a = parse_action('{"action":"move","target":"bob"}')
    assert a.kind == "move" and a.target == "bob"


def test_parse_action_fallback():
    a = parse_action("just saying hi")
    assert a.kind == "speak" and a.text == "just saying hi"


def test_parse_action_speak_valid_json():
    a = parse_action('{"action":"speak","target":"bob","text":"hi bob"}')
    assert a.kind == "speak" and a.target == "bob" and a.text == "hi bob"


def test_parse_action_malformed_json_extracts_text():
    """text 内含未转义引号 → json.loads 失败 → 兜底正则提取台词，不整段当台词（F5）。"""
    a = parse_action('{"action":"speak","text":"Bob said "hi" today","target":"bob"}')
    assert a.kind == "speak"
    assert a.text.startswith("Bob said")
    assert '"action"' not in a.text


def test_parse_action_malformed_json_utterance_key():
    """畸形 JSON 的 "utterance" 键同样能提取（兼容键名）。"""
    a = parse_action('{"action":"speak","utterance":"nice weather "today""}')
    assert a.kind == "speak"
    assert a.text.startswith("nice weather")
    assert '"action"' not in a.text


def test_move_toward_reduces_distance():
    world, agents = build_demo_world(2)
    a = agents[0]  # lucky (2,2)
    d0 = math.hypot(5 - 2, 6 - 2)
    move_toward(a, "bob", world, step=1.5)
    bp = world.position("bob")
    d1 = math.hypot(bp.x - a.x, bp.y - a.y)
    assert d1 < d0


class ScriptedLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.i = 0

    def chat(self, messages, **params):
        r = self.replies[self.i % len(self.replies)]
        self.i += 1
        return LLMResponse(content=r, model="mock", total_tokens=10)


def test_speech_propagates_to_listener(tmp_path):
    path = str(tmp_path / "e.jsonl")
    world, agents = build_demo_world(2)
    # bob 默认人设是 "avoid people"：AVOID_RADIUS 现与感知半径一致(5.0)，
    # 距离恰 5.0 会触发 move_away 使其移出说话半径，干扰纯「言语传播」断言；
    # 这里把 bob 改成中性计划，隔离出本测试想验证的传播行为。
    agents[1].plan = "relax"
    clock = Clock()
    clock.advance()
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = ScriptedLLM(['{"action":"speak","text":"hi bob"}', '{"action":"idle"}'])
        world_tick_interactive(agents, world, bus, llm, clock)
    # lucky 广播说话，bob 在半径内应听到（下一 tick 消费）
    assert any("拉奇 said" in h for h in agents[1].heard)


def test_move_action_updates_world(tmp_path):
    path = str(tmp_path / "e.jsonl")
    world, agents = build_demo_world(2)
    clock = Clock()
    clock.advance()
    x0 = agents[0].x
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = ScriptedLLM(['{"action":"move","target":"bob"}', '{"action":"idle"}'])
        world_tick_interactive(agents, world, bus, llm, clock)
    assert agents[0].x != x0


# ---------- F3：台词逐字重复拦截 ----------

def test_repetition_hard_block_exact_line(tmp_path):
    """逐字重复台词（>=6 字符，与窗口内任一条完全相同）→ 硬拦截为 idle，decide 带标记。"""
    path = str(tmp_path / "e.jsonl")
    world = World(20, 20)
    a = Agent(agent_id="x", name="测试", identity="背景", plan="", x=1.0, y=1.0)
    a.recent_speech = ["今天天气真好，我们聊聊吧"]
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock()
    clock.advance()
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = ScriptedLLM(['{"action":"speak","target":null,"text":"今天天气真好，我们聊聊吧"}'])
        world_tick_interactive([a], world, bus, llm, clock)
    events = list(iter_events(path))
    assert not any(e.type == "agent.speak" for e in events)  # 未广播
    decides = [e for e in events if e.type == "agent.decide"]
    assert decides and decides[0].payload.get("repetition_blocked") is True
    acts = [e for e in events if e.type == "agent.act"]
    assert acts and acts[0].payload.get("kind") == "idle"


def test_repetition_short_greeting_not_blocked(tmp_path):
    """短句（<6 字符，如"你好"）重复 → 豁免，仍是 speak。"""
    path = str(tmp_path / "e.jsonl")
    world = World(20, 20)
    a = Agent(agent_id="x", name="测试", identity="背景", plan="", x=1.0, y=1.0)
    a.recent_speech = ["你好"]
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock()
    clock.advance()
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = ScriptedLLM(['{"action":"speak","target":null,"text":"你好"}'])
        world_tick_interactive([a], world, bus, llm, clock)
    events = list(iter_events(path))
    speaks = [e for e in events if e.type == "agent.speak"]
    assert len(speaks) == 1 and speaks[0].payload["text"] == "你好"
    decides = [e for e in events if e.type == "agent.decide"]
    assert not decides[0].payload.get("repetition_blocked")


def test_repetition_similar_but_not_exact_not_blocked(tmp_path):
    """长句相似但不逐字相同 → 不拦截。"""
    path = str(tmp_path / "e.jsonl")
    world = World(20, 20)
    a = Agent(agent_id="x", name="测试", identity="背景", plan="", x=1.0, y=1.0)
    a.recent_speech = ["今天天气真好，我们聊聊吧"]
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock()
    clock.advance()
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = ScriptedLLM(['{"action":"speak","target":null,"text":"今天天气真不错，想聊聊天吗？"}'])
        world_tick_interactive([a], world, bus, llm, clock)
    events = list(iter_events(path))
    speaks = [e for e in events if e.type == "agent.speak"]
    assert len(speaks) == 1 and speaks[0].payload["text"] == "今天天气真不错，想聊聊天吗？"


def test_repetition_prompt_hint_on_exact_duplicate():
    """build_action_prompt：窗口内存在与最后一条相同的台词（>=6 字符）→ 含强提示。"""
    a = Agent(agent_id="x", name="测试", identity="背景", plan="", x=0, y=0)
    a.recent_speech = ["今天天气真好，我们聊聊吧", "今天天气真好，我们聊聊吧"]
    prompt = build_action_prompt(a, ["I see y."], [])
    assert "You have already said this exact line before" in prompt
    # 无重复 → 无该提示
    a2 = Agent(agent_id="y", name="测试", identity="背景", plan="", x=0, y=0)
    a2.recent_speech = ["今天天气真好，我们聊聊吧", "说点别的吧"]
    assert "You have already said this exact line before" not in build_action_prompt(a2, ["I see y."], [])


def test_recent_speech_window_keeps_10(tmp_path):
    """窗口上限 10 条：连续 12 次不同发言后保留最近 10 条。"""
    path = str(tmp_path / "e.jsonl")
    world = World(20, 20)
    a = Agent(agent_id="x", name="测试", identity="背景", plan="", x=1.0, y=1.0)
    world.add_entity(a.agent_id, a.x, a.y)
    clock = Clock()
    replies = [f'{{"action":"speak","target":null,"text":"这是台词{i}号"}}' for i in range(12)]
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = ScriptedLLM(replies)
        for _ in range(12):
            clock.advance()
            world_tick_interactive([a], world, bus, llm, clock)
    assert len(a.recent_speech) == 10
    assert a.recent_speech[0] == "这是台词2号"  # 最旧的 台词0/台词1 已弹出
    assert a.recent_speech[-1] == "这是台词11号"
