"""LLM 客户端测试：429/5xx/网络错误指数退避重试、4xx 不重试。"""
from __future__ import annotations

import io
import json
import urllib.error

import pytest

from engine.llm.client import OpenAICompatibleClient
from engine.llm.config import LLMConfig


def _client() -> OpenAICompatibleClient:
    return OpenAICompatibleClient(LLMConfig(
        base_url="https://example.invalid", api_key="k", model="m",
    ))


def _http_error(code: int) -> urllib.error.HTTPError:
    fp = io.BytesIO(b'{"error": "busy"}')
    return urllib.error.HTTPError("https://example.invalid/chat/completions",
                                  code, "err", {}, fp)


def _ok_response() -> bytes:
    payload = {
        "model": "m",
        "choices": [{"message": {"content": "你好"}}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
    }
    return json.dumps(payload).encode("utf-8")


class FakeResp:
    def __init__(self, data: bytes):
        self._data = data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self) -> bytes:
        return self._data


def test_retry_on_429_then_success(monkeypatch):
    """429 两次后成功：退避重试且最终返回内容。"""
    calls = {"n": 0}
    sleeps: list[float] = []

    def fake_open(req, timeout):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise _http_error(429)
        return FakeResp(_ok_response())

    monkeypatch.setattr("engine.llm.client.urllib.request.urlopen", fake_open)
    monkeypatch.setattr("engine.llm.client.time.sleep", lambda s: sleeps.append(s))
    resp = _client().chat([{"role": "user", "content": "hi"}])
    assert resp.content == "你好"
    assert calls["n"] == 3
    assert sleeps == [0.5, 1.0]  # 0.5 → 1.0 指数退避


def test_retry_on_503_and_network_error(monkeypatch):
    """503 + 网络错误后成功。"""
    calls = {"n": 0}
    monkeypatch.setattr("engine.llm.client.time.sleep", lambda s: None)

    def fake_open(req, timeout):
        calls["n"] += 1
        if calls["n"] == 1:
            raise _http_error(503)
        if calls["n"] == 2:
            raise urllib.error.URLError("connection reset")
        return FakeResp(_ok_response())

    monkeypatch.setattr("engine.llm.client.urllib.request.urlopen", fake_open)
    resp = _client().chat([{"role": "user", "content": "hi"}])
    assert resp.content == "你好"
    assert calls["n"] == 3


def test_no_retry_on_400(monkeypatch):
    """400 是请求本身问题：立即抛错不重试。"""
    calls = {"n": 0}
    monkeypatch.setattr("engine.llm.client.time.sleep", lambda s: None)

    def fake_open(req, timeout):
        calls["n"] += 1
        raise _http_error(400)

    monkeypatch.setattr("engine.llm.client.urllib.request.urlopen", fake_open)
    with pytest.raises(RuntimeError, match="LLM HTTP 400"):
        _client().chat([{"role": "user", "content": "hi"}])
    assert calls["n"] == 1


def test_retries_exhausted_raises(monkeypatch):
    """持续 429 重试耗尽后抛 RuntimeError。"""
    calls = {"n": 0}
    monkeypatch.setattr("engine.llm.client.time.sleep", lambda s: None)

    def fake_open(req, timeout):
        calls["n"] += 1
        raise _http_error(429)

    monkeypatch.setattr("engine.llm.client.urllib.request.urlopen", fake_open)
    with pytest.raises(RuntimeError, match="LLM HTTP 429"):
        _client().chat([{"role": "user", "content": "hi"}])
    assert calls["n"] == 4  # 1 次初始 + 3 次重试
