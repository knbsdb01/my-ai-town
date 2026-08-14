"""事件数据模型：不可变事件，序列化为 JSONL 每行一个。

Q26：事件带 schema_version，支持跨版本解析/迁移；
tick/game_seconds 为数值权威（seek/排序/时间旅行），ts_game 仅作人类可读展示。
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any

SCHEMA_VERSION = 1


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass
class Event:
    """统一事件 schema。

    字段：
      schema_version  事件 schema 版本（Q26）
      seq             单调递增序号（写入端分配）
      ts_wall         墙钟时间（ISO8601 UTC）
      tick            游戏 tick（数值权威）
      game_seconds    游戏内已过秒数（数值权威）
      ts_game         人类可读游戏时间（仅展示，如 "Day 2 09:15:00"）
      type            事件类型（命名空间常量见 event_types）
      agent_id        关联 agent
      conversation_id 关联对话
      correlation_id  关联 id（把一次操作的多条事件串起来）
      severity        日志级别（仅消费端过滤，写入端 100% 落盘）
      payload         结构化载荷
    """

    type: str
    payload: dict[str, Any] = field(default_factory=dict)
    schema_version: int = SCHEMA_VERSION
    seq: int = 0
    ts_wall: str = field(default_factory=_utcnow_iso)
    tick: int = 0
    game_seconds: float = 0.0
    ts_game: str = ""
    agent_id: str | None = None
    conversation_id: str | None = None
    correlation_id: str | None = None
    severity: str = "info"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Event":
        version = d.get("schema_version")
        if version != SCHEMA_VERSION:
            raise ValueError(
                f"Unsupported schema_version: {version!r} (expected {SCHEMA_VERSION})"
            )
        # 只取已知字段，忽略未知字段（向前兼容旧日志）
        known = set(cls.__dataclass_fields__)
        filtered = {k: v for k, v in d.items() if k in known}
        return cls(**filtered)
