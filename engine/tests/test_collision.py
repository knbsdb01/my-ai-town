"""低配碰撞测试：move 落点被其他 agent 实体占用时本 tick 不移动（原地按 idle 处理）。"""
import pytest

from engine.agents.agent import Agent
from engine.agents.interaction import world_tick_interactive
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.jsonl_writer import JsonlWriter
from engine.core.world import World
from engine.llm.client import LLMResponse


class _RoutedLLM:
    """按 persona 首句（「你是{name}」/ "You are {name}"）路由到各自动作，线程安全。"""

    def __init__(self, replies: dict[str, str]):
        self.replies = replies

    def chat(self, messages, **params):
        content = messages[0]["content"]
        for name, reply in self.replies.items():
            if f"你是{name}" in content or f"You are {name}" in content:
                return LLMResponse(content=reply, model="mock", total_tokens=10)
        return LLMResponse(content='{"action":"idle"}', model="mock", total_tokens=10)


def _two_agents(ax, ay, bx, by):
    world = World(20, 20)
    a = Agent("a", "A", "tester", "chat", x=ax, y=ay)
    b = Agent("b", "B", "tester", "chat", x=bx, y=by)
    world.add_entity(a.agent_id, a.x, a.y)
    world.add_entity(b.agent_id, b.x, b.y)
    return world, a, b


def _run_tick(world, agents, replies, tmp_path):
    clock = Clock()
    clock.advance()
    events = []
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        bus.subscribe(events.append)
        world_tick_interactive(agents, world, bus, _RoutedLLM(replies), clock)
    return events


def test_move_blocked_when_target_cell_occupied(tmp_path):
    # A(0,0) 朝 B(1,0) move：落点 (1.5,0) 距 B 仅 0.5 < 0.6 → 被占用，本 tick 不移动。
    world, a, b = _two_agents(0.0, 0.0, 1.0, 0.0)
    a.needs.energy = 50.0
    events = _run_tick(world, [a, b], {"A": '{"action":"move","target":"b"}',
                                       "B": '{"action":"idle"}'}, tmp_path)
    assert (a.x, a.y) == (0.0, 0.0)                     # 原地不动
    assert not any(e.type == EventType.AGENT_ACT and e.payload.get("kind") == "move"
                   for e in events)                     # 无 move 事件
    assert any(e.type == EventType.AGENT_ACT and e.payload.get("blocked") is True
               for e in events)                         # 被占用 → idle(blocked=True) 事件可观测
    assert not any("moved toward" in m.description for m in a.memory.memories)  # 无 moved 记忆
    assert a.needs.energy == pytest.approx(50.1)        # 被占用 → 按 idle +0.1，不扣 move 体力


def test_move_not_blocked_when_cell_free(tmp_path):
    # B 在 3 格外：落点 (1.5,0) 距 B 1.5 > 0.6 → 正常前进。
    world, a, b = _two_agents(0.0, 0.0, 3.0, 0.0)
    a.needs.energy = 50.0
    events = _run_tick(world, [a, b], {"A": '{"action":"move","target":"b"}',
                                       "B": '{"action":"idle"}'}, tmp_path)
    assert (a.x, a.y) == (1.5, 0.0)                     # 前进一个 step
    assert any(e.type == EventType.AGENT_ACT and e.payload.get("kind") == "move"
               for e in events)                         # 有 move 事件
    assert any("moved toward" in m.description for m in a.memory.memories)
    assert a.needs.energy == pytest.approx(49.6)        # move -0.4


def test_self_not_blocked_by_distant_third_agent(tmp_path):
    # 无关的远距 C 不参与落点占用；A 也不被自己挡住 → 正常朝 B 移动。
    world = World(20, 20)
    a = Agent("a", "A", "tester", "chat", x=0.0, y=0.0)
    b = Agent("b", "B", "tester", "chat", x=3.0, y=0.0)   # 目标，3 格外
    c = Agent("c", "C", "tester", "chat", x=0.0, y=3.0)   # 无关远距
    for ag in (a, b, c):
        world.add_entity(ag.agent_id, ag.x, ag.y)
    events = _run_tick(world, [a, b, c], {"A": '{"action":"move","target":"b"}',
                                          "B": '{"action":"idle"}',
                                          "C": '{"action":"idle"}'}, tmp_path)
    assert (a.x, a.y) == (1.5, 0.0)
    assert any(e.type == EventType.AGENT_ACT and e.payload.get("kind") == "move"
               for e in events)
