"""构造演示世界：World + 若干 Agent（含按人设差异化的种子记忆）。"""
from __future__ import annotations

import json
import os

from engine.core.world import World
from engine.memory.memory import Memory, MemoryStream

from .agent import Agent


PERSONAS = [
    {"id": "lucky", "name": "Lucky", "identity": "always happy and curious, loves cheese and space travel", "plan": "hear all the gossip"},
    {"id": "bob", "name": "Bob", "identity": "grumpy, loves trees and gardening, secretly resents never going to college", "plan": "avoid people"},
    {"id": "stella", "name": "Stella", "identity": "charming sociopath who tricks people for money", "plan": "take advantage of others"},
    {"id": "alice", "name": "Alice", "identity": "famous scientist, speaks in oblique riddles, comes across as forgetful", "plan": "figure out how the world works"},
    {"id": "pete", "name": "Pete", "identity": "deeply religious, sees god or the devil everywhere", "plan": "convert everyone"},
]

# 按人设差异化播种（回应 playtester 报告：记忆无差异化问题）
SEED_MEMORIES: dict[str, list[tuple[str, float]]] = {
    "lucky": [
        ("Lucky just returned from a space adventure to a cheese planet.", 7.0),
        ("Lucky loves to gossip about the townspeople.", 6.0),
        ("Lucky keeps a pet worm named Wiggles.", 5.0),
    ],
    "bob": [
        ("Bob secretly resents never having gone to college.", 8.0),
        ("Bob spends his days gardening among his oaks and ferns.", 7.0),
        ("Bob finds people exhausting and prefers his compost.", 6.0),
    ],
    "stella": [
        ("Stella once tricked a neighbor out of his savings.", 8.0),
        ("Stella is always looking for the next easy mark.", 7.0),
        ("Stella hides her schemes behind a charming smile.", 6.0),
    ],
    "alice": [
        ("Alice discovered a theorem no one else can understand.", 8.0),
        ("Alice keeps forgetting where she left her lab notes.", 7.0),
        ("Alice speaks in riddles to hide how much she knows.", 6.0),
    ],
    "pete": [
        ("Pete believes he saw the devil in the town square last week.", 8.0),
        ("Pete wants to convert everyone to his faith.", 7.0),
        ("Pete sees the hand of god in every small event.", 6.0),
    ],
}


def _load_agents_from_content(content_path: str) -> tuple[World, list[Agent]]:
    """从 JSON 内容文件构造世界与 agent 列表（Phase 6 内容 authoring）。

    期望结构：
      {
        "world": {"width": int, "height": int},
        "agents": [
          {"id", "name", "identity", "plan", "x", "y",
           "seed_memories": [{"description", "importance"}]},
          ...
        ]
      }

    任何解析失败 / 字段缺失 / 空 agents 都抛 ValueError（带中文信息），
    避免把裸 JSONDecodeError / KeyError / OSError 泄漏给调用方。
    """
    try:
        with open(content_path, encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        raise ValueError(f"内容文件 JSON 解析失败：{content_path}（{e}）") from e
    except OSError as e:
        raise ValueError(f"无法读取内容文件：{content_path}（{e}）") from e

    if not isinstance(data, dict):
        raise ValueError(f"内容文件顶层必须是 JSON 对象：{content_path}")

    world_cfg = data.get("world", {})
    world = World(int(world_cfg.get("width", 20)), int(world_cfg.get("height", 20)))

    agents: list[Agent] = []
    try:
        for entry in data.get("agents", []):
            mem = MemoryStream()
            for sm in entry.get("seed_memories", []):
                mem.add(Memory(
                    description=sm["description"],
                    created_tick=0,
                    last_access_tick=0,
                    importance=float(sm.get("importance", 5.0)),
                ))
            a = Agent(
                agent_id=entry["id"],
                name=entry["name"],
                identity=entry["identity"],
                plan=entry["plan"],
                x=float(entry["x"]),
                y=float(entry["y"]),
                memory=mem,
            )
            world.add_entity(a.agent_id, a.x, a.y)
            agents.append(a)
    except KeyError as e:
        raise ValueError(f"内容文件缺必需字段 {e}：{content_path}") from e

    if not agents:
        raise ValueError(f"内容文件 agents 为空或缺失：{content_path}")

    return world, agents


def build_demo_world(
    n_agents: int = 5,
    width: int = 20,
    height: int = 20,
    content_path: str | None = None,
) -> tuple[World, list[Agent]]:
    # Phase 6 内容 authoring：给定内容文件且是普通文件 → 从 JSON 读世界尺寸与 agent
    # （含 seed_memories），内容迭代不动引擎；文件不存在 → 回退内置人设（保持现有测试不回归）；
    # 指向目录 → 抛 ValueError（避免 open 目录的裸 PermissionError/IsADirectoryError）。
    if content_path:
        if os.path.isfile(content_path):
            return _load_agents_from_content(content_path)
        if os.path.isdir(content_path):
            raise ValueError(f"content 路径是目录而非 JSON 文件：{content_path}")

    world = World(width, height)
    agents: list[Agent] = []
    for i in range(n_agents):
        p = PERSONAS[i % len(PERSONAS)]
        x, y = float(2 + (i * 3) % (width - 4)), float(2 + (i * 4) % (height - 4))
        mem = MemoryStream()
        for desc, imp in SEED_MEMORIES.get(p["id"], []):
            mem.add(Memory(description=desc, created_tick=0, last_access_tick=0, importance=imp))
        a = Agent(agent_id=p["id"], name=p["name"], identity=p["identity"], plan=p["plan"], x=x, y=y, memory=mem)
        world.add_entity(a.agent_id, a.x, a.y)
        agents.append(a)
    return world, agents
