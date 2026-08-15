"""交互式循环：结构化动作 + 真实移动 + 言语传播（回应 playtester 报告 #1/#3）。"""
from __future__ import annotations

import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from engine.core.clock import Clock
from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.world import World
from engine.llm.budget import TokenBudget
from engine.memory.memory import Memory, lexical_relevance

from .agent import Agent, PERCEIVE_RADIUS
from .conversation import (
    CONVERSATION_DISTANCE,
    INVITE_TIMEOUT_TICKS,
    Conversation,
    ConversationRegistry,
    generate_reply,
    player_entity_id,
)
from .loop import _context, _perceive_retrieve
from .emotions import emotion_label, Emotions, EmotionShock
from .needs import apply_passive_decay, body_state_text
from .persona import build_persona_prompt
from .relations import (
    REPLY_WINDOW,
    bump_affinity,
    contains_rude_word,
    ensure_relation,
    relation_context_lines,
)


# 目标感知 + 邻近门控：说话距离与回避半径（回应 playtester 报告"隔空喊话/目标-行为矛盾"）
SPEAK_DISTANCE = 3.5
# 与感知半径一致：一感知到邻居即纳入斥力场，避免只躲最近邻、撞向次近邻或边界零位移（复测 HIGH #1）
AVOID_RADIUS = PERCEIVE_RADIUS
# 近距离阈值：最近邻居 ≤ AVOID_CLOSE 时无条件回避（覆盖一切动作）；介于 AVOID_CLOSE 与
# AVOID_RADIUS 之间时仅把「走向人群」的 move 改写为 move_away，speak/idle 保留（W2-1）。
AVOID_CLOSE = 2.0

# 生活行为（修复问题 1：NPC 除了对话还要吃饭/睡觉/工作/娱乐/休息）
EAT_SATIETY_LOW = 35.0       # 饱腹低于此值 → 去找吃的
EAT_SATIETY_FULL = 85.0      # 吃到此值停
EAT_SATIETY_PER_TICK = 12.0  # 每 tick 吃饭恢复的饱腹
EATING_SECONDS_PER_MEAL = 1800  # 一顿饭持续的游戏秒数（30 游戏分钟，按 clock.tick_duration 换算成 tick）
EAT_PLACE_DISTANCE = 0.8     # 距吃饭地点 < 此值视为已到
STRESS_LEISURE = 70.0        # 压力高于此值 → 去兴趣地点放松
AT_PLACE_DISTANCE = 0.8      # 距娱乐地点 < 此值视为已到
SPEAK_COOLDOWN_TICKS = 6     # 主动发言冷却（tick）；被点名/被玩家搭话的回应不受限

# 低配碰撞：move 落点附近（< 此半径，约一格）已有其他 agent 实体 → 本 tick 不移动（视为 idle）。
COLLISION_RADIUS = 0.6


@dataclass
class Action:
    kind: str  # move | move_away | speak | idle | eat | go_place | move_place
    target: str | None = None
    text: str = ""
    targets: list[str] = field(default_factory=list)  # speak 的指定对象列表（1 或 多个）
    forced_reply: bool = False  # 对话状态机强制回应（豁免逐字重复拦截，防止重试死循环）


# 兜底提取 speak 台词的宽松正则：兼容 "text" 与 "utterance" 键，
# 容忍 text 内含未转义引号等畸形 JSON（F5：避免原始 LLM 输出整段入记忆）。
_TEXT_EXTRACT_RE = re.compile(r'"(?:text|utterance)"\s*:\s*"((?:[^"\\]|\\.)*)"')

# CJK 字符区间：输出语言校验用（玩家说英文但 agent 输出中文 → 触发重试）。
_CJK = re.compile(r"[\u4e00-\u9fff]")


def _is_player_utterance(o: str) -> bool:
    """obs 条目是否为玩家发言：兼容两种格式。

    - 广播式：`player-1 said in Chinese: '...'`
    - 定向式（点 NPC 聊天）：`p1 said to you in Chinese: '...'`
    agent 间言语（`拉奇 said to you: ...` / `I overheard 拉奇 said ...`）从不含
    "said in" / "said to you in" 标记，天然不命中。
    """
    s = str(o)
    return "said in" in s or "said to you in" in s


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
    return any(
        (h.startswith("player") and "said in English:" in h)
        or "said to you in English:" in h
        for h in entries
    )


# 睡觉「在家」判定距离：距 home 建筑 rect 中心 ≤ 2.0 视为在家。
AT_HOME_DISTANCE = 2.0
# 睡眠状态机参数：强制入睡阈值 / 睡醒体力 / 最长睡眠 tick（1.5 游戏小时）
SLEEP_ENERGY_TRIGGER = 15.0
WAKE_ENERGY = 90.0
MAX_SLEEP_TICKS = 18
# 夜间节律（night_rhythm=True 时）：23:00 起强制回家入睡，05:00 后不再强制，
# 睡到 06:00 醒来。窗口内无论饥饿/体力都入睡；窗口外恢复现状体力驱动行为。
NIGHT_START_HOUR = 23   # 入睡窗口起点（含）
NIGHT_END_HOUR = 5      # 入睡窗口终点（不含，即 23:00-04:59 强制入睡）
NIGHT_WAKE_HOUR = 6     # 清晨醒来时刻（hour >= 6 醒）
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


def sleep_cycle(agent: Agent, world: World, clock: Clock, places: dict | None = None,
                night_rhythm: bool = False) -> Action | None:
    """睡眠状态机（阶段 B）：返回强制动作或 None（正常 LLM 决策）。

    1) 睡醒判定：night_sleep=True（夜间窗口入睡者）时 23-5 窗口 + 5-6 缓冲持续睡、hour >= 6 醒并清标记；
       否则（含白天应急睡眠）sleeping 且 (energy >= 90 或 clock.tick - sleep_start_tick >= 18) → 醒来（返回 None）
    2) 强制入睡：night_rhythm=True 且 23:00-04:59 → 无论饥饿/体力都强制入睡；否则 energy <= 15 且不在家
        → 强制走向家（返回 Action(kind='move_place', target=home)，
       由 phase 2 的 move_place 分支按地点坐标移动；home 建筑不在 world 实体表，不能用普通 move）
    3) 已在家（或无 home/places）→ 开始睡（sleeping=True, sleep_start_tick=clock.tick），返回 idle；
       night_sleep 仅在夜间窗口内入睡置 True，窗口外应急入睡不置（并清掉旧残留）
    4) 睡觉中 → 返回 idle（不参与对话、不移动）
    5) 窗口外且 energy > 15 时不触发入睡（不困不能睡），天然满足 energy > 35 不允许入睡
    places 为 None 或找不到 home 时，「在家」判定退化：窗口内/energy <= 15 → 原地睡。
    """
    home = agent.home
    hour = int(clock.game_seconds % 86400) // 3600
    night_window = night_rhythm and (hour >= NIGHT_START_HOUR or hour < NIGHT_END_HOUR)
    if agent.sleeping:
        # 1) 睡醒判定
        if agent.night_sleep:
            # 夜间节律入睡者：23-5 强制窗口 + 5-6 缓冲都持续睡；hour >= 6 才醒。
            if hour >= NIGHT_WAKE_HOUR:
                agent.sleeping = False
                agent.night_sleep = False
                return None
            return Action(kind="idle")
        # 非夜间节律入睡（含白天应急睡眠）：恢复体力或睡满最大时长才醒。
        if agent.needs.energy >= WAKE_ENERGY or clock.tick - agent.sleep_start_tick >= MAX_SLEEP_TICKS:
            agent.sleeping = False
            return None
        # 4) 睡觉中：不参与对话、不移动
        return Action(kind="idle")
    # 2/3) 强制入睡：夜间窗口无条件睡；窗口外沿用体力驱动（energy <= 15 才睡）。
    if night_window or agent.needs.energy <= SLEEP_ENERGY_TRIGGER:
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
        # 夜间窗口内入睡才标记 night_sleep（供 6 点强制唤醒判定）；
        # 窗口外应急入睡不置该标记（并清掉旧残留），睡到体力恢复为止。
        agent.night_sleep = night_window
        return Action(kind="idle")
    return None


def pick_eat_place(agent: Agent, places: dict | None) -> str | None:
    """吃饭地点：优先自己家，其次咖啡馆/广场；places 缺失返回 None（交给 LLM）。"""
    if not places:
        return None
    if agent.home and agent.home in places:
        return agent.home
    for pid in ("cafe", "plaza"):
        if pid in places:
            return pid
    return None


def pick_leisure_place(agent: Agent, places: dict | None) -> str | None:
    """娱乐/休息地点：兴趣命中的地点优先，否则广场。"""
    if not places:
        return None
    ordered, matched = _interests_places(agent, places)
    if matched:
        return ordered[0]  # ordered 把兴趣命中的地点排最前（保序）
    if "plaza" in places:
        return "plaza"
    return None


def lifecycle_forced_action(agent: Agent, world: World, clock: Clock,
                            places: dict | None = None) -> Action | None:
    """生活行为调度器（修复问题 1：NPC 有吃饭/睡觉/工作/娱乐/休息的生活，不只对话）。

    确定性状态机，在 LLM 决策之前运行；返回强制动作或 None（交给 LLM 自由决策）。
    优先级：吃饭 > 工作到岗 > 娱乐/休息（睡眠状态机 sleep_cycle 在调用方更高优先级）。
    - 吃饭：satiety 低 → 去吃饭地点（家/咖啡馆/广场）→ 原地吃 EATING_SECONDS_PER_MEAL 游戏秒（30 游戏分钟）恢复饱腹。
    - 工作：工作时段（8-11/14-17 点）且有职业未到岗 → 强制 go_place 上班（LLM 不再靠 24 tick 兜底）。
    - 娱乐：傍晚（17-19 点）或压力高 → 去兴趣地点/广场放松。
    """
    if agent.sleeping:
        return None
    hour = int(clock.game_seconds % 86400) // 3600

    # 1) 吃饭状态机
    if agent.eating:
        meal_ticks = max(1, round(EATING_SECONDS_PER_MEAL / clock.tick_duration))
        if (clock.tick - agent.eat_start_tick >= meal_ticks
                or agent.needs.satiety >= EAT_SATIETY_FULL):
            agent.eating = False
            agent.eat_place = ""
            return None
        return Action(kind="eat")
    if agent.needs.satiety <= EAT_SATIETY_LOW:
        pid = pick_eat_place(agent, places)
        if pid:
            p = places[pid]
            if math.hypot(agent.x - p.x, agent.y - p.y) >= EAT_PLACE_DISTANCE:
                return Action(kind="go_place", target=pid)
            agent.eating = True
            agent.eat_start_tick = clock.tick
            agent.eat_place = pid
            return Action(kind="eat")

    # 2) 工作到岗（work_forced 模式由原兜底负责，此处不重复接管）
    if (agent.profession and agent.workplace and not agent.work_forced
            and places and agent.workplace in places):
        if hour in (8, 9, 10) or hour in (14, 15, 16):
            wp = places[agent.workplace]
            if math.hypot(agent.x - wp.x, agent.y - wp.y) >= AT_WORK_DISTANCE:
                return Action(kind="go_place", target=agent.workplace)

    # 3) 娱乐/休息
    if agent.interests and places:
        if hour in (17, 18) or agent.needs.stress >= STRESS_LEISURE:
            pid = pick_leisure_place(agent, places)
            if pid:
                p = places[pid]
                if math.hypot(agent.x - p.x, agent.y - p.y) >= AT_PLACE_DISTANCE:
                    return Action(kind="go_place", target=pid)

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


# 多对象分隔符（修复问题 2）：target 支持逗号/顿号/分号/空格分隔的多个 agent id。
_TARGET_SPLIT_RE = re.compile(r"[,，、;；\s]+")


def _split_targets(target: Any) -> list[str]:
    """把 target 解析为对象 id 列表（单个 id 返回单元素列表；空/None 返回空列表）。"""
    if target is None:
        return []
    parts = [t for t in _TARGET_SPLIT_RE.split(str(target).strip()) if t]
    return parts


def parse_action(raw: str) -> Action:
    raw = raw.strip()
    try:
        start, end = raw.find("{"), raw.rfind("}") + 1
        if start != -1 and end > start:
            d = json.loads(raw[start:end])
            kind = d.get("action", "idle")
            target = d.get("target") or d.get("place")  # go_place 兼容 place/target 键（阶段 C）
            targets = d.get("targets")
            targets = [str(t) for t in targets] if isinstance(targets, list) else _split_targets(target)
            return Action(kind=kind, target=target, text=d.get("text") or d.get("utterance") or "",
                          targets=targets)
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


def _activity_for(action: Action, agent: Agent, places: dict | None = None) -> str:
    """把结构化动作映射为 AGENT_ACT 事件的 activity 语义标签（仅数据层可观测标注）。

    activity 与 kind 正交：kind 保留原始动作类别，activity 给观察者一个粗粒度语义
    （work/leisure/home/go/eat/sleep/talk/move/avoid/idle）。不影响门控/移动等既有行为。
    """
    kind = action.kind
    if kind == "eat":
        return "eat"
    if kind == "go_place":
        target = action.target or ""
        if target == agent.workplace:
            return "work"
        if "plaza" in target:
            return "leisure"
        if places:
            _, matched = _interests_places(agent, places)
            if target in matched:
                return "leisure"
        if target == agent.home:
            return "home"
        return "go"
    if kind == "move_place":
        return "home"
    if kind == "move":
        return "move"
    if kind == "move_away":
        return "avoid"
    if kind == "speak":
        return "talk"
    if kind == "idle":
        # 睡觉中的 idle 强制动作标为 sleep（区分「原地歇息」与「睡眠」）。
        return "sleep" if agent.sleeping else "idle"
    return kind


def build_action_prompt(agent: Agent, obs: list[str], memories,
                        game_seconds: float | None = None,
                        places: dict | None = None,
                        name2id: dict[str, str] | None = None,
                        tick: int = 0) -> str:
    # F1 二次修复：本 tick 玩家说英文 → 行为指令区整段切换为英文版（强指令 + 示例）。
    player_english = _player_spoke_english(agent, obs)
    # 情绪状态注入 prompt（L0 PAD 三元组 + 七情标签）
    emo = agent.emotions
    emotion_text = f"情绪：valence {emo.valence:+.2f} / arousal {emo.arousal:+.2f} / dominance {emo.dominance:+.2f}（{emotion_label(emo.valence, emo.arousal, emo.dominance)}）"
    lines = [build_persona_prompt(agent), "身体：" + body_state_text(agent.needs), emotion_text,
             f"Your current goal: {agent.plan}"]
    # 六欲/马斯洛：tier 3-5（归属/尊重/自我实现）动机注入（L3，LLM 决定高层行动）
    from .needs import motivation_text
    _motivation = motivation_text(agent.needs)
    if _motivation:
        lines.append("内心驱动：" + _motivation + "。")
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
    # 生活节律（修复问题 1）：明确非社交时段的默认姿态——忙于自己的生活，
    # 不要为了说话而说话；只有确有要事或有人搭话时才开口。
    # 修复：玩家搭话（"player-1 said in Chinese: ..."）同样视为点名，命中强提示分支。
    addressed_me = any(
        "said to you:" in str(o) or _is_player_utterance(o)
        for o in obs
    )
    overheard_only = any("I overheard" in str(o) for o in obs)
    if addressed_me:
        lines.append(
            "Someone just addressed you directly ('said to you'). "
            "You should reply to that person this turn — target them in your answer."
        )
    elif overheard_only:
        lines.append(
            "You overheard other people talking, but they were not speaking to you. "
            "You do NOT need to respond; just go about your own life."
        )
    lines.append(
        "People here have their own lives (eating, working, resting, hobbies). "
        "Do not chat for the sake of chatting — speak only when you have something "
        "specific to say to someone, or when someone speaks to you."
    )
    # 关系系统：把本 tick 有接触的人的关系状态注入决策（不认识/冷淡/厌恶/朋友），
    # 让人际表现更真实——不熟的人保持距离、讨厌的人可以不理或态度差。
    relation_lines = relation_context_lines(agent, obs, name2id, tick)
    if relation_lines:
        lines.append("你与他人的关系：")
        lines += relation_lines
    # 反 AI 味：像真人一样说话，而不是客服机器人。
    lines.append(
        "像真人一样说话：口语化、有真实语气和情绪，允许迟疑、简短、跑题甚至不回应；"
        "不要客服腔，不要每句都完整礼貌地客套。"
    )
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
            "Advance the topic or respond to what others said. Keep speech under 120 characters.\n"
            "You may address several people at once by listing their ids in \"targets\": "
            'e.g. {"action":"speak","targets":["a1","a2"],"text":"..."}.'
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


def next_position_toward(agent: Agent, target_id: str, world: World, step: float = 1.5) -> tuple[float, float] | None:
    """纯计算本 tick 沿 target 方向走 step 的落点；目标不存在/已到达返回 None（不移动）。

    move_toward 与 phase 2 应用段共享此逻辑，保证「碰撞判定用的落点」与「实际移动落点」一致。
    """
    if not world.contains(target_id):
        return None
    tpos = world.position(target_id)
    apos = world.position(agent.agent_id)
    dx, dy = tpos.x - apos.x, tpos.y - apos.y
    dist = math.hypot(dx, dy)
    if dist <= 1e-6:
        return None
    nx = apos.x + dx / dist * step
    ny = apos.y + dy / dist * step
    nx = max(0.0, min(float(world.width - 1), nx))
    ny = max(0.0, min(float(world.height - 1), ny))
    return nx, ny


def _cell_occupied(pos: tuple[float, float], self_agent: Agent, agents: list[Agent], world: World) -> bool:
    """落点附近（< COLLISION_RADIUS）是否已有其他 agent 实体。

    任一 other（≠self 且仍在世界内）距落点 < COLLISION_RADIUS 即视为被占用。
    """
    for other in agents:
        if other.agent_id == self_agent.agent_id or not world.contains(other.agent_id):
            continue
        if math.hypot(other.x - pos[0], other.y - pos[1]) < COLLISION_RADIUS:
            return True
    return False


def move_toward(agent: Agent, target_id: str, world: World, step: float = 1.5) -> None:
    pos = next_position_toward(agent, target_id, world, step)
    if pos is None:
        return
    nx, ny = pos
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


def apply_interaction_rules(action: Action, agent: Agent, world: World, agents: list[Agent],
                              exempt_avoid: set[str] | None = None) -> Action:
    """目标感知 + 邻近门控：avoid 目标分层回避；远距离喊话转移动。纯函数，不改状态。

    exempt_avoid：对话状态机强制走近的 agent 集合——对话义务优先于人设回避，
    否则 Bob（avoid people）会永远走不到对话对象身边、对话永远无法开始。
    """
    # 规则 1（最高优先级）：avoid 目标分层门控（回应 playtester 报告：avoid 却主动走向人群，
    # 以及 36 tick 内被逼到墙角仍持续 move_away 的死锁）。
    # - 最近邻居 ≤ AVOID_CLOSE：无条件 move_away（覆盖 move/speak/idle 任意动作）。
    # - 最近邻居 ∈ (AVOID_CLOSE, AVOID_RADIUS]：仅当原动作是 move（走向人群）时改写为 move_away，
    #   speak/idle 保留（允许远距离说话、允许歇脚）。
    # - 连续 move_away ≥ 6 tick：疲惫效应，跳过本次强制，让 LLM 正常决策一次以打破死循环。
    if ("avoid" in agent.plan.lower() and agent.consecutive_move_away < 6
            and agent.agent_id not in (exempt_avoid or ())):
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
    # 修复问题 2：多对象距离门控——任一指定对象超出 SPEAK_DISTANCE →
    # 先走向最近的超距对象（走近后再说）；全部够近才保留 speak。
    # targets 为空时回退到单 target（兼容直接构造 Action 的旧调用方）。
    if action.kind == "speak":
        targets = action.targets or ([action.target] if action.target else [])
        if targets:
            apos = world.position(agent.agent_id)
            far = [
                t for t in targets
                if world.contains(t) and apos.distance(world.position(t)) > SPEAK_DISTANCE
            ]
            if far:
                nearest = min(far, key=lambda t: apos.distance(world.position(t)))
                return Action(kind="move", target=nearest, targets=action.targets)
    return action


def _conv_ctx(clock: Clock, conv: Conversation, id2agent: dict) -> dict[str, Any]:
    """对话事件的归属上下文：取对话中第一个居民 agent（无则 agent_id=None）。"""
    for mid in conv.members:
        if mid in id2agent:
            return _context(clock, id2agent[mid])
    return {"tick": clock.tick, "game_seconds": clock.game_seconds,
            "ts_game": clock.ts_game, "agent_id": None}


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
    speak_cooldown: int = SPEAK_COOLDOWN_TICKS,
    conversations: ConversationRegistry | None = None,
    night_rhythm: bool = False,
) -> None:
    id2name = {a.agent_id: a.name for a in agents}
    name2id = {a.name: a.agent_id for a in agents}
    id2agent = {a.agent_id: a for a in agents}
    # 阶段 B：每游戏小时被动衰减（体力/饱腹/压力），睡觉则恢复。
    for a in agents:
        apply_passive_decay(a, clock)
    # phase 1: 决策（结构化动作）
    # 1a) 串行感知 + 检索：纯本地、确定，事件（agent.perceive/agent.retrieve）顺序固定，
    #     避免并发检索打分导致事件交错、破坏确定性（保序）。
    prepared = []
    sleeping_actions: dict[str, Action] = {}
    for a in agents:
        obs, scored = _perceive_retrieve(a, world, bus, clock, k, world_facts, places)
        prepared.append((a, obs, scored))
        # 关系系统：我搭话后对方超过 REPLY_WINDOW tick 未回应 → 我感到被冷落（好感 -4）。
        for other, since in list(a.addressed_waiting.items()):
            if clock.tick - since > REPLY_WINDOW:
                bump_affinity(a, other, -4.0, clock.tick)
                a.addressed_waiting.pop(other, None)
        # 阶段 B：睡眠状态机（串行、纯本地）——命中则本 tick 不参加 LLM decide，
        # 直接在 _decide 内返回强制动作，保持 R16 并发结构不变。
        was_sleeping = a.sleeping
        sa = sleep_cycle(a, world, clock, places, night_rhythm)
        if sa is not None:
            sleeping_actions[a.agent_id] = sa
        # 生活行为调度器（修复问题 1）：睡眠优先，其次吃饭/工作/娱乐。
        if a.agent_id not in sleeping_actions:
            la = lifecycle_forced_action(a, world, clock, places)
            if la is not None:
                sleeping_actions[a.agent_id] = la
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

    # 1.5) 对话状态机（第 1 批：把「说话有回应」从概率变成义务，借鉴 ai-town conversation.ts）。
    #      确定性段（LLM 之前）：invited 自动接受 → walking_over 走近 → participating；
    #      participating 计算本 tick 必须回应者（轮替 + 冷却 + awkward）；超时/超条数结束并写记忆。
    replies_due: dict[str, str] = {}   # agent_id -> 必须回应的对方 id
    conv_forced_move: set[str] = set()  # agent_id：本 tick 强制走近对话对象（豁免 avoid 门控）
    ended_convs: list[tuple[Conversation, str]] = []
    if conversations is not None:
        for conv in conversations.active_list():
            # 邀请超时 → 取消（仅当仍有成员停留在 invited 未响应时；
            # 已 walking_over/participating 的对话不因创建时长误杀）
            if (clock.tick - conv.invited_tick > INVITE_TIMEOUT_TICKS
                    and any(m.status == "invited" for m in conv.members.values())):
                ended_convs.append((conv, "invite_timeout"))
                continue
            # invited → walking_over（玩家邀请必接受；睡觉/吃饭中则拒绝，不打断生活）
            accepted = False
            for mid, m in list(conv.members.items()):
                if m.status != "invited":
                    continue
                ag = id2agent.get(mid)
                if ag is None:
                    ended_convs.append((conv, "missing_member"))
                    break
                if ag.sleeping or ag.eating:
                    ended_convs.append((conv, "declined_busy"))
                    break
                m.status = "walking_over"
                accepted = True
            if any(c[0] is conv for c in ended_convs):
                continue
            if accepted:
                bus.emit(Event(type=EventType.AGENT_CONVERSATION,
                               payload={"status": "accepted", "conversation_id": conv.id,
                                        "members": list(conv.members.keys())},
                               **_conv_ctx(clock, conv, id2agent)))
            # walking_over：双方距离足够近 → participating；不够近 → 强制走近
            all_near = True
            for mid, m in conv.members.items():
                if m.status != "walking_over":
                    continue
                ag = id2agent.get(mid)
                if ag is None:
                    continue
                other_id = conv.other_of(mid)
                if other_id is None:
                    continue
                om = conv.member(other_id)
                target_eid = player_entity_id(other_id) if (om and om.is_player) else other_id
                if not world.contains(target_eid):
                    all_near = False
                    continue
                dist = world.position(ag.agent_id).distance(world.position(target_eid))
                if dist > CONVERSATION_DISTANCE:
                    all_near = False
                    if mid not in sleeping_actions:
                        conv_forced_move.add(mid)
                        sleeping_actions[mid] = Action(kind="move", target=target_eid)
            if all_near and any(m.status == "walking_over" for m in conv.members.values()):
                conv.promote_to_participating(clock.tick)
                bus.emit(Event(type=EventType.AGENT_CONVERSATION,
                               payload={"status": "participating", "conversation_id": conv.id,
                                        "members": list(conv.members.keys())},
                               **_conv_ctx(clock, conv, id2agent)))
            # participating：本 tick 谁必须回应（轮替 + 冷却 + awkward）
            resp = conv.due_responder(clock.tick)
            if resp is not None and resp in id2agent and not id2agent[resp].sleeping:
                other = conv.other_of(resp)
                if other is not None:
                    replies_due[resp] = other
            # 结束判定（超条数/超时长）
            reason = conv.should_end(clock.tick)
            if reason:
                ended_convs.append((conv, reason))
        # 结束处理：写双方对话摘要记忆 + 解除登记 + 事件
        for conv, reason in ended_convs:
            if not conv.ended:
                conv.end(clock.tick, reason)
            conversations.finish(conv)
            summary = conv.summary_text()
            for mid in conv.members:
                ag = id2agent.get(mid)
                if ag is not None and summary:
                    ag.memory.add(Memory(
                        description=summary,
                        created_tick=clock.tick, last_access_tick=clock.tick,
                        importance=7.0,
                        metadata={"conversation_id": conv.id, "type": "conversation_summary"}))
            bus.emit(Event(type=EventType.AGENT_CONVERSATION,
                           payload={"status": "ended", "conversation_id": conv.id,
                                    "reason": reason, "num_messages": conv.num_messages},
                           **_conv_ctx(clock, conv, id2agent)))

    # 1b) 并发 decide：llm.chat + parse_action（agent 间并发、单 agent 内串行）。
    #     每个 worker 只触碰自己的 agent（directive 消费、prompt 构建均局部），
    #     llm.request/llm.response 事件的相对顺序允许并发交错（见 engine/llm/logged.py）。
    def _decide(item):
        a, obs, scored = item
        forced = sleeping_actions.get(a.agent_id)
        if forced is not None:
            return forced
        # 对话义务：轮到本 agent 必须回应 → 直接生成回应（绕过 decide 自由裁量）。
        # 生成失败则 fallback 正常 decide——义务不因单次 LLM 故障让世界崩坏。
        if a.agent_id in replies_due and conversations is not None:
            conv = conversations.active_of(a.agent_id)
            if conv is not None:
                reply = generate_reply(a, conv, id2agent, llm, clock)
                if reply:
                    target = replies_due[a.agent_id]
                    return Action(kind="speak", target=target, text=reply,
                                  targets=[target], forced_reply=True)
        if a.directive is not None:
            # 修复（direct_agent bug）：指令交给 parse_action 解析成结构化动作——
            # 支持 {"action":"go_place","target":"cafe"} 等 JSON；纯文本仍回退为 speak 台词。
            # 此前直接把指令文本当台词说出来，注入动作从未真正执行。
            action = parse_action(a.directive)
            a.directive = None
            return action
        if budget is not None and budget.exhausted:
            return Action(kind="idle")
        prompt = build_action_prompt(a, obs, scored, game_seconds=clock.game_seconds,
                                     places=places, name2id=name2id, tick=clock.tick)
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
        # forced_reply（对话义务）豁免逐字重复拦截：否则 LLM 重试同一句会被永久压成 idle，
        # 下一 tick 又轮到它 → 死循环烧钱。重复抑制交给对话 prompt 的 "Do NOT repeat"。
        if (action.kind == "speak" and len(action.text) >= 6
                and action.text in a.recent_speech
                and not action.forced_reply):
            repetition_blocked = True
            action = Action(kind="idle")
        # 主动发言冷却（修复问题 1）：非被点名/非回应玩家的 speak 且距上次开口 < speak_cooldown
        # → 压成 idle（给吃饭/工作/休息留出空间，降低无休止闲聊）。
        # 豁免：有人直接点名我（obs 含 "said to you:"）或玩家搭话 → 必须回应（修复问题 2 的「必达且知情」）。
        cooldown_blocked = False
        if action.kind == "speak" and speak_cooldown > 0:
            # 修复：玩家搭话同样视为点名（豁免冷却 + 命中回应义务）。
            addressed_me = any(
                "said to you:" in str(o) or _is_player_utterance(o)
                for o in obs
            )
            player_talked = any(
                _is_player_utterance(o)
                for o in obs if str(o).startswith("I heard")
            )
            if not addressed_me and not player_talked and clock.tick - a.last_speak_tick < speak_cooldown:
                cooldown_blocked = True
                action = Action(kind="idle")
        action = apply_interaction_rules(action, a, world, agents,
                                             exempt_avoid=conv_forced_move)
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
        gated.append((a, obs, scored, action, gated_from_speak, intent_text, forced,
                      repetition_blocked, cooldown_blocked))

    # phase 2: 应用动作 + 记录言语
    utterances = []  # (speaker, target, text)
    for (a, obs, scored, action, gated_from_speak, intent_text, forced,
         repetition_blocked, cooldown_blocked) in gated:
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
        if cooldown_blocked:
            decide_payload["speak_cooldown_blocked"] = True
        if gated_from_speak:
            decide_payload["gated_from_speak"] = True
            decide_payload["intent"] = intent_text
        bus.emit(Event(type=EventType.AGENT_DECIDE, payload=decide_payload, **_context(clock, a)))
        # 低配碰撞：move 落点附近已有其他 agent 实体 → 本 tick 视为 idle（不移动、不写
        # moved 记忆、不扣 move 体力，改按 idle +0.1），并 emit blocked=True 的 idle act
        # 事件让拦截可观测。只对 kind=="move" 生效。
        move_pos = None
        if action.kind == "move" and action.target and world.contains(action.target):
            move_pos = next_position_toward(a, action.target, world, move_step)
        move_blocked = move_pos is not None and _cell_occupied(move_pos, a, agents, world)
        # 阶段 B：活动消耗（300s/tick 下按比例缩放：speak -0.2 / move -0.4 / idle +0.1），
        # 每次动作后 clamp 到体力上限。move_place 在它自己的分支里单独扣 0.4（避免双扣）。
        if action.kind == "speak":
            a.needs.energy -= 0.2
        elif action.kind == "move" and move_blocked:
            a.needs.energy += 0.1  # 被占用 → 原地歇息（等同 idle）
        elif action.kind in ("move", "move_away"):
            a.needs.energy -= 0.4
        elif action.kind == "idle":
            a.needs.energy += 0.1
        a.needs.clamp(a.max_energy)
        if move_pos is not None and not move_blocked:
            move_toward(a, action.target, world, move_step)
            a.stuck_ticks = 0
            bus.emit(Event(type=EventType.AGENT_ACT, payload={"action": f"move toward {action.target}", "kind": "move", "activity": _activity_for(action, a), "position": [a.x, a.y]}, **_context(clock, a)))
            a.memory.add(Memory(description=f"{a.name} moved toward {action.target}.", created_tick=clock.tick, last_access_tick=clock.tick, importance=1.0))
        elif move_blocked:
            # 低配碰撞拦截：move 落点被占用 → 原地歇息（等同 idle），额外带 blocked 标记，
            # 让「decide=move 却无 move act」的断链可观测（与普通 idle 事件一致，多一个标记）。
            a.stuck_ticks = 0
            bus.emit(Event(type=EventType.AGENT_ACT,
                           payload={"action": "idle", "kind": "idle", "activity": "idle",
                                    "blocked": True},
                           **_context(clock, a)))
            a.memory.add(Memory(description=f"{a.name} idled.", created_tick=clock.tick, last_access_tick=clock.tick, importance=2.0))
        elif action.kind == "eat":
            # 生活行为（修复问题 1）：原地吃饭恢复饱腹、缓解压力；首次吃饭写一条记忆。
            a.needs.satiety += EAT_SATIETY_PER_TICK
            a.needs.stress -= 1.0
            a.needs.clamp(a.max_energy)
            a.stuck_ticks = 0
            bus.emit(Event(type=EventType.AGENT_ACT,
                           payload={"action": f"eating at {a.eat_place or 'home'}", "kind": "eat",
                                    "activity": _activity_for(action, a),
                                    "position": [a.x, a.y]}, **_context(clock, a)))
            if clock.tick - a.eat_start_tick <= 0:
                a.memory.add(Memory(description=f"{a.name} sat down to eat.",
                                    created_tick=clock.tick, last_access_tick=clock.tick,
                                    importance=3.0))
        elif action.kind == "move_place":
            # 阶段 B 缺陷 1 修复：向地点坐标移动（home 建筑不在 world 实体表，普通 move 会被丢弃）。
            arrived = move_toward_place(a, action.target, places, world, move_step)
            a.needs.energy -= 0.4
            a.needs.clamp(a.max_energy)
            bus.emit(Event(type=EventType.AGENT_ACT, payload={"action": f"go to {action.target}", "kind": "move_place", "activity": _activity_for(action, a), "position": [a.x, a.y]}, **_context(clock, a)))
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
                bus.emit(Event(type=EventType.AGENT_ACT, payload={"action": f"go to unknown {action.target}", "kind": "idle", "activity": _activity_for(action, a, places), "position": [a.x, a.y]}, **_context(clock, a)))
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
                    bus.emit(Event(type=EventType.AGENT_ACT, payload={"action": label, "kind": "work", "activity": _activity_for(action, a, places), "position": [a.x, a.y]}, **_context(clock, a)))
                else:
                    move_toward_place(a, action.target, places, world, move_step)
                    a.needs.energy -= 0.4
                    a.needs.clamp(a.max_energy)
                    bus.emit(Event(type=EventType.AGENT_ACT, payload={"action": f"go to {action.target}", "kind": "go_place", "activity": _activity_for(action, a, places), "position": [a.x, a.y]}, **_context(clock, a)))
                    a.memory.add(Memory(description=f"{a.name} went to {action.target}.", created_tick=clock.tick, last_access_tick=clock.tick, importance=1.0))
                    if math.hypot(a.x - pl.x, a.y - pl.y) < 0.8:
                        # 本次移动后到达 → 写一条 arrived 记忆（此后已在家判定走 work 分支，不重复写）
                        a.memory.add(Memory(description=f"{a.name} arrived at {action.target}.", created_tick=clock.tick, last_access_tick=clock.tick, importance=2.0))
        elif action.kind == "move_away":
            # 关系系统：刚被某位居民搭话（2 tick 内）却转身躲开 → 对搭话者好感 -3。
            for conv in a.conversations:
                if (conv.get("kind") == "addressed" and conv.get("with") in id2agent
                        and clock.tick - conv.get("tick", clock.tick) <= 2):
                    bump_affinity(a, conv["with"], -3.0, clock.tick)
            bx, by = a.x, a.y
            move_away(a, world, agents, move_step)
            # R13-2 卡死检测：位移 < 1e-6 视为撞墙/边界空转
            if abs(a.x - bx) < 1e-6 and abs(a.y - by) < 1e-6:
                a.stuck_ticks += 1
            else:
                a.stuck_ticks = 0
            bus.emit(Event(type=EventType.AGENT_ACT, payload={"action": "move away", "kind": "move_away", "activity": _activity_for(action, a), "position": [a.x, a.y]}, **_context(clock, a)))
            a.memory.add(Memory(description=f"{a.name} moved away from others.", created_tick=clock.tick, last_access_tick=clock.tick, importance=1.0))
        elif action.kind == "speak":
            text = action.text
            a.stuck_ticks = 0
            a.last_speak_tick = clock.tick  # 说出口才刷新冷却
            targets = action.targets
            # 关系系统：回复检测——我（a）此刻开口的对象 t 若在 REPLY_WINDOW 内搭话过我
            # （t.addressed_waiting 有对我的登记），本次即为回应：对方好感 +1（被接住），
            # 我 +2（愿意接话），并清掉等待登记（后续超时不再扣分）。
            for t in targets:
                other = id2agent.get(t)
                if other is None:
                    continue
                since = other.addressed_waiting.get(a.agent_id)
                if since is not None and clock.tick - since <= REPLY_WINDOW:
                    bump_affinity(other, a.agent_id, +1.0, clock.tick, exchange=True)
                    bump_affinity(a, other.agent_id, +2.0, clock.tick, exchange=True)
                    other.addressed_waiting.pop(a.agent_id, None)
            # 对话状态机：登记进活跃对话（历史供回应 prompt 与前端面板）+ 事件带 conversation_id
            conv_id = None
            if conversations is not None:
                conv = conversations.active_of(a.agent_id)
                if conv is not None:
                    conv_id = conv.id
                    conv.add_message(a.agent_id, a.name, text, clock.tick)
            # 修复问题 2：发言带 targets（1 或 多个指定对象）+ 保留 target 兼容旧消费方
            bus.emit(Event(type=EventType.AGENT_SPEAK, conversation_id=conv_id,
                           payload={"speaker": a.name, "text": text, "target": action.target,
                                    "targets": targets},
                           **_context(clock, a)))
            utterances.append((a, targets, text))
            a.memory.add(Memory(description=f"{a.name} said: '{text}'", created_tick=clock.tick, last_access_tick=clock.tick, importance=5.0))
            a.recent_speech.append(text)
            if len(a.recent_speech) > 10:
                a.recent_speech.pop(0)
            # 对话记录（修复问题 4）：说话者侧记录「我对谁说」（上限 50 条）
            for t in targets:
                a.conversations.append({"tick": clock.tick, "kind": "spoke", "with": t, "text": text})
            while len(a.conversations) > 50:
                a.conversations.pop(0)
        else:
            a.stuck_ticks = 0
            bus.emit(Event(type=EventType.AGENT_ACT, payload={"action": "idle", "kind": "idle", "activity": _activity_for(action, a)}, **_context(clock, a)))
            a.memory.add(Memory(description=f"{a.name} idled.", created_tick=clock.tick, last_access_tick=clock.tick, importance=2.0))
        # 被门控的 speak 意图同样记入 recent_speech，让「Do NOT repeat」对远距/被覆盖的台词生效
        if gated_from_speak and intent_text:
            a.recent_speech.append(intent_text)
            if len(a.recent_speech) > 10:
                a.recent_speech.pop(0)

    # phase 3: 言语传播（修复问题 2）——两种接收：
    # 1) 指定对象（targets 内且世界可见）：必达 + 知情（"X said to you"），进入 heard 构成对话义务，
    #    并写入较高重要性记忆与对话记录；
    # 2) 偷听者（非 targets 但在 speak_radius 内，路过听到）：留下印象
    #    （heard 带 "I overheard X said to Y" 前缀 + 低重要性记忆），不构成回应义务。
    for speaker, targets, text in utterances:
        sp = world.position(speaker.agent_id)
        target_ids = [t for t in targets if world.contains(t)]
        tname = id2name.get(target_ids[0], target_ids[0]) if target_ids else None
        for a in agents:
            if a.agent_id == speaker.agent_id:
                continue
            d = sp.distance(world.position(a.agent_id))
            if a.agent_id in target_ids:
                a.heard.append(f"{speaker.name} said to you: '{text}'")
                a.memory.add(Memory(
                    description=f"{speaker.name} said to me: '{text}'",
                    created_tick=clock.tick, last_access_tick=clock.tick, importance=6.0,
                    metadata={"addressed": True, "speaker": speaker.agent_id, "text": text}))
                a.conversations.append({"tick": clock.tick, "kind": "addressed",
                                        "with": speaker.agent_id, "text": text})
                while len(a.conversations) > 50:
                    a.conversations.pop(0)
                # 关系系统（有向）：
                # - speaker 主动搭话 a → speaker→a +1（人会找喜欢的人说话），交流次数 +1；
                # - a 从此「认识」speaker（无条目则建立 affinity=0 条目）；
                # - speaker 登记等待 a 的回复（超 REPLY_WINDOW 未回 → speaker→a -4）；
                # - 台词含脏话 → a 对 speaker -8（被骂的人讨厌骂人者）。
                bump_affinity(speaker, a.agent_id, +1.0, clock.tick, exchange=True)
                ensure_relation(a, speaker.agent_id, clock.tick)
                speaker.addressed_waiting[a.agent_id] = clock.tick
                if contains_rude_word(text):
                    bump_affinity(a, speaker.agent_id, -8.0, clock.tick)
                    # 情绪冲击：被辱骂 → valence 急剧下降，arousal 飙升（L0 确定性）
                    a.apply_shocks([EmotionShock(
                        delta_v=-0.5, delta_a=0.5, delta_d=0.0,
                        label=emotion_label(-0.5, 0.5, 0.0),
                        source=f"insult-by-{speaker.agent_id}",
                    )], clock.tick, bus)
            elif d <= speak_radius:
                whom = f" to {tname}" if tname else ""
                a.heard.append(f"I overheard {speaker.name} said{whom}: '{text}'")
                a.memory.add(Memory(
                    description=f"I overheard {speaker.name} say{whom}: '{text}'",
                    created_tick=clock.tick, last_access_tick=clock.tick, importance=2.5,
                    metadata={"overheard": True, "speaker": speaker.agent_id, "text": text}))
                a.conversations.append({"tick": clock.tick, "kind": "overheard",
                                        "with": speaker.agent_id, "text": text})
                while len(a.conversations) > 50:
                    a.conversations.pop(0)
            # R13-1：对方开口回应（无论点名还是被旁听）→ 追逐有成效，清零连续追逐计数
            if (a.agent_id in target_ids or d <= speak_radius) and a.last_move_target == speaker.agent_id:
                a.consecutive_same_target = 0
