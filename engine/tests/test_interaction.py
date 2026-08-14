import math

from engine.agents.demo import build_demo_world
from engine.agents.interaction import move_toward, parse_action, world_tick_interactive
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.core.replay import iter_events
from engine.llm.client import LLMResponse, MockLLMClient


def test_parse_action_json():
    a = parse_action('{"action":"move","target":"bob"}')
    assert a.kind == "move" and a.target == "bob"


def test_parse_action_fallback():
    a = parse_action("just saying hi")
    assert a.kind == "speak" and a.text == "just saying hi"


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
    assert any("Lucky said" in h for h in agents[1].heard)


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
