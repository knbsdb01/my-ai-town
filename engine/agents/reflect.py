"""反思：阈值触发 + 高层洞察 + 证据指针（论文 §4.3）。"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.memory.memory import Memory

from .agent import Agent
from .persona import build_persona_prompt


@dataclass
class Reflection:
    insight: str
    evidence_ids: list[str]


def should_reflect(agent: Agent, threshold: float) -> bool:
    new = [m for m in agent.memory.memories if m.created_tick > agent.last_reflect_tick]
    return sum(m.importance for m in new) > threshold


def reflect(agent: Agent, llm: Any, bus: EventBus, clock, threshold: float = 20.0, num_insights: int = 3) -> list[Reflection]:
    """若重要性累计超过阈值，生成若干高层洞察并作为 reflection 记忆落库。"""
    if not should_reflect(agent, threshold):
        return []

    recent = agent.memory.memories[-50:]
    prompt_lines = ["[no prose]", "[Output only JSON]",
                    build_persona_prompt(agent) + "\nStatements about you:"]
    for i, m in enumerate(recent):
        prompt_lines.append(f"Statement {i}: {m.description}")
    prompt_lines.append(f"What {num_insights} high-level insights can you infer from the above statements?")
    prompt_lines.append(
        'Return a JSON array of objects: [{"insight": "...", "statementIds": [1,2]}, ...]. '
        'statementIds are the indices of the statements that support the insight. '
        'Respond with parseable JSON only.'
    )
    resp = llm.chat([{"role": "user", "content": "\n".join(prompt_lines)}], max_tokens=500, temperature=0.3,
                    _event_context={"tick": clock.tick, "game_seconds": clock.game_seconds,
                                    "ts_game": clock.ts_game, "agent_id": agent.agent_id})
    content = resp.content.strip()
    insights: list[dict] = []
    try:
        start = content.find("[")
        end = content.rfind("]") + 1
        if start != -1 and end > start:
            parsed = json.loads(content[start:end])
            if isinstance(parsed, list):
                insights = parsed
    except Exception:
        insights = []

    reflections: list[Reflection] = []
    for item in insights:
        insight = item.get("insight", "")
        if not insight:
            continue
        idxs = item.get("statementIds", [])
        evidence = [recent[i].id for i in idxs if isinstance(i, int) and 0 <= i < len(recent)]
        reflections.append(Reflection(insight=insight, evidence_ids=evidence))
        agent.memory.add(Memory(
            description=insight,
            created_tick=clock.tick,
            last_access_tick=clock.tick,
            importance=8.0,
            memory_type="reflection",
            metadata={"evidence_ids": evidence},
        ))

    agent.last_reflect_tick = clock.tick
    bus.emit(Event(type=EventType.AGENT_REFLECT, agent_id=agent.agent_id,
                   tick=clock.tick, game_seconds=clock.game_seconds, ts_game=clock.ts_game,
                   payload={"insights": [{"insight": r.insight, "evidence_ids": r.evidence_ids} for r in reflections]}))
    return reflections
