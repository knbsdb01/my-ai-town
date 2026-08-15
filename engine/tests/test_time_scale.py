"""时间尺度（tick_duration）跨不同每 tick 秒数的一致性测试。

引擎已支持 --tick-duration 参数：需求衰减、吃饭时长、夜间节律（night_rhythm）
都应按照「游戏秒」而非「tick 数」保持语义一致。本文件验证：
1. 需求被动衰减在 300s/tick 与 1s/tick 两种时钟下，推进 1 游戏小时的衰减量一致；
2. 一顿饭持续 1800 游戏秒（与 tick_duration 无关）；
3. 夜间节律（night_rhythm）在 23:00 强制入睡/回家，且强制 tick 不调用 LLM；
4. 夜间节律在 06:00 强制醒来；
5. CLI --tick-duration 正确换算 world.tick 事件的 game_seconds。
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from engine.agents.agent import Agent
from engine.agents.interaction import lifecycle_forced_action, world_tick_interactive
from engine.agents.needs import apply_passive_decay
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.core.places import load_places
from engine.core.replay import iter_events
from engine.core.world import World
from engine.llm.client import MockLLMClient

ROOT = Path(__file__).resolve().parents[2]


def _agent(**kw):
    base = dict(agent_id="x", name="测试", identity="背景", plan="", x=1.0, y=1.0)
    base.update(kw)
    return Agent(**base)


def _places():
    # home_01 rect [1,1,3,2] → 中心 (2.5, 2.0)
    return load_places({"buildings": [{"id": "home_01", "name": "小屋", "rect": [1.0, 1.0, 3.0, 2.0]}]})


def _world_of(*agents, w=20, h=20):
    world = World(w, h)
    for a in agents:
        world.add_entity(a.agent_id, a.x, a.y)
    return world


# ---------- 1. 需求衰减跨 tick_duration 等价 ----------

def test_needs_decay_equivalent_across_tick_durations():
    def _run_one_hour(tick_duration):
        a = _agent()
        a.needs.energy = 50.0
        a.needs.satiety = 50.0
        a.needs.stress = 50.0
        clock = Clock(tick_duration=tick_duration)
        hour_ticks = max(1, round(3600 / tick_duration))
        for _ in range(hour_ticks):
            clock.advance()
            apply_passive_decay(a, clock)
        return a

    slow = _run_one_hour(300.0)  # 12 tick 触发 1 次
    fast = _run_one_hour(1.0)    # 3600 tick 触发 1 次
    # 两种时钟下 1 游戏小时的衰减量一致：energy -2、satiety -3
    assert slow.needs.energy == pytest.approx(48.0)
    assert slow.needs.satiety == pytest.approx(47.0)
    assert fast.needs.energy == pytest.approx(48.0)
    assert fast.needs.satiety == pytest.approx(47.0)
    assert slow.needs.energy == pytest.approx(fast.needs.energy)
    assert slow.needs.satiety == pytest.approx(fast.needs.satiety)

    # 300s/tick 下：11 tick 未到 1 小时 → 不触发；12 tick → 触发 1 次
    a = _agent()
    a.needs.energy = 50.0
    a.needs.satiety = 50.0
    clock = Clock(tick_duration=300.0)
    clock.seek(tick=11)
    apply_passive_decay(a, clock)
    assert a.needs.energy == pytest.approx(50.0)
    assert a.needs.satiety == pytest.approx(50.0)
    clock.seek(tick=12)
    apply_passive_decay(a, clock)
    assert a.needs.energy == pytest.approx(48.0)
    assert a.needs.satiety == pytest.approx(47.0)


# ---------- 2. 吃饭时长 = 1800 游戏秒 ----------

def test_eating_meal_duration_in_game_seconds():
    def _meal_game_seconds(tick_duration):
        world = World(20, 20)
        a = _agent(home="home_01", x=2.5, y=2.0)  # 已在吃饭地点（家）
        a.needs.satiety = 30.0  # 饥饿
        world.add_entity(a.agent_id, a.x, a.y)
        clock = Clock(tick_duration=tick_duration)
        places = _places()
        act = lifecycle_forced_action(a, world, clock, places)
        assert act is not None and act.kind == "eat"
        assert a.eating and a.eat_start_tick == clock.tick == 0
        start = clock.game_seconds
        guard = 0
        while a.eating and guard < 100000:
            clock.advance()
            lifecycle_forced_action(a, world, clock, places)
            guard += 1
        assert not a.eating and guard < 100000
        return clock.game_seconds - start

    # 两种时钟下「开始吃到吃完」的游戏秒数都 ≈ 1800（±1 tick）
    assert _meal_game_seconds(300.0) == pytest.approx(1800.0, abs=300.0)
    assert _meal_game_seconds(1.0) == pytest.approx(1800.0, abs=1.0)


# ---------- 3. 夜间节律：23:00 强制入睡/回家，且不烧 LLM ----------

def test_night_rhythm_forces_sleep_through_phase3(tmp_path):
    world = World(20, 20)
    a_home = _agent(agent_id="a1", name="甲", home="home_01", x=2.5, y=2.0)  # 已在家
    a_away = _agent(agent_id="a2", name="乙", home="home_01", x=10.0, y=10.0)  # 离家很远
    world.add_entity(a_home.agent_id, a_home.x, a_home.y)
    world.add_entity(a_away.agent_id, a_away.x, a_away.y)
    places = _places()
    clock = Clock(tick_duration=300.0)
    clock.seek(game_seconds=23 * 3600)  # 23:00，夜间窗口起点
    llm = MockLLMClient(reply='{"action":"idle"}')
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        # 只跑一个 tick：在家的 a_home 当 tick 立即入睡；离家的 a_away 被强制
        # 调度 move_place 回家（sleep_cycle 返回 move_place 时不立即 sleeping，
        # 到家后下一 tick 才入睡）。强制睡眠/回家的 tick 均不走 LLM 决策。
        clock.advance()
        world_tick_interactive([a_home, a_away], world, bus, llm, clock,
                               places=places, night_rhythm=True)
    # 断言逻辑：在家者直接入睡；离家者收到 move_place 强制（kind 事件可见）。
    assert a_home.sleeping is True
    acts = [e for e in iter_events(path) if e.type == "agent.act"]
    assert any(e.payload.get("kind") == "move_place" and e.agent_id == "a2" for e in acts)
    assert not a_away.sleeping  # move_place 阶段尚未入睡（跑到家才开始睡）
    # 强制睡眠/回家的 tick 不触发 LLM 决策（MockLLMClient.calls 为 0）
    assert len(llm.calls) == 0


# ---------- 4. 夜间节律：06:00 强制醒来 ----------

def test_night_rhythm_wakes_at_6(tmp_path):
    a = _agent(agent_id="a1", home="home_01", x=2.5, y=2.0)
    a.sleeping = True
    a.night_sleep = True  # 23:00 夜间窗口入睡 → 夜间节律睡眠标记
    world = _world_of(a)
    clock = Clock(tick_duration=300.0)
    clock.seek(game_seconds=23 * 3600)
    a.sleep_start_tick = clock.tick  # 23:00 入睡
    llm = MockLLMClient(reply='{"action":"idle"}')
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        clock.seek(game_seconds=6 * 3600)  # 06:00
        clock.advance()
        world_tick_interactive([a], world, bus, llm, clock,
                               places=_places(), night_rhythm=True)
    assert not a.sleeping


# ---------- 5. CLI --tick-duration 接线 ----------

def test_cli_tick_duration_plumbing(tmp_path):
    # 跨平台解析项目 venv 解释器：Windows 在 Scripts/，POSIX 在 bin/；
    # 项目 venv 不存在时回退到当前 pytest 解释器（sys.executable）。
    import sys
    candidates = [
        ROOT / ".venv" / "Scripts" / "python.exe",  # Windows
        ROOT / ".venv" / "bin" / "python",          # POSIX
    ]
    python = next((p for p in candidates if p.exists()), Path(sys.executable))
    events = tmp_path / "e.jsonl"
    proc = subprocess.run(
        [str(python), "-m", "engine.cli.main", "simulate",
         "--tick-duration", "60", "--ticks", "2", "--agents", "2",
         "--events", str(events)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    game_seconds = [e.game_seconds for e in iter_events(str(events))
                    if e.type == "world.tick"]
    assert len(game_seconds) == 2
    assert game_seconds[0] == pytest.approx(60.0)
    assert game_seconds[1] == pytest.approx(120.0)
