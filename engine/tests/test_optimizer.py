"""分级优化闭环执行层（Phase 5b）的单元测试。

覆盖：
- ParameterVersion / Optimizer 版本递增与 current_params / history
- apply 与 rollback 的事件载荷（optimizer.apply / optimizer.rollback）
- rollback 到不存在版本抛 ValueError（含默认越界）
- evaluate_gate 的通过 / 跌破阈值 / 空 baseline 通过
- 与 compute_metrics 联动：退化指标 gate 失败，恢复后通过
"""
import pytest

from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.jsonl_writer import JsonlWriter
from engine.metrics import compute_metrics
from engine.optimizer import Optimizer, ParameterVersion, classify_params, evaluate_gate


def _event(type_, agent_id, payload):
    return Event(type=type_, agent_id=agent_id, payload=payload)


# ---------- ParameterVersion / 初始版本 ----------

def test_initial_params_recorded_as_version_zero(tmp_path):
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        opt = Optimizer(EventBus(w), initial_params={"temperature": 0.7})
    assert opt.current_params() == {"temperature": 0.7}
    hist = opt.history()
    assert len(hist) == 1
    assert hist[0].version == 0
    assert hist[0].params == {"temperature": 0.7}
    assert hist[0].reason == "initial"


def test_no_initial_params_has_empty_current(tmp_path):
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        opt = Optimizer(EventBus(w))
    assert opt.current_params() == {}
    assert opt.history() == []


# ---------- apply ----------

def test_apply_increments_version_and_emits_apply(tmp_path):
    collected = []
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        bus.subscribe(collected.append)
        opt = Optimizer(bus, initial_params={"temperature": 0.7})
        v = opt.apply({"temperature": 0.5}, reason="cool down")
    assert v == 1
    assert opt.current_params() == {"temperature": 0.5}
    apply_events = [e for e in collected if e.type == EventType.OPTIMIZER_APPLY]
    assert len(apply_events) == 1
    p = apply_events[0].payload
    assert p["version"] == 1
    assert p["params"] == {"temperature": 0.5}
    assert p["reason"] == "cool down"


def test_apply_without_initial_params_starts_at_one(tmp_path):
    collected = []
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        bus.subscribe(collected.append)
        opt = Optimizer(bus)
        v = opt.apply({"a": 1})
    assert v == 1
    assert opt.current_params() == {"a": 1}


def test_apply_records_gate_field_when_provided(tmp_path):
    collected = []
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        bus.subscribe(collected.append)
        opt = Optimizer(bus, initial_params={"x": 0})
        opt.apply({"x": 1}, reason="tune", gate={"pass": False, "checks": {}})
    p = [e for e in collected if e.type == EventType.OPTIMIZER_APPLY][0].payload
    assert p["gate"] == {"pass": False, "checks": {}}


# ---------- rollback ----------

def test_rollback_to_previous_version(tmp_path):
    collected = []
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        bus.subscribe(collected.append)
        opt = Optimizer(bus, initial_params={"x": 0})
        opt.apply({"x": 1}, reason="up")
        params = opt.rollback()
    assert params == {"x": 0}
    assert opt.current_params() == {"x": 0}
    rb = [e for e in collected if e.type == EventType.OPTIMIZER_ROLLBACK]
    assert len(rb) == 1
    p = rb[0].payload
    assert p["from_version"] == 1
    assert p["to_version"] == 0
    assert p["params"] == {"x": 0}


def test_rollback_to_nonexistent_version_raises(tmp_path):
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        opt = Optimizer(EventBus(w), initial_params={"x": 0})
        opt.apply({"x": 1})
        with pytest.raises(ValueError):
            opt.rollback(5)


def test_rollback_default_when_no_versions_raises(tmp_path):
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        opt = Optimizer(EventBus(w))
        with pytest.raises(ValueError):
            opt.rollback()


# ---------- evaluate_gate ----------

def test_evaluate_gate_all_pass():
    res = evaluate_gate(
        metrics={"a": 0.8, "b": 0.9},
        baseline={"a": 0.7, "b": 0.9},
        thresholds={"a": 0.1, "b": 0.1},
    )
    assert res["pass"] is True
    assert res["checks"]["a"]["ok"] is True
    assert res["checks"]["b"]["ok"] is True


def test_evaluate_gate_metric_below_threshold_fails():
    res = evaluate_gate(
        metrics={"a": 0.5, "b": 0.9},
        baseline={"a": 0.7, "b": 0.9},
        thresholds={"a": 0.1, "b": 0.1},
    )
    assert res["pass"] is False
    assert res["checks"]["a"]["ok"] is False
    assert res["checks"]["a"]["metric"] == 0.5
    assert res["checks"]["a"]["baseline"] == 0.7
    assert res["checks"]["a"]["threshold"] == 0.1
    assert res["checks"]["b"]["ok"] is True


def test_evaluate_gate_allows_regression_within_threshold():
    res = evaluate_gate(
        metrics={"a": 0.65},
        baseline={"a": 0.7},
        thresholds={"a": 0.1},
    )
    assert res["pass"] is True


def test_evaluate_gate_empty_baseline_passes():
    res = evaluate_gate(
        metrics={"a": 0.0},
        baseline={},
        thresholds={"a": 0.1},
    )
    assert res["pass"] is True
    assert res["checks"] == {}


def test_evaluate_gate_empty_metrics_passes():
    res = evaluate_gate(
        metrics={},
        baseline={"a": 0.7},
        thresholds={"a": 0.1},
    )
    assert res["pass"] is True
    assert res["checks"] == {}


def test_evaluate_gate_metric_without_threshold_is_skipped():
    res = evaluate_gate(
        metrics={"a": 0.0, "b": 0.0},
        baseline={"a": 0.7},
        thresholds={"a": 0.1},
    )
    assert res["pass"] is False
    assert set(res["checks"]) == {"a"}


# ---------- 与 metrics 联动 ----------

def test_metrics_gate_integration(tmp_path):
    good = [
        _event(EventType.AGENT_PERCEIVE, "a", {"observations": ["I heard: Bob said: 'hi a'"]}),
        _event(EventType.AGENT_PERCEIVE, "b", {"observations": ["I heard: Alice said: 'hi b'"]}),
        _event(EventType.AGENT_SPEAK, "a", {"speaker": "Alice", "text": "hi b", "target": "b"}),
        _event(EventType.AGENT_SPEAK, "b", {"speaker": "Bob", "text": "hi a", "target": "a"}),
    ]
    baseline = compute_metrics(good)

    degraded = [
        _event(EventType.AGENT_PERCEIVE, "a", {"observations": ["I am Alice."]}),
        _event(EventType.AGENT_PERCEIVE, "b", {"observations": ["I am Bob."]}),
    ]
    degraded_metrics = compute_metrics(degraded)

    thresholds = {"relation_density": 0.1, "diffusion_rate": 0.1}

    # 退化后 gate 应失败
    bad_gate = evaluate_gate(degraded_metrics, baseline, thresholds)
    assert bad_gate["pass"] is False
    assert bad_gate["checks"]["diffusion_rate"]["ok"] is False

    # apply 记录 gate 结果；恢复后的指标（=baseline）再次 gate 应通过
    collected = []
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        bus.subscribe(collected.append)
        opt = Optimizer(bus, initial_params={"temperature": 0.7})
        v = opt.apply({"temperature": 0.5}, reason="tune-down", gate=bad_gate)
    assert v == 1
    apply_payload = [e for e in collected if e.type == EventType.OPTIMIZER_APPLY][0].payload
    assert apply_payload["gate"]["pass"] is False

    recovered = evaluate_gate(baseline, baseline, thresholds)
    assert recovered["pass"] is True


# ---------- 边界：rollback 后再 apply 的版本连续性 ----------

def test_rollback_then_apply_versions_unique_and_monotonic(tmp_path):
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        opt = Optimizer(EventBus(w), initial_params={"x": 0})
        opt.apply({"x": 1}, reason="up1")
        opt.apply({"x": 2}, reason="up2")
        opt.rollback()  # -> v1
        v3 = opt.apply({"x": 9}, reason="re-apply")
    assert v3 == 3
    assert [v.version for v in opt.history()] == [0, 1, 2, 3]
    assert opt.current_params() == {"x": 9}


def test_evaluate_gate_metric_missing_from_baseline_is_skipped():
    # metrics 有、baseline 无的指标：无对照，跳过，不影响 pass 判定
    res = evaluate_gate(
        metrics={"a": 0.9, "extra": 0.0},
        baseline={"a": 0.7},
        thresholds={"a": 0.1, "extra": 0.1},
    )
    assert res["pass"] is True
    assert set(res["checks"]) == {"a"}


def test_evaluate_gate_negative_threshold_requires_improvement():
    # threshold 为负 → base - threshold = base + |threshold|，必须提升 |threshold| 才通过
    assert evaluate_gate({"a": 0.7}, {"a": 0.7}, {"a": -0.1})["pass"] is False
    assert evaluate_gate({"a": 0.9}, {"a": 0.7}, {"a": -0.1})["pass"] is True


def test_evaluate_gate_zero_threshold_forbids_any_regression():
    assert evaluate_gate({"a": 0.69}, {"a": 0.7}, {"a": 0.0})["pass"] is False
    assert evaluate_gate({"a": 0.7}, {"a": 0.7}, {"a": 0.0})["pass"] is True


# ---------- Q13 分级人审护栏 ----------

def test_classify_params_high_risk_keys():
    for key in ["prompt_template", "prompt", "model", "persona",
                "identity", "plan", "system_prompt"]:
        assert classify_params({key: "x"}) == "high"


def test_classify_params_high_risk_by_substring():
    # 键名含 prompt / persona / identity 子串即高风险
    assert classify_params({"retrieval_prompt": "x"}) == "high"
    assert classify_params({"agent_persona": "x"}) == "high"
    assert classify_params({"my_identity": "x"}) == "high"


def test_classify_params_low_risk():
    assert classify_params({"alpha": 0.5}) == "low"
    assert classify_params({"threshold": 0.8, "top_k": 5}) == "low"
    assert classify_params({"temperature": 0.3, "tick_interval": 1.0}) == "low"
    assert classify_params({}) == "low"


def test_apply_high_risk_returns_none_and_no_version(tmp_path):
    collected = []
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        bus.subscribe(collected.append)
        opt = Optimizer(bus, initial_params={"temperature": 0.7})
        v = opt.apply({"model": "deepseek-v4-pro"}, reason="swap model")
    assert v is None
    # 不落新版本、不改 current
    assert len(opt.history()) == 1
    assert opt.current_params() == {"temperature": 0.7}
    apply_events = [e for e in collected if e.type == EventType.OPTIMIZER_APPLY]
    assert len(apply_events) == 1
    p = apply_events[0].payload
    assert p["risk"] == "high"
    assert p["status"] == "requires_human_review"
    assert p["params"] == {"model": "deepseek-v4-pro"}
    assert p["reason"] == "swap model"
    assert "version" not in p


def test_apply_high_risk_force_bypasses(tmp_path):
    collected = []
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        bus.subscribe(collected.append)
        opt = Optimizer(bus, initial_params={"temperature": 0.7})
        v = opt.apply({"model": "deepseek-v4-pro"}, reason="human approved", force=True)
    assert v == 1
    assert opt.current_params() == {"model": "deepseek-v4-pro"}
    p = [e for e in collected if e.type == EventType.OPTIMIZER_APPLY][0].payload
    assert p["version"] == 1
    assert p["params"] == {"model": "deepseek-v4-pro"}


def test_apply_low_risk_behavior_unchanged(tmp_path):
    collected = []
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        bus.subscribe(collected.append)
        opt = Optimizer(bus, initial_params={"temperature": 0.7})
        v = opt.apply({"temperature": 0.5, "top_k": 3}, reason="tune")
    assert v == 1
    assert opt.current_params() == {"temperature": 0.5, "top_k": 3}
    p = [e for e in collected if e.type == EventType.OPTIMIZER_APPLY][0].payload
    assert p["version"] == 1
    assert p["params"] == {"temperature": 0.5, "top_k": 3}


# ---------- Q13 边界补充（测试 agent 独立验证） ----------

def test_classify_params_prompt_substring_variants():
    # 键名含 prompt 子串（含版本后缀 / 复合名）应判高风险
    assert classify_params({"prompt_v2": "x"}) == "high"
    assert classify_params({"retrieval_prompt_v2": "x"}) == "high"
    assert classify_params({"my_prompt_config": "x"}) == "high"


def test_classify_params_case_variant_high_risk_keys():
    # 护栏应对大小写变体同样拦截（Prompt / Model / Persona / System_Prompt 等）
    for key in ["Prompt", "PROMPT", "Model", "MODEL", "Persona",
                "Identity", "System_Prompt", "Prompt_Template"]:
        assert classify_params({key: "x"}) == "high"


def test_apply_high_risk_does_not_consume_version_number(tmp_path):
    # 高风险 apply 返回 None 后，下一个低风险落版仍拿到预期版本号（无空洞）
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        opt = Optimizer(EventBus(w), initial_params={"x": 0})
        assert opt.apply({"model": "m"}) is None
        v = opt.apply({"x": 2}, reason="low")
    assert v == 1
    assert [p.version for p in opt.history()] == [0, 1]


def test_apply_high_risk_then_rollback_unaffected(tmp_path):
    # 高风险 apply 不落版本、不残留 pending 状态，后续 rollback 语义不受影响
    collected = []
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        bus.subscribe(collected.append)
        opt = Optimizer(bus, initial_params={"x": 0})
        opt.apply({"x": 1}, reason="up")
        assert opt.apply({"model": "m"}) is None
        params = opt.rollback()
    assert params == {"x": 0}
    assert [p.version for p in opt.history()] == [0, 1]
    assert opt.current_params() == {"x": 0}
    rb = [e for e in collected if e.type == EventType.OPTIMIZER_ROLLBACK]
    assert len(rb) == 1
    assert rb[0].payload["from_version"] == 1
    assert rb[0].payload["to_version"] == 0
