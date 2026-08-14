"""LoggedLLMClient：包装真实/ Mock LLM 客户端，自动产生 llm.request / llm.response 事件（完整 prompt/输出/token/延迟）。"""
from __future__ import annotations

import uuid
from typing import Any

from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType

from .client import LLMResponse


class LoggedLLMClient:
    """把每次 chat 调用记录为 llm.request / llm.response 事件（决策透明，§9）。"""

    def __init__(self, inner: Any, bus: EventBus, model: str = ""):
        self.inner = inner
        self.bus = bus
        self.model = model
        self.last_response: LLMResponse | None = None

    def chat(self, messages: list[dict[str, str]], **params: Any) -> LLMResponse:
        # 调用方可通过 _event_context 传入 tick/game_seconds/ts_game/agent_id 等归属字段
        context = params.pop("_event_context", None) or {}
        cid = uuid.uuid4().hex
        self.bus.emit(Event(
            type=EventType.LLM_REQUEST,
            correlation_id=cid,
            payload={"model": self.model, "messages": messages, "params": params},
            **context,
        ))
        resp = self.inner.chat(messages, **params)
        self.last_response = resp
        self.bus.emit(Event(
            type=EventType.LLM_RESPONSE,
            correlation_id=cid,
            payload={
                "model": resp.model,
                "content": resp.content,
                "prompt_tokens": resp.prompt_tokens,
                "completion_tokens": resp.completion_tokens,
                "total_tokens": resp.total_tokens,
                "latency_ms": resp.latency_ms,
            },
            **context,
        ))
        return resp
