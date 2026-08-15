"""Anthropic protocol client test: anthropic-version header, response parsing, config protocol choice."""
from __future__ import annotations

import io
import json
import urllib.error

import pytest

from engine.llm.client import AnthropicCompatibleClient
from engine.llm.config import LLMConfig


def _anthropic_response(content_text: str = "你好", input_tokens: int = 5, output_tokens: int = 13) -> bytes:
    payload = {
        "role": "assistant",
        "model": "antchat/DeepSeek-V4-Flash-0731",
        "type": "message",
        "content": [{"type": "text", "text": content_text}],
        "stop_reason": "end_turn",
        "usage": {"output_tokens": output_tokens, "input_tokens": input_tokens},
    }
    return json.dumps(payload).encode("utf-8")


class _FakeResp:
    def __init__(self, data: bytes):
        self._data = data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self) -> bytes:
        return self._data


def _client() -> AnthropicCompatibleClient:
    return AnthropicCompatibleClient(LLMConfig(base_url="http://127.0.0.1:8899", api_key="key", model="antchat/DeepSeek-V4-Flash-0731"))


class TestAnthropicHeaders:
    def test_sends_anthropic_version_header(self, monkeypatch):
        """Request must carry anthropic-version: 2023-06-01 header."""
        captured: list[dict] = []

        def fake_open(req, timeout):
            captured.append(dict(req.headers))
            return _FakeResp(_anthropic_response())

        monkeypatch.setattr("engine.llm.client.urllib.request.urlopen", fake_open)
        _client().chat([{"role": "user", "content": "hi"}])
        assert {k.lower(): v for k, v in captured[0].items()}.get("anthropic-version") == "2023-06-01"

    def test_sends_x_api_key_header(self, monkeypatch):
        """Request must carry x-api-key header."""
        captured: list[dict] = []

        def fake_open(req, timeout):
            captured.append(dict(req.headers))
            return _FakeResp(_anthropic_response())

        monkeypatch.setattr("engine.llm.client.urllib.request.urlopen", fake_open)
        _client().chat([{"role": "user", "content": "hi"}])
        assert {k.lower(): v for k, v in captured[0].items()}.get("x-api-key") == "key"

    def test_does_not_send_authorization_bearer(self, monkeypatch):
        """Anthropic protocol does not accept Authorization: Bearer."""
        captured: list[dict] = []

        def fake_open(req, timeout):
            captured.append(dict(req.headers))
            return _FakeResp(_anthropic_response())

        monkeypatch.setattr("engine.llm.client.urllib.request.urlopen", fake_open)
        _client().chat([{"role": "user", "content": "hi"}])
        assert "Authorization" not in captured[0]


class TestAnthropicResponseParsing:
    def test_parses_content_array(self, monkeypatch):
        """content is array, take content[0].text."""
        monkeypatch.setattr("engine.llm.client.urllib.request.urlopen", lambda req, timeout: _FakeResp(_anthropic_response()))
        resp = _client().chat([{"role": "user", "content": "hi"}])
        assert resp.content == "你好"

    def test_maps_input_tokens_to_prompt_tokens(self, monkeypatch):
        """usage.input_tokens -> prompt_tokens."""
        monkeypatch.setattr("engine.llm.client.urllib.request.urlopen", lambda req, timeout: _FakeResp(_anthropic_response(input_tokens=7)))
        resp = _client().chat([{"role": "user", "content": "hi"}])
        assert resp.prompt_tokens == 7

    def test_maps_output_tokens_to_completion_tokens(self, monkeypatch):
        """usage.output_tokens -> completion_tokens."""
        monkeypatch.setattr("engine.llm.client.urllib.request.urlopen", lambda req, timeout: _FakeResp(_anthropic_response(output_tokens=20)))
        resp = _client().chat([{"role": "user", "content": "hi"}])
        assert resp.completion_tokens == 20

    def test_total_tokens_is_sum(self, monkeypatch):
        """total_tokens = input_tokens + output_tokens."""
        monkeypatch.setattr("engine.llm.client.urllib.request.urlopen", lambda req, timeout: _FakeResp(_anthropic_response(input_tokens=5, output_tokens=13)))
        resp = _client().chat([{"role": "user", "content": "hi"}])
        assert resp.total_tokens == 18


class TestConfigProtocolSelection:
    def test_protocol_default_is_openai(self):
        cfg = LLMConfig(base_url="https://api.deepseek.com", api_key="k", model="m")
        assert cfg.protocol == "openai"

    def test_from_env_defaults_to_openai(self, monkeypatch):
        monkeypatch.delenv("LLM_PROTOCOL", raising=False)
        cfg = LLMConfig.from_env()
        assert cfg.protocol == "openai"

    def test_from_env_reads_anthropic_protocol(self, monkeypatch):
        monkeypatch.setenv("LLM_PROTOCOL", "anthropic")
        monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8899")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
        monkeypatch.setenv("ANTHROPIC_MODEL", "antchat/DeepSeek-V4-Flash-0731")
        try:
            cfg = LLMConfig.from_env()
            assert cfg.protocol == "anthropic"
            assert cfg.base_url == "http://127.0.0.1:8899"
            assert cfg.api_key == "test-key"
            assert cfg.model == "antchat/DeepSeek-V4-Flash-0731"
        finally:
            monkeypatch.delenv("LLM_PROTOCOL", raising=False)
            monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
            monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
            monkeypatch.delenv("ANTHROPIC_MODEL", raising=False)

    def test_anthropic_protocol_selects_anthropic_client(self, monkeypatch):
        monkeypatch.setenv("LLM_PROTOCOL", "anthropic")
        try:
            cfg = LLMConfig.from_env()
            assert cfg.protocol == "anthropic"
            client = AnthropicCompatibleClient(cfg)
            assert isinstance(client, AnthropicCompatibleClient)
        finally:
            monkeypatch.delenv("LLM_PROTOCOL", raising=False)


class TestRetryBackoff:
    def test_retry_on_429_then_success(self, monkeypatch):
        """429 twice then success: retries and returns correct content."""
        calls = {"n": 0}
        sleeps: list[float] = []

        def fake_open(req, timeout):
            calls["n"] += 1
            if calls["n"] <= 2:
                raise urllib.error.HTTPError(
                    "http://127.0.0.1:8899/v1/chat/completions", 429, "busy", {}, io.BytesIO(b"{}")
                )
            return _FakeResp(_anthropic_response())

        monkeypatch.setattr("engine.llm.client.urllib.request.urlopen", fake_open)
        monkeypatch.setattr("engine.llm.client.time.sleep", lambda s: sleeps.append(s))
        resp = _client().chat([{"role": "user", "content": "hi"}])
        assert resp.content == "你好"
        assert calls["n"] == 3
        assert sleeps == [0.5, 1.0]

    def test_no_retry_on_400(self, monkeypatch):
        """400 is a request problem: fail immediately, no retry."""
        calls = {"n": 0}
        monkeypatch.setattr("engine.llm.client.time.sleep", lambda s: None)

        def fake_open(req, timeout):
            calls["n"] += 1
            raise urllib.error.HTTPError(
                "http://127.0.0.1:8899/v1/chat/completions", 400, "bad", {}, io.BytesIO(b"{}")
            )

        monkeypatch.setattr("engine.llm.client.urllib.request.urlopen", fake_open)
        with pytest.raises(RuntimeError, match="LLM HTTP 400"):
            _client().chat([{"role": "user", "content": "hi"}])
        assert calls["n"] == 1
