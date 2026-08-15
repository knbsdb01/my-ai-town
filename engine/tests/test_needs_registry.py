"""需求系统（六欲/马斯洛）测试：注册表数据驱动、紧迫度、效用选择器、动机文本、情绪联动、确定性。"""
from __future__ import annotations

from engine.agents.agent import Agent
from engine.agents.needs import (
    NEED_REGISTRY,
    Needs,
    apply_passive_decay,
    critical_emotion_shocks,
    most_urgent,
    motivation_text,
    urgency,
)
from engine.core.clock import Clock


def _agent() -> Agent:
    return Agent(agent_id="x", name="测试", identity="背景", plan="", x=1.0, y=1.0)


class TestRegistry:
    def test_registry_has_maslow_five_tiers(self):
        tiers = {n.tier for n in NEED_REGISTRY.values()}
        assert tiers == {1, 2, 3, 4, 5}

    def test_new_need_no_code_change(self):
        # 数据驱动：social/esteem/meaning 已在注册表，Needs 容器自动带默认值
        n = Needs()
        assert n.get("social") == 50.0
        assert n.get("esteem") == 50.0
        assert n.get("meaning") == 50.0

    def test_backward_compat_core_fields(self):
        n = Needs(energy=42.0, satiety=28.0, stress=71.0)
        assert n.energy == 42.0 and n.satiety == 28.0 and n.stress == 71.0
        assert n.get("energy") == 42.0
        n.set("energy", 60.0)
        assert n.energy == 60.0

    def test_all_values_covers_registry(self):
        n = Needs()
        vals = n.all_values()
        assert set(vals.keys()) == set(NEED_REGISTRY.keys())


class TestUrgency:
    def test_positive_need_low_value_urgent(self):
        n = Needs(satiety=5.0)  # 远低于 critical 20
        assert urgency(n, "satiety") > 0.5

    def test_positive_need_satisfied_no_urgency(self):
        n = Needs(satiety=80.0)
        assert urgency(n, "satiety") == 0.0

    def test_inverse_need_high_value_urgent(self):
        n = Needs(stress=90.0)  # 压力反向，越高越紧迫（critical 70）
        assert urgency(n, "stress") > 0.0

    def test_inverse_need_low_value_no_urgency(self):
        n = Needs(stress=10.0)
        assert urgency(n, "stress") == 0.0


class TestMostUrgent:
    def test_picks_most_urgent_tier12(self):
        n = Needs(energy=10.0, satiety=80.0, stress=0.0)
        # energy 最紧迫（远低于 critical）
        assert most_urgent(n, (1, 2)) == "energy"

    def test_none_when_all_satisfied(self):
        n = Needs(energy=90.0, satiety=90.0, stress=0.0)
        assert most_urgent(n, (1, 2)) is None

    def test_excludes_higher_tiers(self):
        n = Needs(energy=90.0, satiety=90.0, stress=0.0)
        n.set("social", 5.0)  # tier3 极低，但 most_urgent 只看 tier1-2
        assert most_urgent(n, (1, 2)) is None


class TestMotivationText:
    def test_social_urgency_produces_text(self):
        n = Needs()
        n.set("social", 5.0)
        assert "孤独" in motivation_text(n)

    def test_no_urgency_empty_text(self):
        n = Needs()  # 全部 50，tier3-5 不紧迫
        assert motivation_text(n) == ""


class TestEmotionLinkage:
    def test_critical_need_produces_shock(self):
        n = Needs(satiety=5.0)  # tier1 critical
        shocks = critical_emotion_shocks(n)
        assert len(shocks) >= 1
        assert all(s.delta_v < 0 for s in shocks)  # valence 下降

    def test_satisfied_no_shock(self):
        n = Needs(energy=90.0, satiety=90.0, stress=0.0)
        assert critical_emotion_shocks(n) == []


class TestDecayDeterminism:
    def test_decay_deterministic(self):
        a1, a2 = _agent(), _agent()
        c = Clock(tick_duration=300)
        for _ in range(10):
            c.advance()
            apply_passive_decay(a1, c)
        c2 = Clock(tick_duration=300)
        for _ in range(10):
            c2.advance()
            apply_passive_decay(a2, c2)
        assert a1.needs.all_values() == a2.needs.all_values()

    def test_extended_needs_decay(self):
        a = _agent()
        c = Clock(tick_duration=300)
        before = a.needs.get("social")
        for _ in range(round(3600/300)):  # 1 游戏小时
            c.advance()
            apply_passive_decay(a, c)
        assert a.needs.get("social") < before  # social 按 decay_per_hour=1 衰减
