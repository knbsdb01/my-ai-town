"""分级优化闭环的执行层：参数版本管理、gate 判定与平行评估（Phase 5b/5c）。"""
from .eval import parallel_evaluate
from .optimizer import (
    HIGH_RISK_KEYS,
    Optimizer,
    ParameterVersion,
    classify_params,
    evaluate_gate,
)

__all__ = [
    "HIGH_RISK_KEYS",
    "Optimizer",
    "ParameterVersion",
    "classify_params",
    "evaluate_gate",
    "parallel_evaluate",
]
