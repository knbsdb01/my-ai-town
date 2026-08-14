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
