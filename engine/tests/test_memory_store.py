"""修复问题 4 的契约测试：每角色独立记忆文件存储（MemoryStore）。"""
import json
import os

from engine.agents.agent import Agent
from engine.core.world import World
from engine.memory.memory import Memory
from engine.memory.store import MemoryStore, restore_positions, write_back_positions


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


def test_save_restore_position_and_night_sleep(tmp_path):
    store = MemoryStore(str(tmp_path / "memories"))
    a = _agent()
    a.x = 3.5
    a.y = 4.25
    a.night_sleep = True
    a.sleeping = True
    store.save(a, tick=10)

    b = Agent(agent_id="lucky", name="拉奇", identity="快乐", plan="gossip", x=0.0, y=0.0)
    assert store.restore(b) is True
    assert b.x == 3.5 and b.y == 4.25
    assert b.night_sleep is True
    assert b.sleeping is True


def test_restore_without_position_keeps_original(tmp_path):
    store = MemoryStore(str(tmp_path / "memories"))
    os.makedirs(store.directory, exist_ok=True)
    # 手工写一个缺 position / night_sleep 字段的旧版存档。
    legacy = {
        "schema_version": 1,
        "agent_id": "lucky",
        "memories": [],
        "recent_speech": [],
        "daily_goals": [],
        "needs": {"energy": 50.0, "satiety": 50.0, "stress": 50.0, "max_energy": 100.0},
        "sleeping": False,
        "sleep_start_tick": 0,
    }
    with open(store.path_for("lucky"), "w", encoding="utf-8") as f:
        json.dump(legacy, f, ensure_ascii=False)

    a = Agent(agent_id="lucky", name="拉奇", identity="快乐", plan="gossip", x=7.7, y=8.8)
    assert store.restore(a) is True
    assert a.x == 7.7 and a.y == 8.8  # 无 position → 保持现状
    assert a.night_sleep is False  # 无 night_sleep → 回退 False


def test_restore_positions_clamps_out_of_bounds(tmp_path):
    store = MemoryStore(str(tmp_path / "memories"))
    # 存档：a1 越界（x=99），a2 合法。
    store.save(Agent(agent_id="a1", name="A1", identity="x", plan="x", x=99.0, y=5.0), tick=1)
    store.save(Agent(agent_id="a2", name="A2", identity="x", plan="x", x=4.0, y=6.0), tick=1)

    # 内容世界初始位置（恢复前）。
    w1 = Agent(agent_id="a1", name="A1", identity="x", plan="x", x=1.0, y=1.0)
    w2 = Agent(agent_id="a2", name="A2", identity="x", plan="x", x=2.0, y=2.0)
    world = World(20, 20)
    world.add_entity("a1", 1.0, 1.0)
    world.add_entity("a2", 2.0, 2.0)

    restored = restore_positions([w1, w2], world, store)
    assert restored == 1
    # 越界 → 保持内容初始位置。
    assert w1.x == 1.0 and w1.y == 1.0
    assert world.position("a1").x == 1.0 and world.position("a1").y == 1.0
    # 合法 → 恢复存档位置。
    assert w2.x == 4.0 and w2.y == 6.0
    assert world.position("a2").x == 4.0 and world.position("a2").y == 6.0


def test_restore_then_restore_positions_out_of_bounds_consistency(tmp_path):
    """评审缺陷：restore() 无条件写入越界 position 后，restore_positions 必须把 agent 字段
    重置为世界实体（内容初始位置），保证世界实体是单一事实来源，/state 不再报出界坐标。"""
    store = MemoryStore(str(tmp_path / "memories"))
    os.makedirs(store.directory, exist_ok=True)

    # 内容初始位置 (1,1) 已 add_entity 到世界。
    world = World(20, 20)
    world.add_entity("lucky", 1.0, 1.0)

    # 手工写一个 x=99 越界存档。
    data = {
        "schema_version": 1,
        "agent_id": "lucky",
        "memories": [],
        "recent_speech": [],
        "daily_goals": [],
        "needs": {"energy": 50.0, "satiety": 50.0, "stress": 50.0, "max_energy": 100.0},
        "sleeping": False,
        "sleep_start_tick": 0,
        "position": {"x": 99, "y": 5},
    }
    with open(store.path_for("lucky"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)

    agent = Agent(agent_id="lucky", name="拉奇", identity="x", plan="x", x=1.0, y=1.0)

    # serve 真实顺序：先 restore 再 restore_positions。
    assert store.restore(agent) is True
    assert agent.x == 99 and agent.y == 5  # restore 无条件写入存档位置（缺陷前提）。

    restored = restore_positions([agent], world, store)
    assert restored == 0  # 越界 → 未恢复。
    assert agent.x == 1.0 and agent.y == 1.0  # 被重置为内容初始位置。
    assert world.position(agent.agent_id).x == 1.0 and world.position(agent.agent_id).y == 1.0


def test_write_back_positions_preserves_other_fields(tmp_path):
    content = tmp_path / "town.json"
    content.write_text(json.dumps({
        "world": {"width": 20, "height": 20},
        "agents": [
            {"id": "lucky", "name": "拉奇", "x": 2, "y": 2, "seed_memories": [{"description": "x"}]},
            {"id": "bob", "name": "鲍勃", "x": 5, "y": 6, "extra": "keep"},
        ],
    }, ensure_ascii=False), encoding="utf-8")

    a = Agent(agent_id="lucky", name="拉奇", identity="x", plan="x", x=3.55, y=4.666)
    b = Agent(agent_id="bob", name="鲍勃", identity="x", plan="x", x=7.0, y=8.0)
    assert write_back_positions(str(content), [a, b]) is True

    data = json.loads(content.read_text(encoding="utf-8"))
    assert data["world"] == {"width": 20, "height": 20}
    assert data["agents"][0]["x"] == 3.55 and data["agents"][0]["y"] == 4.67
    assert data["agents"][0]["name"] == "拉奇"
    assert data["agents"][0]["seed_memories"][0]["description"] == "x"
    assert data["agents"][1]["x"] == 7.0 and data["agents"][1]["y"] == 8.0
    assert data["agents"][1]["extra"] == "keep"

    # 文件缺失 → False。
    assert write_back_positions(str(tmp_path / "missing.json"), [a, b]) is False
