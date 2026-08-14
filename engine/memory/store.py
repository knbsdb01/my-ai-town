"""每角色独立记忆/对话文件存储（修复：记忆与对话不再堆进单一文件）。

目录结构：<store_dir>/<agent_id>.json —— 每角色一个 JSON 文件，原子写（tmp + os.replace）。
文件内容：记忆流（全量 Memory）、最近发言、日计划、三维需求、睡眠状态、对话记录
（谁对谁说了什么 / 被谁说 / 偷听到什么——含 tick 与文本，作为「关系史」的载体）。

与事件日志（serve.jsonl）互补：JSONL 仍是全量可观测事件流（审计/回放/外部 AI 读日志），
本文件是「当前世界状态」的持久化载体——服务重启后角色带着记忆继续生活。
"""
from __future__ import annotations

import json
import os
import tempfile
from typing import Any

from engine.memory.memory import MemoryStream


def _position_from_data(data: dict) -> tuple[float, float] | None:
    """从存档 dict 解析 position；字段缺失 / 非数字（含 bool）→ None。"""
    pos = data.get("position")
    if not isinstance(pos, dict):
        return None
    px, py = pos.get("x"), pos.get("y")
    if (isinstance(px, (int, float)) and not isinstance(px, bool)
            and isinstance(py, (int, float)) and not isinstance(py, bool)):
        return float(px), float(py)
    return None


class MemoryStore:
    """按 agent_id 读写独立 JSON 文件的最小存储。"""

    def __init__(self, directory: str) -> None:
        self.directory = directory

    def path_for(self, agent_id: str) -> str:
        return os.path.join(self.directory, f"{agent_id}.json")

    # ---------- 保存 ----------

    def save(self, agent: Any, tick: int = 0) -> None:
        """原子写 <agent_id>.json（tmp + os.replace，不产生半截文件）。"""
        os.makedirs(self.directory, exist_ok=True)
        data = {
            "schema_version": 1,
            "agent_id": agent.agent_id,
            "saved_tick": tick,
            "name": agent.name,
            "recent_speech": list(agent.recent_speech),
            "daily_goals": list(agent.daily_goals),
            "needs": {
                "energy": agent.needs.energy,
                "satiety": agent.needs.satiety,
                "stress": agent.needs.stress,
                "max_energy": agent.max_energy,
            },
            "sleeping": agent.sleeping,
            "sleep_start_tick": agent.sleep_start_tick,
            # 夜间节律入睡标记：重启后 6 点强制唤醒判定依赖它（旧字段缺省 False）。
            "night_sleep": bool(getattr(agent, "night_sleep", False)),
            # 位置持久化：重启后居民回到上次所在坐标。
            "position": {"x": float(agent.x), "y": float(agent.y)},
            "memories": agent.memory.to_list(),
            "conversations": list(getattr(agent, "conversations", [])),
            # 关系系统（有向好感度）：重启后关系延续（未交互过依旧无条目=不认识）。
            "relations": {
                other: {
                    "affinity": rel.affinity,
                    "exchanges": rel.exchanges,
                    "first_met_tick": rel.first_met_tick,
                    "last_tick": rel.last_tick,
                }
                for other, rel in getattr(agent, "relations", {}).items()
            },
        }
        fd, tmp = tempfile.mkstemp(dir=self.directory, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.write("\n")
            os.replace(tmp, self.path_for(agent.agent_id))
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def save_all(self, agents: list[Any], tick: int = 0) -> None:
        for a in agents:
            self.save(a, tick=tick)

    # ---------- 恢复 ----------

    def restore(self, agent: Any) -> bool:
        """若 <agent_id>.json 存在，用其内容覆盖 agent 的记忆/发言/计划/需求/对话记录。

        返回 True 表示发生了恢复；文件缺失/损坏时返回 False（保留种子状态）。
        覆盖语义：完全以文件为准（seed 记忆不重复叠加，避免重启后记忆翻倍）。
        """
        path = self.path_for(agent.agent_id)
        if not os.path.isfile(path):
            return False
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            return False
        if not isinstance(data, dict):
            return False

        agent.memory = MemoryStream.from_list(data.get("memories") or [])
        agent.recent_speech = [str(s) for s in (data.get("recent_speech") or [])]
        agent.daily_goals = [str(g) for g in (data.get("daily_goals") or [])]
        needs = data.get("needs") or {}
        agent.max_energy = float(needs.get("max_energy", agent.max_energy))
        agent.needs.energy = float(needs.get("energy", agent.needs.energy))
        agent.needs.satiety = float(needs.get("satiety", agent.needs.satiety))
        agent.needs.stress = float(needs.get("stress", agent.needs.stress))
        agent.needs.clamp(agent.max_energy)
        agent.sleeping = bool(data.get("sleeping", False))
        agent.sleep_start_tick = int(data.get("sleep_start_tick", 0))
        agent.night_sleep = bool(data.get("night_sleep", False))
        # 位置恢复：仅当 position.x/y 都是数字（非 bool）时才覆盖，否则保留现状（旧存档无该字段不报错）。
        pos = _position_from_data(data)
        if pos is not None:
            agent.x, agent.y = pos
        conv = data.get("conversations")
        if isinstance(conv, list):
            agent.conversations = [dict(c) for c in conv if isinstance(c, dict)]
        # 关系系统恢复（缺字段的老文件跳过，等价于关系从零开始）
        rels = data.get("relations")
        if isinstance(rels, dict):
            from engine.agents.relations import Relation
            for other, entry in rels.items():
                if isinstance(entry, dict):
                    agent.relations[str(other)] = Relation(
                        affinity=float(entry.get("affinity", 0.0)),
                        exchanges=int(entry.get("exchanges", 0)),
                        first_met_tick=int(entry.get("first_met_tick", 0)),
                        last_tick=int(entry.get("last_tick", 0)),
                    )
        return True

    # ---------- 删除 ----------

    def delete(self, agent_id: str) -> None:
        """删除某角色的持久化文件（清空记忆/重置人设时调用）。"""
        path = self.path_for(agent_id)
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass

    def exists(self, agent_id: str) -> bool:
        return os.path.isfile(self.path_for(agent_id))

    # ---------- 位置（只读） ----------

    def load_position(self, agent_id: str) -> tuple[float, float] | None:
        """读取存档里保存的 position；文件缺失 / 解析失败 / 字段缺失或非数字 → None。"""
        path = self.path_for(agent_id)
        if not os.path.isfile(path):
            return None
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        return _position_from_data(data)


def restore_positions(agents: list, world, store: "MemoryStore") -> int:
    """把存档里的位置同步回世界实体：位置在世界边界内才生效，越界/缺失保持内容文件初始位置。

    返回成功恢复位置的 agent 数。
    """
    restored = 0
    for agent in agents:
        pos = store.load_position(agent.agent_id)
        if pos is not None:
            x, y = pos
            if world.in_bounds(x, y) and world.contains(agent.agent_id):
                world.move_entity(agent.agent_id, x, y)
                agent.x = x
                agent.y = y
                restored += 1
                continue
        # 越界 / 缺失存档位置：世界实体是单一事实来源，用它重置 agent 字段，
        # 避免 restore() 已写入的越界坐标与实体实际位置脱节（修复 /state 报出界）。
        if world.contains(agent.agent_id):
            p = world.position(agent.agent_id)
            agent.x = p.x
            agent.y = p.y
    return restored


def write_back_positions(content_path: str, agents: list) -> bool:
    """把运行时 agent 的当前位置写回内容文件（town.json）的 agents[].x/y。

    原子写（tmp + os.replace），保留 world 与其它字段。成功返回 True；
    文件缺失 / 解析失败 / agents 结构异常 → 返回 False（调用方打印警告并继续）。
    """
    if not content_path or not os.path.isfile(content_path):
        return False
    try:
        with open(content_path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(data, dict) or not isinstance(data.get("agents"), list):
        return False

    by_id = {str(a.agent_id): a for a in agents}
    for entry in data["agents"]:
        if isinstance(entry, dict) and entry.get("id") in by_id:
            a = by_id[entry["id"]]
            entry["x"] = round(float(a.x), 2)
            entry["y"] = round(float(a.y), 2)

    d = os.path.dirname(os.path.abspath(content_path))
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, content_path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False
    return True
