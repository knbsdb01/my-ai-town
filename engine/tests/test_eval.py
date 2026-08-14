"""平行评估 parallel_evaluate（Phase 5c）的单元测试。

覆盖：
- 对 2 个不同 param_set 返回 2 条结果，结构正确（params / metrics / n_events）
- metrics 为 4 个 [0,1] float，n_events > 0
- 同一 param_set 跑两次结果完全一致（确定性，mock 无随机）
"""
from engine.optimizer.eval import parallel_evaluate

METRIC_KEYS = ("relation_density", "diffusion_rate", "dialogue_relevance", "behavior_consistency")


def test_two_param_sets_return_two_ordered_results():
    results = parallel_evaluate([
        {"k": 3, "reflect_threshold": 20.0},
        {"k": 5, "reflect_threshold": 50.0},
    ])
    assert len(results) == 2
    assert results[0]["params"] == {"k": 3, "reflect_threshold": 20.0}
    assert results[1]["params"] == {"k": 5, "reflect_threshold": 50.0}


def test_result_structure_and_n_events_positive():
    results = parallel_evaluate([{"k": 3}])
    assert len(results) == 1
    res = results[0]
    assert set(res) == {"params", "metrics", "n_events"}
    assert isinstance(res["n_events"], int)
    assert res["n_events"] > 0


def test_metrics_are_four_unit_floats():
    res = parallel_evaluate([{"k": 3}], ticks=3, agents=4)[0]
    m = res["metrics"]
    for key in METRIC_KEYS:
        assert isinstance(m[key], float), f"{key} 应为 float"
        assert 0.0 <= m[key] <= 1.0, f"{key}={m[key]} 越界"


def test_same_param_set_is_deterministic():
    ps = {"k": 3, "reflect_threshold": 20.0}
    a = parallel_evaluate([ps], ticks=5, agents=4)[0]
    b = parallel_evaluate([ps], ticks=5, agents=4)[0]
    assert a == b


def test_empty_param_sets_returns_empty_list():
    assert parallel_evaluate([]) == []


def test_unknown_keys_preserved_in_params_but_ignored():
    res = parallel_evaluate([{"k": 3, "bogus": "x", "n": 0}], ticks=2, agents=4)[0]
    assert res["params"] == {"k": 3, "bogus": "x", "n": 0}
    assert set(res) == {"params", "metrics", "n_events"}


def test_k_zero_and_negative_do_not_crash():
    # k=0 → 空检索；k=-1 → 切片语义。二者均不抛异常、照常返回结构。
    assert parallel_evaluate([{"k": 0}], ticks=2, agents=4)[0]["n_events"] > 0
    assert parallel_evaluate([{"k": -1}], ticks=2, agents=4)[0]["n_events"] > 0
