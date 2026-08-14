"""OpenAI 兼容 LLM 客户端（DeepSeek，非思考模式）。"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Protocol

from .config import LLMConfig


@dataclass
class LLMResponse:
    content: str
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    latency_ms: float = 0.0
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "content": self.content,
            "model": self.model,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "latency_ms": self.latency_ms,
        }


class LLMClient(Protocol):
    def chat(self, messages: list[dict[str, str]], **params: Any) -> LLMResponse: ...


class OpenAICompatibleClient:
    """OpenAI 协议聊天客户端（可配 DeepSeek 等）。非思考模式默认开启（Q16）。"""

    def __init__(self, config: LLMConfig):
        self.config = config

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 256,
        temperature: float = 0.7,
        **params: Any,
    ) -> LLMResponse:
        body: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        if self.config.thinking_disabled:
            body["thinking"] = {"type": "disabled"}  # 非思考模式
        body.update(params)

        url = self.config.base_url + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = "Bearer " + self.config.api_key

        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        start = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")
            raise RuntimeError(f"LLM HTTP {e.code}: {detail}") from e

        latency = (time.perf_counter() - start) * 1000
        usage = data.get("usage") or {}
        content = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        return LLMResponse(
            content=content,
            model=data.get("model", self.config.model),
            prompt_tokens=usage.get("prompt_tokens", 0),
            completion_tokens=usage.get("completion_tokens", 0),
            total_tokens=usage.get("total_tokens", 0),
            latency_ms=latency,
            raw=data,
        )

    def embed(self, text: str) -> list[float]:
        # DeepSeek 无公开 embedding 端点；Phase 1 的 relevance 用词法回退，故此处不支持。
        raise NotImplementedError("embedding not available; use lexical relevance for Phase 1")


class MockLLMClient:
    """确定性 Mock 客户端（测试/离线用）：返回固定动作文本。"""

    def __init__(self, reply: str = "wander"):
        self.reply = reply
        self.calls: list[list[dict[str, str]]] = []

    def chat(self, messages: list[dict[str, str]], **params: Any) -> LLMResponse:
        self.calls.append(messages)
        return LLMResponse(
            content=self.reply,
            model="mock",
            prompt_tokens=sum(len(m.get("content", "")) for m in messages),
            completion_tokens=len(self.reply),
            total_tokens=sum(len(m.get("content", "")) for m in messages) + len(self.reply),
            latency_ms=0.0,
        )
