"""事件 type 命名空间常量。

命名空间：
  world.*       时间推进、物体状态
  agent.*       感知/检索/反思/规划/决策/动作/对话
  llm.*         LLM 调用
  player.*      玩家行为
  ai.*          AI 化身/神视角介入
  playtester.*  AI 体验报告
  optimizer.*   优化动作
  user.*        注入命令
  system.*      系统事件
"""
from __future__ import annotations


class EventType:
    """事件类型命名空间常量。"""

    # world
    WORLD_TICK = "world.tick"
    WORLD_STATE_CHANGE = "world.state_change"

    # agent
    AGENT_PERCEIVE = "agent.perceive"
    AGENT_RETRIEVE = "agent.retrieve"
    AGENT_REFLECT = "agent.reflect"
    AGENT_PLAN = "agent.plan"
    AGENT_DECIDE = "agent.decide"
    AGENT_ACT = "agent.act"
    AGENT_SPEAK = "agent.speak"
    AGENT_SLEEP = "agent.sleep"  # payload={"sleeping": bool}：入睡 True / 醒来 False
    # 对话状态机（第 1 批）：payload={"status": started|ended|promoted, "conversation_id", ...}
    AGENT_CONVERSATION = "agent.conversation"
    # 情绪变化（L0 PAD）：payload={"agent_id","delta_v","delta_a","delta_d","label","source"}
    EMOTION_CHANGE = "emotion.change"
    # 需求变化（六欲/马斯洛）：payload={"agent_id","need","value","urgency","tier","source"}
    NEED_CHANGE = "need.change"
    # 生命周期（生老病死）：payload 因类型而异
    LIFECYCLE_AGE_UP = "lifecycle.age_up"          # {agent_id, age, life_stage}
    LIFECYCLE_STAGE_CHANGE = "lifecycle.stage_change"  # {agent_id, from_stage, to_stage, age}
    LIFECYCLE_BIRTH = "lifecycle.birth"            # {child_id, parent_ids, household_id}
    LIFECYCLE_DEATH = "lifecycle.death"            # {agent_id, age, cause, life_stage}
    LIFECYCLE_ILLNESS = "lifecycle.illness"        # {agent_id, kind, severity}

    # llm
    LLM_REQUEST = "llm.request"
    LLM_RESPONSE = "llm.response"
    # 客户端限流：因 RPM 上限实际发生排队等待时发射（payload={"wait_seconds": float, "rpm_limit": int}）
    LLM_THROTTLED = "llm.throttled"

    # player
    PLAYER_MOVE = "player.move"
    PLAYER_SPEAK = "player.speak"
    PLAYER_INTERVENE = "player.intervene"

    # ai
    AI_EMBODY = "ai.embody"
    AI_OBSERVE = "ai.observe"
    AI_SPEAK = "ai.speak"
    AI_MOVE = "ai.move"

    # playtester
    PLAYTESTER_REPORT = "playtester.report"

    # optimizer
    OPTIMIZER_APPLY = "optimizer.apply"
    OPTIMIZER_ROLLBACK = "optimizer.rollback"

    # user
    USER_COMMAND = "user.command"

    # system
    SYSTEM_START = "system.start"
    SYSTEM_SNAPSHOT = "system.snapshot"
    SYSTEM_ERROR = "system.error"
    SYSTEM_TRIGGER = "system.trigger"


# severity 等级（写入端 100% 落盘，severity 仅消费端过滤，Q24）
SEVERITY_LEVELS = ("trace", "debug", "info", "warn", "error")
DEFAULT_SEVERITY = "info"
