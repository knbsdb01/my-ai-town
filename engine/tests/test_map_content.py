"""地图 authoring 内容（data/map.json）的加载/校验测试。"""
import json

import pytest

from engine.core.map_content import DEFAULT_PALETTE, load_map


VALID = {
    "schema_version": 1,
    "world": {"width": 8, "height": 6},
    "palette": {"grass": "#123456"},
    "roads": [{"rect": [0, 2, 8, 1]}],
    "plaza": {"center": [4, 3], "radius": 1.5},
    "ponds": [{"center": [1, 1], "radius": 0.8}],
    "buildings": [
        {"id": "cafe", "name": "咖啡馆", "rect": [0.2, 0.2, 2.0, 1.6],
         "roof": "#c24f45", "wall": "#f4e3c1", "sign": "☕"},
    ],
    "lamps": [{"id": "l1", "pos": [4.0, 1.0]}],
    "decor": [
        {"kind": "tree", "pos": [6.5, 5.0]},
        {"kind": "flower", "pos": [0.5, 5.5]},
        {"kind": "well", "pos": [7.0, 0.5]},
        {"kind": "bench", "pos": [0.5, 0.5]},
    ],
}


def _write(tmp_path, data):
    p = tmp_path / "map.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return str(p)


def test_load_valid_map(tmp_path):
    m = load_map(_write(tmp_path, VALID), width=8, height=6)
    assert m["schema_version"] == 1
    assert m["world"] == {"width": 8, "height": 6}
    assert m["roads"] == [{"rect": [0.0, 2.0, 8.0, 1.0], "kind": "main"}]
    assert m["plaza"] == {"rect": [2.5, 1.5, 3.0, 3.0]}  # 圆形写法自动换算为矩形
    assert m["ponds"] == [{"center": [1.0, 1.0], "radius": 0.8}]
    assert m["buildings"][0]["id"] == "cafe"
    assert m["buildings"][0]["name"] == "咖啡馆"
    assert m["buildings"][0]["rect"] == [0.2, 0.2, 2.0, 1.6]
    assert m["buildings"][0]["roof"] == "#c24f45"
    assert m["buildings"][0]["sign"] == "☕"
    assert m["buildings"][0]["style"] == "gable"  # 缺省样式
    assert m["buildings"][0]["door"] == "s"
    assert m["farms"] == []
    assert m["lamps"] == [{"id": "l1", "pos": [4.0, 1.0]}]
    assert [d["kind"] for d in m["decor"]] == ["tree", "flower", "well", "bench"]
    # palette 覆盖 + 缺省兜底
    assert m["palette"]["grass"] == "#123456"
    assert m["palette"]["road"] == DEFAULT_PALETTE["road"]


def test_missing_file_falls_back_to_empty(tmp_path):
    m = load_map(str(tmp_path / "nope.json"), width=7, height=5)
    assert m["world"] == {"width": 7, "height": 5}
    assert m["roads"] == [] and m["buildings"] == [] and m["decor"] == []
    assert m["plaza"] is None and m["ponds"] == [] and m["lamps"] == []
    assert m["palette"] == DEFAULT_PALETTE


def test_none_path_falls_back():
    m = load_map(None, width=3, height=4)
    assert m["world"] == {"width": 3, "height": 4}
    assert m["buildings"] == []


def test_bad_json_raises(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text("{oops", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON 解析失败"):
        load_map(str(p))


def test_top_level_not_object_raises(tmp_path):
    with pytest.raises(ValueError, match="顶层必须是 JSON 对象"):
        load_map(_write(tmp_path, [1, 2, 3]))


def test_wrong_schema_raises(tmp_path):
    d = dict(VALID)
    d["schema_version"] = 99
    with pytest.raises(ValueError, match="schema_version"):
        load_map(_write(tmp_path, d))


def test_rect_out_of_bounds_raises(tmp_path):
    d = dict(VALID)
    d["buildings"] = [{"id": "x", "rect": [7.5, 0.0, 2.0, 2.0]}]  # 8 宽世界越界
    with pytest.raises(ValueError, match="越界"):
        load_map(_write(tmp_path, d))


def test_rect_non_positive_size_raises(tmp_path):
    d = dict(VALID)
    d["buildings"] = [{"id": "x", "rect": [1.0, 1.0, 0.0, 2.0]}]
    with pytest.raises(ValueError, match="宽高必须 > 0"):
        load_map(_write(tmp_path, d))


def test_duplicate_building_id_raises(tmp_path):
    d = dict(VALID)
    d["buildings"] = [
        {"id": "cafe", "rect": [0.2, 0.2, 2.0, 1.6]},
        {"id": "cafe", "rect": [4.0, 0.2, 2.0, 1.6]},
    ]
    with pytest.raises(ValueError, match="id 重复"):
        load_map(_write(tmp_path, d))


def test_bad_hex_color_raises(tmp_path):
    d = dict(VALID)
    d["palette"] = {"grass": "not-a-color"}
    with pytest.raises(ValueError, match="#RRGGBB"):
        load_map(_write(tmp_path, d))


def test_bad_roof_color_raises(tmp_path):
    d = dict(VALID)
    d["buildings"] = [{"id": "cafe", "rect": [0.2, 0.2, 2.0, 1.6], "roof": "red"}]
    with pytest.raises(ValueError, match="#RRGGBB"):
        load_map(_write(tmp_path, d))


def test_unknown_decor_kind_raises(tmp_path):
    d = dict(VALID)
    d["decor"] = [{"kind": "dragon", "pos": [1.0, 1.0]}]
    with pytest.raises(ValueError, match="decor.kind 不支持"):
        load_map(_write(tmp_path, d))


def test_non_positive_radius_raises(tmp_path):
    d = dict(VALID)
    d["plaza"] = {"center": [4.0, 3.0], "radius": -1}
    with pytest.raises(ValueError, match="radius"):
        load_map(_write(tmp_path, d))


def test_missing_world_raises(tmp_path):
    d = dict(VALID)
    del d["world"]
    with pytest.raises(ValueError, match="缺 world"):
        load_map(_write(tmp_path, d))


def test_pos_out_of_bounds_raises(tmp_path):
    d = dict(VALID)
    d["lamps"] = [{"id": "l1", "pos": [9.0, 1.0]}]  # 8 宽世界越界
    with pytest.raises(ValueError, match="pos 越界"):
        load_map(_write(tmp_path, d))


def test_plaza_rect_form_farms_and_building_styles(tmp_path):
    """矩形 plaza / farms / 建筑样式与门向字段的加载与校验。"""
    d = dict(VALID)
    d["plaza"] = {"rect": [1.0, 1.0, 2.0, 2.0]}
    d["farms"] = [{"rect": [4.0, 4.0, 2.0, 2.0]}]
    d["buildings"] = [
        {"id": "shop", "rect": [0.2, 0.2, 2.0, 1.6], "style": "shop",
         "door": "n", "chimney": True, "balcony": True},
    ]
    m = load_map(_write(tmp_path, d), width=8, height=6)
    assert m["plaza"] == {"rect": [1.0, 1.0, 2.0, 2.0]}
    assert m["farms"] == [{"rect": [4.0, 4.0, 2.0, 2.0]}]
    b = m["buildings"][0]
    assert b["style"] == "shop" and b["door"] == "n"
    assert b["chimney"] is True and b["balcony"] is True and b["path"] is True


def test_fountain_decor_kind_accepted(tmp_path):
    d = dict(VALID)
    d["decor"] = [{"kind": "fountain", "pos": [4.0, 3.0]}]
    m = load_map(_write(tmp_path, d), width=8, height=6)
    assert m["decor"] == [{"kind": "fountain", "pos": [4.0, 3.0]}]


def test_invalid_building_style_raises(tmp_path):
    d = dict(VALID)
    d["buildings"] = [{"id": "x", "rect": [1.0, 1.0, 2.0, 2.0], "style": "castle"}]
    with pytest.raises(ValueError, match="style 不支持"):
        load_map(_write(tmp_path, d))


def test_invalid_door_side_raises(tmp_path):
    d = dict(VALID)
    d["buildings"] = [{"id": "x", "rect": [1.0, 1.0, 2.0, 2.0], "door": "w"}]
    with pytest.raises(ValueError, match="door 不支持"):
        load_map(_write(tmp_path, d))


def test_places_include_plaza_when_present(tmp_path):
    """plaza 不再是死地点：有广场时 load_places 注册 Place("plaza")。"""
    from engine.core.places import load_places
    m = load_map(_write(tmp_path, VALID), width=8, height=6)
    places = load_places(m)
    assert "plaza" in places
    assert places["plaza"].name == "广场"
    assert places["plaza"].x == 4.0 and places["plaza"].y == 3.0
    # 无广场的地图不注册 plaza
    d = dict(VALID)
    d["plaza"] = None
    m2 = load_map(_write(tmp_path, d), width=8, height=6)
    assert "plaza" not in load_places(m2)
