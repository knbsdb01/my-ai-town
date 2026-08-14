"""Agent：身份 + 记忆流 + perceive→retrieve→decide→act 最小循环。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from engine.core.world import World
from engine.llm.client import LLMResponse
from engine.memory.memory import MemoryStream, ScoredMemory


# 感知半径：交互层回避半径与其保持一致，避免「感知到邻居却不触发回避」的漏判。
PERCEIVE_RADIUS: float = 5.0


@dataclass
class Agent:
    agent_id: str
    name: str
    identity: str
    plan: str
    x: float
    y: float
    memory: MemoryStream = field(default_factory=MemoryStream)
    directive: str | None = None  # 神视角 direct_agent 的一次性动作覆盖
    daily_goals: list[str] = field(default_factory=list)  # 当日计划目标（plan_daily 写入，决策 prompt 用）
    last_reflect_tick: int = 0
    heard: list[str] = field(default_factory=list)  # 本 tick 听到的他人话语
    recent_speech: list[str] = field(default_factory=list)  # 最近发言（反重复，最多 3 条）
    consecutive_move_away: int = 0  # 连续 move_away 计数（疲惫效应：>=6 跳过 avoid 强制）
    last_move_target: str | None = None  # 上次 move 的目标（追逐疲劳用）
    consecutive_same_target: int = 0  # 连续朝同一目标 move 的 tick 数
    chase_fatigue: bool = False  # 本 tick 被强制放弃追逐（一次性标记，decide 事件可归因）
    stuck_ticks: int = 0  # move_away 零位移连续计数（卡死检测：>=2 强制 idle）

    def perceive(self, world: World, radius: float = PERCEIVE_RADIUS) -> list[str]:
        """感知：自身位置 + 小镇尺寸与边界提示 + 邻近实体 + 本 tick 听到的他人话语（听一次后清空）。"""
        obs = [f"I am {self.name} at ({self.x:.1f}, {self.y:.1f})."]
        obs.append(f"The town is {world.width}x{world.height}.")
        if self.y > world.height - 0.6:
            obs.append("You are near the southern edge of town; you cannot go further that way.")
        elif self.y < 0.6:
            obs.append("You are near the northern edge of town; you cannot go further that way.")
        if self.x > world.width - 0.6:
            obs.append("You are near the eastern edge of town; you cannot go further that way.")
        elif self.x < 0.6:
            obs.append("You are near the western edge of town; you cannot go further that way.")
        for eid, _pos, dist in world.neighbors(self.x, self.y, radius):
            if eid == self.agent_id:
                continue
            obs.append(f"I see {eid} at distance {dist:.1f}.")
        for u in self.heard:
            obs.append(f"I heard: {u}")
        self.heard.clear()
        return obs

    def retrieve(self, query: str, k: int = 3, current_tick: int = 0) -> list[ScoredMemory]:
        return self.memory.retrieve(query, k, current_tick)

    def build_decide_prompt(self, obs: list[str], memories: list[ScoredMemory]) -> str:
        lines = [f"You are {self.name}. {self.identity}", f"Your current goal: {self.plan}"]
        lines.append("What you perceive now:")
        lines += [f"- {o}" for o in obs]
        lines.append("Relevant memories:")
        lines += [f"- {m.memory.description}" for m in memories] or ["- (none)"]
        lines.append("Describe your next action in one short sentence.")
        return "\n".join(lines)

    def decide(self, llm: Any, obs: list[str], memories: list[ScoredMemory], event_context: dict | None = None) -> tuple[str, LLMResponse]:
        prompt = self.build_decide_prompt(obs, memories)
        resp = llm.chat(
            [{"role": "user", "content": prompt}],
            max_tokens=64,
            temperature=0.7,
            _event_context=event_context or {},
        )
        return resp.content.strip(), resp
