"""客观 gate 指标（Phase 5a）的单元测试。"""
import pytest

from engine.core.event import Event
from engine.core.event_types import EventType
from engine.metrics import compute_metrics


def _event(type_, agent_id, payload):
    return Event(type=type_, agent_id=agent_id, payload=payload)


def test_mutual_speak_hear_gives_positive_diffusion_and_density():
    events = [
        _event(EventType.AGENT_PERCEIVE, "a", {"observations": ["I heard: Bob said: 'hi a'"]}),
        _event(EventType.AGENT_PERCEIVE, "b", {"observations": ["I heard: Alice said: 'hi b'"]}),
        _event(EventType.AGENT_SPEAK, "a", {"speaker": "Alice", "text": "hi b", "target": "b"}),
        _event(EventType.AGENT_SPEAK, "b", {"speaker": "Bob", "text": "hi a", "target": "a"}),
    ]
    m = compute_metrics(events)
    assert m["diffusion_rate"] > 0.0
    assert m["relation_density"] > 0.0
    assert m["speak_hear_edges"] == 2
    assert m["interaction_pairs"] == 1


def test_no_interaction_zero_metrics():
    events = [
        _event(EventType.AGENT_PERCEIVE, "a", {"observations": ["I am Alice."]}),
        _event(EventType.AGENT_PERCEIVE, "b", {"observations": ["I am Bob."]}),
    ]
    m = compute_metrics(events)
    assert m["relation_density"] == 0.0
    assert m["diffusion_rate"] == 0.0


def test_dialogue_relevance_high():
    text = "the quick brown fox jumps over the lazy dog"
    events = [
        _event(EventType.AGENT_PERCEIVE, "a", {"observations": [f"I heard: {text}"]}),
        _event(EventType.AGENT_SPEAK, "a", {"speaker": "Alice", "text": text}),
    ]
    m = compute_metrics(events)
    assert m["dialogue_relevance"] == pytest.approx(1.0, abs=1e-3)


def test_dialogue_relevance_low():
    events = [
        _event(EventType.AGENT_PERCEIVE, "a", {"observations": ["I heard: abc"]}),
        _event(EventType.AGENT_SPEAK, "a", {"speaker": "Alice", "text": "xyz"}),
    ]
    m = compute_metrics(events)
    assert m["dialogue_relevance"] == pytest.approx(0.0, abs=1e-3)


def test_behavior_consistency_all_move_away_is_one():
    events = [
        _event(EventType.AGENT_ACT, "a", {"kind": "move_away"}),
        _event(EventType.AGENT_ACT, "a", {"kind": "move_away"}),
    ]
    m = compute_metrics(events, plans={"a": "avoid people"})
    assert m["behavior_consistency"] == pytest.approx(1.0)


def test_behavior_consistency_all_move_toward_is_zero():
    events = [
        _event(EventType.AGENT_ACT, "a", {"kind": "move", "target": "b"}),
        _event(EventType.AGENT_ACT, "a", {"kind": "move", "target": "b"}),
    ]
    m = compute_metrics(events, plans={"a": "avoid people"})
    assert m["behavior_consistency"] == pytest.approx(0.0)


def test_behavior_consistency_mixed_is_half():
    events = [
        _event(EventType.AGENT_ACT, "a", {"kind": "move_away"}),
        _event(EventType.AGENT_ACT, "a", {"kind": "move", "target": "b"}),
    ]
    m = compute_metrics(events, plans={"a": "avoid people"})
    assert m["behavior_consistency"] == pytest.approx(0.5)


def test_behavior_consistency_from_plan_events():
    events = [
        _event(EventType.AGENT_PLAN, "a", {"goals": ["avoid the crowd"]}),
        _event(EventType.AGENT_PLAN, "b", {"goals": ["relax"]}),
        _event(EventType.AGENT_ACT, "a", {"kind": "move_away"}),
        _event(EventType.AGENT_ACT, "a", {"kind": "move", "target": "b"}),
        _event(EventType.AGENT_ACT, "b", {"kind": "move", "target": "a"}),
    ]
    m = compute_metrics(events)  # plans=None → 从 agent.plan 解析
    # a：avoid，1 away / 2 动作 = 0.5；b：非 avoid = 1.0；均值 0.75
    assert m["behavior_consistency"] == pytest.approx(0.75)


def test_behavior_consistency_no_plan_info_defaults_one():
    events = [
        _event(EventType.AGENT_ACT, "a", {"kind": "move_away"}),
        _event(EventType.AGENT_ACT, "a", {"kind": "move", "target": "b"}),
    ]
    m = compute_metrics(events)
    assert m["behavior_consistency"] == pytest.approx(1.0)
