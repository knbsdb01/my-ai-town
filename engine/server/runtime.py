"""TownRuntime：把引擎封装成可被 HTTP 服务驱动的运行时（外部 AI 协议 v0）。"""
from __future__ import annotations

import collections
import re
import threading
import time
from typing import Any

from engine.agents.conversation import ConversationRegistry
from engine.agents.emotions import emotion_label
from engine.agents.lifecycle import settle_lifecycle_daily
from engine.agents.phase3 import run_phase3_tick
from engine.commands.commands import CommandHandler
from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.map_content import load_map
from engine.core.places import load_places
from engine.core.world import Position
from engine.metrics.metrics import compute_metrics
from engine.town import Town
from engine.triggers.triggers import TriggerScheduler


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
        memory_store: Any | None = None,
        night_rhythm: bool = False,
        idle_timeout_seconds: float = 300.0,
    ) -> None:
        self.agents = list(agents)
        self.world = world
        self.clock = clock
        self.llm = llm
        self.bus = bus
        self.tick_interval = tick_interval
        # 内容文件路径（town.json）：update_agent 修改属性后原子写回；None（内置人设模式）则跳过持久化。
        self.content_path = content_path
        # 每角色独立记忆存储（修复问题 4）：data/memories/<agent_id>.json；None 时不持久化。
        self.memory_store = memory_store
        # 夜间节律（23-5 强制入睡、6 醒）：serve 开启（cmd_serve 传 True）；测试默认关闭，否则 0 点开局的测试首 tick 全员入睡、LLM 不被调用
        self.night_rhythm = night_rhythm
        # 无 SSE 观众超过该秒数即「停世界」：只推时钟、跳过 phase3，省 DeepSeek 费用。
        self.idle_timeout_seconds = idle_timeout_seconds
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

        # llm_override 缓存：神视角 set_llm_override 后按 mode 切换 LLM（修复：此前命令写字段但无人读取）。
        self._override_llm_cache: dict[str, Any] = {}

        # 对话状态机（第 1 批）：玩家与 NPC 的强交互闭环（invited→walking_over→participating）
        self.conversations = ConversationRegistry()

        # Phase 5 最小接线：外部 AI 介入节奏（每 100 tick emit system.trigger）
        self.triggers = TriggerScheduler(self.bus, interval_ticks=100)

        # 事件缓冲（供 SSE 回放）：每条事件追加为 dict
        self._events: collections.deque[dict[str, Any]] = collections.deque(maxlen=10000)
        self._event_cond = threading.Condition()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.bus.subscribe(self._on_event)

        # SSE 观众最后在线时刻；超时跳过 phase3 省 LLM。
        self.last_viewed = time.monotonic()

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

    def note_viewer(self) -> None:
        """SSE 心跳/回放即视为有观众：刷新最后在线时刻，重置停世界计时器。"""
        self.last_viewed = time.monotonic()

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
            # 修复（暂停 bug）：暂停时跳过整拍——此前只冻结时钟显示，世界仍运转、LLM 仍在烧钱。
            if self.clock.paused:
                self._stop_event.wait(self.tick_interval)
                continue
            try:
                prev_game_day = self.clock.game_days
                self.clock.advance()
                # Phase 5：按 tick 节奏 emit system.trigger（外部 AI 介入），须在 run_phase3_tick 之前。
                self.triggers.maybe_trigger(self.clock)
                # 生命周期（生老病死）：跨日历日时做日结算（L0 确定性，零 LLM）。
                if self.clock.game_days != prev_game_day:
                    settle_lifecycle_daily(self.agents, self.bus, self.clock,
                                           days_per_year=getattr(self.clock, "days_per_year", 36))
                self.bus.emit(Event(
                    type=EventType.WORLD_TICK,
                    tick=self.clock.tick,
                    game_seconds=self.clock.game_seconds,
                    ts_game=self.clock.ts_game,
                    payload={},
                ))
                # idle 停世界：无观众时只推时钟不烧 LLM（跳过 phase3 与记忆落盘，直接到本拍 wait）。
                idle_skipped = time.monotonic() - self.last_viewed > self.idle_timeout_seconds
                if idle_skipped:
                    self._stop_event.wait(self._wait_seconds())
                    continue
                run_phase3_tick(self.agents, self.world, self.bus, self._active_llm(), self.clock, k=3,
                                world_facts=self.town.facts,
                                world_context=self.world_context or "",
                                places=self.places,
                                conversations=self.conversations,
                                night_rhythm=self.night_rhythm)
                # 每 tick 落盘每角色记忆/对话文件（修复问题 4）：原子写、失败不影响 tick 线程。
                if self.memory_store is not None:
                    try:
                        self.memory_store.save_all(self.agents, tick=self.clock.tick)
                    except Exception as e:  # noqa: BLE001
                        self._emit_tick_error(e)
            except Exception as e:  # noqa: BLE001 - tick 线程必须存活，异常记录后继续
                self._emit_tick_error(e)
            # 用 wait 代替 sleep，stop() 可立即打断。
            self._stop_event.wait(self._wait_seconds())

    def _wait_seconds(self) -> float:
        """单拍墙钟间隔 = tick_interval / speed（修复：此前加速倍速不生效）。"""
        return self.tick_interval / max(self.clock.speed, 1e-6)

    def _active_llm(self) -> Any:
        """按神视角 llm_override 选择本拍 LLM 客户端（修复：此前 set_llm_override 是 no-op）。

        mode=None → 启动时选定的 self.llm；mode='mock' → 缓存的 Mock 客户端（决策恒 idle）；
        未知 mode → 回退默认并 emit system.error（一次）。
        """
        mode = self.town.llm_override
        if mode is None:
            return self.llm
        cached = self._override_llm_cache.get(str(mode))
        if cached is not None:
            return cached
        if str(mode) == "mock":
            from engine.llm.client import MockLLMClient
            from engine.llm.logged import LoggedLLMClient

            mock = LoggedLLMClient(
                MockLLMClient(reply='{"action":"idle"}'), self.bus, model="mock"
            )
            self._override_llm_cache[str(mode)] = mock
            return mock
        self._emit_tick_error(
            ValueError(f"unknown llm_override mode: {mode!r}; falling back to default LLM")
        )
        return self.llm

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
                    "satiety": a.needs.satiety,
                    "stress": a.needs.stress,
                    # 六欲/马斯洛：全部需求值（含 social/esteem/meaning 扩展）
                    "needs_all": a.needs.all_values(),
                    "sleeping": a.sleeping,
                    "eating": a.eating,
                    "eat_place": a.eat_place,
                    "profession": a.profession,
                    "workplace": a.workplace,
                    "interests": list(a.interests),
                    # 情绪（L0 PAD 三维 + 七情标签，工程性投射）
                    "emotions": {
                        **a.emotions.to_dict(),
                        "label": emotion_label(a.emotions.valence, a.emotions.arousal, a.emotions.dominance),
                    },
                    # 生命周期（生老病死：年龄/健康/生命阶段/存活）
                    "body": {
                        "age": round(a.body.age, 2),
                        "health": round(a.body.health, 1),
                        "life_stage": a.body.life_stage,
                        "life_stage_cn": a.body.life_stage_cn,
                        "alive": a.body.alive,
                    },
                    "relations": {
                        other: {
                            "affinity": round(rel.affinity, 1),
                            "exchanges": rel.exchanges,
                            "first_met_tick": rel.first_met_tick,
                        }
                        for other, rel in a.relations.items()
                    },
                }
                for aid, a in self.town.agents.items()
            },
            "event_buffer_len": len(self._events),
            "players": {sid: dict(entry) for sid, entry in self.players.items()},
        }

    def map_payload(self) -> dict[str, Any]:
        """地图布景内容（纯展示层，前端渲染用；不参与模拟）。"""
        return dict(self.map_content)

    def metrics_payload(self) -> dict[str, Any]:
        """客观 gate 指标（Phase 5b）：把事件缓冲转回 Event 流交给 compute_metrics。

        任何异常兜底为 {"error": ...}，避免 HTTP/tick 调用方因指标计算失败而崩溃。
        """
        try:
            events = [Event.from_dict(e) for e in self._events]
            return compute_metrics(events)
        except Exception as e:  # noqa: BLE001 - 指标失败不影响主流程
            return {"error": str(e)}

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
                # 六欲/马斯洛：全部需求值（含 social/esteem/meaning 扩展）
                "all": agent.needs.all_values(),
                "max_energy": agent.max_energy,
                "home": agent.home,
                "sleeping": agent.sleeping,
                "eating": agent.eating,
                "eat_place": agent.eat_place,
            },
            "profession": agent.profession,
            "workplace": agent.workplace,
            "interests": list(agent.interests),
            # 情绪（L0 PAD 三维 + 七情标签，工程性投射）
            "emotions": {
                **agent.emotions.to_dict(),
                "label": emotion_label(agent.emotions.valence, agent.emotions.arousal, agent.emotions.dominance),
            },
            # 生命周期（生老病死：年龄/健康/生命阶段/存活）
            "body": {
                "age": round(agent.body.age, 2),
                "health": round(agent.body.health, 1),
                "life_stage": agent.body.life_stage,
                "life_stage_cn": agent.body.life_stage_cn,
                "alive": agent.body.alive,
            },
            # 关系系统：other_id -> {name, affinity, exchanges, first_met_tick}
            # name 为对方居民名（玩家 id 原样展示）。
            "relations": {
                other: {
                    "name": self.town.agents[other].name if other in self.town.agents else other,
                    "affinity": round(rel.affinity, 1),
                    "exchanges": rel.exchanges,
                    "first_met_tick": rel.first_met_tick,
                }
                for other, rel in agent.relations.items()
            },
            # 补丁 C：活跃对话消息（前端「对话」卡片；无活跃对话为空列表）
            "conversation_messages": self.conversations.messages_of(agent_id),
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
            # 修复问题 4：同步删除该角色的持久化记忆文件，避免旧记忆在下次启动时复活
            if self.memory_store is not None:
                try:
                    self.memory_store.delete(agent_id)
                except OSError:
                    pass
            agent.daily_goals.clear()
            agent.recent_speech.clear()
            agent.heard.clear()
            # 关系系统：人设重置 → 关系归零（重新积累，保持「没交互过=不认识」语义）。
            agent.relations.clear()
            agent.addressed_waiting.clear()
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
        target_id: str | None = None,
    ) -> None:
        """外部输入：kind in {player, ai}，action in {speak, move}。

        player.* 与 ai.* 共用「扮演角色闭环」：move 落成世界实体（统一 "player:" 前缀），
        speak 注入半径内 agent 的 heard；可选 target_id 做定向发言（点 NPC 聊天）：
        目标 NPC 必达且明确「你是在跟它说话」。二者只按 kind 区分事件类型与注册表 kind 字段。
        """
        if not isinstance(source_id, str) or not source_id.strip():
            raise ValueError("source_id must be a non-empty string")
        if kind not in ("player", "ai"):
            raise ValueError(f"kind must be 'player' or 'ai', got {kind!r}")
        if action == "speak":
            self._player_speak(source_id, text, target_id, kind=kind)
        elif action == "move":
            if x is None or y is None:
                raise ValueError("move requires x and y")
            self._player_move(source_id, x, y, kind=kind)
        else:
            raise ValueError(f"action must be 'speak' or 'move', got {action!r}")

    def _player_move(self, source_id: str, x: Any, y: Any, kind: str = "player") -> None:
        """把外部输入角色（player/ai）落成世界实体（已存在则移动），并 emit move 事件。

        实体统一 "player:" 前缀（AI 化身视作另一位外部玩家）；kind 只进注册表与事件类型。
        """
        fx, fy = float(x), float(y)
        # 先校验坐标：越界直接抛 ValueError，避免在 self.players 留下脏数据，
        # 保证 players 注册表与世界实体一致。
        if not self.world.in_bounds(fx, fy):
            raise ValueError(f"position ({fx}, {fy}) out of bounds")

        entry = dict(self.players.get(source_id, {}))
        entry["name"] = entry.get("name", source_id)
        entry["kind"] = kind
        entry["x"] = fx
        entry["y"] = fy
        self.players[source_id] = entry

        entity_id = "player:" + source_id
        if self.world.contains(entity_id):
            self.world.move_entity(entity_id, fx, fy)
        else:
            self.world.add_entity(entity_id, fx, fy)

        move_type = EventType.PLAYER_MOVE if kind == "player" else EventType.AI_MOVE
        self.bus.emit(Event(
            type=move_type,
            payload={"source_id": source_id, "x": fx, "y": fy},
            **self._ctx(),
        ))

    def _track_conversation(self, source_id: str, text: str | None, invitee: Any | None) -> str | None:
        """对话状态机（第 1 批）：登记玩家发言。

        - 玩家已有活跃对话 → 追加消息，返回对话 id；
        - 无对话且 invitee 空闲 → 与 invitee 建对话（NPC 进入 invited→walking_over→
          participating 义务闭环：conversation_tick 会强制它回应）；
        - invitee 为 None 或已在别的对话 → 返回 None（纯广播，不建对话）。
        """
        if not text:
            return None
        conv = self.conversations.active_of(source_id)
        if conv is not None:
            conv.add_message(source_id, source_id, text, self.clock.tick)
            return conv.id
        if invitee is None:
            return None
        iid = getattr(invitee, "agent_id", invitee)
        if self.conversations.active_of(iid) is not None:
            return None  # 对方已在别的对话
        conv = self.conversations.start(source_id, iid, self.clock.tick, creator_is_player=True)
        conv.add_message(source_id, source_id, text, self.clock.tick)
        self.bus.emit(Event(
            type=EventType.AGENT_CONVERSATION,
            payload={"status": "started", "conversation_id": conv.id,
                     "members": [source_id, iid]},
            **self._ctx(),
        ))
        return conv.id

    def _pick_conversation_partner(self, entry: dict[str, Any] | None) -> Any | None:
        """挑选空闲居民作为玩家对话对象（补丁 A2/A3）。

        - entry 为 None（玩家尚无位置）→ 第一个不睡觉、无活跃对话的居民；
        - entry 有位置 → 说话半径内最近的不睡觉、无活跃对话居民。
        """
        player_pos = Position(entry["x"], entry["y"]) if entry is not None else None
        best: Any = None
        best_dist: float | None = None
        for agent in self.town.agents.values():
            if not self.world.contains(agent.agent_id):
                continue
            if getattr(agent, "sleeping", False):
                continue
            if self.conversations.active_of(agent.agent_id) is not None:
                continue
            if player_pos is None:
                return agent  # 无位置：第一个空闲居民即可
            dist = player_pos.distance(self.world.position(agent.agent_id))
            if dist > PLAYER_SPEAK_RADIUS:
                continue
            if best_dist is None or dist < best_dist:
                best, best_dist = agent, dist
        return best

    def _player_speak(self, source_id: str, text: str | None, target_id: str | None = None,
                      kind: str = "player") -> None:
        """emit player.speak / ai.speak 事件，并把话语注入说话半径内每个 agent 的 heard。

        target_id 给出且是已知居民 → 定向发言：目标必达，措辞为 "said to you in {marker}"
        （命中 interaction.py 的「被点名必须回应」强提示），半径内其他居民只偷听
        （无回应义务）；目标未知或未给出 → 维持原广播/半径行为。

        游玩 agent 反馈：玩家话语还应写入 NPC 的持久记忆（addressed），
        否则「被玩家搭话」这件事在检索池里无痕迹，重启/反思后即丢失。
        """
        from engine.agents.emotions import EmotionShock, emotion_label
        from engine.agents.relations import bump_affinity, contains_rude_word
        from engine.memory.memory import Memory

        lang = _detect_language(text)
        marker = "Chinese" if lang == "zh" else "English"
        entry = self.players.get(source_id)
        target = self.town.agents.get(target_id or "")

        # 补丁 A1：emit 前登记/创建对话——玩家已有活跃对话则追加消息；
        # 点名空闲居民则新建对话（该居民进入 invited→walking_over→participating 义务闭环）。
        conv_id = self._track_conversation(source_id, text, target)
        # 补丁 A2/A3：未点名（点名对象忙时同样兜底）自动挑选空闲居民建对话，
        # 保证「玩家说话必有居民回应」的运行时闭环：无位置→第一个空闲居民；
        # 有位置→说话半径内最近的空闲居民。
        if conv_id is None and target is None:
            partner = self._pick_conversation_partner(entry)
            if partner is not None:
                conv_id = self._track_conversation(source_id, text, partner)

        def _deliver(agent: Any, addressed: bool, direct: bool, utterance: str) -> None:
            agent.heard.append(utterance)
            agent.memory.add(Memory(
                description=(f"{source_id} said to me: {text!r}" if addressed
                             else f"I overheard {source_id} say: {text!r}"),
                created_tick=self.clock.tick,
                last_access_tick=self.clock.tick,
                importance=6.0 if addressed else 2.5,
                metadata={"addressed": addressed, "speaker": "player:" + source_id, "text": text},
            ))
            agent.conversations.append({"tick": self.clock.tick,
                                        "kind": "addressed" if addressed else "overheard",
                                        "with": "player:" + source_id, "text": text})
            while len(agent.conversations) > 50:
                agent.conversations.pop(0)
            if addressed and direct:
                # 关系系统：NPC 对玩家的单向好感随定向聊天缓慢上升（+1/次）；
                # 广播式发言不产生关系（那只是公开喊话）。
                bump_affinity(agent, source_id, +1.0, self.clock.tick, exchange=True)
                # 情绪冲击：玩家辱骂 → valence 急剧下降、arousal 飙升（L0 确定性）。
                # 与 interaction.py 的 agent-to-agent 辱骂冲击同规则，补齐玩家→NPC 路径。
                if text and contains_rude_word(text):
                    bump_affinity(agent, source_id, -8.0, self.clock.tick)
                    agent.apply_shocks([EmotionShock(
                        delta_v=-0.5, delta_a=0.5, delta_d=0.0,
                        label=emotion_label(-0.5, 0.5, 0.0),
                        source=f"insult-by-{source_id}",
                    )], self.clock.tick, self.bus)

        speak_type = EventType.PLAYER_SPEAK if kind == "player" else EventType.AI_SPEAK
        self.bus.emit(Event(
            type=speak_type,
            payload={"source_id": source_id, "text": text, "target_id": target_id,
                     "conversation_id": conv_id},
            **self._ctx(),
        ))

        # 定向发言：目标必达（无论距离），措辞 "said to you in {marker}" 命中「被点名必须回应」；
        # 有位置时半径内其他居民只偷听（"I overheard ..." 无回应义务、不产生关系）。
        if target is not None:
            _deliver(target, addressed=True, direct=True,
                     utterance=f"{source_id} said to you in {marker}: {text!r}")
            if entry is not None:
                player_pos = Position(entry["x"], entry["y"])
                for agent in self.town.agents.values():
                    if agent.agent_id == target.agent_id or not self.world.contains(agent.agent_id):
                        continue
                    if player_pos.distance(self.world.position(agent.agent_id)) <= PLAYER_SPEAK_RADIUS:
                        _deliver(agent, addressed=False, direct=False,
                                 utterance=f"I overheard {source_id} said to {target.name}: {text!r}")
            return

        if entry is None:
            # 玩家尚无位置：广播到全体（保证 NPC 至少能感知到玩家发言）
            for agent in self.town.agents.values():
                _deliver(agent, addressed=True, direct=False,
                         utterance=f"{source_id} said in {marker}: {text!r}")
            return
        player_pos = Position(entry["x"], entry["y"])
        for agent in self.town.agents.values():
            if not self.world.contains(agent.agent_id):
                continue
            if player_pos.distance(self.world.position(agent.agent_id)) <= PLAYER_SPEAK_RADIUS:
                _deliver(agent, addressed=True, direct=False,
                         utterance=f"{source_id} said in {marker}: {text!r}")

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
