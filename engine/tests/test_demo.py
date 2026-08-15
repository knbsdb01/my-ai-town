"""Phase 6 内容 authoring：build_demo_world 的 content_path JSON 加载。"""
import json
from pathlib import Path

import pytest

from engine.agents.demo import PERSONAS, SEED_MEMORIES, build_demo_world

ROOT = Path(__file__).resolve().parents[2]
TOWN_JSON = ROOT / "data" / "town.json"


def _load_town():
    with open(TOWN_JSON, encoding="utf-8") as f:
        return json.load(f)


def test_content_path_loads_agents_and_memories_from_json():
    data = _load_town()
    world, agents = build_demo_world(content_path=str(TOWN_JSON))

    # world 尺寸来自 JSON（数据驱动，跟随 data/town.json 的 world 字段）
    assert world.width == data["world"]["width"]
    assert world.height == data["world"]["height"]

    # agent 数 / 名字 / 身份与 JSON 一致
    expected = data["agents"]
    assert len(agents) == len(expected)
    assert [a.agent_id for a in agents] == [e["id"] for e in expected]
    assert [a.name for a in agents] == [e["name"] for e in expected]
    assert [a.identity for a in agents] == [e["identity"] for e in expected]
    assert [a.plan for a in agents] == [e["plan"] for e in expected]

    # 坐标在世界范围内且彼此不重叠
    positions = [(a.x, a.y) for a in agents]
    assert all(0 <= x < world.width and 0 <= y < world.height for x, y in positions)
    assert len(set(positions)) == len(positions)

    # seed_memories 与 JSON 一致（description / importance）
    for a, e in zip(agents, expected):
        mems = [(m.description, m.importance) for m in a.memory.memories]
        assert mems == [(sm["description"], sm["importance"]) for sm in e["seed_memories"]]


def test_cli_serve_content_loads_town_json():
    """serve 命令带 --content（默认 data/town.json）后能加载 town.json。"""
    from engine.cli.main import build_parser

    args = build_parser().parse_args(["serve"])
    assert args.content == "data/town.json"

    world, agents = build_demo_world(content_path=str(ROOT / args.content))
    data = _load_town()
    assert [a.agent_id for a in agents] == [e["id"] for e in data["agents"]]
    assert world.width == data["world"]["width"]
    assert world.height == data["world"]["height"]


def test_without_content_path_matches_builtin_default():
    world, agents = build_demo_world()

    assert world.width == 20 and world.height == 20
    assert len(agents) == 5
    assert [a.agent_id for a in agents] == [p["id"] for p in PERSONAS]
    assert [a.name for a in agents] == [p["name"] for p in PERSONAS]
    assert [a.identity for a in agents] == [p["identity"] for p in PERSONAS]

    for a in agents:
        mems = [(m.description, m.importance) for m in a.memory.memories]
        assert mems == SEED_MEMORIES[a.agent_id]


def test_missing_content_path_falls_back_to_builtin():
    """content_path 指向不存在的文件时回退内置人设，与默认一致。"""
    world, agents = build_demo_world(content_path=str(ROOT / "data" / "does_not_exist.json"))
    assert [a.agent_id for a in agents] == [p["id"] for p in PERSONAS]

def test_town_json_has_five_agents_with_memories_and_valid_coords():
    """data/town.json 结构完整性：5 个 agent、seed_memories 非空、坐标在世界范围内且不重叠。"""
    data = _load_town()
    agents = data["agents"]
    w, h = data["world"]["width"], data["world"]["height"]
    assert w > 0 and h > 0

    assert len(agents) == 5
    ids = [e["id"] for e in agents]
    assert len(set(ids)) == len(ids), "agent id 必须唯一"

    positions = [(e["x"], e["y"]) for e in agents]
    for e in agents:
        # seed_memories 非空，且每条 description 非空、importance 为数值
        sms = e["seed_memories"]
        assert sms, f"{e['id']} 的 seed_memories 为空"
        for sm in sms:
            assert sm["description"].strip(), f"{e['id']} 存在空 description"
            assert isinstance(sm["importance"], (int, float))
        # 坐标在世界范围内
        assert 0 <= e["x"] < w and 0 <= e["y"] < h, f"{e['id']} 坐标越界"
    # 坐标彼此不重叠
    assert len(set(positions)) == len(positions), "agent 坐标重叠"


def test_content_path_broken_json_raises_not_silent(tmp_path):
    """损坏 JSON → 抛 ValueError（json.JSONDecodeError 是其子类），不静默回退/崩溃。"""
    bad = tmp_path / "bad.json"
    bad.write_text("{ this is not json ", encoding="utf-8")
    with pytest.raises(ValueError):
        build_demo_world(content_path=str(bad))


def test_content_path_missing_required_field_raises(tmp_path):
    """缺必需字段（x/y）→ 抛 ValueError（清晰中文信息），不裸抛 KeyError。"""
    bad = tmp_path / "missing_xy.json"
    bad.write_text(json.dumps({
        "world": {"width": 20, "height": 20},
        "agents": [{"id": "a", "name": "A", "identity": "i", "plan": "p"}],
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="缺必需字段"):
        build_demo_world(content_path=str(bad))


def test_content_path_directory_raises_not_silent(tmp_path):
    """content_path 指向目录 → 抛 ValueError（清晰中文信息），不静默回退、不裸抛 OSError。"""
    with pytest.raises(ValueError, match="目录"):
        build_demo_world(content_path=str(tmp_path))


def test_content_path_empty_agents_raises_value_error(tmp_path):
    """空 agents 数组 → 抛 ValueError（清晰中文信息），不静默返回空世界。"""
    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"world": {"width": 20, "height": 20}, "agents": []}),
                     encoding="utf-8")
    with pytest.raises(ValueError, match="agents 为空"):
        build_demo_world(content_path=str(empty))

