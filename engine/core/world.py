"""最小空间模型：坐标 / 区域 / 邻近查询（具体地图内容 Phase 6 填，引擎不动）。"""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Position:
    x: float
    y: float

    def distance(self, other: "Position") -> float:
        return math.hypot(self.x - other.x, self.y - other.y)


class World:
    """grid 世界：宽高 + 实体位置 + 邻近查询。"""

    def __init__(self, width: int, height: int):
        if width <= 0 or height <= 0:
            raise ValueError("width/height must be > 0")
        self.width = width
        self.height = height
        self._entities: dict[str, Position] = {}

    def in_bounds(self, x: float, y: float) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def add_entity(self, entity_id: str, x: float, y: float) -> None:
        if entity_id in self._entities:
            raise ValueError(f"entity {entity_id} already exists")
        if not self.in_bounds(x, y):
            raise ValueError(f"position ({x}, {y}) out of bounds")
        self._entities[entity_id] = Position(x, y)

    def move_entity(self, entity_id: str, x: float, y: float) -> None:
        if entity_id not in self._entities:
            raise KeyError(entity_id)
        if not self.in_bounds(x, y):
            raise ValueError(f"position ({x}, {y}) out of bounds")
        self._entities[entity_id] = Position(x, y)

    def remove_entity(self, entity_id: str) -> None:
        del self._entities[entity_id]

    def contains(self, entity_id: str) -> bool:
        return entity_id in self._entities

    def position(self, entity_id: str) -> Position:
        return self._entities[entity_id]

    def neighbors(self, x: float, y: float, radius: float) -> list[tuple[str, Position, float]]:
        """返回半径 radius 内的实体 (id, 位置, 距离)，按距离升序。"""
        origin = Position(x, y)
        result: list[tuple[str, Position, float]] = []
        for eid, pos in self._entities.items():
            d = origin.distance(pos)
            if d <= radius:
                result.append((eid, pos, d))
        result.sort(key=lambda t: t[2])
        return result

    def __len__(self) -> int:
        return len(self._entities)
