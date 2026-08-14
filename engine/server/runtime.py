"""TownRuntime：把引擎封装成可被 HTTP 服务驱动的运行时（外部 AI 协议 v0）。"""
from __future__ import annotations

import collections
import threading
from typing import Any

from engine.agents.phase3 import run_phase3_tick
from engine.commands.commands import CommandHandler
from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.map_content import load_map
from engine.core.world import Position
from engine.town import Town


# 玩家话语的可听半径：与 agent 言语传播的 speak_radius 保持一致（interaction 默认 6.0）。
PLAYER_SPEAK_RADIUS: float = 6.0


class TownRuntime:
    """线程化运行时：一个 daemon tick 线程推进世界，HTTP 层通过命令/输入注入事件流。"""

    def __init__(
        self,
        agents: list[Any],
        world: Any,
        clock: Any,
        llm: Any,
        bus: EventBus,
        tick_interval: float = 1.0,
        town: Town | None = None,
        cmds: CommandHandler | None = None,
        map_content: dict[str, Any] | None = None,
        world_context: str | None = None,
    ) -> None:
        self.agents = list(agents)
        self.world = world
        self.clock = clock
        self.llm = llm
        self.bus = bus
        self.tick_interval = tick_interval
        # 地图布景内容（纯展示层）：缺省回退空地图（世界尺寸取运行时世界）
        self.map_content = (
            map_content if map_content is not None
            else load_map(None, width=world.width, height=world.height)
        )
        # 世界上下文（内容驱动的 plan 防幻觉）：None 时交给 plan_daily 的默认句兜底。
        self.world_context = world_context

        self.town = town if town is not None else self._build_town(world, clock, agents)
        self.cmds = cmds if cmds is not None else CommandHandler(self.town, bus)

        # 事件缓冲（供 SSE 回放）：每条事件追加为 dict
        self._events: collections.deque[dict[str, Any]] = collections.deque(maxlen=10000)
        self._event_cond = threading.Condition()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.bus.subscribe(self._on_event)

        # 玩家角色（外部输入）登记表：source_id -> {name, x, y}
        self.players: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _build_town(world: Any, clock: Any, agents: list[Any]) -> Town:
        town = Town(world=world, clock=clock)
        for a in agents:
            town.add_agent(a)
        return town

    def _ctx(self) -> dict[str, Any]:
        return {
            "tick": self.clock.tick,
            "game_seconds": self.clock.game_seconds,
            "ts_game": self.clock.ts_game,
        }

    def _on_event(self, event: Event) -> None:
        with self._event_cond:
            self._events.append(event.to_dict())
            self._event_cond.notify_all()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """启动 daemon tick 线程。"""
        if self.running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="town-tick", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """置停止事件并结束 tick 线程（join 带超时，不挂起）。"""
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=self.tick_interval + 5.0)

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.clock.advance()
                self.bus.emit(Event(
                    type=EventType.WORLD_TICK,
                    tick=self.clock.tick,
                    game_seconds=self.clock.game_seconds,
                    ts_game=self.clock.ts_game,
                    payload={},
                ))
                run_phase3_tick(self.agents, self.world, self.bus, self.llm, self.clock, k=3,
                                world_facts=self.town.facts,
                                world_context=self.world_context or "")
            except Exception as e:  # noqa: BLE001 - tick 线程必须存活，异常记录后继续
                self._emit_tick_error(e)
            # 用 wait 代替 sleep，stop() 可立即打断
            self._stop_event.wait(self.tick_interval)

    def _emit_tick_error(self, error: Exception) -> None:
        """tick 内异常 → emit system.error，不退出 daemon 线程。"""
        try:
            self.bus.emit(Event(
                type=EventType.SYSTEM_ERROR,
                payload={"error": str(error), "source": "town-tick"},
                **self._ctx(),
            ))
        except Exception:
            pass

    def state(self) -> dict[str, Any]:
        """当前引擎状态：clock / facts / agents / 事件缓冲长度。"""
        return {
            "clock": {
                "tick": self.clock.tick,
                "game_seconds": self.clock.game_seconds,
                "ts_game": self.clock.ts_game,
            },
            "facts": dict(self.town.facts),
            "agents": {
                aid: {
                    "id": aid,
                    "name": a.name,
                    "x": a.x,
                    "y": a.y,
                    "plan": a.plan,
                    "identity": a.identity,
                    "memory_count": len(a.memory.memories),
                }
                for aid, a in self.town.agents.items()
            },
            "event_buffer_len": len(self._events),
            "players": {sid: dict(entry) for sid, entry in self.players.items()},
        }

    def map_payload(self) -> dict[str, Any]:
        """地图布景内容（纯展示层，前端渲染用；不参与模拟）。"""
        return dict(self.map_content)

    def agent_detail(self, agent_id: str) -> dict[str, Any]:
        """单个 agent 的富状态：身份/计划/位置/指令/最近发言 + 记忆流（created_tick 降序）。"""
        agent = self.town.agents.get(agent_id)
        if agent is None:
            raise KeyError(agent_id)
        memories = sorted(agent.memory.memories, key=lambda m: m.created_tick, reverse=True)
        return {
            "id": agent.agent_id,
            "name": agent.name,
            "identity": agent.identity,
            "plan": agent.plan,
            "x": agent.x,
            "y": agent.y,
            "directive": agent.directive,
            "recent_speech": list(agent.recent_speech),
            "memories": [
                {
                    "id": m.id,
                    "description": m.description,
                    "type": m.memory_type,
                    "importance": m.importance,
                    "created_tick": m.created_tick,
                    "last_access_tick": m.last_access_tick,
                    "metadata": dict(m.metadata),
                }
                for m in memories
            ],
        }

    def submit_command(self, name: str, args: dict[str, Any], idempotency_key: str | None = None) -> None:
        """神视角命令注入（走 CommandHandler.handle）。"""
        if not isinstance(name, str) or not name.strip():
            raise ValueError("command name must be a non-empty string")
        if not self.cmds.has_command(name):
            raise ValueError(f"unknown command: {name!r}")
        self.cmds.handle(name, args, idempotency_key)

    def submit_input(
        self,
        kind: str,
        source_id: str,
        action: str,
        text: str | None = None,
        x: float | None = None,
        y: float | None = None,
    ) -> None:
        """外部输入：kind in {player, ai}，action in {speak, move}。

        player.* 走「扮演角色闭环」：move 落成世界实体，speak 注入半径内 agent 的 heard；
        ai.* 复用 CommandHandler 已注册的处理器（纯事件）。
        """
        if not isinstance(source_id, str) or not source_id.strip():
            raise ValueError("source_id must be a non-empty string")
        if kind not in ("player", "ai"):
            raise ValueError(f"kind must be 'player' or 'ai', got {kind!r}")
        if action == "speak":
            if kind == "player":
                self._player_speak(source_id, text)
            else:
                self.cmds.handle(f"{kind}.speak", {"text": text, "source_id": source_id})
        elif action == "move":
            if x is None or y is None:
                raise ValueError("move requires x and y")
            if kind == "player":
                self._player_move(source_id, x, y)
            else:
                self.cmds.handle(f"{kind}.move", {"x": x, "y": y, "source_id": source_id})
        else:
            raise ValueError(f"action must be 'speak' or 'move', got {action!r}")

    def _player_move(self, source_id: str, x: Any, y: Any) -> None:
        """把玩家落成世界实体（已存在则移动），并 emit player.move 事件。"""
        fx, fy = float(x), float(y)
        # 先校验坐标：越界直接抛 ValueError，避免在 self.players 留下脏数据，
        # 保证 players 注册表与世界实体一致。
        if not self.world.in_bounds(fx, fy):
            raise ValueError(f"position ({fx}, {fy}) out of bounds")

        entry = dict(self.players.get(source_id, {}))
        entry["name"] = entry.get("name", source_id)
        entry["x"] = fx
        entry["y"] = fy
        self.players[source_id] = entry

        entity_id = "player:" + source_id
        if self.world.contains(entity_id):
            self.world.move_entity(entity_id, fx, fy)
        else:
            self.world.add_entity(entity_id, fx, fy)

        self.bus.emit(Event(
            type=EventType.PLAYER_MOVE,
            payload={"source_id": source_id, "x": fx, "y": fy},
            **self._ctx(),
        ))

    def _player_speak(self, source_id: str, text: str | None) -> None:
        """emit player.speak 事件，并把话语注入说话半径内每个 agent 的 heard。"""
        self.bus.emit(Event(
            type=EventType.PLAYER_SPEAK,
            payload={"source_id": source_id, "text": text},
            **self._ctx(),
        ))
        utterance = f"{source_id} said: {text!r}"
        entry = self.players.get(source_id)
        if entry is None:
            # 玩家尚无位置：广播到全体（保证 NPC 至少能感知到玩家发言）
            for agent in self.town.agents.values():
                agent.heard.append(utterance)
            return
        player_pos = Position(entry["x"], entry["y"])
        for agent in self.town.agents.values():
            if not self.world.contains(agent.agent_id):
                continue
            if player_pos.distance(self.world.position(agent.agent_id)) <= PLAYER_SPEAK_RADIUS:
                agent.heard.append(utterance)

    def recent_events(self) -> list[dict[str, Any]]:
        """返回缓冲里的最近事件 dict 列表。"""
        return list(self._events)

    def wait_for_events(self, after_seq: int, timeout: float) -> list[dict[str, Any]]:
        """阻塞等待 seq > after_seq 的新事件，最多 timeout 秒；返回新事件 dict 列表。"""
        with self._event_cond:
            def _new() -> list[dict[str, Any]]:
                return [e for e in self._events if e.get("seq", 0) > after_seq]
            new = _new()
            if not new:
                self._event_cond.wait(timeout)
                new = _new()
            return new
