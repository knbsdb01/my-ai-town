"""成本模型 v0：token 预算与超限降级（Q20 成本护栏）。"""
from __future__ import annotations


class TokenBudget:
    """按 tick / 总量限制 token 用量。超限后 can_call() 返回 False，调用方降级。"""

    def __init__(self, tick_limit: int | None = None, total_limit: int | None = None):
        self.tick_limit = tick_limit
        self.total_limit = total_limit
        self.tick_used = 0
        self.total_used = 0

    def reset_tick(self) -> None:
        self.tick_used = 0

    def record(self, tokens: int) -> None:
        self.tick_used += tokens
        self.total_used += tokens

    def can_call(self) -> bool:
        if self.tick_limit is not None and self.tick_used >= self.tick_limit:
            return False
        if self.total_limit is not None and self.total_used >= self.total_limit:
            return False
        return True

    @property
    def exhausted(self) -> bool:
        return not self.can_call()

    def to_dict(self) -> dict:
        return {
            "tick_limit": self.tick_limit,
            "total_limit": self.total_limit,
            "tick_used": self.tick_used,
            "total_used": self.total_used,
            "exhausted": self.exhausted,
        }
