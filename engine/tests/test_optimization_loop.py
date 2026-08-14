"""分级优化闭环的最小端到端用例（Phase 5b/5c 串连）。

闭环：
  baseline metrics（默认参数）→ apply(新参数) → parallel_evaluate 对比
  → evaluate_gate 判定 → 判定失败 rollback 回初始参数。
"""
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.jsonl_writer import JsonlWriter
from engine.optimizer import Optimizer, evaluate_gate, parallel_evaluate


def test_optimization_loop_baseline_apply_evaluate_gate_rollback(tmp_path):
    # 1) baseline metrics（默认参数：k=3、speak_radius=6.0 → 有扩散）
    baseline = parallel_evaluate([{"k": 3}], ticks=3, agents=4)[0]["metrics"]
    assert baseline["diffusion_rate"] > 0.0

    collected = []
    with JsonlWriter(str(tmp_path / "e.jsonl")) as w:
        bus = EventBus(w)
        bus.subscribe(collected.append)
        opt = Optimizer(bus, initial_params={"k": 3, "speak_radius": 6.0})

        # 2) apply 新参数（speak_radius=0 → 无人听到 → 扩散崩盘）
        v = opt.apply({"k": 3, "speak_radius": 0.0}, reason="try silent radius")
        assert v == 1

        # 3) parallel_evaluate 对新参数做平行评估
        cand = parallel_evaluate(
            [{"k": 3, "speak_radius": 0.0}], ticks=3, agents=4
        )[0]["metrics"]

        # 4) evaluate_gate 判定（相对 baseline 是否在阈值内）
        thresholds = {
            "relation_density": 0.1,
            "diffusion_rate": 0.1,
            "dialogue_relevance": 0.1,
            "behavior_consistency": 0.1,
        }
        gate = evaluate_gate(cand, baseline, thresholds)
        assert gate["pass"] is False
        assert gate["checks"]["diffusion_rate"]["ok"] is False

        # 5) 判定失败 → rollback 回初始参数
        params = opt.rollback()
        assert params == {"k": 3, "speak_radius": 6.0}
        assert opt.current_params() == {"k": 3, "speak_radius": 6.0}

    # 事件流完整：apply 与 rollback 各一条，可回放
    types = [e.type for e in collected]
    assert types.count(EventType.OPTIMIZER_APPLY) == 1
    assert types.count(EventType.OPTIMIZER_ROLLBACK) == 1
