"""生命周期（生老病死）测试：日历层、生命阶段、Gompertz 衰减、日结算、死亡、丧亲冲击、确定性。

注：与 test_lifecycle.py（生活行为调度：吃饭/工作/发言冷却）是不同概念——本文件测
生老病死（Body/年龄/健康/死亡/丧亲）。
"""
from __future__ import annotations

from engine.agents.agent import Agent
from engine.agents.body import (
    Body,
    check_death,
    health_decay_per_year,
    life_stage_of,
    settle_body_daily,
)
from engine.agents.lifecycle import settle_lifecycle_daily
from engine.agents.relations import bump_affinity, ensure_relation
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.jsonl_writer import JsonlWriter
from engine.core.replay import iter_events


def _agent(aid="x", age=25.0) -> Agent:
    a = Agent(agent_id=aid, name="测试"+aid, identity="背景", plan="", x=1.0, y=1.0)
    a.body.age = age
    return a


class TestCalendar:
    def test_game_days(self):
        c = Clock(tick_duration=300)
        c.seek(game_seconds=86400 * 5)
        assert c.game_days == 5

    def test_year_month_season(self):
        c = Clock(tick_duration=300, days_per_year=36)
        c.seek(game_seconds=86400 * 40)
        assert c.year == 2 and 1 <= c.month <= 12 and c.season in ("春", "夏", "秋", "冬")

    def test_days_per_year_custom(self):
        c = Clock(tick_duration=300, days_per_year=12)
        c.seek(game_seconds=86400 * 12)
        assert c.year == 2


class TestLifeStage:
    def test_stages(self):
        assert life_stage_of(1) == "infant"
        assert life_stage_of(5) == "child"
        assert life_stage_of(20) == "youth"
        assert life_stage_of(45) == "adult"
        assert life_stage_of(70) == "elderly"


class TestHealthDecay:
    def test_gompertz_elderly_decays_faster(self):
        assert health_decay_per_year(70) > health_decay_per_year(25)

    def test_daily_settle_deterministic(self):
        b1, b2 = Body(age=60), Body(age=60)
        d1 = settle_body_daily(b1, nutrition=0.8)
        d2 = settle_body_daily(b2, nutrition=0.8)
        assert d1 == d2 and b1.health == b2.health

    def test_poor_nutrition_faster_decay(self):
        b_good, b_poor = Body(age=60), Body(age=60)
        settle_body_daily(b_good, nutrition=1.0)
        settle_body_daily(b_poor, nutrition=0.0)
        assert b_poor.health < b_good.health


class TestDeath:
    def test_health_zero_death(self):
        b = Body(age=80, health=0.0)
        assert check_death(b) is True and b.alive is False

    def test_alive_no_death(self):
        b = Body(age=30, health=80.0)
        assert check_death(b) is False and b.alive is True


class TestLifecycleDaily:
    def _bus(self, tmp_path):
        w = JsonlWriter(str(tmp_path / "e.jsonl"))
        return EventBus(w), w

    def test_age_grows_daily(self, tmp_path):
        bus, w = self._bus(tmp_path)
        a = _agent(age=25.0)
        c = Clock(tick_duration=300)
        c.seek(game_seconds=86400)
        settle_lifecycle_daily([a], bus, c, days_per_year=36)
        w.close()
        assert abs(a.body.age - (25.0 + 1/36)) < 1e-6

    def test_stage_change_event(self, tmp_path):
        bus, w = self._bus(tmp_path)
        a = _agent(age=29.99)
        c = Clock(tick_duration=300)
        c.seek(game_seconds=86400)
        settle_lifecycle_daily([a], bus, c, days_per_year=36)
        w.close()
        evs = [e for e in iter_events(str(tmp_path / "e.jsonl")) if e.type == EventType.LIFECYCLE_STAGE_CHANGE]
        assert len(evs) == 1
        assert evs[0].payload["from_stage"] == "youth" and evs[0].payload["to_stage"] == "adult"

    def test_death_event_and_bereavement(self, tmp_path):
        bus, w = self._bus(tmp_path)
        dying = _agent("dying", age=80)
        dying.body.health = 0.0
        friend = _agent("friend", age=30)
        ensure_relation(friend, "dying", 0)
        bump_affinity(friend, "dying", 80.0, 0)
        c = Clock(tick_duration=300)
        c.seek(game_seconds=86400)
        settle_lifecycle_daily([dying, friend], bus, c, days_per_year=36)
        w.close()
        assert dying.body.alive is False
        evs = [e for e in iter_events(str(tmp_path / "e.jsonl"))]
        death = [e for e in evs if e.type == EventType.LIFECYCLE_DEATH]
        assert len(death) == 1 and death[0].agent_id == "dying"
        assert friend.emotions.valence < 0
        emo = [e for e in evs if e.type == EventType.EMOTION_CHANGE and e.payload.get("source", "").startswith("bereavement")]
        assert len(emo) == 1

    def test_dead_agent_skipped(self, tmp_path):
        bus, w = self._bus(tmp_path)
        a = _agent(age=25)
        a.body.alive = False
        c = Clock(tick_duration=300)
        c.seek(game_seconds=86400)
        age_before = a.body.age
        settle_lifecycle_daily([a], bus, c, days_per_year=36)
        w.close()
        assert a.body.age == age_before

    def test_determinism(self, tmp_path):
        def run():
            w = JsonlWriter(str(tmp_path / "e.jsonl"))
            bus = EventBus(w)
            a = _agent(age=60)
            c = Clock(tick_duration=300)
            c.seek(game_seconds=86400)
            for _ in range(5):
                settle_lifecycle_daily([a], bus, c, days_per_year=36)
                c.seek(game_seconds=c.game_seconds + 86400)
            w.close()
            return a.body.age, a.body.health
        assert run() == run()
