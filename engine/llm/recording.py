"""审计回放：RecordingClient 记录响应，ReplayClient 按 prompt hash 回放（Q25）。

注意（Q25 语义边界）：ReplayClient 只在「同参数」下命中（prompt hash 一致）——
改参数会改变 prompt → hash 无法命中 → 不能做「确定性重放」，优化对照须用平行评估。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from .client import LLMResponse


def prompt_hash(messages: list[dict[str, str]], params: dict[str, Any]) -> str:
    payload = json.dumps({"messages": messages, "params": params}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class RecordingClient:
    """包装真实客户端，把 prompt hash -> 响应记录到内存（供回放/审计）。"""

    def __init__(self, inner: Any):
        self.inner = inner
        self.records: dict[str, LLMResponse] = {}

    def chat(self, messages: list[dict[str, str]], **params: Any) -> LLMResponse:
        h = prompt_hash(messages, {k: v for k, v in params.items() if k != "_event_context"})
        resp = self.inner.chat(messages, **params)
        self.records[h] = resp
        return resp


class ReplayClient:
    """同参数离线复现：按 prompt hash 回放已记录响应；未命中即抛错（不可确定性重放）。"""

    def __init__(self, records: dict[str, LLMResponse]):
        self.records = records

    def chat(self, messages: list[dict[str, str]], **params: Any) -> LLMResponse:
        h = prompt_hash(messages, {k: v for k, v in params.items() if k != "_event_context"})
        if h not in self.records:
            raise KeyError("prompt hash not recorded; deterministic replay not possible (Q25)")
        return self.records[h]
