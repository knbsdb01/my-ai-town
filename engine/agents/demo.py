"""构造演示世界：World + 若干 Agent（含按人设差异化的种子记忆）。"""
from __future__ import annotations

import json
import os

from engine.core.world import World
from engine.memory.memory import Memory, MemoryStream

from .agent import Agent
from .needs import Needs


PERSONAS = [
    {"id": "lucky", "name": "拉奇", "identity": "总是快乐又好奇，热爱奶酪和太空旅行", "plan": "hear all the gossip", "language": "zh", "max_energy": 100.0, "home": "home_01", "profession": "", "workplace": "", "interests": ["八卦消息", "奶酪", "太空旅行"]},
    {"id": "bob", "name": "鲍勃", "identity": "脾气暴躁，热爱树木和园艺，暗自遗憾没上过大学", "plan": "avoid people", "language": "zh", "max_energy": 115.0, "home": "home_02", "profession": "工坊木匠", "workplace": "workshop", "interests": ["园艺", "独处", "木工"]},
    {"id": "stella", "name": "斯特拉", "identity": "魅力十足的反社会者，靠骗人钱财为生", "plan": "take advantage of others", "language": "zh", "max_energy": 95.0, "home": "home_03", "profession": "咖啡馆招待", "workplace": "cafe", "interests": ["珠宝鉴定", "赚钱机会", "闲聊"]},
    {"id": "alice", "name": "爱丽丝", "identity": "著名科学家，说话爱绕弯子打哑谜，看起来有点健忘", "plan": "figure out how the world works", "language": "zh", "max_energy": 85.0, "home": "home_04", "profession": "图书馆员", "workplace": "library", "interests": ["谜题", "科学研究", "旧书"]},
    {"id": "pete", "name": "皮特", "identity": "虔诚的信徒，在一切事物中看到神或魔鬼的影子", "plan": "convert everyone", "language": "zh", "max_energy": 105.0, "home": "home_05", "profession": "诊所义工", "workplace": "clinic", "interests": ["布道", "祷告", "帮助病人"]},
]

# 按人设差异化播种（回应 playtester 报告：记忆无差异化问题）
SEED_MEMORIES: dict[str, list[tuple[str, float]]] = {
    "lucky": [
        ("拉奇刚从一趟前往奶酪星球的太空冒险中归来。", 7.0),
        ("拉奇喜欢跟镇上的人聊八卦。", 6.0),
        ("拉奇养了一条叫威格尔斯的宠物虫。", 5.0),
    ],
    "bob": [
        ("鲍勃暗自遗憾自己从没上过大学。", 8.0),
        ("鲍勃整天在橡树和蕨类植物间打理花园。", 7.0),
        ("鲍勃觉得和人打交道很累，他更喜欢他的堆肥。", 6.0),
    ],
    "stella": [
        ("斯特拉曾骗走一位邻居的积蓄。", 8.0),
        ("斯特拉总在物色下一个好骗的对象。", 7.0),
        ("斯特拉用迷人的微笑掩盖她的阴谋。", 6.0),
    ],
    "alice": [
        ("爱丽丝发现了一个没人能看懂的定理。", 8.0),
        ("爱丽丝老是忘记把实验笔记放在哪里。", 7.0),
        ("爱丽丝说话爱打哑谜，好隐藏自己知道的太多。", 6.0),
    ],
    "pete": [
        ("皮特相信他上周在镇广场看到了魔鬼。", 8.0),
        ("皮特想劝所有人都皈依他的信仰。", 7.0),
        ("皮特在每一件小事里都看到神的手。", 6.0),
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
                language=entry.get("language", "zh"),  # 旧 schema 缺该字段时按 zh 处理
                max_energy=float(entry.get("max_energy", 100.0)),  # 个体差异体力上限（旧 schema 缺省 100）
                home=entry.get("home", ""),  # 旧 schema 缺 home 时无家
                profession=entry.get("profession", ""),  # 阶段 C：旧 schema 缺省无职业
                workplace=entry.get("workplace", ""),
                interests=list(entry.get("interests", [])),  # 阶段 D：旧 schema 缺省空列表
                needs=Needs(energy=float(entry.get("max_energy", 100.0)) / 2.0, satiety=50.0, stress=50.0),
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
        a = Agent(agent_id=p["id"], name=p["name"], identity=p["identity"], plan=p["plan"], x=x, y=y,
                  language=p.get("language", "zh"),
                  max_energy=float(p.get("max_energy", 100.0)),
                  home=p.get("home", ""),
                  profession=p.get("profession", ""),
                  workplace=p.get("workplace", ""),
                  interests=list(p.get("interests", [])),
                  needs=Needs(energy=float(p.get("max_energy", 100.0)) / 2.0, satiety=50.0, stress=50.0),
                  memory=mem)
        world.add_entity(a.agent_id, a.x, a.y)
        agents.append(a)
    return world, agents
