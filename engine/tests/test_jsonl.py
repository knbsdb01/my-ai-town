import json

from engine.core.jsonl_writer import JsonlWriter


def test_append_writes_lines(tmp_path):
    path = str(tmp_path / "events.jsonl")
    with JsonlWriter(path) as w:
        w.write({"seq": 0, "type": "world.tick"})
        w.write({"seq": 1, "type": "world.tick"})
    with open(path, "r", encoding="utf-8") as f:
        lines = f.read().strip().split("\n")
    assert len(lines) == 2
    assert json.loads(lines[0])["seq"] == 0
    assert json.loads(lines[1])["type"] == "world.tick"


def test_append_preserves_existing(tmp_path):
    path = str(tmp_path / "events.jsonl")
    with open(path, "w", encoding="utf-8") as f:
        f.write('{"seq":0,"type":"a"}\n')
    with JsonlWriter(path) as w:
        w.write({"seq": 1, "type": "b"})
    with open(path, "r", encoding="utf-8") as f:
        lines = f.read().strip().split("\n")
    assert len(lines) == 2
    assert json.loads(lines[1])["type"] == "b"


def test_unicode_content(tmp_path):
    path = str(tmp_path / "events.jsonl")
    with JsonlWriter(path) as w:
        w.write({"seq": 0, "text": "你好，AI 小镇"})
    with open(path, "r", encoding="utf-8") as f:
        assert json.loads(f.read().strip())["text"] == "你好，AI 小镇"
