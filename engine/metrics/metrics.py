"""客观 gate 指标：从事件流计算 4 个可量化代理指标（分级优化闭环的 gate 前提）。

输入：list[Event]（engine.core.event.Event，含 .type/.agent_id/.payload/.tick）。
可选：plans（{agent_id: plan_text}），用于 behavior_consistency 的「avoid」判定；
      传入 None 时改为从 agent.plan 事件解析 goals。

指标：
  relation_density    关系密度：交互（speak 带 target / act kind=move 带 target）
                      覆盖的无序 agent 对数 / C(n,2)。
  diffusion_rate      信息扩散率：有向「说话→听到」边数 / (n*(n-1))。
  dialogue_relevance  对话相关度：每条 speak 与说话者最近一条 heard 的
                      lexical_relevance 平均值。
  behavior_consistency 行为一致性：avoid agent 的 move_away / (move_away + move)
                      均值（无此类动作记 1.0；非 avoid agent 记 1.0）。
"""
from __future__ import annotations

from typing import Any

from engine.core.event import Event
from engine.core.event_types import EventType
from engine.memory.memory import lexical_relevance

_HEARD_PREFIX = "I heard: "


def _round4(x: float) -> float:
    return round(x, 4)


def _distinct_agents(events: list[Event]) -> set[str]:
    agents: set[str] = set()
    for e in events:
        if e.agent_id:
            agents.add(e.agent_id)
    return agents


def _relation_density(events: list[Event], n: int) -> tuple[float, int]:
    """交互 = 定向 speak / 定向 move。

    定向交互的权威来源是 agent.decide 事件（payload.action_kind + payload.target），
    这是 world_tick_interactive 写入定向交互的位置；同时兼容旧式 agent.speak /
    agent.act 直接带 target 字段的事件。
    """
    pairs: set[frozenset[str]] = set()

    def add_pair(aid: str, target: Any) -> None:
        if target is None:
            return
        t = str(target).strip()
        if t:
            pairs.add(frozenset((aid, t)))

    for e in events:
        aid = e.agent_id
        if not aid:
            continue
        if e.type == EventType.AGENT_DECIDE:
            if e.payload.get("action_kind") in {"speak", "move"}:
                add_pair(aid, e.payload.get("target"))
        elif e.type == EventType.AGENT_SPEAK:
            add_pair(aid, e.payload.get("target"))
        elif e.type == EventType.AGENT_ACT:
            if e.payload.get("kind") == "move":
                add_pair(aid, e.payload.get("target"))
    # 只保留两个不同 agent 的无序对（去掉自环 (a,a)）
    valid = {p for p in pairs if len(p) == 2}
    if n < 2:
        return 0.0, len(valid)
    density = len(valid) / (n * (n - 1) / 2)
    return density, len(valid)


def _diffusion_rate(events: list[Event], n: int) -> tuple[float, int]:
    """有向边：speak 的 speaker S，被 H 的 perceive 观测含 "S said"。"""
    speaks: list[tuple[str, str]] = []
    perceives: list[tuple[str, str]] = []
    for e in events:
        aid = e.agent_id
        if not aid:
            continue
        if e.type == EventType.AGENT_SPEAK:
            name = e.payload.get("speaker")
            if name:
                speaks.append((aid, str(name)))
        elif e.type == EventType.AGENT_PERCEIVE:
            obs = e.payload.get("observations") or []
            # 仅把「I heard: 」观测计入听到，避免普通 observe/复述中的 "X said" 被误判
            heard_texts = [
                str(o)[len(_HEARD_PREFIX):]
                for o in obs
                if str(o).startswith(_HEARD_PREFIX)
            ]
            text = "\n".join(heard_texts)
            perceives.append((aid, text))

    edges: set[tuple[str, str]] = set()
    for sid, sname in speaks:
        needle = f"{sname} said"
        for hid, text in perceives:
            if hid != sid and needle in text:
                edges.add((sid, hid))
    if n < 2:
        return 0.0, len(edges)
    return len(edges) / (n * (n - 1)), len(edges)


def _dialogue_relevance(events: list[Event]) -> tuple[float, int]:
    """每条 speak 与说话者最近一条 heard 的 lexical_relevance 均值。"""
    heard_texts: dict[str, str] = {}
    relevances: list[float] = []
    evaluated = 0
    for e in events:
        aid = e.agent_id
        if not aid:
            continue
        if e.type == EventType.AGENT_PERCEIVE:
            obs = e.payload.get("observations") or []
            for o in obs:
                o = str(o)
                if o.startswith(_HEARD_PREFIX):
                    heard_texts[aid] = o[len(_HEARD_PREFIX):]
        elif e.type == EventType.AGENT_SPEAK:
            text = e.payload.get("text")
            if text is None:
                continue
            if aid in heard_texts:
                relevances.append(lexical_relevance(str(text), heard_texts[aid]))
                evaluated += 1
    if not relevances:
        return 0.0, evaluated
    return sum(relevances) / len(relevances), evaluated


def _avoid_agents_and_universe(
    events: list[Event], plans: dict[str, str] | None
) -> tuple[set[str], set[str]]:
    """返回 (avoid agent 集合, 参与取均值的 agent 集合)。"""
    if plans is not None:
        universe = set(plans.keys())
        avoid = {aid for aid, p in plans.items() if "avoid" in str(p).lower()}
        return avoid, universe

    goals_by_agent: dict[str, list[str]] = {}
    for e in events:
        if e.type != EventType.AGENT_PLAN or not e.agent_id:
            continue
        goals = e.payload.get("goals")
        if isinstance(goals, list):
            goals_by_agent[e.agent_id] = [str(g) for g in goals]
        elif goals is not None:
            goals_by_agent[e.agent_id] = [str(goals)]
    universe = set(goals_by_agent.keys())
    avoid = {
        aid for aid, goals in goals_by_agent.items()
        if "avoid" in " ".join(goals).lower()
    }
    return avoid, universe


def _behavior_consistency(
    events: list[Event], plans: dict[str, str] | None
) -> tuple[float, int]:
    avoid, universe = _avoid_agents_and_universe(events, plans)
    move_away: dict[str, int] = {}
    move_toward: dict[str, int] = {}
    for e in events:
        if e.type != EventType.AGENT_ACT or not e.agent_id:
            continue
        kind = e.payload.get("kind")
        if kind == "move_away":
            move_away[e.agent_id] = move_away.get(e.agent_id, 0) + 1
        elif kind == "move":
            move_toward[e.agent_id] = move_toward.get(e.agent_id, 0) + 1

    if not universe:
        # 空事件流（无任何 agent）记 0.0；有动作但无 plan 信息时保守记 1.0
        if not _distinct_agents(events):
            return 0.0, len(avoid)
        return 1.0, len(avoid)
    per_agent: list[float] = []
    for aid in universe:
        if aid in avoid:
            away = move_away.get(aid, 0)
            toward = move_toward.get(aid, 0)
            denom = away + toward
            per_agent.append(away / denom if denom > 0 else 1.0)
        else:
            per_agent.append(1.0)
    return sum(per_agent) / len(per_agent), len(avoid)


def compute_metrics(events: list[Event], plans: dict[str, str] | None = None) -> dict[str, Any]:
    """从事件流计算 4 个客观 gate 指标，附计数便于观察。"""
    events = list(events)
    agents = _distinct_agents(events)
    n = len(agents)

    relation_density, interaction_pairs = _relation_density(events, n)
    diffusion_rate, speak_hear_edges = _diffusion_rate(events, n)
    dialogue_relevance, speaks_evaluated = _dialogue_relevance(events)
    behavior_consistency, n_avoid = _behavior_consistency(events, plans)

    n_speaks = sum(1 for e in events if e.type == EventType.AGENT_SPEAK)

    return {
        "relation_density": _round4(relation_density),
        "diffusion_rate": _round4(diffusion_rate),
        "dialogue_relevance": _round4(dialogue_relevance),
        "behavior_consistency": _round4(behavior_consistency),
        "n_agents": n,
        "interaction_pairs": interaction_pairs,
        "speak_hear_edges": speak_hear_edges,
        "speaks_evaluated": speaks_evaluated,
        "n_speaks": n_speaks,
        "n_avoid_agents": n_avoid,
    }
