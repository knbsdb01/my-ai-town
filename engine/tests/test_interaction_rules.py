import math
import threading

import pytest

from engine.agents.agent import Agent
from engine.agents.interaction import (
    AVOID_RADIUS,
    SPEAK_DISTANCE,
    Action,
    apply_interaction_rules,
    build_action_prompt,
    move_away,
    parse_action,
    world_tick_interactive,
)
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.jsonl_writer import JsonlWriter
from engine.core.world import World
from engine.llm.client import LLMResponse


def _two_agent_world(ax, ay, bx, by, a_plan="plan"):
    world = World(20, 20)
    a = Agent("a", "A", "tester", a_plan, x=ax, y=ay)
    b = Agent("b", "B", "tester", "plan", x=bx, y=by)
    world.add_entity(a.agent_id, a.x, a.y)
    world.add_entity(b.agent_id, b.x, b.y)
    return world, a, b


def test_speak_far_target_becomes_move():
    world, a, b = _two_agent_world(0.0, 0.0, 10.0, 0.0)
    action = Action(kind="speak", target="b", text="hi")
    out = apply_interaction_rules(action, a, world, [a, b])
    assert out.kind == "move"
    assert out.target == "b"


def test_speak_near_target_stays_speak():
    world, a, b = _two_agent_world(0.0, 0.0, 1.0, 0.0)
    action = Action(kind="speak", target="b", text="hi")
    out = apply_interaction_rules(action, a, world, [a, b])
    assert out.kind == "speak"


def test_idle_avoid_with_neighbor_becomes_move_away():
    world, a, b = _two_agent_world(5.0, 5.0, 6.0, 5.0, a_plan="avoid people")
    out = apply_interaction_rules(Action(kind="idle"), a, world, [a, b])
    assert out.kind == "move_away"


def test_idle_avoid_without_neighbor_stays_idle():
    world, a, b = _two_agent_world(5.0, 5.0, 15.0, 15.0, a_plan="avoid people")
    out = apply_interaction_rules(Action(kind="idle"), a, world, [a, b])
    assert out.kind == "idle"


def test_move_away_increases_nearest_distance():
    world, a, b = _two_agent_world(5.0, 5.0, 5.0, 6.0)
    d0 = world.position("a").distance(world.position("b"))
    move_away(a, world, [a, b], step=1.5)
    d1 = world.position("a").distance(world.position("b"))
    assert d1 > d0


class ScriptedIdleLLM:
    def chat(self, messages, **params):
        return LLMResponse(content='{"action":"idle"}', model="mock", total_tokens=10)


def test_avoid_agent_moves_after_tick(tmp_path):
    world = World(20, 20)
    a = Agent("lucky", "Lucky", "tester", "avoid people", x=5.0, y=5.0)
    b = Agent("bob", "Bob", "tester", "relax", x=5.0, y=6.0)
    world.add_entity(a.agent_id, a.x, a.y)
    world.add_entity(b.agent_id, b.x, b.y)
    clock = Clock()
    clock.advance()
    x0, y0 = a.x, a.y
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        world_tick_interactive([a, b], world, bus, ScriptedIdleLLM(), clock)
    assert (a.x, a.y) != (x0, y0)


class ScriptedLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.i = 0

    def chat(self, messages, **params):
        r = self.replies[self.i % len(self.replies)]
        self.i += 1
        return LLMResponse(content=r, model="mock", total_tokens=10)


class PromptRoutedLLM:
    """并发 decide（R16 ThreadPoolExecutor）下的线程安全测试双。

    ScriptedLLM 依赖「按调用顺序轮流取回复」，而 _decide 是 agent 间并发的：
    两个线程同时取号会竞争错位（本次实测 a 12 次发言意图只剩 6 次入 recent_speech）。
    改为按 prompt 内容（persona 首句 "You are A."）路由到各自回复队列，
    结果与线程调度顺序无关。
    """

    def __init__(self, a_replies, b_replies):
        self._lock = threading.Lock()
        self._a = list(a_replies)
        self._b = list(b_replies)
        self._ai = 0
        self._bi = 0

    def chat(self, messages, **params):
        content = messages[0]["content"]
        with self._lock:
            # persona 首句：中文「你是A。」或英文 "You are A."（按语言指令二选一）
            if "You are A." in content or "你是A。" in content:
                r = self._a[self._ai % len(self._a)]
                self._ai += 1
            else:
                r = self._b[self._bi % len(self._b)]
                self._bi += 1
        return LLMResponse(content=r, model="mock", total_tokens=10)


# ---- 补充边界用例（独立验证） ----

def test_speak_nonexistent_target_stays_speak():
    world, a, b = _two_agent_world(0.0, 0.0, 10.0, 0.0)
    action = Action(kind="speak", target="ghost", text="hello?")
    out = apply_interaction_rules(action, a, world, [a, b])
    assert out.kind == "speak"
    assert out.target == "ghost"


def test_speak_nonexistent_target_full_tick_no_crash(tmp_path):
    # target 不在 world：不崩溃，且按半径广播兜底（b 在 speak_radius 内应听到）
    world, a, b = _two_agent_world(0.0, 0.0, 1.0, 0.0)
    clock = Clock()
    clock.advance()
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = ScriptedLLM(['{"action":"speak","target":"ghost","text":"hello"}', '{"action":"idle"}'])
        world_tick_interactive([a, b], world, bus, llm, clock)
    assert any("A said" in h for h in b.heard)


def test_speak_at_speak_distance_boundary_stays_speak():
    # 距离恰好等于 SPEAK_DISTANCE：> 比较，应保持 speak
    world, a, b = _two_agent_world(0.0, 0.0, SPEAK_DISTANCE, 0.0)
    out = apply_interaction_rules(Action(kind="speak", target="b", text="hi"), a, world, [a, b])
    assert out.kind == "speak"


def test_speak_just_beyond_speak_distance_becomes_move():
    world, a, b = _two_agent_world(0.0, 0.0, SPEAK_DISTANCE + 0.01, 0.0)
    out = apply_interaction_rules(Action(kind="speak", target="b", text="hi"), a, world, [a, b])
    assert out.kind == "move"
    assert out.target == "b"


def test_move_away_with_no_other_agent_stays_put():
    world = World(20, 20)
    a = Agent("a", "A", "tester", "plan", x=5.0, y=5.0)
    world.add_entity(a.agent_id, a.x, a.y)
    move_away(a, world, [a], step=1.5)
    pos = world.position("a")
    assert (pos.x, pos.y) == (5.0, 5.0)
    assert (a.x, a.y) == (5.0, 5.0)


def test_move_away_no_neighbor_within_radius_stays_put():
    # 邻居 b 在 AVOID_RADIUS 外：半径内无邻居，move_away 应原地不动
    world, a, b = _two_agent_world(5.0, 5.0, 15.0, 15.0)
    move_away(a, world, [a, b], step=1.5)
    pos = world.position("a")
    assert (pos.x, pos.y) == (5.0, 5.0)
    assert (a.x, a.y) == (5.0, 5.0)


def test_move_away_clamps_at_world_edge():
    # 贴右边界，邻居在左侧：远离方向出界，clamp 后应停在 width-1
    world = World(10, 10)
    a = Agent("a", "A", "tester", "plan", x=9.0, y=5.0)
    b = Agent("b", "B", "tester", "plan", x=8.0, y=5.0)
    world.add_entity(a.agent_id, a.x, a.y)
    world.add_entity(b.agent_id, b.x, b.y)
    move_away(a, world, [a, b], step=1.5)
    pos = world.position("a")
    assert 0 <= pos.x < world.width and 0 <= pos.y < world.height
    assert pos.x == 9.0


def test_move_away_at_identical_position_no_crash():
    # 两 agent 同坐标：dist<=1e-6 的兜底分支，不应崩溃且保持界内
    world = World(10, 10)
    a = Agent("a", "A", "tester", "plan", x=5.0, y=5.0)
    b = Agent("b", "B", "tester", "plan", x=5.0, y=5.0)
    world.add_entity(a.agent_id, a.x, a.y)
    world.add_entity(b.agent_id, b.x, b.y)
    move_away(a, world, [a, b], step=1.5)
    pos = world.position("a")
    assert 0 <= pos.x < world.width and 0 <= pos.y < world.height


def test_apply_rules_move_action_passes_through():
    world, a, b = _two_agent_world(0.0, 0.0, 10.0, 0.0)
    out = apply_interaction_rules(Action(kind="move", target="b"), a, world, [a, b])
    assert out.kind == "move"
    assert out.target == "b"


def test_apply_rules_move_without_target_passes_through():
    world, a, b = _two_agent_world(0.0, 0.0, 10.0, 0.0)
    out = apply_interaction_rules(Action(kind="move"), a, world, [a, b])
    assert out.kind == "move"
    assert out.target is None


# ---- Bug 1：avoid 目标对 move/speak 也要最高优先级覆盖 ----

def test_avoid_agent_move_action_with_neighbor_becomes_move_away():
    world, a, b = _two_agent_world(5.0, 5.0, 6.0, 5.0, a_plan="avoid people")
    out = apply_interaction_rules(Action(kind="move", target="b"), a, world, [a, b])
    assert out.kind == "move_away"


def test_avoid_agent_speak_action_with_nearby_neighbor_stays_speak():
    # R14-1：近距离邻居时，就近发言（目标 ≤ SPEAK_DISTANCE）保留——沉默的逃亡者
    # 不如脾气差的对话者鲜活；不再无条件覆盖为 move_away。
    world, a, b = _two_agent_world(5.0, 5.0, 6.0, 5.0, a_plan="avoid people")
    out = apply_interaction_rules(Action(kind="speak", target="b", text="hi"), a, world, [a, b])
    assert out.kind == "speak"


# ---- Bug 2：门控用决策时点距离，而非本 tick 已移动后的距离 ----

def test_gate_uses_decision_time_distance_not_post_move_distance(tmp_path):
    # 顺序 [b, a]：b 先 move 靠近 a；a 决策 speak→b 但初始距离 > SPEAK_DISTANCE。
    # 门控应在 phase 1（任何移动发生前）生效，a 最终动作仍是 move（而非漏网 speak）。
    world = World(20, 20)
    a = Agent("a", "A", "tester", "plan", x=0.0, y=0.0)
    b = Agent("b", "B", "tester", "plan", x=4.5, y=0.0)
    world.add_entity(a.agent_id, a.x, a.y)
    world.add_entity(b.agent_id, b.x, b.y)
    clock = Clock()
    clock.advance()
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = ScriptedLLM([
            '{"action":"move","target":"a"}',
            '{"action":"speak","target":"b","text":"hi"}',
        ])
        world_tick_interactive([b, a], world, bus, llm, clock)
    assert a.x > 0.0          # 被门控为 move，向 b 方向移动
    assert a.recent_speech == ["hi"]  # 被门控的意图文本已记入 recent_speech（反重复生效）
    assert not any("hi" in h for h in b.heard)  # 但未作为真实言语漏网

def test_avoid_agent_move_without_neighbor_passes_through():
    # 无邻居（距离 > AVOID_RADIUS）：avoid-agent 的 move 不被覆盖
    world, a, b = _two_agent_world(5.0, 5.0, 15.0, 15.0, a_plan="avoid people")
    out = apply_interaction_rules(Action(kind="move", target="b"), a, world, [a, b])
    assert out.kind == "move"
    assert out.target == "b"


def test_avoid_agent_speak_far_target_without_neighbor_becomes_move():
    # 无邻居（>AVOID_RADIUS）且 speak 目标远（>SPEAK_DISTANCE）：走正常 speak 门控 → move，
    # 而非被 avoid 覆盖为 move_away
    world, a, b = _two_agent_world(5.0, 5.0, 15.0, 15.0, a_plan="avoid people")
    out = apply_interaction_rules(Action(kind="speak", target="b", text="hi"), a, world, [a, b])
    assert out.kind == "move"
    assert out.target == "b"


def test_avoid_agent_speak_broadcast_without_neighbor_stays_speak():
    # 无邻居时 avoid-agent 的广播 speak（target=None）正常保留
    world, a, b = _two_agent_world(5.0, 5.0, 15.0, 15.0, a_plan="avoid people")
    out = apply_interaction_rules(Action(kind="speak", target=None, text="hi"), a, world, [a, b])
    assert out.kind == "speak"


def test_avoid_close_speak_to_far_target_stays_move_away():
    # R14-1：近距离（≤ AVOID_CLOSE）只对「就近发言」保留 speak——广播/目标 None、目标不存在
    # 或目标 ≤ SPEAK_DISTANCE；对远处目标（>SPEAK_DISTANCE）仍 move_away，
    # 否则会被 speak 距离门控转成走向人群，与 avoid 人设冲突。
    world = World(20, 20)
    a = Agent("a", "A", "tester", "avoid people", x=5.0, y=5.0)
    b = Agent("b", "B", "tester", "plan", x=6.0, y=5.0)   # 邻居，距离 1.0 <= AVOID_CLOSE
    c = Agent("c", "C", "tester", "plan", x=15.0, y=5.0)  # speak 目标，距离 10.0 > SPEAK_DISTANCE
    for ag in (a, b, c):
        world.add_entity(ag.agent_id, ag.x, ag.y)
    out = apply_interaction_rules(Action(kind="speak", target="c", text="hi"), a, world, [a, b, c])
    assert out.kind == "move_away"


# ---- 复测修复：move_away 合力 / speak 阈值放宽 / move_away 作为可选动作 ----

def test_move_away_two_same_side_neighbors_increases_both_distances():
    # 两个同侧邻居（均位于 agent 东侧，对称于 x 轴）：合力沿西侧远离，
    # 应同时增大与两者的距离，而非只避最近邻、逼近次近邻。
    world = World(20, 20)
    a = Agent("a", "A", "tester", "plan", x=5.0, y=5.0)
    b = Agent("b", "B", "tester", "plan", x=7.0, y=6.0)
    c = Agent("c", "C", "tester", "plan", x=7.0, y=4.0)
    for ag in (a, b, c):
        world.add_entity(ag.agent_id, ag.x, ag.y)
    d0b = world.position("a").distance(world.position("b"))
    d0c = world.position("a").distance(world.position("c"))
    move_away(a, world, [a, b, c], step=1.5)
    d1b = world.position("a").distance(world.position("b"))
    d1c = world.position("a").distance(world.position("c"))
    assert d1b > d0b
    assert d1c > d0c


def test_speak_at_distance_3_stays_speak():
    # 距离 3.0（> 旧阈值 2.5、<= 新阈值 3.5）：放行，不转 move
    world, a, b = _two_agent_world(0.0, 0.0, 3.0, 0.0)
    out = apply_interaction_rules(Action(kind="speak", target="b", text="hi"), a, world, [a, b])
    assert out.kind == "speak"


def test_speak_at_distance_4_becomes_move():
    # 距离 4.0（> 新阈值 3.5）：仍转 move
    world, a, b = _two_agent_world(0.0, 0.0, 4.0, 0.0)
    out = apply_interaction_rules(Action(kind="speak", target="b", text="hi"), a, world, [a, b])
    assert out.kind == "move"
    assert out.target == "b"


def test_build_action_prompt_offers_move_away():
    world = World(20, 20)
    a = Agent("a", "A", "tester", "avoid people", x=5.0, y=5.0)
    world.add_entity(a.agent_id, a.x, a.y)
    prompt = build_action_prompt(a, ["I see b"], [])
    assert '{"action":"move_away"}' in prompt


def test_parse_action_move_away():
    a = parse_action('{"action":"move_away"}')
    assert a.kind == "move_away"


class ScriptedMoveAwayLLM:
    def chat(self, messages, **params):
        return LLMResponse(content='{"action":"move_away"}', model="mock", total_tokens=10)


def test_move_away_action_emits_agent_act(tmp_path):
    # LLM 自主选择 move_away 后被执行：emit agent.act kind=move_away
    world = World(20, 20)
    a = Agent("a", "A", "tester", "plan", x=5.0, y=5.0)
    b = Agent("b", "B", "tester", "plan", x=7.0, y=5.0)
    world.add_entity(a.agent_id, a.x, a.y)
    world.add_entity(b.agent_id, b.x, b.y)
    clock = Clock()
    clock.advance()
    path = str(tmp_path / "e.jsonl")
    events = []
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        bus.subscribe(events.append)
        world_tick_interactive([a, b], world, bus, ScriptedMoveAwayLLM(), clock)
    assert any(e.type == EventType.AGENT_ACT and e.payload.get("kind") == "move_away" for e in events)


# ---- 独立验证补充边界用例 ----

def test_move_away_symmetric_opposite_neighbors_cancel_no_crash():
    # 两侧对称邻居（东/西各一个，合力抵消）：不报错、仍移动，且回退避最近邻（列表中首个并列最近）
    world = World(20, 20)
    a = Agent("a", "A", "tester", "plan", x=5.0, y=5.0)
    b = Agent("b", "B", "tester", "plan", x=7.0, y=5.0)  # 东
    c = Agent("c", "C", "tester", "plan", x=3.0, y=5.0)  # 西
    for ag in (a, b, c):
        world.add_entity(ag.agent_id, ag.x, ag.y)
    d0b = world.position("a").distance(world.position("b"))
    move_away(a, world, [a, b, c], step=1.5)
    pos = world.position("a")
    assert (pos.x, pos.y) != (5.0, 5.0)                       # 仍会移动
    assert 0 <= pos.x < world.width and 0 <= pos.y < world.height
    assert pos.distance(world.position("b")) > d0b            # 合理兜底：至少远离所选最近邻


def test_speak_at_3_5_boundary_stays_speak():
    # 距离恰好 3.5（== SPEAK_DISTANCE）：<= 放行，保持 speak
    world, a, b = _two_agent_world(0.0, 0.0, 3.5, 0.0)
    out = apply_interaction_rules(Action(kind="speak", target="b", text="hi"), a, world, [a, b])
    assert out.kind == "speak"


def test_speak_at_3_6_becomes_move():
    # 距离 3.6（> SPEAK_DISTANCE）：转 move
    world, a, b = _two_agent_world(0.0, 0.0, 3.6, 0.0)
    out = apply_interaction_rules(Action(kind="speak", target="b", text="hi"), a, world, [a, b])
    assert out.kind == "move"
    assert out.target == "b"


def test_move_away_llm_output_executes_once_no_loop(tmp_path):
    # LLM 输出 move_away：phase2 直接执行一次，不再二次触发 avoid 覆盖导致死循环
    world = World(20, 20)
    a = Agent("a", "A", "tester", "avoid people", x=5.0, y=5.0)
    b = Agent("b", "B", "tester", "plan", x=7.0, y=5.0)
    world.add_entity(a.agent_id, a.x, a.y)
    world.add_entity(b.agent_id, b.x, b.y)
    clock = Clock()
    clock.advance()
    d0 = world.position("a").distance(world.position("b"))
    path = str(tmp_path / "e.jsonl")
    events = []
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        bus.subscribe(events.append)
        world_tick_interactive([a, b], world, bus, ScriptedMoveAwayLLM(), clock)
    assert world.position("a").distance(world.position("b")) > d0  # 确实远离
    act_away = [e for e in events if e.type == EventType.AGENT_ACT and e.payload.get("kind") == "move_away"]
    assert len(act_away) == 2  # a、b 各执行一次，无重复/死循环


def test_avoid_safety_net_overrides_move_toward_full_tick(tmp_path):
    # avoid 安全网：LLM 选 move toward 且邻居在 AVOID_RADIUS 内 → 覆盖为 move_away，实际远离
    world = World(20, 20)
    a = Agent("a", "A", "tester", "avoid people", x=5.0, y=5.0)
    b = Agent("b", "B", "tester", "plan", x=6.0, y=5.0)
    world.add_entity(a.agent_id, a.x, a.y)
    world.add_entity(b.agent_id, b.x, b.y)
    clock = Clock()
    clock.advance()
    d0 = world.position("a").distance(world.position("b"))
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = ScriptedLLM(['{"action":"move","target":"b"}', '{"action":"idle"}'])
        world_tick_interactive([a, b], world, bus, llm, clock)
    assert world.position("a").distance(world.position("b")) > d0  # 未走向 b，而是远离


# ---- 复测修复：speak 被门控时意图保留（反重复 + 观察痕迹） ----

def test_speak_gated_intent_preserved_in_recent_speech_and_decide_event(tmp_path):
    # speak→远目标被门控为 move：意图文本应记入 recent_speech（反重复生效），
    # 且 agent.decide 事件 payload 带 gated_from_speak=true 与 intent 原文。
    world = World(20, 20)
    a = Agent("a", "A", "tester", "plan", x=0.0, y=0.0)
    b = Agent("b", "B", "tester", "plan", x=10.0, y=0.0)
    world.add_entity(a.agent_id, a.x, a.y)
    world.add_entity(b.agent_id, b.x, b.y)
    clock = Clock()
    clock.advance()
    path = str(tmp_path / "e.jsonl")
    events = []
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        bus.subscribe(events.append)
        llm = ScriptedLLM([
            '{"action":"speak","target":"b","text":"The distance between us is 10."}',
            '{"action":"idle"}',
        ])
        world_tick_interactive([a, b], world, bus, llm, clock)
    assert "The distance between us is 10." in a.recent_speech
    decide = [e for e in events if e.type == EventType.AGENT_DECIDE and e.payload.get("action_kind") == "move"]
    assert decide
    assert decide[0].payload.get("gated_from_speak") is True
    assert decide[0].payload.get("intent") == "The distance between us is 10."


# ---- 独立验证：斥力场边界 + 门控意图边界 ----

def test_move_away_three_surrounding_neighbors_escapes_without_oscillation():
    # 三个邻居东/北/西环绕：平方反比合力应从「开口」的南方稳定逃离。
    # 断言多步后距最近邻居的距离整体增大且单调不减（不振荡回缩）。
    world = World(40, 40)
    a = Agent("a", "A", "tester", "plan", x=10.0, y=10.0)
    b = Agent("b", "B", "tester", "plan", x=12.0, y=10.0)   # 东
    c = Agent("c", "C", "tester", "plan", x=10.0, y=12.0)   # 北
    d = Agent("d", "D", "tester", "plan", x=8.0, y=10.0)    # 西
    for ag in (a, b, c, d):
        world.add_entity(ag.agent_id, ag.x, ag.y)
    others = [b, c, d]

    def min_dist():
        return min(world.position("a").distance(world.position(o.agent_id)) for o in others)

    min_dists = [min_dist()]
    for _ in range(6):
        move_away(a, world, [a, b, c, d], step=1.5)
        min_dists.append(min_dist())

    assert min_dists[-1] > min_dists[0]                       # 整体远离最近邻居
    assert all(nxt >= prev - 1e-9 for prev, nxt in zip(min_dists, min_dists[1:]))  # 无振荡回缩


def test_move_away_single_neighbor_moves_full_step_away():
    # 仅一个邻居：合力方向 = 远离该邻居的单位向量（与 1/d² 缩放无关），
    # 移动幅度恒为 step，不因距离近而放大、距离远而缩小。
    for dist in (1.0, 2.0, 2.9):
        world = World(20, 20)
        a = Agent("a", "A", "tester", "plan", x=5.0, y=5.0)
        b = Agent("b", "B", "tester", "plan", x=5.0 + dist, y=5.0)
        world.add_entity(a.agent_id, a.x, a.y)
        world.add_entity(b.agent_id, b.x, b.y)
        move_away(a, world, [a, b], step=1.5)
        pos = world.position("a")
        assert pos.distance(world.position("b")) == pytest.approx(dist + 1.5, abs=1e-9)  # 恰远离一个 step
        assert pos.y == 5.0  # 无横向分量
        assert pos.x < 5.0   # 向西远离


def test_gated_speak_recent_speech_capped_at_ten(tmp_path):
    # speak 反复被门控为 move：意图仍入 recent_speech，且最多保留 10 条（最旧被挤出，F3 扩大窗口）。
    world = World(60, 60)
    a = Agent("a", "A", "tester", "plan", x=0.0, y=0.0)
    b = Agent("b", "B", "tester", "plan", x=50.0, y=0.0)
    world.add_entity(a.agent_id, a.x, a.y)
    world.add_entity(b.agent_id, b.x, b.y)
    clock = Clock()
    texts = ["speak-%02d" % i for i in range(12)]
    a_replies = ['{"action":"speak","target":"b","text":"%s"}' % t for t in texts]
    b_replies = ['{"action":"idle"}'] * 12  # b 每 tick 空闲
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        # 并发 decide 下按 prompt 内容路由（ScriptedLLM 的顺序取号在 ThreadPoolExecutor 中会错位）
        llm = PromptRoutedLLM(a_replies, b_replies)
        for _ in range(12):
            clock.advance()
            world_tick_interactive([a, b], world, bus, llm, clock)
    assert len(a.recent_speech) == 10
    assert a.recent_speech == texts[2:]  # 最旧的 2 条被挤出


def test_avoid_override_move_does_not_add_recent_speech(tmp_path):
    # 非 speak 动作（move）被 avoid 覆盖为 move_away：不得误加 recent_speech，
    # 且 decide 事件不带 gated_from_speak 标记。
    world = World(20, 20)
    a = Agent("a", "A", "tester", "avoid people", x=5.0, y=5.0)
    b = Agent("b", "B", "tester", "plan", x=6.0, y=5.0)
    world.add_entity(a.agent_id, a.x, a.y)
    world.add_entity(b.agent_id, b.x, b.y)
    clock = Clock()
    clock.advance()
    path = str(tmp_path / "e.jsonl")
    events = []
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        bus.subscribe(events.append)
        llm = ScriptedLLM(['{"action":"move","target":"b"}', '{"action":"idle"}'])
        world_tick_interactive([a, b], world, bus, llm, clock)
    assert a.recent_speech == []
    decide_away = [e for e in events if e.type == EventType.AGENT_DECIDE and e.payload.get("action_kind") == "move_away"]
    assert decide_away
    assert all("gated_from_speak" not in e.payload for e in decide_away)


def test_avoid_override_idle_does_not_add_recent_speech(tmp_path):
    # 非 speak 动作（idle）被 avoid 覆盖为 move_away：同样不得误加 recent_speech。
    world = World(20, 20)
    a = Agent("a", "A", "tester", "avoid people", x=5.0, y=5.0)
    b = Agent("b", "B", "tester", "plan", x=6.0, y=5.0)
    world.add_entity(a.agent_id, a.x, a.y)
    world.add_entity(b.agent_id, b.x, b.y)
    clock = Clock()
    clock.advance()
    path = str(tmp_path / "e.jsonl")
    with JsonlWriter(path) as w:
        bus = EventBus(w)
        llm = ScriptedLLM(['{"action":"idle"}', '{"action":"idle"}'])
        world_tick_interactive([a, b], world, bus, llm, clock)
    assert a.recent_speech == []


def test_move_away_symmetric_opposite_neighbors_stable_no_oscillation():
    # 两侧对称邻居（东/西各一个，合力精确抵消）：沿最大角度间隙（垂直方向）逃离，
    # 最近邻居距离单调不减，多步后整体远离、不再在两点间往返振荡。
    world = World(40, 40)
    a = Agent("a", "A", "tester", "plan", x=10.0, y=10.0)
    b = Agent("b", "B", "tester", "plan", x=12.0, y=10.0)  # 东
    c = Agent("c", "C", "tester", "plan", x=8.0, y=10.0)   # 西
    for ag in (a, b, c):
        world.add_entity(ag.agent_id, ag.x, ag.y)
    min_dists = [min(world.position("a").distance(world.position(o.agent_id)) for o in (b, c))]
    for _ in range(6):
        move_away(a, world, [a, b, c], step=1.5)
        min_dists.append(min(world.position("a").distance(world.position(o.agent_id)) for o in (b, c)))
    assert all(nxt >= prev - 1e-9 for prev, nxt in zip(min_dists, min_dists[1:]))
    assert min_dists[-1] > min_dists[0]


# ---- 复测 HIGH #1：AVOID_RADIUS 与感知半径一致 -------

def test_move_away_two_chasers_2_and_3_5_escape_gap():
    # 两追兵在 2.0 与 3.5（都在新 AVOID_RADIUS=5.0 感知半径内）：斥力场聚合两者，
    # 沿缺口（-x）远离，到两者距离都增大，不再只躲最近邻、撞向次近邻。
    world = World(20, 20)
    a = Agent("a", "A", "tester", "plan", x=5.0, y=5.0)
    b = Agent("b", "B", "tester", "plan", x=7.0, y=5.0)   # 距离 2.0
    c = Agent("c", "C", "tester", "plan", x=8.5, y=5.0)   # 距离 3.5
    for ag in (a, b, c):
        world.add_entity(ag.agent_id, ag.x, ag.y)
    d0b = world.position("a").distance(world.position("b"))
    d0c = world.position("a").distance(world.position("c"))
    assert AVOID_RADIUS == 5.0
    move_away(a, world, [a, b, c], step=1.5)
    d1b = world.position("a").distance(world.position("b"))
    d1c = world.position("a").distance(world.position("c"))
    assert d1b > d0b
    assert d1c > d0c


def test_move_away_at_perceive_boundary_has_nonzero_displacement():
    # 追兵恰在 5.0（感知边界）：新 AVOID_RADIUS=5.0 含边界，move_away 应有非零位移，
    # 不再因「无邻居在 3.0 内」而零位移。
    world = World(20, 20)
    a = Agent("a", "A", "tester", "plan", x=5.0, y=5.0)
    b = Agent("b", "B", "tester", "plan", x=10.0, y=5.0)  # 距离恰好 5.0
    world.add_entity(a.agent_id, a.x, a.y)
    world.add_entity(b.agent_id, b.x, b.y)
    x0, y0 = a.x, a.y
    move_away(a, world, [a, b], step=1.5)
    pos = world.position("a")
    assert (pos.x, pos.y) != (x0, y0)
    assert pos.distance(world.position("b")) > 5.0


def test_avoid_radius_is_single_source_with_perceive_radius():
    # AVOID_RADIUS 必须与 PERCEIVE_RADIUS 同源（interaction.py 中 AVOID_RADIUS = PERCEIVE_RADIUS），
    # 改一处另一处自动同步，而非两个独立硬编码 5.0。
    from engine.agents.agent import PERCEIVE_RADIUS
    assert AVOID_RADIUS == PERCEIVE_RADIUS == 5.0


def test_move_away_uneven_surround_escapes_gap_monotonically():
    # 三追兵环绕但距离不均（东 d=1、西 d=2、北 d=4，缺口朝 -y）：
    # 按验收标准「多步距最近邻居单调不减」，应稳定沿缺口逃离。
    # 实际现象：step1 最近邻居距离由 1.0 掉到 ~0.52（被最近邻居的强斥力推向次近邻）。
    world = World(40, 40)
    a = Agent("a", "A", "tester", "plan", x=10.0, y=10.0)
    b = Agent("b", "B", "tester", "plan", x=11.0, y=10.0)  # 东 d=1
    c = Agent("c", "C", "tester", "plan", x=8.0, y=10.0)   # 西 d=2
    d = Agent("d", "D", "tester", "plan", x=10.0, y=14.0)  # 北 d=4
    for ag in (a, b, c, d):
        world.add_entity(ag.agent_id, ag.x, ag.y)
    others = [b, c, d]

    def min_dist():
        return min(world.position("a").distance(world.position(o.agent_id)) for o in others)

    min_dists = [min_dist()]
    for _ in range(6):
        move_away(a, world, [a, b, c, d], step=1.5)
        min_dists.append(min_dist())

    assert all(nxt >= prev - 1e-9 for prev, nxt in zip(min_dists, min_dists[1:]))
    assert min_dists[-1] > min_dists[0]
