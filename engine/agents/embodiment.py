"""外部输入 agent：Player 与 AIEmbodiment 共用同一 ExternalInput 接口（Q18）。"""
from __future__ import annotations

from typing import Any, Callable


class ExternalInput:
    """统一外部输入通道：人类玩家与 AI 化身都通过它提交命令/输入进事件流。"""

    def __init__(self, source_id: str, kind: str, submit: Callable[[str, dict, str | None], None]):
        self.source_id = source_id
        self.kind = kind  # "player" | "ai"
        self._submit = submit  # (name, args, idempotency_key) -> None

    def command(self, name: str, args: dict[str, Any], idempotency_key: str | None = None) -> None:
        self._submit(name, args, idempotency_key)

    def speak(self, text: str) -> None:
        self.command(f"{self.kind}.speak", {"text": text, "source_id": self.source_id})

    def move(self, x: float, y: float) -> None:
        self.command(f"{self.kind}.move", {"x": x, "y": y, "source_id": self.source_id})


class Player:
    """人类玩家 = 访客角色（Q14）。"""

    def __init__(self, name: str, source_id: str, ext_input: ExternalInput):
        self.name = name
        self.source_id = source_id
        self.ext = ext_input

    def speak(self, text: str) -> None:
        self.ext.speak(text)

    def move(self, x: float, y: float) -> None:
        self.ext.move(x, y)


class AIEmbodiment:
    """AI 化身：接管居民或 spawn 访客（Q18）。与 Player 同构。"""

    def __init__(self, name: str, source_id: str, ext_input: ExternalInput):
        self.name = name
        self.source_id = source_id
        self.ext = ext_input

    def speak(self, text: str) -> None:
        self.ext.speak(text)

    def move(self, x: float, y: float) -> None:
        self.ext.move(x, y)
