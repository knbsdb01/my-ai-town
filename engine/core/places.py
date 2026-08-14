"""地点：map 布景建筑的逻辑坐标（rect 中心），供睡觉/移动目标使用。"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Place:
    id: str
    name: str
    x: float
    y: float


def load_places(map_content: dict) -> dict[str, Place]:
    """从 map_content 提取逻辑地点：buildings（rect 中心）+ plaza（若有，接成真实地点）。

    rect 格式为 [x, y, w, h]（本项目 map.json 约定），中心 = (x + w/2, y + h/2)。
    plaza 曾是死地点（只在布景里画出来、逻辑层无对应 Place），这里补接线：
    有广场时注册 Place("plaza", "广场")，供休息/闲逛/移动目标使用。
    """
    places = {}
    for b in map_content.get("buildings", []):
        r = b.get("rect") or []
        if len(r) == 4:
            places[b["id"]] = Place(id=b["id"], name=b.get("name", b["id"]),
                                    x=r[0] + r[2] / 2, y=r[1] + r[3] / 2)
    plaza = map_content.get("plaza")
    if isinstance(plaza, dict):
        r = plaza.get("rect") or []
        if len(r) == 4:
            places["plaza"] = Place(id="plaza", name="广场",
                                    x=r[0] + r[2] / 2, y=r[1] + r[3] / 2)
    return places
