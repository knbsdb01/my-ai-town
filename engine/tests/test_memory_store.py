"""修复问题 4 的契约测试：每角色独立记忆文件存储（MemoryStore）。"""
import json
import os

from engine.agents.agent import Agent
from engine.memory.memory import Memory
from engine.memory.store import MemoryStore


def _agent():
    a = Agent(agent_id="lucky", name="拉奇", identity="快乐", plan="gossip", x=1.0, y=1.0)
    a.memory.add(Memory(description="拉奇喜欢奶酪。", created_tick=1, last_access_tick=1, importance=7.0))
    a.memory.add(Memory(description="拉奇去过太空。", created_tick=2, last_access_tick=2, importance=6.0))
    a.recent_speech = ["你好", "再见"]
    a.daily_goals = ["吃早饭"]
    a.needs.energy = 44.0
    a.needs.satiety = 66.0
    a.needs.stress = 33.0
    a.sleeping = True
    a.sleep_start_tick = 9
    a.conversations = [{"tick": 3, "kind": "spoke", "with": "bob", "text": "hi"}]
    return a


def test_save_and_restore_roundtrip(tmp_path):
    store = MemoryStore(str(tmp_path / "memories"))
    a = _agent()
    store.save(a, tick=10)

    path = store.path_for("lucky")
    assert os.path.isfile(path)
    data = json.loads(open(path, encoding="utf-8").read())
    assert data["schema_version"] == 1
    assert data["saved_tick"] == 10
    assert len(data["memories"]) == 2
    assert data["conversations"][0]["with"] == "bob"

    # 恢复到全新 agent（种子记忆不叠加）
    b = Agent(agent_id="lucky", name="拉奇", identity="快乐", plan="gossip", x=2.0, y=2.0)
    assert store.restore(b) is True
    assert [m.description for m in b.memory.memories] == ["拉奇喜欢奶酪。", "拉奇去过太空。"]
    assert b.recent_speech == ["你好", "再见"]
    assert b.daily_goals == ["吃早饭"]
    assert b.needs.energy == 44.0 and b.needs.satiety == 66.0
    assert b.sleeping is True and b.sleep_start_tick == 9
    assert b.conversations[0]["kind"] == "spoke"


def test_restore_missing_file_returns_false_and_keeps_seed(tmp_path):
    store = MemoryStore(str(tmp_path / "memories"))
    a = _agent()
    assert store.restore(a) is False
    # 种子记忆保持
    assert len(a.memory.memories) == 2


def test_restore_corrupt_file_returns_false(tmp_path):
    store = MemoryStore(str(tmp_path / "memories"))
    os.makedirs(store.directory, exist_ok=True)
    with open(store.path_for("lucky"), "w", encoding="utf-8") as f:
        f.write("{ broken json")
    a = _agent()
    assert store.restore(a) is False
    assert len(a.memory.memories) == 2  # 种子保留


def test_trim_keeps_type_diversity():
    """游玩 agent 反馈：修剪后三类记忆共存——reflection 高 importance 不得挤光 observation。"""
    from engine.memory.memory import MemoryStream
    s = MemoryStream()
    s.MAX_MEMORIES = 30
    s.PLAN_QUOTA = 5
    s.REFLECTION_QUOTA = 10
    for i in range(25):
        s.add(Memory(description=f"reflect{i}", created_tick=i, last_access_tick=i,
                     importance=8.0, memory_type="reflection"))
    for i in range(25):
        s.add(Memory(description=f"obs{i}", created_tick=100 + i, last_access_tick=100 + i,
                     importance=2.5, memory_type="observation"))
    types = [m.memory_type for m in s.memories]
    assert types.count("reflection") <= 10
    assert types.count("observation") >= 15  # 具体事件得以保留
    # 最新 observation 优先保留
    assert any("obs24" == m.description for m in s.memories)


def test_memory_ids_monotonic_after_trim():
    """游玩 agent 反馈：容量修剪后新记忆 id 不应复用（旧 id 用于反思证据指针）。"""
    from engine.memory.memory import MemoryStream
    s = MemoryStream()
    s.MAX_MEMORIES = 5  # 缩小上限以便快速修剪
    for i in range(8):
        s.add(Memory(description=f"obs{i}", created_tick=i, last_access_tick=i, importance=1.0))
    ids = [m.id for m in s.memories]
    assert len(set(ids)) == len(ids)  # 无重复 id
    last = max(int(m.id[1:]) for m in s.memories)
    s.add(Memory(description="new one", created_tick=99, last_access_tick=99, importance=1.0))
    newest = max(int(m.id[1:]) for m in s.memories)
    assert newest > last  # 新 id 递增，不复用


def test_delete_removes_file(tmp_path):
    store = MemoryStore(str(tmp_path / "memories"))
    a = _agent()
    store.save(a, tick=5)
    assert store.exists("lucky")
    store.delete("lucky")
    assert not store.exists("lucky")
    store.delete("ghost")  # 不存在也不抛
