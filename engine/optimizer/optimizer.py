"""分级优化闭环的执行层：参数版本管理 + gate 判定（Phase 5b）。

- ParameterVersion：一次参数落版的记录（版本号 / 参数快照 / 原因）。
- Optimizer：持有 EventBus，apply/rollback 都 emit optimizer.* 事件，
  使参数演化可回放（与事件流折叠一致）。
- evaluate_gate：依据 baseline + thresholds 判断新指标是否通过 gate。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType


# Q13 分级人审护栏：命中这些键（或键名含 prompt/persona/identity）即高风险。
HIGH_RISK_KEYS = {
    "prompt_template",
    "prompt",
    "model",
    "persona",
    "identity",
    "plan",
    "system_prompt",
}

_HIGH_RISK_KEY_SUBSTRINGS = ("prompt", "persona", "identity")


def classify_params(params: dict[str, Any]) -> str:
    """把参数集分级：任一键在高风险集合、或键名含 prompt/persona/identity → 'high'。

    其余（检索权重 α / 阈值 / top-k / 时间 / 温度等）返回 'low'。
    """
    for key in params:
        k = str(key).lower()
        if k in HIGH_RISK_KEYS:
            return "high"
        if any(sub in k for sub in _HIGH_RISK_KEY_SUBSTRINGS):
            return "high"
    return "low"


@dataclass
class ParameterVersion:
    """一次参数落版记录。"""

    version: int
    params: dict[str, Any] = field(default_factory=dict)
    reason: str = ""


class Optimizer:
    """参数版本的追加式管理，所有变更以事件形式落盘。

    - 初始参数（若非空）记为 version 0。
    - apply：分配独立递增版本号，记录并 emit optimizer.apply。
    - rollback：把当前指针拨回目标版本（默认上一版），emit optimizer.rollback。
    """

    def __init__(self, bus: EventBus, initial_params: dict[str, Any] | None = None):
        self.bus = bus
        self.versions: list[ParameterVersion] = []
        self._next_version = 1
        self._current = -1
        if initial_params:
            self.versions.append(
                ParameterVersion(version=0, params=dict(initial_params), reason="initial")
            )
            self._current = 0

    def apply(
        self,
        params: dict[str, Any],
        reason: str = "",
        gate: dict[str, Any] | None = None,
        force: bool = False,
    ) -> int | None:
        """落版一套新参数，返回新版本号（独立单调递增）。

        Q13 分级人审护栏：
        - 低风险参数（检索权重 α / 阈值 / top-k / 时间 / 温度等）自动落版并返回版本号。
        - 高风险参数（prompt / model / persona / identity / plan 等）默认不落版、
          不改 current，只 emit 一条 status='requires_human_review' 的 optimizer.apply
          事件并返回 None；人审通过后显式传 force=True 才会落版。
        """
        risk = classify_params(params)
        if risk == "high" and not force:
            self.bus.emit(
                Event(
                    type=EventType.OPTIMIZER_APPLY,
                    payload={
                        "risk": "high",
                        "status": "requires_human_review",
                        "params": dict(params),
                        "reason": reason,
                    },
                )
            )
            return None

        new_version = self._next_version
        self._next_version += 1
        self.versions.append(
            ParameterVersion(version=new_version, params=dict(params), reason=reason)
        )
        self._current = len(self.versions) - 1
        payload: dict[str, Any] = {
            "version": new_version,
            "params": dict(params),
            "reason": reason,
        }
        if gate is not None:
            payload["gate"] = gate
        self.bus.emit(Event(type=EventType.OPTIMIZER_APPLY, payload=payload))
        return new_version

    def rollback(self, to_version: int | None = None) -> dict[str, Any]:
        """把当前指针拨回目标版本（默认上一版），返回回退后的 params。

        目标版本必须存在，否则抛 ValueError（含默认越界到 -1 的情况）。
        """
        if to_version is None:
            if self._current <= 0:
                raise ValueError(f"unknown version: {self._current - 1!r}")
            to_version = self.versions[self._current - 1].version
        existing = {v.version for v in self.versions}
        if to_version not in existing:
            raise ValueError(f"unknown version: {to_version!r}")
        from_version = self.versions[self._current].version
        target_index = next(i for i, v in enumerate(self.versions) if v.version == to_version)
        self._current = target_index
        params = self.current_params()
        self.bus.emit(
            Event(
                type=EventType.OPTIMIZER_ROLLBACK,
                payload={
                    "from_version": from_version,
                    "to_version": to_version,
                    "params": dict(params),
                },
            )
        )
        return params

    def current_params(self) -> dict[str, Any]:
        """返回当前指针指向版本的参数快照（无任何版本时返回空 dict）。"""
        if 0 <= self._current < len(self.versions):
            return self.versions[self._current].params
        return {}

    def history(self) -> list[ParameterVersion]:
        """返回全部版本记录（按落版顺序）。"""
        return list(self.versions)


def evaluate_gate(
    metrics: dict[str, Any],
    baseline: dict[str, Any],
    thresholds: dict[str, Any],
) -> dict[str, Any]:
    """判断 metrics 相对 baseline 是否在 thresholds 允许的回退范围内。

    对每个同时存在于 metrics / baseline / thresholds 的指标 k：
        ok = metrics[k] >= baseline[k] - thresholds[k]
    （允许阈值内的小幅回退）。baseline 或 metrics 为空时无对照，pass=True（不拦）。
    """
    checks: dict[str, dict[str, Any]] = {}
    ok_all = True
    for k, threshold in thresholds.items():
        if k not in metrics or k not in baseline:
            continue
        metric = metrics[k]
        base = baseline[k]
        ok = metric >= base - threshold
        checks[k] = {"metric": metric, "baseline": base, "threshold": threshold, "ok": ok}
        if not ok:
            ok_all = False
    return {"pass": ok_all, "checks": checks}
