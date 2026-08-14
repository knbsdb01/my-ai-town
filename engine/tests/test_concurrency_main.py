"""主 agent 兜底补测（wave1 并发化）：并发 tick 与串行 tick 行为一致 + EventBus 并发写原子性。

与测试 agent 独立（若其也产出 test_concurrency.py 可共存，语义相同）。
"""
import json
import threading

from engine.agents.agent import Agent
from engine.agents.phase3 import run_phase3_tick
from engine.core.clock import Clock
from engine.core.event import Event
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.core.replay import iter_events
from engine.core.world import World
from engine.llm.client import MockLLMClient
from engine.llm.logged import LoggedLLMClient

SPEAK_REPLY = '{"action":"speak","target":null,"text":"hi"}'


def _make_world(n=3):
    world = World(20, 20)
    agents = []
    for i in range(n):
        a = Agent(agent_id=f"a{i}", name=f"A{i}", identity="test", plan="chat",
                  x=float(i * 2 + 1), y=float(i * 2 + 1))
        world.add_entity(a.agent_id, a.x, a.y)
        agents.append(a)
    return world, agents


def _run_one_tick(tmp_path, tag, n=3):
    world, agents = _make_world(n)
    bus = EventBus(JsonlWriter(str(tmp_path / f"{tag}.jsonl")))
    clock = Clock()
    clock.advance()
    llm = LoggedLLMClient(MockLLMClient(reply=SPEAK_REPLY), bus, model="mock")
    run_phase3_tick(agents, world, bus, llm, clock, k=3)
    return [e for e in iter_events(str(tmp_path / f"{tag}.jsonl"))]


def test_concurrent_tick_outcome_matches_serial(tmp_path):
    """并发 tick 与串行 tick 的关键事件顺序与集合一致（wave1 已内置并发，串行参考用单 agent 复用同一路径验证语义）。"""
    serial = _run_one_tick(tmp_path, "serial", n=1)
    concurrent = _run_one_tick(tmp_path, "concurrent", n=4)

    # 每种事件类型的数量 = agent 数（perceive/retrieve/request/response/decide/speak 各 n）
    for events in (serial, concurrent):
        from collections import Counter
        counts = Counter(e.type for e in events)
        n_agents = 1 if events is serial else 4
        assert counts["agent.perceive"] == n_agents
        assert counts["agent.retrieve"] == n_agents
        assert counts["llm.request"] == n_agents
        assert counts["llm.response"] == n_agents
        assert counts["agent.decide"] == n_agents
        assert counts["agent.speak"] == n_agents

    # 并发下 decide/speak 事件顺序 = agent 原顺序（phase 2/3 保序串行）
    decide_order = [e.agent_id for e in concurrent if e.type == "agent.decide"]
    speak_order = [e.agent_id for e in concurrent if e.type == "agent.speak"]
    assert decide_order == ["a0", "a1", "a2", "a3"]
    assert speak_order == ["a0", "a1", "a2", "a3"]

    # perceive/retrieve 顺序同样保序（phase 1a 串行）
    perceive_order = [e.agent_id for e in concurrent if e.type == "agent.perceive"]
    assert perceive_order == ["a0", "a1", "a2", "a3"]

    # 每个决策动作都是 speak（mock 回复被正确解析）
    for e in concurrent:
        if e.type == "agent.decide":
            assert e.payload.get("action_kind") == "speak"


def test_concurrent_emit_seq_continuous_and_atomic(tmp_path):
    """EventBus 并发 emit：JSONL 每行完整、seq 0..N-1 连续无重复。"""
    path = str(tmp_path / "bus.jsonl")
    bus = EventBus(JsonlWriter(path))
    n = 50
    barrier = threading.Barrier(8)

    def worker(offset):
        barrier.wait()
        for i in range(offset, n, 8):
            bus.emit(Event(type="test.concurrent", payload={"i": i}))

    threads = [threading.Thread(target=worker, args=(off,)) for off in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    events = [e for e in iter_events(path)]
    assert len(events) == n
    seqs = sorted(e.seq for e in events)
    assert seqs == list(range(n))
    # 每行可完整解析（iter_events 已保证），再确认 payload 数量完整
    assert len({e.payload["i"] for e in events}) == n
    # 状态折叠计数与事件总数一致
    assert sum(bus.state.counts.values()) == n


def test_concurrent_tick_no_exceptions_and_budget_recorded(tmp_path):
    """带预算的并发 tick 不抛异常，且记账总量 = 各响应 token 之和。"""
    from engine.llm.budget import TokenBudget

    world, agents = _make_world(3)
    bus = EventBus(JsonlWriter(str(tmp_path / "budget.jsonl")))
    clock = Clock()
    clock.advance()
    llm = LoggedLLMClient(MockLLMClient(reply=SPEAK_REPLY), bus, model="mock")
    budget = TokenBudget(tick_limit=10_000, total_limit=100_000)
    run_phase3_tick(agents, world, bus, llm, clock, k=3, budget=budget)

    total = sum(e.payload.get("total_tokens", 0) for e in iter_events(str(tmp_path / "budget.jsonl"))
                if e.type == "llm.response")
    assert budget.total_used == total  # 记账与响应总量一致
    assert total > 0
