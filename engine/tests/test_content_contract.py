"""内容契约测试：data/map.json 与 data/town.json 必须互相自洽且各自内部不变式成立。

任何内容改动破坏以下契约时，本文件立即变红，防止内容与逻辑之间发生漂移：

  1. map 与 town 声明的世界尺寸一致；
  2. 每个 agent 的 home/workplace（非空时）必须是地图上真实存在的建筑；
  3. 每个 agent 的坐标在世界边界内（in_bounds 半开区间 [0, width)）；
  4. agent 的 id 与 name 各自唯一；
  5. 任意两栋建筑矩形不重叠（允许恰好贴边）；
  6. decor / lamp 的位置在世界边界内。

本文件只读内容，不改源码、不改内容文件。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.core.map_content import load_map
from engine.core.world import World

ROOT = Path(__file__).resolve().parents[2]
MAP_PATH = ROOT / "data" / "map.json"
TOWN_PATH = ROOT / "data" / "town.json"


@pytest.fixture(scope="module")
def map_data():
    """经 load_map 加载并完成 schema / 边界 / 颜色校验后的地图内容。"""
    return load_map(str(MAP_PATH))


@pytest.fixture(scope="module")
def town_data():
    """直接解析 data/town.json 原始结构。"""
    with open(TOWN_PATH, encoding="utf-8") as f:
        return json.load(f)


def _world(map_data):
    return World(map_data["world"]["width"], map_data["world"]["height"])


def test_map_and_town_world_sizes_match(map_data, town_data):
    assert map_data["world"] == town_data["world"]


def test_agent_homes_and_workplaces_exist_in_map_buildings(map_data, town_data):
    building_ids = {b["id"] for b in map_data["buildings"]}
    for agent in town_data["agents"]:
        for field in ("home", "workplace"):
            target = agent.get(field, "")
            if target:  # 空字符串代表无家 / 无职业，允许
                assert target in building_ids, (
                    f"agent {agent['id']} 的 {field}={target!r} 不在地图建筑 id 集合中"
                )


def test_agent_positions_within_world_bounds(map_data, town_data):
    world = _world(map_data)
    for agent in town_data["agents"]:
        x, y = agent["x"], agent["y"]
        assert world.in_bounds(x, y), (
            f"agent {agent['id']} 位置 ({x}, {y}) 越界（世界 {world.width}x{world.height}）"
        )


def test_agent_ids_and_names_unique(town_data):
    agents = town_data["agents"]
    ids = [a["id"] for a in agents]
    names = [a["name"] for a in agents]
    assert len(ids) == len(set(ids)), f"agent id 重复：{ids}"
    assert len(names) == len(set(names)), f"agent name 重复：{names}"


def test_buildings_do_not_overlap(map_data):
    buildings = map_data["buildings"]
    for i in range(len(buildings)):
        for j in range(i + 1, len(buildings)):
            a, b = buildings[i], buildings[j]
            ax, ay, aw, ah = a["rect"]
            bx, by, bw, bh = b["rect"]
            # 严格小于：面积相交 > 0 才算重叠，恰好贴边（面积相交 == 0）允许。
            overlaps = (
                ax < bx + bw and bx < ax + aw
                and ay < by + bh and by < ay + ah
            )
            assert not overlaps, f"建筑 {a['id']} 与 {b['id']} 矩形重叠"


def test_decor_and_lamps_within_bounds(map_data):
    world = _world(map_data)
    for lamp in map_data["lamps"]:
        x, y = lamp["pos"]
        assert world.in_bounds(x, y), (
            f"lamp {lamp['id']} 位置 ({x}, {y}) 越界（世界 {world.width}x{world.height}）"
        )
    for item in map_data["decor"]:
        x, y = item["pos"]
        assert world.in_bounds(x, y), (
            f"decor {item['kind']} 位置 ({x}, {y}) 越界（世界 {world.width}x{world.height}）"
        )
