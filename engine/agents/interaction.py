"""交互式循环：结构化动作 + 真实移动 + 言语传播（回应 playtester 报告 #1/#3）。"""
from __future__ import annotations

import json
import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from engine.core.clock import Clock
from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.world import World
from engine.llm.budget import TokenBudget
from engine.memory.memory import Memory, lexical_relevance

from .agent import Agent, PERCEIVE_RADIUS
from .loop import _context, _perceive_retrieve


# 目标感知 + 邻近门控：说话距离与回避半径（回应 playtester 报告"隔空喊话/目标-行为矛盾"）
SPEAK_DISTANCE = 3.5
# 与感知半径一致：一感知到邻居即纳入斥力场，避免只躲最近邻、撞向次近邻或边界零位移（复测 HIGH #1）
AVOID_RADIUS = PERCEIVE_RADIUS
# 近距离阈值：最近邻居 ≤ AVOID_CLOSE 时无条件回避（覆盖一切动作）；介于 AVOID_CLOSE 与
# AVOID_RADIUS 之间时仅把「走向人群」的 move 改写为 move_away，speak/idle 保留（W2-1）。
AVOID_CLOSE = 2.0


@dataclass
class Action:
    kind: str  # move | move_away | speak | idle
    target: str | None = None
    text: str = ""


def parse_action(raw: str) -> Action:
    raw = raw.strip()
    try:
        start, end = raw.find("{"), raw.rfind("}") + 1
        if start != -1 and end > start:
            d = json.loads(raw[start:end])
            kind = d.get("action", "idle")
            return Action(kind=kind, target=d.get("target"), text=d.get("text") or d.get("utterance") or "")
    except Exception:
        pass
    # 兜底：整段当说话
    return Action(kind="speak", text=raw)


def build_action_prompt(agent: Agent, obs: list[str], memories) -> str:
    lines = [f"You are {agent.name}. {agent.identity}", f"Your current goal: {agent.plan}"]
    if agent.daily_goals:
        lines.append("Today's plan: " + " ".join(f"{i}) {g}" for i, g in enumerate(agent.daily_goals, 1)))
    lines.append("What you perceive now:")
    lines += [f"- {o}" for o in obs]
    lines.append("Relevant memories:")
    lines += [f"- {m.memory.description}" for m in memories] or ["- (none)"]
    if agent.recent_speech:
        lines.append("You recently said (do NOT restate these; advance or change topic):")
        lines += [f"- {s}" for s in agent.recent_speech]
    lines.append(
        "If your last two lines were about the same topic, switch to a different one — "
        "ask about the other person, mention something you just perceived, or act on your goal."
    )
    # R14-2 话题锁死硬提示：最后两句词法相似度过高 → 强制换题（人设驱动的同题循环用弱提示压不住）
    if len(agent.recent_speech) >= 2:
        sim = lexical_relevance(agent.recent_speech[-1], agent.recent_speech[-2])
        if sim > 0.25:
            lines.append(
                f"Your last two lines were nearly identical in subject (similarity {sim:.2f}). "
                "You MUST change the subject this turn — do NOT mention the same topic again."
            )
    # R13-1 追逐疲劳提示：连续朝同一目标无进展时引导放弃（硬规则在 1c 门控段，>=6 强制 idle）
    if agent.consecutive_same_target >= 3 and agent.last_move_target:
        lines.append(
            f"You have been moving toward {agent.last_move_target} for "
            f"{agent.consecutive_same_target} ticks with no visible progress. "
            "Consider giving up, switching targets, or doing something else."
        )
    # R13-2 卡死提示：上次 move_away 未移动时引导换方向或停下
    if agent.stuck_ticks == 1:
        lines.append(
            "You are stuck: your last attempt to move away did not change your position. "
            "Try a different direction or stop and idle."
        )
    lines.append(
        "Choose ONE action. Reply with JSON only, one of:\n"
        '  {"action":"move","target":"<agent_id>"}\n'
        '  {"action":"speak","target":"<agent_id>","text":"<what you say>"}\n'
        '  {"action":"move_away"}\n'
        '  {"action":"idle"}\n'
        "If your goal is to avoid the crowd and someone is nearby, you may choose move_away to move away from them. "
        "Do NOT repeat yourself or merely rephrase your previous line. "
        "Advance the topic or respond to what others said. Keep speech under 120 characters."
    )
    # R14-3 回避人设发言引导：不必每次逃跑，可以嘟囔或简短回话
    if "avoid" in agent.plan.lower():
        lines.append(
            "Even though you prefer to keep your distance, you may grumble to yourself "
            "or give a curt reply if someone speaks to you — you do not have to flee every time."
        )
    return "\n".join(lines)


def move_toward(agent: Agent, target_id: str, world: World, step: float = 1.5) -> None:
    tpos = world.position(target_id)
    apos = world.position(agent.agent_id)
    dx, dy = tpos.x - apos.x, tpos.y - apos.y
    dist = math.hypot(dx, dy)
    if dist <= 1e-6:
        return
    nx = apos.x + dx / dist * step
    ny = apos.y + dy / dist * step
    nx = max(0.0, min(float(world.width - 1), nx))
    ny = max(0.0, min(float(world.height - 1), ny))
    agent.x, agent.y = nx, ny
    world.move_entity(agent.agent_id, nx, ny)


def move_away(agent: Agent, world: World, agents: list[Agent], step: float = 1.5) -> None:
    """沿 AVOID_RADIUS 内所有邻居的「最大角度间隙」中点方向逃离 step，坐标 clamp 到世界边界。

    把半径内每个邻居相对 agent 的极角排序，相邻角（含首尾 2π 环绕）之间最大空隙的中点，
    即离所有邻居最远、最开放的方向——天然远离所有邻居，不被最近邻的强斥力主导而撞向
    次近邻：单个邻居时中点恰为避开它的方向，两个同侧邻居时为其反方向，对称/不均环绕时
    为缺口方向。半径内无任何邻居时原地不动（不沿远处的全局最近邻移动）。
    """
    apos = world.position(agent.agent_id)
    angles: list[float] = []
    for other in agents:
        if other.agent_id == agent.agent_id or not world.contains(other.agent_id):
            continue
        opos = world.position(other.agent_id)
        if apos.distance(opos) > AVOID_RADIUS:
            continue
        ang = math.atan2(opos.y - apos.y, opos.x - apos.x)
        if ang < 0:
            ang += 2 * math.pi
        angles.append(ang)
    if not angles:
        return  # 半径内无邻居：原地不动
    angles.sort()
    max_gap = 0.0
    gap_start = 0.0
    n = len(angles)
    for i in range(n):
        nxt = angles[i + 1] if i + 1 < n else angles[0] + 2 * math.pi
        gap = nxt - angles[i]
        if gap > max_gap:
            max_gap = gap
            gap_start = angles[i]
    mid_angle = gap_start + max_gap / 2.0
    nx = apos.x + math.cos(mid_angle) * step
    ny = apos.y + math.sin(mid_angle) * step
    nx = max(0.0, min(float(world.width - 1), nx))
    ny = max(0.0, min(float(world.height - 1), ny))
    agent.x, agent.y = nx, ny
    world.move_entity(agent.agent_id, nx, ny)


def apply_interaction_rules(action: Action, agent: Agent, world: World, agents: list[Agent]) -> Action:
    """目标感知 + 邻近门控：avoid 目标分层回避；远距离喊话转移动。纯函数，不改状态。"""
    # 规则 1（最高优先级）：avoid 目标分层门控（回应 playtester 报告：avoid 却主动走向人群，
    # 以及 36 tick 内被逼到墙角仍持续 move_away 的死锁）。
    # - 最近邻居 ≤ AVOID_CLOSE：无条件 move_away（覆盖 move/speak/idle 任意动作）。
    # - 最近邻居 ∈ (AVOID_CLOSE, AVOID_RADIUS]：仅当原动作是 move（走向人群）时改写为 move_away，
    #   speak/idle 保留（允许远距离说话、允许歇脚）。
    # - 连续 move_away ≥ 6 tick：疲惫效应，跳过本次强制，让 LLM 正常决策一次以打破死循环。
    if "avoid" in agent.plan.lower() and agent.consecutive_move_away < 6:
        apos = world.position(agent.agent_id)
        nearest: float | None = None
        for other in agents:
            if other.agent_id == agent.agent_id or not world.contains(other.agent_id):
                continue
            d = apos.distance(world.position(other.agent_id))
            if nearest is None or d < nearest:
                nearest = d
        if nearest is not None and nearest <= AVOID_RADIUS:
            if nearest <= AVOID_CLOSE:
                # R14-1：近距离允许「就近发言」——目标为 None（嘟囔/广播）或目标在
                # SPEAK_DISTANCE 内的 speak 保留（沉默的逃亡者不如脾气差的对话者鲜活）；
                # 但对远处喊话仍 move_away（否则会被 speak 门控转成走向人群，与 avoid 冲突）。
                if action.kind == "speak":
                    if action.target is None or not world.contains(action.target):
                        return action
                    if apos.distance(world.position(action.target)) <= SPEAK_DISTANCE:
                        return action
                return Action(kind="move_away")
            if action.kind == "move":
                return Action(kind="move_away")
    if action.kind == "speak" and action.target and world.contains(action.target):
        apos = world.position(agent.agent_id)
        tpos = world.position(action.target)
        if apos.distance(tpos) > SPEAK_DISTANCE:
            return Action(kind="move", target=action.target)
    return action


def world_tick_interactive(
    agents: list[Agent],
    world: World,
    bus: EventBus,
    llm: Any,
    clock: Clock,
    k: int = 3,
    budget: TokenBudget | None = None,
    move_step: float = 1.5,
    speak_radius: float = 6.0,
    world_facts: dict | None = None,
) -> None:
    id2name = {a.agent_id: a.name for a in agents}
    # phase 1: 决策（结构化动作）
    # 1a) 串行感知 + 检索：纯本地、确定，事件（agent.perceive/agent.retrieve）顺序固定，
    #     避免并发检索打分导致事件交错、破坏确定性（保序）。
    prepared = []
    for a in agents:
        obs, scored = _perceive_retrieve(a, world, bus, clock, k, world_facts)
        prepared.append((a, obs, scored))

    # 1b) 并发 decide：llm.chat + parse_action（agent 间并发、单 agent 内串行）。
    #     每个 worker 只触碰自己的 agent（directive 消费、prompt 构建均局部），
    #     llm.request/llm.response 事件的相对顺序允许并发交错（见 engine/llm/logged.py）。
    def _decide(item):
        a, obs, scored = item
        if a.directive is not None:
            action = Action(kind="speak", target=None, text=a.directive)
            a.directive = None
            return action
        if budget is not None and budget.exhausted:
            return Action(kind="idle")
        prompt = build_action_prompt(a, obs, scored)
        resp = llm.chat([{"role": "user", "content": prompt}], max_tokens=120, temperature=0.7,
                        _event_context=_context(clock, a))
        action = parse_action(resp.content)
        # budget.record 在并发线程内记账：TokenBudget.record 是非原子的 +=，线程间
        # 计数可能存在极小竞态误差（丢失个别线程的增量），与串行时语义一致即可容忍；
        # 且并发下 exhausted 判定为竞态快照（与串行的逐 agent 判定略有差异，均在容差内）。
        if budget is not None:
            budget.record(resp.total_tokens)
        return action

    # 空 agent 列表跳过执行器（ThreadPoolExecutor 要求 max_workers >= 1）。
    if prepared:
        with ThreadPoolExecutor(max_workers=min(len(agents), 8)) as ex:
            decisions = list(ex.map(_decide, prepared))
    else:
        decisions = []

    # 1c) 串行门控：结果按原 agent 顺序映射回，apply_interaction_rules 保持串行、顺序确定
    #     （世界坐标尚未被本 tick 的移动改变，决策后立刻门控得到最终动作）。
    #     先记下原始 speak 意图：被门控为 move/move_away 时也要保留文本（反重复 + 观察痕迹）。
    #     R13 疲劳强制优先级高于 avoid 门控（r13-spec-fatigue.md）：directive > 预算耗尽 >
    #     疲劳/卡死强制 idle > avoid 分层门控 > 原动作。
    gated = []
    for (a, obs, scored), action in zip(prepared, decisions):
        was_speak = action.kind == "speak"
        intent_text = action.text if was_speak else None
        action = apply_interaction_rules(action, a, world, agents)
        forced = None
        if (action.kind == "move" and action.target == a.last_move_target
                and a.consecutive_same_target >= 6):
            # R13-1 追逐疲劳硬规则：连续 6 tick 追同一目标无进展 → 强制放弃（idle）
            a.chase_fatigue = True
            forced = "chase"
            action = Action(kind="idle")
        elif action.kind == "move_away" and a.stuck_ticks >= 2:
            # R13-2 卡死强制 idle：move_away 零位移累计 2 tick → 停下歇脚
            forced = "stuck"
            action = Action(kind="idle")
        gated_from_speak = was_speak and action.kind != "speak"
        gated.append((a, obs, scored, action, gated_from_speak, intent_text, forced))

    # phase 2: 应用动作 + 记录言语
    utterances = []  # (speaker, target, text)
    for a, obs, scored, action, gated_from_speak, intent_text, forced in gated:
        # 疲惫效应计数：应用 move_away 后 +1，其他动作清零（W2-1 打破连续逃离死循环）。
        if action.kind == "move_away":
            a.consecutive_move_away += 1
        else:
            a.consecutive_move_away = 0
        # R13-1 追逐计数：move 同目标 +1；目标变化重记；其他动作清零。
        if action.kind == "move" and action.target:
            if action.target == a.last_move_target:
                a.consecutive_same_target += 1
            else:
                a.last_move_target = action.target
                a.consecutive_same_target = 1
        else:
            a.consecutive_same_target = 0
        decide_payload = {
            "decision": action.text or action.kind, "action_kind": action.kind,
            "target": action.target, "memories_used": [s.memory.description for s in scored],
        }
        if forced == "chase":
            decide_payload["chase_fatigue"] = True
            decide_payload["target"] = a.last_move_target
            a.chase_fatigue = False
        if forced == "stuck":
            decide_payload["stuck_forced_idle"] = True
        if gated_from_speak:
            decide_payload["gated_from_speak"] = True
            decide_payload["intent"] = intent_text
        bus.emit(Event(type=EventType.AGENT_DECIDE, payload=decide_payload, **_context(clock, a)))
        if action.kind == "move" and action.target and world.contains(action.target):
            move_toward(a, action.target, world, move_step)
            a.stuck_ticks = 0
            bus.emit(Event(type=EventType.AGENT_ACT, payload={"action": f"move toward {action.target}", "kind": "move", "position": [a.x, a.y]}, **_context(clock, a)))
            a.memory.add(Memory(description=f"{a.name} moved toward {action.target}.", created_tick=clock.tick, last_access_tick=clock.tick, importance=1.0))
        elif action.kind == "move_away":
            bx, by = a.x, a.y
            move_away(a, world, agents, move_step)
            # R13-2 卡死检测：位移 < 1e-6 视为撞墙/边界空转
            if abs(a.x - bx) < 1e-6 and abs(a.y - by) < 1e-6:
                a.stuck_ticks += 1
            else:
                a.stuck_ticks = 0
            bus.emit(Event(type=EventType.AGENT_ACT, payload={"action": "move away", "kind": "move_away", "position": [a.x, a.y]}, **_context(clock, a)))
            a.memory.add(Memory(description=f"{a.name} moved away from others.", created_tick=clock.tick, last_access_tick=clock.tick, importance=1.0))
        elif action.kind == "speak":
            text = action.text
            a.stuck_ticks = 0
            # R15：发言带 target（conversation 轻量方案——可归因"对谁说"）
            bus.emit(Event(type=EventType.AGENT_SPEAK, conversation_id=None,
                           payload={"speaker": a.name, "text": text, "target": action.target},
                           **_context(clock, a)))
            utterances.append((a, action.target, text))
            a.memory.add(Memory(description=f"{a.name} said: '{text}'", created_tick=clock.tick, last_access_tick=clock.tick, importance=5.0))
            a.recent_speech.append(text)
            if len(a.recent_speech) > 3:
                a.recent_speech.pop(0)
        else:
            a.stuck_ticks = 0
            bus.emit(Event(type=EventType.AGENT_ACT, payload={"action": "idle", "kind": "idle"}, **_context(clock, a)))
            a.memory.add(Memory(description=f"{a.name} idled.", created_tick=clock.tick, last_access_tick=clock.tick, importance=2.0))
        # 被门控的 speak 意图同样记入 recent_speech，让「Do NOT repeat」对远距/被覆盖的台词生效
        if gated_from_speak and intent_text:
            a.recent_speech.append(intent_text)
            if len(a.recent_speech) > 3:
                a.recent_speech.pop(0)

    # phase 3: 言语空间广播——显式 target 必达 + 半径内旁听者也能听到（信息三角扩散）
    for speaker, target, text in utterances:
        sp = world.position(speaker.agent_id)
        for a in agents:
            if a.agent_id == speaker.agent_id:
                continue
            d = sp.distance(world.position(a.agent_id))
            if a.agent_id == target or d <= speak_radius:
                a.heard.append(f"{speaker.name} said: '{text}'")
                # R13-1：对方开口回应 → 追逐有成效，清零连续追逐计数
                if a.last_move_target == speaker.agent_id:
                    a.consecutive_same_target = 0
