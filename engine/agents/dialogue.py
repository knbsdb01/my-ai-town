"""对话：多轮 + 记忆条件生成（论文 §4.4）。"""
from __future__ import annotations

import uuid
from typing import Any

from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType

from .agent import Agent
from .persona import build_persona_prompt


def _dialogue_prompt(speaker: Agent, listener: Agent, memories, history, opening: bool) -> str:
    lines = [build_persona_prompt(speaker),
             f"Your current goal: {speaker.plan}",
             f"You are talking to {listener.name}. About them: {listener.identity}"]
    if memories:
        lines.append("Your memories about them:")
        lines += [f"- {m.memory.description}" for m in memories]
    if opening:
        lines.append(f"You just started a conversation with {listener.name}. Greet them naturally.")
    else:
        lines.append("Continue the conversation naturally. Keep it brief (under 200 characters).")
    lines.append("Conversation so far:")
    for who, text in history:
        lines.append(f"{who}: {text}")
    lines.append(f"{speaker.name}:")
    return "\n".join(lines)


def converse(a: Agent, b: Agent, llm: Any, bus: EventBus, clock, max_turns: int = 4, k: int = 3) -> list[tuple[str, str]]:
    """a 与 b 多轮对话，每轮按记忆条件生成并 emit agent.speak。"""
    cid = uuid.uuid4().hex
    history: list[tuple[str, str]] = []
    for turn in range(max_turns):
        speaker = a if turn % 2 == 0 else b
        listener = b if speaker is a else a
        mems = speaker.retrieve(f"What do I think about {listener.name}?", k=k, current_tick=clock.tick)
        prompt = _dialogue_prompt(speaker, listener, mems, history, opening=(turn == 0))
        resp = llm.chat([{"role": "user", "content": prompt}], max_tokens=200, temperature=0.8,
                        _event_context={"tick": clock.tick, "game_seconds": clock.game_seconds,
                                        "ts_game": clock.ts_game, "agent_id": speaker.agent_id})
        text = resp.content.strip()
        history.append((speaker.name, text))
        bus.emit(Event(type=EventType.AGENT_SPEAK, agent_id=speaker.agent_id, conversation_id=cid,
                       tick=clock.tick, game_seconds=clock.game_seconds, ts_game=clock.ts_game,
                       payload={"speaker": speaker.name, "text": text, "conversation_id": cid}))
    return history
