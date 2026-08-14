"""交互式循环：结构化动作 + 真实移动 + 言语传播（回应 playtester 报告 #1/#3）。"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

from engine.core.clock import Clock
from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.world import World
from engine.llm.budget import TokenBudget
from engine.memory.memory import Memory

from .agent import Agent, PERCEIVE_RADIUS
from .loop import _context, _perceive_retrieve


# 目标感知 + 邻近门控：说话距离与回避半径（回应 playtester 报告"隔空喊话/目标-行为矛盾"）
SPEAK_DISTANCE = 3.5
# 与感知半径一致：一感知到邻居即纳入斥力场，避免只躲最近邻、撞向次近邻或边界零位移（复测 HIGH #1）
AVOID_RADIUS = PERCEIVE_RADIUS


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
    lines.append("What you perceive now:")
    lines += [f"- {o}" for o in obs]
    lines.append("Relevant memories:")
    lines += [f"- {m.memory.description}" for m in memories] or ["- (none)"]
    if agent.recent_speech:
        lines.append("You recently said (do NOT restate these; advance or change topic):")
        lines += [f"- {s}" for s in agent.recent_speech]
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
    """目标感知 + 邻近门控：avoid 目标最高优先级回避；远距离喊话转移动。纯函数，不改状态。"""
    # 规则 1（最高优先级）：avoid 目标 + 邻居在 AVOID_RADIUS 内 → 无条件回避，
    # 覆盖 move/speak/idle 任意动作（回应 playtester 报告：avoid 却主动走向人群）。
    if "avoid" in agent.plan.lower():
        apos = world.position(agent.agent_id)
        for other in agents:
            if other.agent_id == agent.agent_id or not world.contains(other.agent_id):
                continue
            if apos.distance(world.position(other.agent_id)) <= AVOID_RADIUS:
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
) -> None:
    id2name = {a.agent_id: a.name for a in agents}
    # phase 1: 决策（结构化动作）
    prepared = []
    for a in agents:
        obs, scored = _perceive_retrieve(a, world, bus, clock, k)
        if a.directive is not None:
            action = Action(kind="speak", target=None, text=a.directive)
            a.directive = None
        elif budget is not None and budget.exhausted:
            action = Action(kind="idle")
        else:
            prompt = build_action_prompt(a, obs, scored)
            resp = llm.chat([{"role": "user", "content": prompt}], max_tokens=120, temperature=0.7,
                            _event_context=_context(clock, a))
            action = parse_action(resp.content)
            if budget is not None:
                budget.record(resp.total_tokens)
        # 决策后立刻门控（世界坐标尚未被本 tick 的移动改变），得到最终动作。
        # 先记下原始 speak 意图：被门控为 move/move_away 时也要保留文本（反重复 + 观察痕迹）。
        was_speak = action.kind == "speak"
        intent_text = action.text if was_speak else None
        action = apply_interaction_rules(action, a, world, agents)
        gated_from_speak = was_speak and action.kind != "speak"
        prepared.append((a, obs, scored, action, gated_from_speak, intent_text))

    # phase 2: 应用动作 + 记录言语
    utterances = []  # (speaker, target, text)
    for a, obs, scored, action, gated_from_speak, intent_text in prepared:
        decide_payload = {
            "decision": action.text or action.kind, "action_kind": action.kind,
            "target": action.target, "memories_used": [s.memory.description for s in scored],
        }
        if gated_from_speak:
            decide_payload["gated_from_speak"] = True
            decide_payload["intent"] = intent_text
        bus.emit(Event(type=EventType.AGENT_DECIDE, payload=decide_payload, **_context(clock, a)))
        if action.kind == "move" and action.target and world.contains(action.target):
            move_toward(a, action.target, world, move_step)
            bus.emit(Event(type=EventType.AGENT_ACT, payload={"action": f"move toward {action.target}", "kind": "move", "position": [a.x, a.y]}, **_context(clock, a)))
            a.memory.add(Memory(description=f"{a.name} moved toward {action.target}.", created_tick=clock.tick, last_access_tick=clock.tick, importance=3.0))
        elif action.kind == "move_away":
            move_away(a, world, agents, move_step)
            bus.emit(Event(type=EventType.AGENT_ACT, payload={"action": "move away", "kind": "move_away", "position": [a.x, a.y]}, **_context(clock, a)))
            a.memory.add(Memory(description=f"{a.name} moved away from others.", created_tick=clock.tick, last_access_tick=clock.tick, importance=3.0))
        elif action.kind == "speak":
            text = action.text
            bus.emit(Event(type=EventType.AGENT_SPEAK, conversation_id=None, payload={"speaker": a.name, "text": text}, **_context(clock, a)))
            utterances.append((a, action.target, text))
            a.memory.add(Memory(description=f"{a.name} said: '{text}'", created_tick=clock.tick, last_access_tick=clock.tick, importance=5.0))
            a.recent_speech.append(text)
            if len(a.recent_speech) > 3:
                a.recent_speech.pop(0)
        else:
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
