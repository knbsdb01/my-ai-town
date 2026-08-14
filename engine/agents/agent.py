"""Agent：身份 + 记忆流 + perceive→retrieve→decide→act 最小循环。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from engine.agents.needs import Needs
from engine.agents.persona import build_persona_prompt
from engine.agents.relations import Relation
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
    # 语言属性：枚举 "zh"/"en"，默认 zh（旧数据缺该字段时按 zh 处理）。
    # 放在全部必填字段之后（dataclass 要求带默认值字段不得先于必填字段）。
    language: str = "zh"
    # 三维需求系统（阶段 B）：个体差异体力槽上限（80-120）、家（building id）、睡觉状态。
    needs: Needs = field(default_factory=Needs)
    max_energy: float = 100.0   # 个体差异体力槽上限（80-120）
    home: str = ""              # 家（building id，如 home_01）
    sleeping: bool = False      # 睡觉中
    sleep_start_tick: int = 0   # 本次睡眠开始 tick
    night_sleep: bool = False   # 夜间节律入睡标记：仅 night_rhythm 窗口内入睡才置 True，用于 6 点强制唤醒判定
    # 职业与工作地点（阶段 C）：职业中文名 + 工作地点 building id；空串=无
    profession: str = ""
    workplace: str = ""
    # 喜好（阶段 D）：驱动活动/话题倾向的兴趣列表（≤3 条，中文）
    interests: list[str] = field(default_factory=list)
    # 工作到岗硬兜底（阶段 D minor）：工作时段连续未到岗 tick 计数（>=24 强制 go_place 上班）
    work_missed_ticks: int = 0
    # 持续强制到岗模式：True 时每 tick 强制 go_place 直到到达工作地点（LLM 不参与）
    work_forced: bool = False
    # F4 修复（阶段 C）：move_away 反复撞墙 → 强制回家冷却计数（>0 时每 tick 强制 move_place 回家）
    home_retreat: int = 0
    memory: MemoryStream = field(default_factory=MemoryStream)
    directive: str | None = None  # 神视角 direct_agent 的一次性动作覆盖
    daily_goals: list[str] = field(default_factory=list)  # 当日计划目标（plan_daily 写入，决策 prompt 用）
    last_reflect_tick: int = 0
    heard: list[str] = field(default_factory=list)  # 本 tick 听到的他人话语
    recent_speech: list[str] = field(default_factory=list)  # 最近发言（反重复，最多 10 条；F3 扩大窗口防逐字重复）
    consecutive_move_away: int = 0  # 连续 move_away 计数（疲惫效应：>=6 跳过 avoid 强制）
    last_move_target: str | None = None  # 上次 move 的目标（追逐疲劳用）
    consecutive_same_target: int = 0  # 连续朝同一目标 move 的 tick 数
    chase_fatigue: bool = False  # 本 tick 被强制放弃追逐（一次性标记，decide 事件可归因）
    stuck_ticks: int = 0  # move_away 零位移连续计数（卡死检测：>=2 强制 idle）
    # 生活行为（修复问题 1）：吃饭状态机 + 主动发言冷却 + 对话记录（修复问题 4 的载体）
    eating: bool = False        # 正在吃饭
    eat_start_tick: int = 0     # 本次吃饭开始 tick
    eat_place: str = ""         # 当前吃饭地点（building id，空=未知/无）
    last_speak_tick: int = -10**9  # 上次主动发言 tick（冷却用；响应他人发言不受限）
    conversations: list[dict] = field(default_factory=list)  # 对话记录：{tick, kind, with, text}
    # 关系系统（有向好感度）：relations[other_id] = 我对 other 的看法；未交互过则无条目（=不认识）。
    relations: dict[str, Relation] = field(default_factory=dict)
    # 我搭话后等待对方回复的登记：other_id -> 搭话 tick；超 REPLY_WINDOW 未回复 → 好感 -4。
    addressed_waiting: dict[str, int] = field(default_factory=dict)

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
        lines = [build_persona_prompt(self), f"Your current goal: {self.plan}"]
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
