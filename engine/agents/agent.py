"""Agent：身份 + 记忆流 + perceive→retrieve→decide→act 最小循环。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from engine.agents.body import Body
from engine.agents.emotions import Emotions, EmotionShock, emotion_label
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
    # 情绪系统（七情/PAD，L0 确定性）：valence/arousal/dominance ∈[-1,1]，每 tick 回归基线。
    emotions: Emotions = field(default_factory=Emotions)
    # 生命周期（生老病死，L0 确定性）：年龄/健康/生命阶段/存活。
    body: Body = field(default_factory=Body)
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
        scored = self.memory.retrieve(query, k, current_tick)
        # L0 情绪一致性加权 (Bower 效应): |valence| >= 0.4 时触发。
        # 与当前情绪极性一致的记忆加分（悲伤时易想起负面记忆），不一致的减分。
        # boost 取情绪强度（绝对值），polarity 只决定「哪类记忆与当前情绪一致」，不改变 boost 符号——
        # 否则负面情绪时 boost 为负，加到负面记忆上反而降分（与 Bower 相反）。
        v = self.emotions.valence
        if abs(v) >= 0.4:
            polarity = 1.0 if v > 0 else -1.0
            boost = 0.1 * abs(v)
            neg_words = {"坏", "差", "痛", "讨厌", "失败", "危险"}
            for s in scored:
                desc_lower = s.memory.description.lower()
                is_neg = any(w in desc_lower for w in neg_words) or "bad" in desc_lower or "hate" in desc_lower or "pain" in desc_lower
                mem_polarity = -1.0 if is_neg else 1.0
                s.total += boost if mem_polarity == polarity else -boost * 0.5
        return scored

    def build_decide_prompt(self, obs: list[str], memories: list[ScoredMemory]) -> str:
        lines = [build_persona_prompt(self), f"Your current goal: {self.plan}"]
        lines.append("What you perceive now:")
        lines += [f"- {o}" for o in obs]
        lines.append("Relevant memories:")
        lines += [f"- {m.memory.description}" for m in memories] or ["- (none)"]
        lines.append("Describe your next action in one short sentence.")
        return "\n".join(lines)

    def apply_shocks(self, shocks: list[EmotionShock], current_tick: int, bus: Any | None = None) -> None:
        """施加情绪冲击列表（每 tick 结算后、或事件触发时即时调用）。

        同时发射 emotion.change 事件（若 bus 不为空）。
        """
        from engine.core.event import Event
        from engine.core.event_types import EventType
        for shock in shocks:
            self.emotions = self.emotions.apply_shock(shock)
            if bus is not None:
                bus.emit(Event(
                    type=EventType.EMOTION_CHANGE,
                    payload={
                        "agent_id": self.agent_id,
                        "delta_v": shock.delta_v,
                        "delta_a": shock.delta_a,
                        "delta_d": shock.delta_d,
                        "label": emotion_label(self.emotions.valence, self.emotions.arousal, self.emotions.dominance),
                        "source": shock.source,
                    },
                    tick=current_tick,
                ))

    def tick_regression(self, rate: float = 0.95) -> None:
        """每 tick 情绪按指数衰减回归基线（确定性、零 LLM）。"""
        self.emotions = self.emotions.regression(rate)

    def decide(self, llm: Any, obs: list[str], memories: list[ScoredMemory], event_context: dict | None = None) -> tuple[str, LLMResponse]:
        prompt = self.build_decide_prompt(obs, memories)
        resp = llm.chat(
            [{"role": "user", "content": prompt}],
            max_tokens=64,
            temperature=0.7,
            _event_context=event_context or {},
        )
        return resp.content.strip(), resp
