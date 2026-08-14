"""TownRuntime：把引擎封装成可被 HTTP 服务驱动的运行时（外部 AI 协议 v0）。"""
from __future__ import annotations

import collections
import re
import threading
from typing import Any

from engine.agents.phase3 import run_phase3_tick
from engine.commands.commands import CommandHandler
from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.map_content import load_map
from engine.core.places import load_places
from engine.core.world import Position
from engine.town import Town


# 玩家话语的可听半径：与 agent 言语传播的 speak_radius 保持一致（interaction 默认 6.0）。
PLAYER_SPEAK_RADIUS: float = 6.0

# CJK 字符区间：含任意 CJK 字符即判定为中文（玩家语言跟随启发式）。
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _detect_language(text: str | None) -> str:
    """启发式检测玩家话语语言：含任意 CJK 字符 → "zh"，否则 → "en"。"""
    if text and _CJK_RE.search(text):
        return "zh"
    return "en"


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
        content_path: str | None = None,
    ) -> None:
        self.agents = list(agents)
        self.world = world
        self.clock = clock
        self.llm = llm
        self.bus = bus
        self.tick_interval = tick_interval
        # 内容文件路径（town.json）：update_agent 修改属性后原子写回；None（内置人设模式）则跳过持久化。
        self.content_path = content_path
        # 地图布景内容（纯展示层）：缺省回退空地图（世界尺寸取运行时世界）
        self.map_content = (
            map_content if map_content is not None
            else load_map(None, width=world.width, height=world.height)
        )
        # 地点（阶段 B）：map 布景建筑 rect 中心坐标，供睡觉/移动目标使用。
        self.places = load_places(self.map_content)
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
                                world_context=self.world_context or "",
                                places=self.places)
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
                    "language": a.language,
                    "memory_count": len(a.memory.memories),
                    "energy": a.needs.energy,
                    "sleeping": a.sleeping,
                    "profession": a.profession,
                    "workplace": a.workplace,
                    "interests": list(a.interests),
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
            "language": agent.language,
            "plan": agent.plan,
            "x": agent.x,
            "y": agent.y,
            "directive": agent.directive,
            "recent_speech": list(agent.recent_speech),
            "needs": {
                "energy": agent.needs.energy,
                "satiety": agent.needs.satiety,
                "stress": agent.needs.stress,
                "max_energy": agent.max_energy,
                "home": agent.home,
                "sleeping": agent.sleeping,
            },
            "profession": agent.profession,
            "workplace": agent.workplace,
            "interests": list(agent.interests),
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

    def update_agent(self, agent_id: str, fields: dict[str, Any] | None = None, reset: bool = False,
                     clear_memory: bool = True) -> dict[str, Any]:
        """修改 agent 属性（name/identity/language/max_energy/home）→ 可选清空记忆 → 写回 town.json。

        reset=True 时从 demo.PERSONAS 还原默认人设（PERSONAS 已是中文版 + language zh）。
        clear_memory=False 时跳过记忆/关联状态清空（如仅改 max_energy/home/profession/workplace，不影响人格记忆）。
        needs 当前值保持不变（不重置）。
        """
        agent = self.town.agents.get(agent_id)
        if agent is None:
            raise KeyError(agent_id)
        if reset:
            from engine.agents.demo import PERSONAS
            persona = next((p for p in PERSONAS if p["id"] == agent_id), None)
            if persona is None:
                raise ValueError(f"agent {agent_id!r} has no built-in default persona")
            agent.name = persona["name"]
            agent.identity = persona["identity"]
            agent.language = persona.get("language", "zh")
            agent.max_energy = float(persona.get("max_energy", 100.0))
            agent.home = persona.get("home", "")
            agent.profession = persona.get("profession", "")
            agent.workplace = persona.get("workplace", "")
            agent.interests = list(persona.get("interests", []))
        else:
            fields = fields or {}
            if not fields:
                raise ValueError("no fields to update (pass fields or reset=true)")
            if "name" in fields:
                agent.name = str(fields["name"])
            if "identity" in fields:
                agent.identity = str(fields["identity"])
            if "language" in fields:
                lang = str(fields["language"])
                if lang not in ("zh", "en"):
                    raise ValueError(f"language must be 'zh' or 'en', got {lang!r}")
                agent.language = lang
            if "max_energy" in fields:
                me = float(fields["max_energy"])
                if not 80.0 <= me <= 120.0:
                    raise ValueError(f"max_energy must be in [80, 120], got {me!r}")
                agent.max_energy = me
            if "home" in fields:
                agent.home = str(fields["home"])
            # 阶段 C：职业/工作地点（str；workplace 允许空串清空）
            if "profession" in fields:
                agent.profession = str(fields["profession"])
            if "workplace" in fields:
                agent.workplace = str(fields["workplace"])
            # 阶段 D：兴趣（list[str]，允许空列表清空）
            if "interests" in fields:
                raw = fields["interests"]
                if not isinstance(raw, list):
                    raise ValueError("interests must be a list of strings")
                agent.interests = [str(x) for x in raw]
        if clear_memory:
            # 清空记忆及关联状态（定案：按新配置重新积累，避免新旧配置记忆混乱）
            agent.memory.memories.clear()
            agent.daily_goals.clear()
            agent.recent_speech.clear()
            agent.heard.clear()
            agent.last_reflect_tick = 0
            agent.directive = None
            agent.consecutive_move_away = 0
            agent.last_move_target = None
            agent.consecutive_same_target = 0
            agent.chase_fatigue = False
            agent.stuck_ticks = 0
        self._persist_town()
        return self.agent_detail(agent_id)

    def _persist_town(self) -> None:
        """原子写回 town.json：只更新 agents 的 name/identity/language/max_energy/home，其余原样保留。

        未提供 content_path 或文件不存在（内置人设模式）→ 跳过持久化。
        """
        import json
        import os
        import tempfile

        if not self.content_path or not os.path.isfile(self.content_path):
            return  # 未提供 content 文件（内置人设模式）则跳过持久化
        with open(self.content_path, encoding="utf-8") as f:
            data = json.load(f)
        live = {a.agent_id: a for a in self.town.agents.values()}
        for entry in data.get("agents", []):
            a = live.get(entry.get("id"))
            if a is not None:
                entry["name"] = a.name
                entry["identity"] = a.identity
                entry["language"] = a.language
                entry["max_energy"] = a.max_energy
                entry["home"] = a.home
                entry["profession"] = a.profession
                entry["workplace"] = a.workplace
                entry["interests"] = list(a.interests)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.content_path), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.write("\n")
            os.replace(tmp, self.content_path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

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
        # 语言标记注入 heard：让 agent 在感知层面明确玩家当前语言（F1 语言跟随）。
        # zh 玩家 → "said in Chinese"，en 玩家 → "said in English"。
        lang = _detect_language(text)
        marker = "Chinese" if lang == "zh" else "English"
        utterance = f"{source_id} said in {marker}: {text!r}"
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
