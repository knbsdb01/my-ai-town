"""命令处理层（注入台，神视角）：所有命令走 user.command 事件，幂等 + 按到达顺序。

命令：inject_event / set_agent_memory / direct_agent / set_world_state / set_clock /
spawn_agent / remove_agent / set_llm_override / submit_report + 外部输入(player.*/ai.*)。
所有由命令产生的事件都盖上当前 clock 的 tick/game_seconds/ts_game，保证可归因、不被 compaction 误归档。
"""
from __future__ import annotations

from typing import Any, Callable

from engine.agents.agent import Agent
from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.memory.memory import Memory
from engine.town import Town


class CommandHandler:
    def __init__(self, town: Town, bus: EventBus):
        self.town = town
        self.bus = bus
        self._processed: set[str] = set()

        def emit(event_type: str) -> Callable[[dict], None]:
            def handler(a: dict) -> None:
                self.bus.emit(Event(type=event_type, payload=a, **self._ctx()))
            return handler

        self._handlers: dict[str, Callable[[dict], None]] = {
            "set_clock": self._set_clock,
            "set_agent_memory": self._set_agent_memory,
            "direct_agent": self._direct_agent,
            "set_world_state": self._set_world_state,
            "spawn_agent": self._spawn_agent,
            "remove_agent": self._remove_agent,
            "inject_event": self._inject_event,
            "set_llm_override": self._set_llm_override,
            "submit_report": self._submit_report,
            # 外部输入（Q18：Player 与 AIEmbodiment 共用）
            "player.speak": emit(EventType.PLAYER_SPEAK),
            "player.move": emit(EventType.PLAYER_MOVE),
            "player.intervene": emit(EventType.PLAYER_INTERVENE),
            "ai.embody": emit(EventType.AI_EMBODY),
            "ai.observe": emit(EventType.AI_OBSERVE),
            "ai.speak": emit(EventType.AI_SPEAK),
            "ai.move": emit(EventType.AI_MOVE),
        }

    def _ctx(self) -> dict[str, Any]:
        return {
            "tick": self.town.clock.tick,
            "game_seconds": self.town.clock.game_seconds,
            "ts_game": self.town.clock.ts_game,
        }

    def has_command(self, name: str) -> bool:
        """是否已注册该命令名（供调用方在 handle 前校验）。"""
        return name in self._handlers

    def handle(self, name: str, args: dict[str, Any], idempotency_key: str | None = None) -> None:
        duplicate = idempotency_key is not None and idempotency_key in self._processed
        if idempotency_key is not None:
            self._processed.add(idempotency_key)
        self.bus.emit(Event(type=EventType.USER_COMMAND, payload={
            "name": name, "args": args, "idempotency_key": idempotency_key, "duplicate": duplicate,
        }, **self._ctx()))
        if duplicate:
            return
        handler = self._handlers.get(name)
        if handler is None:
            self.bus.emit(Event(type=EventType.SYSTEM_ERROR, payload={"error": f"unknown command: {name}"}, **self._ctx()))
            return
        handler(args)

    def _set_clock(self, a: dict) -> None:
        c = self.town.clock
        action = a["action"]
        if action == "pause":
            c.pause()
        elif action == "resume":
            c.resume()
        elif action == "seek":
            c.seek(tick=a.get("tick"), game_seconds=a.get("game_seconds"))
        elif action == "set_speed":
            c.set_speed(a["speed"])
        else:
            raise ValueError(f"unknown clock action: {action}")
        self._state_change({"clock": {"tick": c.tick, "game_seconds": c.game_seconds, "paused": c.paused}})

    def _set_agent_memory(self, a: dict) -> None:
        agent = self.town.agents[a["agent_id"]]
        agent.memory.add(Memory(
            description=a["description"],
            created_tick=self.town.clock.tick,
            last_access_tick=self.town.clock.tick,
            importance=float(a.get("importance", 5.0)),
            memory_type=a.get("memory_type", "observation"),
        ))
        self._state_change({"memory_set": {"agent_id": a["agent_id"], "description": a["description"]}})

    def _direct_agent(self, a: dict) -> None:
        agent = self.town.agents[a["agent_id"]]
        agent.directive = a["action"]
        # W2-3：directive 一次性覆盖后，指令也应进入检索池影响后续决策——
        # 追加一条高重要性 observation 记忆，使 direct_agent 不只生效 1 tick。
        agent.memory.add(Memory(
            description=f"{agent.name} was directly told by an unseen guide: {a['action']}",
            created_tick=self.town.clock.tick,
            last_access_tick=self.town.clock.tick,
            importance=8.0,
            memory_type="observation",
        ))
        self._state_change({"directed": {"agent_id": a["agent_id"], "action": a["action"]}})

    def _set_world_state(self, a: dict) -> None:
        self.town.facts[a["key"]] = a["value"]
        self._state_change({"facts": dict(self.town.facts)})

    def _spawn_agent(self, a: dict) -> None:
        agent = Agent(
            agent_id=a["agent_id"],
            name=a["name"],
            identity=a.get("identity", ""),
            plan=a.get("plan", ""),
            x=float(a["x"]),
            y=float(a["y"]),
        )
        self.town.add_agent(agent)
        self._state_change({"spawned": a["agent_id"]})

    def _remove_agent(self, a: dict) -> None:
        self.town.remove_agent(a["agent_id"])
        self._state_change({"removed": a["agent_id"]})

    def _inject_event(self, a: dict) -> None:
        fields = a.get("fields", {})
        ctx = self._ctx()
        ctx.update(fields)
        self.bus.emit(Event(type=a["type"], payload=a.get("payload", {}), **ctx))

    def _set_llm_override(self, a: dict) -> None:
        self.town.llm_override = a.get("mode")
        self._state_change({"llm_override": self.town.llm_override})

    def _submit_report(self, a: dict) -> None:
        self.bus.emit(Event(type=EventType.PLAYTESTER_REPORT, payload={"report": a["report"]}, **self._ctx()))

    def _state_change(self, payload: dict) -> None:
        self.bus.emit(Event(type=EventType.WORLD_STATE_CHANGE, payload=payload, **self._ctx()))
