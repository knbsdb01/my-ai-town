"""第 0 批修复的运行时集成测试（暂停/加速/llm_override/direct_agent/玩家措辞）。

此前这些 bug 没有测试防线：单测只覆盖库函数，不覆盖运行时接线。
本文件全部通过启动真实 TownRuntime + MockLLM 验证运行时行为。
"""
import time

from engine.agents.demo import build_demo_world
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.llm.client import MockLLMClient
from engine.llm.logged import LoggedLLMClient
from engine.server.runtime import TownRuntime


def _make_runtime(tmp_path, reply='{"action":"idle"}', tick_interval=0.05):
    world, agents = build_demo_world(5)
    clock = Clock(tick_duration=300.0)
    writer = JsonlWriter(str(tmp_path / "events.jsonl"))
    bus = EventBus(writer)
    llm = LoggedLLMClient(MockLLMClient(reply=reply), bus, model="mock")
    rt = TownRuntime(agents=agents, world=world, clock=clock, llm=llm, bus=bus,
                     tick_interval=tick_interval)
    return rt, writer


def test_pause_stops_all_events(tmp_path):
    """暂停后 tick 线程不得再产生任何事件（此前世界仍运转、LLM 仍烧钱）。"""
    rt, writer = _make_runtime(tmp_path)
    try:
        rt.start()
        time.sleep(0.25)  # ~5 ticks
        assert clock_advanced(rt)
        rt.submit_command("set_clock", {"action": "pause"})
        time.sleep(0.2)  # 等暂停前已在途的一拍落定（避免竞态 flaky）
        tick_at_pause = rt.clock.tick
        n_before = len(rt.recent_events())
        time.sleep(0.3)
        assert rt.clock.tick == tick_at_pause
        fresh = rt.recent_events()[n_before:]
        simulated = [
            e for e in fresh
            if e.get("type") in ("agent.act", "agent.speak", "world.tick", "llm.request")
        ]
        assert not simulated, f"暂停后仍产生 {len(simulated)} 个模拟事件"
        rt.submit_command("set_clock", {"action": "resume"})
        time.sleep(0.25)
        assert len(rt.recent_events()) > n_before
    finally:
        rt.stop()
        writer.close()


def clock_advanced(rt: TownRuntime) -> bool:
    return rt.clock.tick > 0


def test_speed_changes_wait_seconds(tmp_path):
    """加速倍速应缩短单拍墙钟间隔（此前 serve 固定 tick_interval）。"""
    rt, writer = _make_runtime(tmp_path)
    try:
        assert rt._wait_seconds() == 0.05
        rt.clock.set_speed(5)
        assert abs(rt._wait_seconds() - 0.01) < 1e-9
        rt.clock.set_speed(0.25)
        assert abs(rt._wait_seconds() - 0.2) < 1e-9
    finally:
        rt.stop()
        writer.close()


def test_llm_override_mock_switches_client(tmp_path):
    """set_llm_override(mode=mock) 后 tick 使用 mock 客户端（此前命令是 no-op）。"""
    rt, writer = _make_runtime(tmp_path)
    try:
        default_llm = rt._active_llm()
        rt.submit_command("set_llm_override", {"mode": "mock"})
        override_llm = rt._active_llm()
        assert override_llm is not default_llm
        assert override_llm.model == "mock"
        # 同一 mode 重复调用应命中缓存
        assert rt._active_llm() is override_llm
        # 清除 override 回到默认
        rt.submit_command("set_llm_override", {"mode": None})
        assert rt._active_llm() is default_llm
    finally:
        rt.stop()
        writer.close()


def test_direct_agent_json_executes_as_action(tmp_path):
    """direct_agent 的 JSON 指令应解析为结构化动作（此前把指令当台词说出来）。"""
    rt, writer = _make_runtime(tmp_path)
    try:
        rt.start()
        time.sleep(0.2)
        n_before = len(rt.recent_events())
        rt.submit_command("direct_agent", {
            "agent_id": "lucky",
            "action": '{"action":"move","target":"bob"}',
        })
        # 等待指令被下一拍消费
        time.sleep(0.3)
        acts = [
            e for e in rt.recent_events()[n_before:]
            if e.get("type") == "agent.act" and e.get("agent_id") == "lucky"
            and e.get("payload", {}).get("kind") == "move"
        ]
        assert acts, "directive JSON 应产生 move 动作而非 speak"
    finally:
        rt.stop()
        writer.close()


def test_player_speak_injects_heard_and_counts_as_addressed(tmp_path):
    """玩家发言应注入 heard（带语言标记），且被识别为「点名」命中回应强提示分支。"""
    rt, writer = _make_runtime(tmp_path)
    try:
        rt.submit_input("player", "player-1", "move", x=3.0, y=3.0)
        rt.submit_input("player", "player-1", "speak", text="你好")
        lucky = rt.town.agents["lucky"]
        assert any("player-1 said in Chinese: '你好'" in h for h in lucky.heard), lucky.heard
    finally:
        rt.stop()
        writer.close()


def test_player_talk_hits_addressed_prompt(tmp_path):
    """玩家搭话的 obs 应触发 build_action_prompt 的点名强提示。"""
    from engine.agents.interaction import build_action_prompt

    world, agents = build_demo_world(2)
    lucky = agents[0]
    obs = [
        f"I am {lucky.name} at ({lucky.x:.1f}, {lucky.y:.1f}).",
        "I heard: player-1 said in Chinese: '你好'",
    ]
    prompt = build_action_prompt(lucky, obs, [])
    assert "Someone just addressed you directly" in prompt
    # 偷听（无 player 前缀）不应触发点名提示
    obs2 = [
        f"I am {lucky.name} at ({lucky.x:.1f}, {lucky.y:.1f}).",
        "I heard: I overheard 甲 said to 乙: '你好'",
    ]
    prompt2 = build_action_prompt(lucky, obs2, [])
    assert "Someone just addressed you directly" not in prompt2
