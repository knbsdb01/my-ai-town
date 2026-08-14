"""地图 authoring 内容（Phase 6 内容层的布景部分）：加载/校验 data/map.json。

地图是纯布景内容：引擎只负责加载、校验并经 HTTP（GET /map）提供给前端渲染，
不参与模拟逻辑（无碰撞 / 无路径 / 不影响感知），保证核心玩法与可观测能力不变。

约定（data/map.json）：
  schema_version 1；坐标单位与世界网格一致（1 格 = 1 世界单位）。
  字段：
    world      {"width": int, "height": int}      地图声明的世界尺寸
    palette    可选配色覆盖（#RRGGBB 字符串）
    roads      [{"rect": [x, y, w, h], "kind"?: str}]
    plaza      {"rect": [x, y, w, h]} | null（网格对齐铺装；旧式 center/radius 自动换算）
    farms      [{"rect": [x, y, w, h]}]（农田，前端画耕地+作物+栅栏）
    ponds      [{"center": [x, y], "radius": float}]
    buildings  [{"id", "name"?, "rect", "roof"?, "wall"?, "sign"?,
                 "style"?: gable|flat|shop, "door"?: s|n, "chimney"?: bool,
                 "balcony"?: bool, "path"?: bool}]
    lamps      [{"id", "pos": [x, y]}]
    decor      [{"kind": "tree|flower|well|bench|fountain", "pos": [x, y]}]

行为：
  - 文件缺失 / None → 回退空地图（world 尺寸取调用方期望值）
  - 解析失败 / schema 不符 / 数值越界 / id 重复 / 非法颜色等 → ValueError（中文信息），
    与 town.json 内容加载的严格约定一致
"""
from __future__ import annotations

import json
import os
import re
from typing import Any

MAP_SCHEMA_VERSION = 1

DEFAULT_PALETTE: dict[str, str] = {
    "grass": "#7cae6a",
    "grass_alt": "#74a561",
    "road": "#d9c9a3",
    "road_edge": "#c5b289",
    "plaza": "#e8d9b2",
    "plaza_edge": "#d3c296",
    "water": "#7fb8d9",
    "water_edge": "#5f9cc4",
}

DECOR_KINDS = {"tree", "flower", "well", "bench", "fountain"}
BUILDING_STYLES = {"gable", "flat", "shop"}
DOOR_SIDES = {"s", "n"}

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _fallback(width: int, height: int) -> dict[str, Any]:
    return {
        "schema_version": MAP_SCHEMA_VERSION,
        "world": {"width": width, "height": height},
        "palette": dict(DEFAULT_PALETTE),
        "roads": [],
        "plaza": None,
        "farms": [],
        "ponds": [],
        "buildings": [],
        "lamps": [],
        "decor": [],
    }


def _num_list(value: Any, name: str, n: int) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != n:
        raise ValueError(f"地图字段 {name} 必须是 {n} 个数字的数组：{value!r}")
    out: list[float] = []
    for x in value:
        if isinstance(x, bool) or not isinstance(x, (int, float)):
            raise ValueError(f"地图字段 {name} 的元素必须都是数字：{value!r}")
        out.append(float(x))
    return out


def _rect(value: Any, mw: int, mh: int) -> list[float]:
    x, y, w, h = _num_list(value, "rect", 4)
    if w <= 0 or h <= 0:
        raise ValueError(f"地图 rect 宽高必须 > 0：{value!r}")
    if x < 0 or y < 0 or x + w > mw or y + h > mh:
        raise ValueError(f"地图 rect 越界：{value!r}（地图世界 {mw}x{mh}）")
    return [x, y, w, h]


def _pos(value: Any, mw: int, mh: int) -> list[float]:
    x, y = _num_list(value, "pos", 2)
    if x < 0 or y < 0 or x > mw or y > mh:
        raise ValueError(f"地图 pos 越界：{value!r}（地图世界 {mw}x{mh}）")
    return [x, y]


def _plaza(value: Any, mw: int, mh: int) -> dict[str, Any]:
    """plaza 规范化为矩形 {rect:[x,y,w,h]}。

    支持两种写法：{"rect": [...]}（推荐，网格对齐无锯齿边）或旧式
    {"center": [...], "radius": r}（自动换算成内接正方形，保持向后兼容）。
    """
    if not isinstance(value, dict):
        raise ValueError(f"地图字段 plaza 必须是对象：{value!r}")
    if "rect" in value:
        return {"rect": _rect(value.get("rect"), mw, mh)}
    center = _pos(value.get("center"), mw, mh)
    radius = value.get("radius")
    if isinstance(radius, bool) or not isinstance(radius, (int, float)) or radius <= 0:
        raise ValueError(f"地图字段 plaza.radius 必须为正数：{radius!r}")
    r = float(radius)
    return {"rect": [center[0] - r, center[1] - r, r * 2, r * 2]}


def _center_radius(value: Any, field: str, mw: int, mh: int) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"地图字段 {field} 必须是对象：{value!r}")
    center = _pos(value.get("center"), mw, mh)
    radius = value.get("radius")
    if isinstance(radius, bool) or not isinstance(radius, (int, float)) or radius <= 0:
        raise ValueError(f"地图字段 {field}.radius 必须为正数：{radius!r}")
    return {"center": center, "radius": float(radius)}


def _hex_or(value: Any, field: str, default: str) -> str:
    if value is None:
        return default
    if not isinstance(value, str) or not _HEX_RE.match(value):
        raise ValueError(f"地图字段 {field} 必须是 #RRGGBB 颜色：{value!r}")
    return value


def load_map(path: str | None, width: int = 20, height: int = 20) -> dict[str, Any]:
    """加载地图文件并返回规范化 dict；文件缺失时回退空地图（不抛错）。

    解析/结构/数值错误一律抛 ValueError（中文信息），与 town.json 内容加载约定一致。
    """
    if not path or not os.path.isfile(path):
        return _fallback(width, height)

    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        raise ValueError(f"地图文件 JSON 解析失败：{path}（{e}）") from e
    except OSError as e:
        raise ValueError(f"无法读取地图文件：{path}（{e}）") from e

    if not isinstance(data, dict):
        raise ValueError(f"地图文件顶层必须是 JSON 对象：{path}")
    if data.get("schema_version") != MAP_SCHEMA_VERSION:
        raise ValueError(
            f"地图文件 schema_version 不支持：{data.get('schema_version')!r} "
            f"（期望 {MAP_SCHEMA_VERSION}）：{path}"
        )

    world_cfg = data.get("world")
    if not isinstance(world_cfg, dict):
        raise ValueError(f"地图文件缺 world 对象：{path}")
    try:
        mw = int(world_cfg.get("width", width))
        mh = int(world_cfg.get("height", height))
    except (TypeError, ValueError) as e:
        raise ValueError(f"地图 world 尺寸非法：{world_cfg!r}（{e}）") from e
    if mw <= 0 or mh <= 0:
        raise ValueError(f"地图 world 尺寸必须为正：{mw}x{mh}")

    palette = dict(DEFAULT_PALETTE)
    raw_palette = data.get("palette")
    if raw_palette is not None:
        if not isinstance(raw_palette, dict):
            raise ValueError(f"地图 palette 必须是对象：{raw_palette!r}")
        for k, v in raw_palette.items():
            if not isinstance(v, str) or not _HEX_RE.match(v):
                raise ValueError(f"地图 palette.{k} 必须是 #RRGGBB 颜色：{v!r}")
            palette[str(k)] = v

    try:
        roads = [
            {"rect": _rect(r.get("rect"), mw, mh), "kind": r.get("kind") or "main"}
            for r in data.get("roads", [])
        ]

        plaza_raw = data.get("plaza")
        plaza = _plaza(plaza_raw, mw, mh) if plaza_raw is not None else None

        farms = [
            {"rect": _rect(f.get("rect"), mw, mh)}
            for f in data.get("farms", [])
        ]

        ponds = [
            _center_radius(p, "ponds", mw, mh)
            for p in data.get("ponds", [])
        ]

        buildings: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for b in data.get("buildings", []):
            if not isinstance(b, dict):
                raise ValueError(f"地图 building 必须是对象：{b!r}")
            bid = b.get("id")
            if not isinstance(bid, str) or not bid.strip():
                raise ValueError(f"地图 building 缺 id：{b!r}")
            if bid in seen_ids:
                raise ValueError(f"地图 building id 重复：{bid!r}")
            seen_ids.add(bid)
            style = b.get("style") or "gable"
            if style not in BUILDING_STYLES:
                raise ValueError(
                    f"地图 building {bid} 的 style 不支持：{style!r}"
                    f"（可选 {sorted(BUILDING_STYLES)}）"
                )
            door = b.get("door") or "s"
            if door not in DOOR_SIDES:
                raise ValueError(
                    f"地图 building {bid} 的 door 不支持：{door!r}（可选 {sorted(DOOR_SIDES)}）"
                )
            chimney_raw = b.get("chimney")
            if chimney_raw is not None and not isinstance(chimney_raw, bool):
                raise ValueError(f"地图 building {bid} 的 chimney 必须是布尔：{chimney_raw!r}")
            if not isinstance(b.get("balcony", False), bool):
                raise ValueError(f"地图 building {bid} 的 balcony 必须是布尔：{b.get('balcony')!r}")
            if b.get("path") is not None and not isinstance(b.get("path"), bool):
                raise ValueError(f"地图 building {bid} 的 path 必须是布尔：{b.get('path')!r}")
            buildings.append({
                "id": bid,
                "name": b.get("name") if isinstance(b.get("name"), str) and b["name"].strip() else bid,
                "rect": _rect(b.get("rect"), mw, mh),
                "roof": _hex_or(b.get("roof"), f"buildings.{bid}.roof", "#c96a4a"),
                "wall": _hex_or(b.get("wall"), f"buildings.{bid}.wall", "#f4e3c1"),
                "sign": b.get("sign") if isinstance(b.get("sign"), str) else None,
                "style": style,
                "door": door,
                "chimney": chimney_raw,
                "balcony": bool(b.get("balcony", False)),
                "path": True if b.get("path") is None else bool(b.get("path")),
            })

        lamps: list[dict[str, Any]] = []
        seen_lamps: set[str] = set()
        for lp in data.get("lamps", []):
            if not isinstance(lp, dict):
                raise ValueError(f"地图 lamp 必须是对象：{lp!r}")
            lid = lp.get("id")
            if not isinstance(lid, str) or not lid.strip():
                raise ValueError(f"地图 lamp 缺 id：{lp!r}")
            if lid in seen_lamps:
                raise ValueError(f"地图 lamp id 重复：{lid!r}")
            seen_lamps.add(lid)
            lamps.append({"id": lid, "pos": _pos(lp.get("pos"), mw, mh)})

        decor: list[dict[str, Any]] = []
        for d in data.get("decor", []):
            if not isinstance(d, dict):
                raise ValueError(f"地图 decor 必须是对象：{d!r}")
            kind = d.get("kind")
            if kind not in DECOR_KINDS:
                raise ValueError(
                    f"地图 decor.kind 不支持：{kind!r}（可选 {sorted(DECOR_KINDS)}）"
                )
            decor.append({"kind": kind, "pos": _pos(d.get("pos"), mw, mh)})
    except (KeyError, TypeError) as e:
        raise ValueError(f"地图文件字段非法：{path}（{e}）") from e

    return {
        "schema_version": MAP_SCHEMA_VERSION,
        "world": {"width": mw, "height": mh},
        "palette": palette,
        "roads": roads,
        "plaza": plaza,
        "farms": farms,
        "ponds": ponds,
        "buildings": buildings,
        "lamps": lamps,
        "decor": decor,
    }
