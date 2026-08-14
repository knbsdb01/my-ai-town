"""idle 停世界测试：无 SSE 观众超时后跳过 phase3（只推时钟、不调 LLM），观众回来即恢复。

世界在无观众 `idle_timeout_seconds` 后进入 idle：tick 线程仍 emit world.tick、推进时钟，
但跳过 run_phase3_tick（不产生 llm.request / agent.act / agent.speak）与记忆落盘。
"""
import time

from engine.agents.demo import build_demo_world
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.llm.client import MockLLMClient
from engine.llm.logged import LoggedLLMClient
from engine.server.runtime import TownRuntime


def _make_runtime(tmp_path, idle_timeout_seconds=0.15, tick_interval=0.1):
    world, agents = build_demo_world(3)
    clock = Clock(tick_duration=300.0)
    writer = JsonlWriter(str(tmp_path / "events.jsonl"))
    bus = EventBus(writer)
    llm = LoggedLLMClient(MockLLMClient(reply='{"action":"idle"}'), bus, model="mock")
    rt = TownRuntime(agents=agents, world=world, clock=clock, llm=llm, bus=bus,
                     tick_interval=tick_interval, idle_timeout_seconds=idle_timeout_seconds)
    return rt, writer


def _types(events):
    return {e.get("type") for e in events}


def test_idle_skips_phase3_events(tmp_path):
    """无观众超时后只推时钟（有 world.tick），不调 LLM、不产生 agent 动作/言语；观众回来恢复。"""
    rt, writer = _make_runtime(tmp_path, idle_timeout_seconds=0.15, tick_interval=0.1)
    try:
        rt.start()
        # 先让世界越过 idle 阈值进入停世界（首拍 last_viewed 刚初始化，会跑一次 phase3，不计入窗口）。
        time.sleep(0.6)

        # idle 窗口：无观众，应只有 world.tick。
        n_idle_start = len(rt.recent_events())
        time.sleep(0.6)
        idle_types = _types(rt.recent_events()[n_idle_start:])
        assert "world.tick" in idle_types, "idle 期间仍应推进时钟（emit world.tick）"
        assert "llm.request" not in idle_types, "idle 期间不应调用 LLM"
        assert "agent.act" not in idle_types and "agent.speak" not in idle_types, \
            "idle 期间不应产生 agent 动作/言语"

        # 观众回来：note_viewer 前后切分，恢复窗口应有 llm/agent 事件（世界恢复运转）。
        n_resume_start = len(rt.recent_events())
        rt.note_viewer()
        time.sleep(0.6)
        resume_types = _types(rt.recent_events()[n_resume_start:])
        assert ("llm.request" in resume_types) or ("agent.act" in resume_types) \
            or ("agent.speak" in resume_types), "note_viewer 后世界应恢复运转"
    finally:
        rt.stop()
        writer.close()


def test_note_viewer_keeps_world_alive(tmp_path):
    """持续心跳（note_viewer）应让世界在整段观察窗口内不停拍（不被 idle 打断）。"""
    rt, writer = _make_runtime(tmp_path, idle_timeout_seconds=0.3, tick_interval=0.1)
    try:
        rt.start()
        rt.note_viewer()
        deadline = time.monotonic() + 0.6
        while time.monotonic() < deadline:
            time.sleep(0.15)
            rt.note_viewer()

        events = rt.recent_events()
        types = _types(events)
        assert "llm.request" in types
        assert "agent.act" in types or "agent.speak" in types
        # 观众持续在线：LLM 调用应贯穿整个观察窗口，而非开头一两拍后戛然而止（idle 打断的特征）。
        llm_ticks = sorted({e.get("tick") for e in events if e.get("type") == "llm.request"})
        assert len(llm_ticks) >= 3, "观众持续在线时应有多次 LLM 调用"
        assert max(llm_ticks) >= rt.clock.tick - 2, "世界应在整个观察窗口内持续运转（未被 idle 打断）"
    finally:
        rt.stop()
        writer.close()
