"""town CLI 骨架：run / log / replay。"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Any

from engine.core.clock import Clock
from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.jsonl_writer import JsonlWriter
from engine.core.replay import iter_events, rebuild_state


def cmd_run(args: argparse.Namespace) -> int:
    writer = JsonlWriter(args.events)
    clock = Clock(tick_duration=args.tick_duration, speed=args.speed)
    bus = EventBus(writer)
    try:
        bus.emit(Event(type=EventType.SYSTEM_START, payload={"cli": "run", "ticks": args.ticks}))
        for _ in range(args.ticks):
            clock.advance()
            bus.emit(Event(
                type=EventType.WORLD_TICK,
                tick=clock.tick,
                game_seconds=clock.game_seconds,
                ts_game=clock.ts_game,
                payload={"tick_duration": args.tick_duration},
            ))
            if not args.fast:
                time.sleep(args.tick_duration / args.speed)
    finally:
        writer.close()
    print(f"wrote {args.ticks} world.tick events to {args.events}")
    return 0


def cmd_log(args: argparse.Namespace) -> int:
    n = 0
    for event in iter_events(args.events):
        if args.type and event.type != args.type:
            continue
        if args.agent and event.agent_id != args.agent:
            continue
        if args.severity and event.severity != args.severity:
            continue
        n += 1
        if args.json:
            print(json.dumps(event.to_dict(), ensure_ascii=False))
        else:
            print(
                f"seq={event.seq} tick={event.tick} ts_game={event.ts_game} "
                f"type={event.type} agent={event.agent_id} severity={event.severity}"
            )
    print(f"--- {n} events", file=sys.stderr)
    return 0


def cmd_replay(args: argparse.Namespace) -> int:
    state = rebuild_state(args.events)
    print(json.dumps(state.to_dict(), ensure_ascii=False))
    if args.verbose:
        for event in iter_events(args.events):
            print(json.dumps(event.to_dict(), ensure_ascii=False))
    return 0


def cmd_simulate(args: argparse.Namespace) -> int:
    from engine.agents.demo import build_demo_world
    from engine.agents.loop import world_tick, world_tick_concurrent
    from engine.llm.budget import TokenBudget
    from engine.llm.client import MockLLMClient
    from engine.llm.config import LLMConfig, load_dotenv
    from engine.llm.logged import LoggedLLMClient

    load_dotenv()
    writer = JsonlWriter(args.events)
    bus = EventBus(writer)
    clock = Clock(tick_duration=args.tick_duration)
    world, agents = build_demo_world(args.agents, content_path=args.content)

    model = "mock"
    if args.real_llm:
        cfg = LLMConfig.from_env()
        raw = _build_llm_client(cfg, bus)
        model = cfg.model
    else:
        raw = MockLLMClient(reply="walk around the town")
    llm = LoggedLLMClient(raw, bus, model=model)

    budget = TokenBudget(tick_limit=args.tick_token_limit, total_limit=args.total_token_limit)
    bus.emit(Event(type=EventType.SYSTEM_START, payload={
        "simulate": True, "agents": [a.agent_id for a in agents],
        "ticks": args.ticks, "llm": model, "concurrent": args.concurrent,
    }))

    tick_fn = world_tick_concurrent if args.concurrent else world_tick
    try:
        for _ in range(args.ticks):
            clock.advance()
            bus.emit(Event(type=EventType.WORLD_TICK, tick=clock.tick,
                           game_seconds=clock.game_seconds, ts_game=clock.ts_game, payload={}))
            budget.reset_tick()
            tick_fn(agents, world, bus, llm, clock, args.k, budget)
    finally:
        writer.close()
    print(f"simulated {args.ticks} ticks x {len(agents)} agents -> {args.events}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    """Phase 2 全场景演示：跑 tick + 神视角注入 + 外部输入 + 报告 + 快照/压缩。"""
    from engine.agents.demo import build_demo_world
    from engine.agents.embodiment import AIEmbodiment, ExternalInput
    from engine.agents.loop import world_tick
    from engine.commands.commands import CommandHandler
    from engine.core.snapshot import Snapshot, compact_events, save_snapshot
    from engine.llm.budget import TokenBudget
    from engine.llm.client import MockLLMClient
    from engine.llm.config import LLMConfig, load_dotenv
    from engine.llm.logged import LoggedLLMClient
    from engine.town import Town

    load_dotenv()
    writer = JsonlWriter(args.events)
    bus = EventBus(writer)
    clock = Clock(tick_duration=args.tick_duration)
    world, agents = build_demo_world(args.agents, content_path=args.content)
    town = Town(world=world, clock=clock)
    for a in agents:
        town.add_agent(a)
    cmds = CommandHandler(town, bus)

    if args.real_llm:
        cfg = LLMConfig.from_env()
        raw = _build_llm_client(cfg, bus)
        model = cfg.model
    else:
        raw = MockLLMClient(reply="walk around the town")
        model = "mock"
    llm = LoggedLLMClient(raw, bus, model=model)
    budget = TokenBudget(tick_limit=args.tick_token_limit, total_limit=args.total_token_limit)

    bus.emit(Event(type=EventType.SYSTEM_START, payload={
        "demo": True, "agents": [a.agent_id for a in agents], "llm": model,
    }))

    try:
        for _ in range(args.ticks):
            clock.advance()
            bus.emit(Event(type=EventType.WORLD_TICK, tick=clock.tick,
                           game_seconds=clock.game_seconds, ts_game=clock.ts_game, payload={}))
            budget.reset_tick()
            world_tick(agents, world, bus, llm, clock, args.k, budget)

        # 神视角注入（全走 user.command；幂等键演示）
        cmds.handle("set_world_state", {"key": "weather", "value": "sunny"}, idempotency_key="w1")
        cmds.handle("set_world_state", {"key": "weather", "value": "sunny"}, idempotency_key="w1")
        cmds.handle("direct_agent", {"agent_id": agents[0].agent_id, "action": "go to the fountain"})
        cmds.handle("set_agent_memory", {"agent_id": agents[1].agent_id,
                                         "description": "Bob dislikes crowds.", "importance": 8.0})
        cmds.handle("spawn_agent", {"agent_id": "guest", "name": "Guest",
                                    "identity": "a visiting tourist", "plan": "explore", "x": 10.0, "y": 10.0})

        # 外部输入（Q18：AI 化身与玩家同构）
        ext = ExternalInput("AI小镇游者", "ai", cmds.handle)
        embodiment = AIEmbodiment("AI小镇游者", "AI小镇游者", ext)
        embodiment.speak("I am here to experience the town.")
        embodiment.move(7.0, 7.0)

        cmds.handle("submit_report", {"report": {
            "playtester": "AI小镇游者", "verdict": "demo", "issues": [], "suggestions": [],
        }})
    finally:
        writer.close()

    # 快照 + 压缩（writer 已关闭）
    save_snapshot(Snapshot(tick=clock.tick, game_seconds=clock.game_seconds, state=town.to_dict()), args.snapshot)
    if args.compact_tick is not None:
        archived, remaining = compact_events(args.events, args.compact_tick, args.archive)
        print(f"compacted {archived} events -> {args.archive}; {remaining} remain")
    print(f"demo done -> {args.events}; snapshot -> {args.snapshot}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    """把事件流导出为结构化摘要（供外部 AI / 游玩者阅读）。"""
    events = list(iter_events(args.events))
    summary = {
        "total_events": len(events),
        "agents": sorted({e.agent_id for e in events if e.agent_id}),
        "type_counts": {},
        "actions": [{"tick": e.tick, "agent": e.agent_id, "action": e.payload.get("action")}
                    for e in events if e.type == EventType.AGENT_ACT],
        "decisions": [{"tick": e.tick, "agent": e.agent_id, "decision": e.payload.get("decision"),
                       "memories_used": e.payload.get("memories_used")}
                      for e in events if e.type == EventType.AGENT_DECIDE],
        "llm_responses": [{"tick": e.tick, "agent": e.agent_id, "content": e.payload.get("content"),
                           "total_tokens": e.payload.get("total_tokens")}
                          for e in events if e.type == EventType.LLM_RESPONSE],
        "reports": [e.payload.get("report") for e in events if e.type == EventType.PLAYTESTER_REPORT],
    }
    for e in events:
        summary["type_counts"][e.type] = summary["type_counts"].get(e.type, 0) + 1
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(f"exported summary -> {args.out}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    """把游玩体验报告（playtester.report）追加进事件流。"""
    report = {}
    if args.report_file:
        with open(args.report_file, encoding="utf-8") as f:
            report = json.load(f)
    elif args.report:
        report = json.loads(args.report)
    writer = JsonlWriter(args.events)
    bus = EventBus(writer)
    bus.emit(Event(type=EventType.PLAYTESTER_REPORT, payload={"report": report}))
    writer.close()
    print(f"report appended -> {args.events}")
    return 0


def cmd_run3(args: argparse.Namespace) -> int:
    """Phase 3 模拟：基础循环 + 反思 + 规划 + 对话。"""
    from engine.agents.demo import build_demo_world
    from engine.agents.phase3 import run_phase3_tick
    from engine.llm.budget import TokenBudget
    from engine.llm.client import MockLLMClient
    from engine.llm.config import LLMConfig, load_dotenv
    from engine.llm.logged import LoggedLLMClient

    load_dotenv()
    writer = JsonlWriter(args.events)
    bus = EventBus(writer)
    clock = Clock(tick_duration=args.tick_duration)
    world, agents = build_demo_world(args.agents, content_path=args.content)

    if args.real_llm:
        cfg = LLMConfig.from_env()
        raw = _build_llm_client(cfg, bus)
        model = cfg.model
    else:
        raw = MockLLMClient(reply="walk around the town")
        model = "mock"
    llm = LoggedLLMClient(raw, bus, model=model)
    budget = TokenBudget(tick_limit=args.tick_token_limit, total_limit=args.total_token_limit)
    bus.emit(Event(type=EventType.SYSTEM_START, payload={
        "phase3": True, "agents": [a.agent_id for a in agents], "ticks": args.ticks, "llm": model,
    }))

    try:
        for _ in range(args.ticks):
            clock.advance()
            bus.emit(Event(type=EventType.WORLD_TICK, tick=clock.tick,
                           game_seconds=clock.game_seconds, ts_game=clock.ts_game, payload={}))
            budget.reset_tick()
            run_phase3_tick(agents, world, bus, llm, clock, args.k, budget,
                            reflect_threshold=args.reflect_threshold,
                            plan_every=max(1, round(args.plan_every_seconds / clock.tick_duration)))
    finally:
        writer.close()
    print(f"phase3 simulated {args.ticks} ticks x {len(agents)} agents -> {args.events}")
    return 0




def _build_llm_client(cfg, bus=None) -> Any:
    """根据 config.protocol 选择 LLM 客户端并用 RateLimitedLLMClient 限流。

    mock 客户端不受限流约束；若提供 bus，发出 llm.throttled 事件（可观测）。
    """
    from engine.llm.client import AnthropicCompatibleClient, OpenAICompatibleClient
    from engine.llm.rate_limit import RateLimitedLLMClient
    if cfg.protocol == "anthropic":
        inner = AnthropicCompatibleClient(cfg)
    else:
        inner = OpenAICompatibleClient(cfg)
    if cfg.rpm_limit <= 0:
        return inner
    on_wait = None
    if bus is not None:
        from engine.core.event import Event
        from engine.core.event_types import EventType
        def _on_wait(wait_seconds):
            bus.emit(Event(
                type=EventType.LLM_THROTTLED,
                payload={"wait_seconds": wait_seconds, "rpm_limit": cfg.rpm_limit},
            ))
        on_wait = _on_wait
    return RateLimitedLLMClient(inner, rpm_limit=cfg.rpm_limit, on_wait=on_wait)

def resolve_serve_llm(mock: bool) -> tuple[Any, str]:
    """选择 serve 用的 LLM：--mock 返回轮换 Mock；否则返回真实 DeepSeek。

    真实模式下（load_dotenv 后）无 DEEPSEEK_API_KEY 则抛 RuntimeError，调用方负责退出。
    """
    from engine.llm.client import AnthropicCompatibleClient, OpenAICompatibleClient, RotatingMockLLMClient
    from engine.llm.config import LLMConfig

    if mock:
        # serve --mock 用轮换结构化动作：让演示世界里的 agent 真的会动/去地点/说话，
        # 而不是固定 "walk around the town" 被兜底成重复 speak 再被反重复拦成 idle。
        # target 用真实 agent id / 地点 id（demo.PERSONAS + data/map.json）；
        # speak 台词保持短且互不相同，以绕过反重复拦截。
        replies = [
            '{"action":"idle"}',
            '{"action":"go_place","target":"plaza"}',
            '{"action":"move","target":"bob"}',
            '{"action":"idle"}',
            '{"action":"go_place","target":"cafe"}',
            '{"action":"speak","target":"lucky","text":"今天天气不错"}',
        ]
        return RotatingMockLLMClient(replies=replies), "mock"
    cfg = LLMConfig.from_env()
    if cfg.protocol == "anthropic":
        return AnthropicCompatibleClient(cfg), cfg.model
    if not cfg.api_key:
        raise RuntimeError(
            "DEEPSEEK_API_KEY not set (export it or add it to .env; "
            "or pass --mock to run with the mock LLM)"
        )
    return OpenAICompatibleClient(cfg), cfg.model


def cmd_serve(args: argparse.Namespace) -> int:
    """启动 HTTP 服务（外部 AI 协议 v0）：headless 引擎 → 线程化 HTTP + SSE。"""
    from engine.agents.demo import build_demo_world
    from engine.commands.commands import CommandHandler
    from engine.core.clock import Clock
    from engine.core.event_bus import EventBus
    from engine.core.jsonl_writer import JsonlWriter
    from engine.core.map_content import load_map
    from engine.llm.config import load_dotenv
    from engine.llm.logged import LoggedLLMClient
    from engine.memory.store import MemoryStore, restore_positions, write_back_positions
    from engine.server import TownRuntime, serve
    from engine.town import Town

    load_dotenv()
    try:
        raw, model = resolve_serve_llm(args.mock)
    except RuntimeError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)

    writer = JsonlWriter(args.events)
    bus = EventBus(writer)
    clock = Clock(tick_duration=args.tick_duration)
    # 阶段 B 缺陷 3 修复：从 Day 1 06:00 早晨开局（避免凌晨 00:00 居民就活动）
    clock.seek(game_seconds=6 * 3600)
    world, agents = build_demo_world(args.agents, content_path=args.content)

    # 地图布景内容（纯展示）：文件缺失回退空地图；尺寸与内容世界不一致时忽略布景
    map_content = load_map(args.map, width=world.width, height=world.height)
    mw, mh = map_content["world"]["width"], map_content["world"]["height"]
    if (mw, mh) != (world.width, world.height):
        print(f"warning: 地图尺寸 {mw}x{mh} 与内容世界 {world.width}x{world.height} "
              f"不一致，忽略地图布景（{args.map}）", file=sys.stderr)
        map_content = load_map(None, width=world.width, height=world.height)

    # 世界上下文（plan 防幻觉）：从地图 buildings 提取 id(name) 列表拼接；无建筑时走默认句。
    building_names = [f"{b['id']}({b['name']})" for b in map_content.get("buildings", [])]
    world_context = f"Places: {', '.join(building_names)}" if building_names else None

    town = Town(world=world, clock=clock)
    for a in agents:
        town.add_agent(a)
    # 默认天气：NPC 环境感知需要（时间每 tick 自动注入感知；天气可由注入台/API 覆盖）。
    town.facts.setdefault("weather", "sunny")
    cmds = CommandHandler(town, bus)
    # serve 路径：将真实 LLM 客户端用 RateLimitedLLMClient 包装（mock 不限流，日志层在最外，保证延迟诚实）。
    if not args.mock:
        from engine.llm.config import LLMConfig
        from engine.llm.rate_limit import RateLimitedLLMClient
        cfg = LLMConfig.from_env()
        on_wait = None
        def _make_on_wait(b):
            from engine.core.event import Event
            from engine.core.event_types import EventType
            def _on_wait(wait_seconds):
                b.emit(Event(
                    type=EventType.LLM_THROTTLED,
                    payload={"wait_seconds": wait_seconds, "rpm_limit": cfg.rpm_limit},
                ))
            return _on_wait
        if cfg.rpm_limit > 0:
            on_wait = _make_on_wait(bus)
            raw = RateLimitedLLMClient(raw, rpm_limit=cfg.rpm_limit, on_wait=on_wait)
    llm = LoggedLLMClient(raw, bus, model=model)

    # 每角色独立记忆存储（修复问题 4）：启动时恢复 <agent_id>.json（存在才覆盖种子记忆）。
    memory_store = MemoryStore(args.memories_dir) if args.memories_dir else None
    if memory_store is not None:
        restored = [a.agent_id for a in agents if memory_store.restore(a)]
        if restored:
            print(f"memory store: restored {len(restored)} agents from {args.memories_dir} "
                  f"({', '.join(restored)})", file=sys.stderr)
        # 恢复后把存档位置同步进世界实体（越界/缺失则保持内容文件的初始位置）。
        n_pos = restore_positions(agents, world, memory_store)
        if n_pos:
            print(f"memory store: restored positions for {n_pos} agents", file=sys.stderr)
        # 恢复后校准睡眠状态（修复）：存档的 sleep_start_tick 来自旧时钟（重启后 tick 归零），
        # 直接沿用会导致「tick 差为负 → 永不醒」；夜间节律入睡者若已过 6 点则强制唤醒。
        for a in agents:
            if a.sleeping and a.sleep_start_tick > clock.tick:
                a.sleep_start_tick = 0
            if a.night_sleep and int(clock.game_seconds % 86400) // 3600 >= 6:
                a.sleeping = False
                a.night_sleep = False

    bus.emit(Event(type=EventType.SYSTEM_START, payload={
        "serve": True, "agents": [a.agent_id for a in agents], "llm": model,
    }))

    runtime = TownRuntime(agents=agents, world=world, clock=clock, llm=llm, bus=bus,
                          tick_interval=args.tick_interval, town=town, cmds=cmds,
                          map_content=map_content, world_context=world_context,
                          content_path=args.content, memory_store=memory_store,
                          night_rhythm=True)  # serve 开启夜间节律
    runtime.start()
    server = serve(runtime, host=args.host, port=args.port, static_dir=args.static_dir)
    static_note = "on" if args.static_dir and os.path.isdir(args.static_dir) else "off (dir missing)"
    print(f"town serve -> http://{args.host}:{args.port} "
          f"(agents={args.agents}, tick_interval={args.tick_interval}, mock={args.mock}, "
          f"static={args.static_dir}:{static_note})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopping...")
    finally:
        runtime.stop()
        server.server_close()
        # 退出时把居民当前位置写回内容文件（town.json），保留其它字段；失败仅告警，不影响退出。
        if not write_back_positions(args.content, agents):
            print(f"warning: 未写回居民位置到 {args.content}（文件缺失或解析失败）", file=sys.stderr)
        writer.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="town", description="AI 小镇引擎 CLI")
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser("run", help="跑一段 tick 并写 JSONL")
    r.add_argument("--events", default="data/events.jsonl")
    r.add_argument("--ticks", type=int, default=10)
    r.add_argument("--tick-duration", type=float, default=1.0)
    r.add_argument("--speed", type=float, default=1.0)
    r.add_argument("--fast", action="store_true", help="不按墙钟 sleep")
    r.set_defaults(func=cmd_run)

    l = sub.add_parser("log", help="过滤查看事件日志")
    l.add_argument("--events", default="data/events.jsonl")
    l.add_argument("--type", dest="type", default=None)
    l.add_argument("--agent", dest="agent", default=None)
    l.add_argument("--severity", dest="severity", default=None)
    l.add_argument("--json", action="store_true")
    l.set_defaults(func=cmd_log)

    rp = sub.add_parser("replay", help="回放并重建状态")
    rp.add_argument("--events", default="data/events.jsonl")
    rp.add_argument("--verbose", action="store_true")
    rp.set_defaults(func=cmd_replay)

    s = sub.add_parser("simulate", help="headless 模拟：N 个 agent 若干 tick")
    s.add_argument("--events", default="data/simulate.jsonl")
    s.add_argument("--agents", type=int, default=5)
    s.add_argument("--content", default="data/town.json",
                   help="内容 JSON 文件（世界尺寸 + agents + seed_memories）")
    s.add_argument("--ticks", type=int, default=3)
    s.add_argument("--tick-duration", type=float, default=300.0, help="每 tick 推进的游戏秒数（默认 300）")
    s.add_argument("--k", type=int, default=3)
    s.add_argument("--concurrent", action="store_true", help="LLM 并发（agent 间）")
    s.add_argument("--real-llm", action="store_true", help="用真实 DeepSeek；默认 Mock")
    s.add_argument("--tick-token-limit", type=int, default=None)
    s.add_argument("--total-token-limit", type=int, default=None)
    s.set_defaults(func=cmd_simulate)

    d = sub.add_parser("demo", help="Phase 2 全场景演示（注入 + 化身 + 报告 + 快照/压缩）")
    d.add_argument("--events", default="data/demo.jsonl")
    d.add_argument("--agents", type=int, default=5)
    d.add_argument("--content", default="data/town.json",
                   help="内容 JSON 文件（世界尺寸 + agents + seed_memories）")
    d.add_argument("--ticks", type=int, default=3)
    d.add_argument("--tick-duration", type=float, default=300.0, help="每 tick 推进的游戏秒数（默认 300）")
    d.add_argument("--k", type=int, default=3)
    d.add_argument("--real-llm", action="store_true")
    d.add_argument("--tick-token-limit", type=int, default=None)
    d.add_argument("--total-token-limit", type=int, default=None)
    d.add_argument("--snapshot", default="data/snapshots/latest.json")
    d.add_argument("--compact-tick", type=int, default=None)
    d.add_argument("--archive", default="data/archive/events.jsonl.gz")
    d.set_defaults(func=cmd_demo)

    x = sub.add_parser("export", help="导出事件流摘要（供外部 AI 阅读）")
    x.add_argument("--events", default="data/demo.jsonl")
    x.add_argument("--out", default="data/summary.json")
    x.set_defaults(func=cmd_export)

    rp2 = sub.add_parser("report", help="追加 playtester.report 事件")
    rp2.add_argument("--events", default="data/demo.jsonl")
    rp2.add_argument("--report", default=None)
    rp2.add_argument("--report-file", default=None)
    rp2.set_defaults(func=cmd_report)

    p3 = sub.add_parser("run3", help="Phase 3 模拟：反思 + 规划 + 对话")
    p3.add_argument("--events", default="data/phase3.jsonl")
    p3.add_argument("--agents", type=int, default=5)
    p3.add_argument("--content", default="data/town.json",
                    help="内容 JSON 文件（世界尺寸 + agents + seed_memories）")
    p3.add_argument("--ticks", type=int, default=6)
    p3.add_argument("--tick-duration", type=float, default=300.0, help="每 tick 推进的游戏秒数（默认 300）")
    p3.add_argument("--k", type=int, default=3)
    p3.add_argument("--real-llm", action="store_true")
    p3.add_argument("--reflect-threshold", type=float, default=20.0)
    p3.add_argument("--plan-every-seconds", type=float, default=86400.0,
                    help="日计划触发间隔（游戏秒；默认 86400 = 一天，按 tick_duration 换算成 tick）")
    p3.add_argument("--tick-token-limit", type=int, default=None)
    p3.add_argument("--total-token-limit", type=int, default=None)
    p3.set_defaults(func=cmd_run3)

    sv = sub.add_parser("serve", help="启动 HTTP 服务（外部 AI 协议 v0）")
    sv.add_argument("--port", type=int, default=8080)
    sv.add_argument("--host", default="0.0.0.0")
    sv.add_argument("--agents", type=int, default=5)
    sv.add_argument("--content", default="data/town.json",
                    help="内容 JSON 文件（世界尺寸 + agents + seed_memories）")
    sv.add_argument("--map", default="data/map.json",
                    help="地图布景内容 JSON（纯展示层，缺失回退空地图）")
    sv.add_argument("--tick-interval", type=float, default=1.0)
    sv.add_argument("--tick-duration", type=float, default=300.0,
                    help="每 tick 推进的游戏秒数（默认 300，即一天 ≈ 288 tick）")
    sv.add_argument("--mock", action="store_true", help="用 Mock LLM；默认真实 DeepSeek")
    sv.add_argument("--events", default="data/serve.jsonl")
    sv.add_argument("--static-dir", default="frontend/dist",
                    help="静态资源目录（不存在则跳过静态托管，纯 API）")
    sv.add_argument("--memories-dir", default="data/memories",
                    help="每角色记忆/对话文件目录（修复问题 4；传空串禁用持久化）")
    sv.set_defaults(func=cmd_serve)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
