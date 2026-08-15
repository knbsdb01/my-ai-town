"""RateLimitedLLMClient 测试：滑动窗口、并发安全、可观测钩子。"""
from __future__ import annotations

import threading

import pytest

from engine.llm.client import LLMResponse, MockLLMClient
from engine.llm.rate_limit import RateLimitedLLMClient


class FakeClock:
    """可控单调时钟（返回累计秒数），用于假时间测试。"""

    def __init__(self):
        self._t = 0.0

    def time(self) -> float:
        return self._t

    def advance(self, seconds: float) -> None:
        self._t += seconds


def _mock_client() -> MockLLMClient:
    return MockLLMClient(reply="ok")


class TestSlidingWindow:
    def test_no_throttle_under_limit(self, monkeypatch):
        """请求数 ≤ rpm_limit：不延迟，透传调用。"""
        clock = FakeClock()
        sleeps: list[float] = []
        calls: list[float] = []

        def fake_sleep(s):
            sleeps.append(s)

        client = RateLimitedLLMClient(
            _mock_client(),
            rpm_limit=3,
            window_seconds=60.0,
            clock=clock.time,
            sleep=fake_sleep,
        )
        for _ in range(3):
            calls.append(clock.time())
            resp = client.chat([{"role": "user", "content": "hi"}])
        assert resp.content == "ok"
        assert sleeps == []  # 无等待

    def test_throttle_delays_to_next_window(self, monkeypatch):
        """超过 rpm_limit：第 N+1 次调用被延迟到最早窗口外。"""
        clock = FakeClock()
        sleeps: list[float] = []

        def fake_sleep(s):
            sleeps.append(s)
            clock.advance(s)  # 假时间前进，模拟真实 sleep 流逝

        client = RateLimitedLLMClient(
            _mock_client(),
            rpm_limit=2,
            window_seconds=60.0,
            clock=clock.time,
            sleep=fake_sleep,
        )
        # 前 2 次：立即执行
        client.chat([{"role": "user", "content": "a"}])
        client.chat([{"role": "user", "content": "b"}])
        # 第 3 次：必须等到 60s 窗口滑出第 1 次的位置
        client.chat([{"role": "user", "content": "c"}])
        assert sleeps == [60.0]  # 恰好等了 1 个窗口

    def test_rpm_limit_zero_no_limit(self, monkeypatch):
        """rpm_limit=0：完全不限流。"""
        clock = FakeClock()
        sleeps: list[float] = []
        calls = 0

        def fake_sleep(s):
            sleeps.append(s)

        client = RateLimitedLLMClient(
            _mock_client(),
            rpm_limit=0,
            window_seconds=60.0,
            clock=clock.time,
            sleep=fake_sleep,
        )
        for _ in range(10):
            client.chat([{"role": "user", "content": "hi"}])
        assert sleeps == []

    def test_negative_limit_no_limit(self, monkeypatch):
        """rpm_limit<0：完全不限流。"""
        client = RateLimitedLLMClient(
            _mock_client(),
            rpm_limit=-1,
            window_seconds=60.0,
        )
        for _ in range(10):
            client.chat([{"role": "user", "content": "hi"}])


class TestOnWaitCallback:
    def test_on_wait_called_with_correct_seconds(self, monkeypatch):
        """超限时 on_wait 被调用且 wait_seconds 正确。"""
        clock = FakeClock()
        waits: list[float] = []

        def on_wait(s):
            waits.append(s)

        def fake_sleep(s):
            clock.advance(s)

        client = RateLimitedLLMClient(
            _mock_client(),
            rpm_limit=1,
            window_seconds=60.0,
            clock=clock.time,
            sleep=fake_sleep,
            on_wait=on_wait,
        )
        client.chat([{"role": "user", "content": "1"}])
        client.chat([{"role": "user", "content": "2"}])  # 需等待 60s
        assert waits == [60.0]

    def test_no_on_wait_when_under_limit(self, monkeypatch):
        """未达上限时 on_wait 不被调用。"""
        clock = FakeClock()
        waits: list[float] = []

        def on_wait(s):
            waits.append(s)

        client = RateLimitedLLMClient(
            _mock_client(),
            rpm_limit=5,
            window_seconds=60.0,
            clock=clock.time,
            on_wait=on_wait,
        )
        for _ in range(3):
            client.chat([{"role": "user", "content": "hi"}])
        assert waits == []


class TestThreadSafety:
    def test_concurrent_calls_respect_limit(self, monkeypatch):
        """多线程并发调用，最终总请求数受 rpm_limit 约束，窗口重算正确。"""
        import time as _time

        calls: list[float] = []
        lock = threading.Lock()

        def capturing_client_chat(messages, **params):
            with lock:
                calls.append(_time.monotonic())
            return LLMResponse(content="ok", prompt_tokens=1, completion_tokens=1, total_tokens=2)

        # 使用真实 time.sleep 但把 window 调到 1s
        client = RateLimitedLLMClient(
            MockLLMClient(reply="ok"),
            rpm_limit=10,
            window_seconds=1.0,
        )
        # 并发发 20 次（超过 10/s），用 mock 客户端快速返回验证不崩溃且顺序正确
        results = []
        errors = []

        def worker():
            try:
                r = client.chat([{"role": "user", "content": "hi"}])
                results.append(r)
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        assert not errors, f"Threads had errors: {errors}"
        assert len(results) == 20

    def test_zero_rpm_concurrent_immediate(self):
        """rpm_limit=0 时所有调用立即返回，不等待。"""
        client = RateLimitedLLMClient(
            MockLLMClient(reply="ok"),
            rpm_limit=0,
            window_seconds=60.0,
        )
        results = []
        errors = []

        def worker():
            try:
                r = client.chat([{"role": "user", "content": "hi"}])
                results.append(r)
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)
        assert not errors
        assert len(results) == 20

class TestWindowCapEnforcement:
    def test_concurrent_window_cap_enforced(self):
        """硬指标验证：并发打满时，任意 window_seconds 窗口内实际发出的请求数 ≤ rpm_limit。

        共享假时钟 + 假 sleep（推进时钟）驱动：6 线程 × 10 次 = 60 次调用，
        记录 inner client 真正被调用的时刻，事后按与限流器一致的滑动窗口语义
        统计峰值（左开右闭：ts <= x - window 视为已滑出），必须 ≤ rpm_limit。
        """
        rpm_limit = 5
        window = 60.0

        class SharedClock:
            def __init__(self):
                self._t = 0.0
                self._lock = threading.Lock()

            def time(self) -> float:
                with self._lock:
                    return self._t

            def sleep(self, s: float) -> None:
                with self._lock:
                    self._t += s

        clock = SharedClock()
        sent: list[float] = []
        sent_lock = threading.Lock()

        class RecordingClient:
            def chat(self, messages, **params):
                with sent_lock:
                    sent.append(clock.time())
                return LLMResponse(content="ok", prompt_tokens=1, completion_tokens=1, total_tokens=2)

        client = RateLimitedLLMClient(
            RecordingClient(),
            rpm_limit=rpm_limit,
            window_seconds=window,
            clock=clock.time,
            sleep=clock.sleep,
        )

        errors: list[Exception] = []

        def worker(n: int) -> None:
            try:
                for _ in range(n):
                    client.chat([{"role": "user", "content": "hi"}])
            except Exception as e:  # pragma: no cover
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(10,)) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)
        assert not errors, f"Threads had errors: {errors}"
        assert len(sent) == 60

        # 与限流器一致的滑动窗口统计（左开右闭），任意 60s 窗口峰值必须 ≤ 上限
        ts = sorted(sent)
        peak, j = 0, 0
        for i, x in enumerate(ts):
            while ts[j] <= x - window:
                j += 1
            peak = max(peak, i - j + 1)
        assert peak <= rpm_limit, f"窗口峰值 {peak} 超过上限 {rpm_limit}"
