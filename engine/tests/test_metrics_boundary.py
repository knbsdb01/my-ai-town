"""客观 gate 指标边界用例（测试 agent 独立验证补充，Phase 5a）。

覆盖：
- 空事件列表 / 单 agent 的分母为 0 场景
- 广播 speak（无 target）是否计入 relation_density
- diffusion 对非 heard 观测的误判
- dialogue_relevance 对空串/None 的鲁棒性
- 真实交互事件流（world_tick_interactive + mock LLM）跑 compute_metrics
"""
import pytest

from engine.core.event import Event
from engine.core.event_types import EventType
from engine.metrics import compute_metrics

from engine.agents.demo import build_demo_world
from engine.agents.interaction import world_tick_interactive
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.llm.client import LLMResponse


def _event(type_, agent_id, payload):
    return Event(type=type_, agent_id=agent_id, payload=payload)


# ---------- 空事件 / 单 agent ----------

def test_empty_events_no_crash_and_zero_counts():
    m = compute_metrics([])
    assert m["relation_density"] == 0.0
    assert m["diffusion_rate"] == 0.0
    assert m["dialogue_relevance"] == 0.0
    assert m["n_agents"] == 0
    assert m["interaction_pairs"] == 0
    assert m["speak_hear_edges"] == 0
    assert m["speaks_evaluated"] == 0
    assert m["n_speaks"] == 0


def test_empty_events_behavior_consistency_is_zero():
    assert compute_metrics([])["behavior_consistency"] == 0.0


def test_single_agent_no_division_by_zero():
    m = compute_metrics([
        _event(EventType.AGENT_PERCEIVE, "a", {"observations": ["I heard: Bob said: hi"]}),
        _event(EventType.AGENT_SPEAK, "a", {"speaker": "Alice", "text": "hi", "target": "a"}),
    ])
    assert m["relation_density"] == 0.0
    assert m["diffusion_rate"] == 0.0
    assert m["interaction_pairs"] == 0
    assert m["speak_hear_edges"] == 0


# ---------- 广播 speak 无 target ----------

def test_broadcast_speak_is_not_counted_in_relation_density():
    # 明确语义：relation_density 只统计带 target 的交互，广播（target=None）不计。
    m = compute_metrics([
        _event(EventType.AGENT_SPEAK, "a", {"speaker": "Alice", "text": "hi"}),
        _event(EventType.AGENT_SPEAK, "b", {"speaker": "Bob", "text": "hi"}),
    ])
    assert m["relation_density"] == 0.0
    assert m["interaction_pairs"] == 0


# ---------- diffusion 误判 ----------

def test_diffusion_ignores_non_heard_observation():
    m = compute_metrics([
        _event(EventType.AGENT_SPEAK, "a", {"speaker": "Alice", "text": "hello"}),
        _event(EventType.AGENT_PERCEIVE, "b", {"observations": ["Alice said hello earlier (not heard)"]}),
    ])
    assert m["diffusion_rate"] == 0.0
    assert m["speak_hear_edges"] == 0


# ---------- dialogue_relevance 空串/None ----------

def test_dialogue_relevance_empty_heard_text_no_crash():
    m = compute_metrics([
        _event(EventType.AGENT_PERCEIVE, "a", {"observations": ["I heard: "]}),
        _event(EventType.AGENT_SPEAK, "a", {"speaker": "Alice", "text": "hi"}),
    ])
    assert m["dialogue_relevance"] == 0.0


def test_dialogue_relevance_none_observation_no_crash():
    m = compute_metrics([
        _event(EventType.AGENT_PERCEIVE, "a", {"observations": [None]}),
        _event(EventType.AGENT_SPEAK, "a", {"speaker": "Alice", "text": "hi"}),
    ])
    assert m["dialogue_relevance"] == 0.0
    assert m["speaks_evaluated"] == 0


def test_dialogue_relevance_none_speak_text_is_skipped():
    m = compute_metrics([
        _event(EventType.AGENT_PERCEIVE, "a", {"observations": ["I heard: hi"]}),
        _event(EventType.AGENT_SPEAK, "a", {"speaker": "Alice", "text": None}),
    ])
    assert m["dialogue_relevance"] == 0.0
    assert m["speaks_evaluated"] == 0


# ---------- relation_density 与真实事件流载荷不匹配 ----------

def test_relation_density_counts_targeted_speak_from_decide_event():
    # 生产端 world_tick_interactive 通过 agent.decide 写入 action_kind + target，
    # 两条定向 speak 决策应覆盖 {a,b} 这一对。
    m = compute_metrics([
        _event(EventType.AGENT_DECIDE, "a", {"action_kind": "speak", "target": "b"}),
        _event(EventType.AGENT_DECIDE, "b", {"action_kind": "speak", "target": "a"}),
    ])
    assert m["interaction_pairs"] == 1
    assert m["relation_density"] == 1.0


# ---------- 值域 ----------

def test_all_metrics_within_unit_range():
    events = [
        _event(EventType.AGENT_PERCEIVE, "a", {"observations": ["I heard: Bob said: hi"]}),
        _event(EventType.AGENT_PERCEIVE, "b", {"observations": ["I heard: Alice said: hi"]}),
        _event(EventType.AGENT_SPEAK, "a", {"speaker": "Alice", "text": "hi", "target": "b"}),
        _event(EventType.AGENT_SPEAK, "b", {"speaker": "Bob", "text": "hi", "target": "a"}),
        _event(EventType.AGENT_ACT, "a", {"kind": "move_away"}),
        _event(EventType.AGENT_ACT, "a", {"kind": "move", "target": "b"}),
    ]
    m = compute_metrics(events, plans={"a": "avoid people", "b": "relax"})
    for k in ("relation_density", "diffusion_rate", "dialogue_relevance", "behavior_consistency"):
        v = m[k]
        assert isinstance(v, float)
        assert 0.0 <= v <= 1.0, f"{k}={v} 越界"


# ---------- 真实事件流（mock 模拟） ----------

class _ScriptedLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.i = 0

    def chat(self, messages, **params):
        r = self.replies[self.i % len(self.replies)]
        self.i += 1
        return LLMResponse(content=r, model="mock", total_tokens=10)


def test_real_event_stream_returns_unit_metrics_and_counts(tmp_path):
    world, agents = build_demo_world(3)
    agents[1].plan = "relax"  # bob 中性计划，避免 move_away 覆盖 speak 门控
    world.move_entity("bob", 2.0, 3.0)
    agents[1].x, agents[1].y = 2.0, 3.0

    clock = Clock()
    collected = []
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        bus.subscribe(collected.append)
        llm = _ScriptedLLM([
            '{"action":"speak","target":"bob","text":"hello bob"}',
            '{"action":"idle"}',
            '{"action":"idle"}',
            '{"action":"speak","target":"bob","text":"hello again bob"}',
            '{"action":"idle"}',
            '{"action":"idle"}',
        ])
        for _ in range(2):
            clock.advance()
            # speak_cooldown=0：本测试验证 metrics 计数，主动发言冷却由 test_interaction 专测
            world_tick_interactive(agents, world, bus, llm, clock, speak_cooldown=0)

    m = compute_metrics(collected)
    for k in ("relation_density", "diffusion_rate", "dialogue_relevance", "behavior_consistency"):
        assert isinstance(m[k], float)
        assert 0.0 <= m[k] <= 1.0, f"{k}={m[k]} 越界"
    assert m["n_agents"] == 3
    assert m["n_speaks"] == 2
    # 定向 speak（Lucky→bob）经半径广播被 bob 听到：1 条有向边 / (3*2)
    assert m["speak_hear_edges"] == 1
    assert m["diffusion_rate"] == pytest.approx(1 / 6, abs=1e-4)


def test_real_event_stream_relation_density_positive_with_targeted_interaction(tmp_path):
    # 定向 speak 决策应经 agent.decide 事件被 relation_density 记为一对交互。
    world, agents = build_demo_world(3)
    agents[1].plan = "relax"  # bob 中性计划，避免 move_away 覆盖 speak 门控
    world.move_entity("bob", 2.0, 3.0)
    agents[1].x, agents[1].y = 2.0, 3.0

    clock = Clock()
    collected = []
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        bus.subscribe(collected.append)
        llm = _ScriptedLLM([
            '{"action":"speak","target":"bob","text":"hello bob"}',
            '{"action":"idle"}',
            '{"action":"idle"}',
        ])
        clock.advance()
        world_tick_interactive(agents, world, bus, llm, clock)

    m = compute_metrics(collected)
    assert m["relation_density"] > 0.0
    assert m["interaction_pairs"] == 1
