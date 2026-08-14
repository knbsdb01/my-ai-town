"""交互式循环：结构化动作 + 真实移动 + 言语传播（回应 playtester 报告 #1/#3）。"""
from __future__ import annotations

import json
import math
import re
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
from .needs import apply_passive_decay, body_state_text
from .persona import build_persona_prompt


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


# 兜底提取 speak 台词的宽松正则：兼容 "text" 与 "utterance" 键，
# 容忍 text 内含未转义引号等畸形 JSON（F5：避免原始 LLM 输出整段入记忆）。
_TEXT_EXTRACT_RE = re.compile(r'"(?:text|utterance)"\s*:\s*"((?:[^"\\]|\\.)*)"')

# CJK 字符区间：输出语言校验用（玩家说英文但 agent 输出中文 → 触发重试）。
_CJK = re.compile(r"[\u4e00-\u9fff]")


def _player_spoke_english(agent: Agent, obs: list[str] | None = None) -> bool:
    """检测本 tick 玩家是否用英文发言（F1 二次修复）。

    heard 在 perceive（phase 1a）后已被消费进 obs 的 'I heard: ...' 条目并清空，
    因此同时查 agent.heard（直接调用 build_action_prompt 的测试/场景）与
    obs（真实 tick 运行场景）。agent 间广播条目无 'said in English:' 标记，
    天然不受影响。
    """
    entries = list(getattr(agent, "heard", []) or [])
    for o in obs or []:
        if o.startswith("I heard: "):
            entries.append(o[len("I heard: "):])
    return any(h.startswith("player") and "said in English:" in h for h in entries)


# 睡觉「在家」判定距离：距 home 建筑 rect 中心 ≤ 2.0 视为在家。
AT_HOME_DISTANCE = 2.0
# 睡眠状态机参数：强制入睡阈值 / 睡醒体力 / 最长睡眠 tick（1.5 游戏小时）
SLEEP_ENERGY_TRIGGER = 15.0
WAKE_ENERGY = 90.0
MAX_SLEEP_TICKS = 18
# F4（阶段 C）：move_away 反复撞墙 → 强制回家冷却 tick 数
HOME_RETREAT_TICKS = 3
# ① 工作到岗硬兜底（阶段 D minor）：距工作地点 >= 2.0 视为未到岗；连续 24 tick（2 游戏小时）强制 go_place
AT_WORK_DISTANCE = 2.0
WORK_MISSED_LIMIT = 24

# 阶段 D：兴趣关键词 → 匹配地点 id（地点清单兴趣排序用）
INTEREST_PLACE_KEYWORDS = {
    "奶酪": ["cafe"], "咖啡": ["cafe"], "八卦": ["plaza"], "闲聊": ["plaza"],
    "园艺": ["home_02"], "木工": ["workshop"], "独处": ["home_02"],
    "珠宝": ["cafe"], "赚钱": ["plaza"],
    "谜题": ["library"], "科学": ["library"], "旧书": ["library"], "书": ["library"],
    "布道": ["clinic"], "祷告": ["clinic"], "病人": ["clinic"], "帮助": ["clinic"],
    "太空": ["plaza"],
}


def _interests_places(agent: Agent, places: dict) -> tuple[list[str], set[str]]:
    """兴趣排序：返回 (ordered_ids, matched_ids)。

    与兴趣关键词命中的地点按兴趣顺序排前（保序），未命中排后；matched 为命中的地点 id 集合。
    """
    ordered = list(places)
    matched: list[str] = []
    for interest in agent.interests:
        for pid in INTEREST_PLACE_KEYWORDS.get(interest, []):
            if pid in places and pid not in matched:
                matched.append(pid)
    return matched + [pid for pid in ordered if pid not in matched], set(matched)


def sleep_cycle(agent: Agent, world: World, clock: Clock, places: dict | None = None) -> Action | None:
    """睡眠状态机（阶段 B）：返回强制动作或 None（正常 LLM 决策）。

    1) 睡醒判定：sleeping 且 (energy >= 90 或 clock.tick - sleep_start_tick >= 18) → 醒来（返回 None）
    2) 强制入睡：energy <= 15 且不在家 → 强制走向家（返回 Action(kind='move_place', target=home)，
       由 phase 2 的 move_place 分支按地点坐标移动；home 建筑不在 world 实体表，不能用普通 move）
    3) 已在家且 energy <= 15 → 开始睡（sleeping=True, sleep_start_tick=clock.tick），返回 idle
    4) 睡觉中 → 返回 idle（不参与对话、不移动）
    5) energy > 15 时不触发入睡（不困不能睡），天然满足 energy > 35 不允许入睡
    places 为 None 或找不到 home 时，「在家」判定退化：energy <= 15 → 原地睡。
    """
    home = agent.home
    if agent.sleeping:
        # 1) 睡醒判定
        if agent.needs.energy >= WAKE_ENERGY or clock.tick - agent.sleep_start_tick >= MAX_SLEEP_TICKS:
            agent.sleeping = False
            return None
        # 4) 睡觉中：不参与对话、不移动
        return Action(kind="idle")
    # 2/3) 强制入睡（energy <= 15）
    if agent.needs.energy <= SLEEP_ENERGY_TRIGGER:
        at_home = False
        if home and places and home in places:
            p = places[home]
            at_home = math.hypot(agent.x - p.x, agent.y - p.y) <= AT_HOME_DISTANCE
        if home and places and home in places and not at_home:
            # 不在家 → 强制走向家（move_place 内部动作，不走 LLM）
            return Action(kind="move_place", target=home)
        # 已在家（或无 home/places）→ 原地入睡
        agent.sleeping = True
        agent.sleep_start_tick = clock.tick
        return Action(kind="idle")
    return None


def move_toward_place(agent: Agent, place_id: str, places: dict, world: World, step: float = 1.5) -> bool:
    """向地点坐标移动一步；返回是否已到达（距离 < 0.8 视为到达）。

    places 缺失或地点未知返回 True（无法到达，原地）。用于强制回家睡觉（阶段 B 缺陷 1 修复）。
    """
    p = (places or {}).get(place_id)
    if p is None:
        return True
    dx, dy = p.x - agent.x, p.y - agent.y
    dist = math.hypot(dx, dy)
    if dist < 0.8:
        return True
    nx = agent.x + dx / dist * min(step, dist)
    ny = agent.y + dy / dist * min(step, dist)
    agent.x, agent.y = nx, ny
    world.move_entity(agent.agent_id, nx, ny)
    return False


def parse_action(raw: str) -> Action:
    raw = raw.strip()
    try:
        start, end = raw.find("{"), raw.rfind("}") + 1
        if start != -1 and end > start:
            d = json.loads(raw[start:end])
            kind = d.get("action", "idle")
            target = d.get("target") or d.get("place")  # go_place 兼容 place/target 键（阶段 C）
            return Action(kind=kind, target=target, text=d.get("text") or d.get("utterance") or "")
    except Exception:
        pass
    # 兜底（F5）：LLM 偶发输出 JSON 不合法（如 text 内含未转义引号）导致整窗口解析失败。
    # 先宽松正则提取 "text"/"utterance" 键的台词，避免把整段含花括号的原始输出当台词，
    # 否则记忆/事件里会出现 `{"action":"speak",...}` 原文。
    m = _TEXT_EXTRACT_RE.search(raw)
    if m:
        text = m.group(1).replace("\\\\", "\\").replace('\\"', '"')
        return Action(kind="speak", text=text)
    # 完全无 JSON 的散文：整段当说话
    return Action(kind="speak", text=raw)


def _place_name(places: dict | None, place_id: str) -> str:
    """地点 id → 中文名（places 缺失/未知时回退 id）。"""
    p = (places or {}).get(place_id)
    return p.name if p is not None else place_id


def build_action_prompt(agent: Agent, obs: list[str], memories,
                        game_seconds: float | None = None,
                        places: dict | None = None) -> str:
    # F1 二次修复：本 tick 玩家说英文 → 行为指令区整段切换为英文版（强指令 + 示例）。
    player_english = _player_spoke_english(agent, obs)
    lines = [build_persona_prompt(agent), "身体：" + body_state_text(agent.needs),
             f"Your current goal: {agent.plan}"]
    # 阶段 C：职业行（有 profession 时，persona 后注入）
    if agent.profession:
        lines.append(f"你的职业是{agent.profession}，工作地点是{_place_name(places, agent.workplace)}。")
    # 阶段 D：兴趣行（interests 非空时）
    if agent.interests:
        lines.append("你的兴趣：" + "、".join(agent.interests) + "。")
    # 阶段 B：低体力 / 很饿 / 时段节律提示（游戏内时钟可选注入）
    if agent.needs.energy <= 35:
        lines.append("你精力偏低，应优先考虑回家休息。")
    if agent.needs.satiety <= 20:
        lines.append("你饿得厉害，想找点吃的。")
    if game_seconds is not None:
        hour = int(game_seconds % 86400) // 3600
        if hour >= 23 or hour < 5:
            lines.append("现在是深夜，人们都在睡觉，你应该在家休息。")
        elif 21 <= hour <= 22:
            lines.append("夜深了，是时候回家了。")
        elif 5 <= hour <= 7:
            lines.append("清晨了，可以起床开始新的一天。")
        elif hour in (8, 9, 10) or hour in (14, 15, 16):
            if agent.profession and not agent.sleeping:
                # 阶段 C：工作时段 → 提示去上班（地点名动态取）；
                # ① 到岗后引导留在原地工作，不要反复选 go_place 白耗体力。
                lines.append(
                    f"现在是工作时段，你应该去{_place_name(places, agent.workplace)}上班；"
                    "若你已经在工作地点，就留在那里工作（idle 或与附近的人说话），不要再次选择 go_place。"
                )
            else:
                lines.append("现在是白天的工作时段。")
        elif hour in (12, 13):
            lines.append("中午了，可以午休或吃午饭。")
    if agent.daily_goals:
        lines.append("Today's plan: " + " ".join(f"{i}) {g}" for i, g in enumerate(agent.daily_goals, 1)))
    lines.append("What you perceive now:")
    lines += [f"- {o}" for o in obs]
    lines.append("Relevant memories:")
    lines += [f"- {m.memory.description}" for m in memories] or ["- (none)"]
    if agent.recent_speech:
        lines.append("You recently said (do NOT restate these; advance or change topic):")
        lines += [f"- {s}" for s in agent.recent_speech]
    # F3 精确重复提示：最后一条台词在窗口内重复出现过（且长度>=6）→ 强提示换内容
    if len(agent.recent_speech) >= 1:
        last = agent.recent_speech[-1]
        if len(last) >= 6 and last in agent.recent_speech[:-1]:
            lines.append(
                "You have already said this exact line before. Say something completely different, "
                "or choose idle if you have nothing new to add."
            )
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
    if player_english:
        lines.append(
            "The player just spoke to you in English. You MUST reply in English — "
            "write the text field in English.\n"
            'Example of a valid reply: {"action":"speak","target":"player-1","text":"I run a small shop in town."}\n'
            "Choose ONE action. Reply with JSON only, one of:\n"
            '  {"action":"move","target":"<agent_id>"}\n'
            '  {"action":"go_place","place":"<place_id>"}\n'
            '  {"action":"speak","target":"<agent_id>","text":"<what you say>"}\n'
            '  {"action":"move_away"}\n'
            '  {"action":"idle"}'
        )
    else:
        lines.append(
            "Choose ONE action. Reply with JSON only, one of:\n"
            '  {"action":"move","target":"<agent_id>"}\n'
            '  {"action":"go_place","place":"<place_id>"}\n'
            '  {"action":"speak","target":"<agent_id>","text":"<what you say>"}\n'
            '  {"action":"move_away"}\n'
            '  {"action":"idle"}\n'
            "If your goal is to avoid the crowd and someone is nearby, you may choose move_away to move away from them. "
            "Do NOT repeat yourself or merely rephrase your previous line. "
            "Advance the topic or respond to what others said. Keep speech under 120 characters."
        )
    # 阶段 C/D：可去地点清单（从 places 动态生成 + 家；无 places 时省略）。
    # 阶段 D：兴趣命中的地点排前并标注「符合你的兴趣」。
    if places:
        ordered, matched = _interests_places(agent, places)
        names = []
        for pid in ordered:
            label = f"{pid}（{_place_name(places, pid)}）"
            if pid in matched:
                label += "（符合你的兴趣）"
            names.append(label)
        if agent.home and agent.home in places:
            names.append("你的家")
        lines.append("Places you can go to: " + ", ".join(names) + ".")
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
    places: dict | None = None,
) -> None:
    id2name = {a.agent_id: a.name for a in agents}
    # 阶段 B：每游戏小时被动衰减（体力/饱腹/压力），睡觉则恢复。
    for a in agents:
        apply_passive_decay(a, clock)
    # phase 1: 决策（结构化动作）
    # 1a) 串行感知 + 检索：纯本地、确定，事件（agent.perceive/agent.retrieve）顺序固定，
    #     避免并发检索打分导致事件交错、破坏确定性（保序）。
    prepared = []
    sleeping_actions: dict[str, Action] = {}
    for a in agents:
        obs, scored = _perceive_retrieve(a, world, bus, clock, k, world_facts)
        prepared.append((a, obs, scored))
        # 阶段 B：睡眠状态机（串行、纯本地）——命中则本 tick 不参加 LLM decide，
        # 直接在 _decide 内返回强制动作，保持 R16 并发结构不变。
        was_sleeping = a.sleeping
        sa = sleep_cycle(a, world, clock, places)
        if sa is not None:
            sleeping_actions[a.agent_id] = sa
        if a.sleeping != was_sleeping:
            bus.emit(Event(type=EventType.AGENT_SLEEP,
                           payload={"sleeping": a.sleeping}, **_context(clock, a)))
        # F4（阶段 C）：home_retreat 冷却（优先级低于睡眠）——强制 move_place 回家，
        # 到家清零；否则每 tick 递减（最多 HOME_RETREAT_TICKS tick）。
        if a.agent_id not in sleeping_actions and a.home_retreat > 0:
            at_home = False
            if a.home and places and a.home in places:
                p = places[a.home]
                at_home = math.hypot(a.x - p.x, a.y - p.y) <= AT_HOME_DISTANCE
            if at_home or not a.home:
                a.home_retreat = 0
            else:
                sleeping_actions[a.agent_id] = Action(kind="move_place", target=a.home)
                a.home_retreat -= 1
        # ① 工作到岗硬兜底（阶段 D minor，状态机；优先级低于睡眠/回家冷却）：
        # - work_forced=True：每 tick 强制 go_place 上班（LLM 不参与、不 speak），
        #   到达工作地点（距 workplace < 2.0）→ 解除强制并清零计数。
        # - 工作时段（8-11/14-17 点）且距 workplace >= 2.0 → 连续计数；
        #   >= 24 tick（2 游戏小时）未到岗 → 进入 work_forced 模式。
        # - 到岗/非工作时段清零；work_forced 模式下不重复计数。
        if (a.agent_id not in sleeping_actions and a.profession and a.workplace
                and places and a.workplace in places and not a.sleeping):
            wp = places[a.workplace]
            at_work = math.hypot(a.x - wp.x, a.y - wp.y) < AT_WORK_DISTANCE
            if a.work_forced:
                if at_work:
                    a.work_forced = False  # 到达 → 解除强制模式
                    a.work_missed_ticks = 0
                else:
                    sleeping_actions[a.agent_id] = Action(kind="go_place", target=a.workplace)
            else:
                hour = int(clock.game_seconds % 86400) // 3600
                in_work_hours = hour in (8, 9, 10) or hour in (14, 15, 16)
                if in_work_hours and not at_work:
                    a.work_missed_ticks += 1
                    if a.work_missed_ticks >= WORK_MISSED_LIMIT:
                        a.work_forced = True
                        a.work_missed_ticks = 0
                        sleeping_actions[a.agent_id] = Action(kind="go_place", target=a.workplace)
                else:
                    a.work_missed_ticks = 0  # 已在岗或非工作时段 → 清零

    # 1b) 并发 decide：llm.chat + parse_action（agent 间并发、单 agent 内串行）。
    #     每个 worker 只触碰自己的 agent（directive 消费、prompt 构建均局部），
    #     llm.request/llm.response 事件的相对顺序允许并发交错（见 engine/llm/logged.py）。
    def _decide(item):
        a, obs, scored = item
        forced = sleeping_actions.get(a.agent_id)
        if forced is not None:
            return forced
        if a.directive is not None:
            action = Action(kind="speak", target=None, text=a.directive)
            a.directive = None
            return action
        if budget is not None and budget.exhausted:
            return Action(kind="idle")
        prompt = build_action_prompt(a, obs, scored, game_seconds=clock.game_seconds, places=places)
        resp = llm.chat([{"role": "user", "content": prompt}], max_tokens=120, temperature=0.7,
                        _event_context=_context(clock, a))
        action = parse_action(resp.content)
        # budget.record 在并发线程内记账：TokenBudget.record 是非原子的 +=，线程间
        # 计数可能存在极小竞态误差（丢失个别线程的增量），与串行时语义一致即可容忍；
        # 且并发下 exhausted 判定为竞态快照（与串行的逐 agent 判定略有差异，均在容差内）。
        if budget is not None:
            budget.record(resp.total_tokens)
        # F1 二次修复（行为层双保险之二）：玩家本 tick 说英文但输出中文 → 用英文强指令
        # 追加到 prompt 末尾重试一次（上限 1 次，重试仍中文则接受）。重试仍在并发
        # _decide worker 内进行，保持 R16 并发结构不变。
        if (_player_spoke_english(a, obs) and action.kind == "speak"
                and action.text and _CJK.search(action.text)):
            retry_prompt = (prompt + "\n\nIMPORTANT: You replied in Chinese, but the player is "
                            "speaking English. Reply again in English, using the same JSON format.")
            resp = llm.chat([{"role": "user", "content": retry_prompt}], max_tokens=120, temperature=0.7,
                            _event_context=_context(clock, a))
            action = parse_action(resp.content)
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
        # F3 硬拦截：逐字重复台词（长度>=6，且与窗口内任一条完全相同）→ 强制 idle。
        # 比 prompt 提示更可靠；短句（如"你好""谢谢"）豁免，避免误杀正常寒暄。
        repetition_blocked = False
        if (action.kind == "speak" and len(action.text) >= 6
                and action.text in a.recent_speech):
            repetition_blocked = True
            action = Action(kind="idle")
        action = apply_interaction_rules(action, a, world, agents)
        forced = None
        if (action.kind == "move" and action.target == a.last_move_target
                and a.consecutive_same_target >= 6):
            # R13-1 追逐疲劳硬规则：连续 6 tick 追同一目标无进展 → 强制放弃（idle）
            a.chase_fatigue = True
            forced = "chase"
            action = Action(kind="idle")
        elif action.kind == "move_away" and a.stuck_ticks >= 2:
            # F4（阶段 C）：move_away 反复撞墙 → 强制回家（不再只强制 1 tick idle，
            # 否则下一 tick LLM 又选 move_away）；home 为空时退回 idle。
            forced = "stuck"
            if a.home:
                a.home_retreat = HOME_RETREAT_TICKS
                a.stuck_ticks = 0
                action = Action(kind="move_place", target=a.home)
            else:
                action = Action(kind="idle")
        gated_from_speak = was_speak and action.kind != "speak"
        gated.append((a, obs, scored, action, gated_from_speak, intent_text, forced, repetition_blocked))

    # phase 2: 应用动作 + 记录言语
    utterances = []  # (speaker, target, text)
    for a, obs, scored, action, gated_from_speak, intent_text, forced, repetition_blocked in gated:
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
        if repetition_blocked:
            decide_payload["repetition_blocked"] = True
        if gated_from_speak:
            decide_payload["gated_from_speak"] = True
            decide_payload["intent"] = intent_text
        bus.emit(Event(type=EventType.AGENT_DECIDE, payload=decide_payload, **_context(clock, a)))
        # 阶段 B：活动消耗（300s/tick 下按比例缩放：speak -0.2 / move -0.4 / idle +0.1），
        # 每次动作后 clamp 到体力上限。move_place 在它自己的分支里单独扣 0.4（避免双扣）。
        if action.kind == "speak":
            a.needs.energy -= 0.2
        elif action.kind in ("move", "move_away"):
            a.needs.energy -= 0.4
        elif action.kind == "idle":
            a.needs.energy += 0.1
        a.needs.clamp(a.max_energy)
        if action.kind == "move" and action.target and world.contains(action.target):
            move_toward(a, action.target, world, move_step)
            a.stuck_ticks = 0
            bus.emit(Event(type=EventType.AGENT_ACT, payload={"action": f"move toward {action.target}", "kind": "move", "position": [a.x, a.y]}, **_context(clock, a)))
            a.memory.add(Memory(description=f"{a.name} moved toward {action.target}.", created_tick=clock.tick, last_access_tick=clock.tick, importance=1.0))
        elif action.kind == "move_place":
            # 阶段 B 缺陷 1 修复：向地点坐标移动（home 建筑不在 world 实体表，普通 move 会被丢弃）。
            arrived = move_toward_place(a, action.target, places, world, move_step)
            a.needs.energy -= 0.4
            a.needs.clamp(a.max_energy)
            bus.emit(Event(type=EventType.AGENT_ACT, payload={"action": f"go to {action.target}", "kind": "move_place", "position": [a.x, a.y]}, **_context(clock, a)))
            a.memory.add(Memory(description=f"{a.name} went toward {action.target}.", created_tick=clock.tick, last_access_tick=clock.tick, importance=1.0))
            # 到达家后不做额外处理：下一 tick sleep_cycle 会看到「在家」→ 入睡（保持状态机单一入口）
            _ = arrived
        elif action.kind == "go_place":
            # 阶段 C：LLM 主动去地点（go_place 动作）。未知地点 → 原地 idle（+0.1 歇息）。
            # ② 中文地点名反查：target 不在 places 时按 name 反查（如"诊所"→clinic）。
            if places and action.target not in places:
                for pid, pl in places.items():
                    if action.target == pl.name or (pl.name and pl.name in action.target):
                        action.target = pid
                        break
            if not places or action.target not in places:
                a.needs.energy += 0.1
                a.needs.clamp(a.max_energy)
                bus.emit(Event(type=EventType.AGENT_ACT, payload={"action": f"go to unknown {action.target}", "kind": "idle", "position": [a.x, a.y]}, **_context(clock, a)))
            else:
                pl = places[action.target]
                dist = math.hypot(a.x - pl.x, a.y - pl.y)
                already_there = dist < 0.8
                if already_there:
                    # ① 到岗后原地重选同一地点：不移动、不扣体力（+0.1 等同歇息），
                    # act 事件用 kind="work"（在岗工作），不再重复写 arrived 记忆。
                    a.needs.energy += 0.1
                    a.needs.clamp(a.max_energy)
                    # ② 文案：有职业 → "working at {place}"；无业者 → "visiting {place}"
                    label = f"working at {action.target}" if a.profession else f"visiting {action.target}"
                    bus.emit(Event(type=EventType.AGENT_ACT, payload={"action": label, "kind": "work", "position": [a.x, a.y]}, **_context(clock, a)))
                else:
                    move_toward_place(a, action.target, places, world, move_step)
                    a.needs.energy -= 0.4
                    a.needs.clamp(a.max_energy)
                    bus.emit(Event(type=EventType.AGENT_ACT, payload={"action": f"go to {action.target}", "kind": "go_place", "position": [a.x, a.y]}, **_context(clock, a)))
                    a.memory.add(Memory(description=f"{a.name} went to {action.target}.", created_tick=clock.tick, last_access_tick=clock.tick, importance=1.0))
                    if math.hypot(a.x - pl.x, a.y - pl.y) < 0.8:
                        # 本次移动后到达 → 写一条 arrived 记忆（此后已在家判定走 work 分支，不重复写）
                        a.memory.add(Memory(description=f"{a.name} arrived at {action.target}.", created_tick=clock.tick, last_access_tick=clock.tick, importance=2.0))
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
            if len(a.recent_speech) > 10:
                a.recent_speech.pop(0)
        else:
            a.stuck_ticks = 0
            bus.emit(Event(type=EventType.AGENT_ACT, payload={"action": "idle", "kind": "idle"}, **_context(clock, a)))
            a.memory.add(Memory(description=f"{a.name} idled.", created_tick=clock.tick, last_access_tick=clock.tick, importance=2.0))
        # 被门控的 speak 意图同样记入 recent_speech，让「Do NOT repeat」对远距/被覆盖的台词生效
        if gated_from_speak and intent_text:
            a.recent_speech.append(intent_text)
            if len(a.recent_speech) > 10:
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
