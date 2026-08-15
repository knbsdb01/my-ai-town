"""RateLimitedLLMClient：滑动窗口限流包装器（≤20 RPM），复用任意 LLMClient。"""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Callable

from .client import LLMClient, LLMResponse
from .config import LLMConfig


class RateLimitedLLMClient:
    """滑动窗口限流包装器。

     包装任意 LLMClient（OpenAI / Anthropic 均可），保证在一个滑动时间窗口
    内发出的请求不超过 rpm_limit；超限时**排队等待**到窗口腾出位置，不是拒绝。

    线程安全：decide 是 ThreadPoolExecutor 并发调用的，所有状态修改均受锁保护。
    时钟可注入（测试用假时间），on_wait 回调在每次因限流实际等待时被调用。
    """

    def __init__(
        self,
        inner: LLMClient,
        rpm_limit: int = 20,
        window_seconds: float = 60.0,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
        on_wait: Callable[[float], None] | None = None,
    ):
        self.inner = inner
        self.rpm_limit = rpm_limit
        self.window_seconds = window_seconds
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._on_wait = on_wait
        self._timestamps: deque[float] = deque()  # 当前窗口内的请求时刻（单调递增）
        self._lock = threading.Lock()

    def chat(self, messages: list[dict[str, str]], **params: Any) -> LLMResponse:
        if self.rpm_limit <= 0:
            return self.inner.chat(messages, **params)
        self._wait_for_slot()
        return self.inner.chat(messages, **params)

    def _wait_for_slot(self) -> None:
        """获取一个请求槽位；必要时阻塞直到窗口内请求数 < rpm_limit。

        算法（滑动窗口）：记录每次请求的时刻 timestamp，调用时先清除早于
        当前时刻 − window_seconds 的过期条目，再判断当前数量是否已达上限。
        若已达上限，令本次需等到最早那条过期的时刻 + window_seconds，
        sleep 差值后再重试清理。

        并发安全：整个检查+清理+注册当前请求受 self._lock 保护。
        """
        while True:
            with self._lock:
                now = self._clock()
                cutoff = now - self.window_seconds
                # 清除窗口之外的旧时刻
                while self._timestamps and self._timestamps[0] <= cutoff:
                    self._timestamps.popleft()
                if len(self._timestamps) < self.rpm_limit:
                    self._timestamps.append(now)
                    return  # 获得槽位
                # 已达上限：需要等待最早的请求滑出窗口
                earliest = self._timestamps[0]
                wait_until = earliest + self.window_seconds
                wait_seconds = wait_until - now
            # 在锁外面 sleep，避免阻塞其他线程的槽位检查
            if wait_seconds > 0:
                if self._on_wait is not None:
                    self._on_wait(wait_seconds)
                self._sleep(wait_seconds)
            # 循环回去重新清理并抢槽位

    def embed(self, text: str) -> list[float]:
        raise NotImplementedError("embedding not available; use lexical relevance for Phase 1")
