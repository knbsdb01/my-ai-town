"""OpenAI 兼容 LLM 客户端（DeepSeek，非思考模式）。"""
from __future__ import annotations

import json
import threading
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
        with self._open_with_backoff(req) as resp:
            data = json.loads(resp.read().decode("utf-8"))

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

    def _open_with_backoff(self, req: urllib.request.Request, max_retries: int = 3,
                           base_delay: float = 0.5) -> Any:
        """指数退避重试（照搬 ai-town retryWithBackoff 语义）。

        - 429 / 5xx：服务端过载/暂障 → 重试（0.5s → 1s → 2s，封顶 8s）；
        - 网络错误 / 超时（URLError/OSError）：同样重试；
        - 4xx（除 429）：请求本身有问题，立即失败不重试。
        最多 max_retries 次重试（共 max_retries+1 次尝试），重试耗尽抛 RuntimeError。
        """
        delay = base_delay
        for attempt in range(max_retries + 1):
            try:
                return urllib.request.urlopen(req, timeout=120)
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "replace")
                retryable = e.code in (429, 500, 502, 503, 504)
                if not retryable or attempt >= max_retries:
                    raise RuntimeError(f"LLM HTTP {e.code}: {detail}") from e
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                if attempt >= max_retries:
                    raise RuntimeError(f"LLM 网络错误（重试 {max_retries} 次后放弃）：{e}") from e
            time.sleep(delay)
            delay = min(delay * 2, 8.0)
        raise RuntimeError("LLM 重试耗尽")  # 理论上不可达（循环内必 raise）

    def embed(self, text: str) -> list[float]:
        # DeepSeek 无公开 embedding 端点；Phase 1 的 relevance 用词法回退，故此处不支持。
        raise NotImplementedError("embedding not available; use lexical relevance for Phase 1")



class AnthropicCompatibleClient:
    """Anthropic 协议聊天客户端（强制 x-api-key + anthropic-version 头）。"""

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
        }
        body.update(params)

        url = self.config.base_url.rstrip("/") + "/v1/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "x-api-key": self.config.api_key or "anything",
            "anthropic-version": "2023-06-01",
        }

        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        start = time.perf_counter()
        with self._open_with_backoff(req) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        latency = (time.perf_counter() - start) * 1000
        usage = data.get("usage") or {}
        content_parts = data.get("content") or []
        content = ""
        if content_parts and isinstance(content_parts, list):
            for part in content_parts:
                if isinstance(part, dict) and part.get("type") == "text":
                    content = part.get("text", "")
                    break
        return LLMResponse(
            content=content,
            model=data.get("model", self.config.model),
            prompt_tokens=usage.get("input_tokens", 0),
            completion_tokens=usage.get("output_tokens", 0),
            total_tokens=usage.get("input_tokens", 0) + usage.get("output_tokens", 0),
            latency_ms=latency,
            raw=data,
        )

    def _open_with_backoff(self, req: urllib.request.Request, max_retries: int = 3,
                           base_delay: float = 0.5) -> Any:
        """指数退避重试（与 OpenAICompatibleClient 相同语义：429/5xx/网络错误重试，4xx 立即失败）。"""
        delay = base_delay
        for attempt in range(max_retries + 1):
            try:
                return urllib.request.urlopen(req, timeout=120)
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "replace")
                retryable = e.code in (429, 500, 502, 503, 504)
                if not retryable or attempt >= max_retries:
                    raise RuntimeError(f"LLM HTTP {e.code}: {detail}") from e
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                if attempt >= max_retries:
                    raise RuntimeError(f"LLM 网络错误（重试 {max_retries} 次后放弃）：{e}") from e
            time.sleep(delay)
            delay = min(delay * 2, 8.0)
        raise RuntimeError("LLM 重试耗尽")

    def embed(self, text: str) -> list[float]:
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


class RotatingMockLLMClient:
    """轮换 Mock 客户端（serve --mock 演示用）：按调用顺序轮换返回预置回复。

    与 MockLLMClient 的区别：每次 chat() 返回 replies[i % len(replies)] 中的下一条，
    让 mock 模式下 agent 轮流产出多样化的结构化动作（idle/移动/去地点/说话），
    避免单一固定回复（如 "walk around the town"）被 parse_action 兜底成 speak 台词、
    再被反重复拦截成 idle，导致 mock 下 agent 几乎不动、演示观感差。
    chat() 用 threading.Lock + 计数器保证线程安全（serve 的 tick 决策是 agent 间并发的）。
    """

    def __init__(self, replies: list[str]):
        if not replies:
            raise ValueError("replies must be a non-empty list")
        self.replies = list(replies)
        self._lock = threading.Lock()
        self._index = 0
        self.calls: list[list[dict[str, str]]] = []

    def chat(self, messages: list[dict[str, str]], **params: Any) -> LLMResponse:
        with self._lock:
            reply = self.replies[self._index % len(self.replies)]
            self._index += 1
            self.calls.append(messages)
        return LLMResponse(
            content=reply,
            model="mock",
            prompt_tokens=sum(len(m.get("content", "")) for m in messages),
            completion_tokens=len(reply),
            total_tokens=sum(len(m.get("content", "")) for m in messages) + len(reply),
            latency_ms=0.0,
        )
