"""情绪系统（七情/PAD）测试：L0 确定性、冲击源、七情投射、事件发射、Bower 记忆一致性。"""
from __future__ import annotations

from engine.agents.agent import Agent
from engine.agents.emotions import (
    Emotions,
    EmotionShock,
    emotion_label,
    pad_to_emotion,
)
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.jsonl_writer import JsonlWriter
from engine.core.replay import iter_events
from engine.memory.memory import Memory


def _agent() -> Agent:
    return Agent(agent_id="x", name="测试", identity="背景", plan="", x=1.0, y=1.0)


class TestShockAndRegression:
    def test_shock_applies(self):
        e = Emotions()
        s = e.apply_shock(EmotionShock(-0.8, 0.9, 0.5, "怒", "insult"))
        assert s.valence == -0.8 and s.arousal == 0.9 and s.dominance == 0.5

    def test_shock_clamps_to_bounds(self):
        e = Emotions(valence=0.9, arousal=0.9, dominance=0.9)
        s = e.apply_shock(EmotionShock(0.5, 0.5, 0.5, "喜", "praise"))
        assert s.valence == 1.0 and s.arousal == 1.0 and s.dominance == 1.0
        e2 = Emotions(valence=-0.9)
        s2 = e2.apply_shock(EmotionShock(-0.5, 0.0, 0.0, "悲", "loss"))
        assert s2.valence == -1.0

    def test_regression_decays_to_baseline(self):
        a = _agent()
        a.emotions = Emotions(valence=1.0, arousal=1.0, dominance=1.0)
        for _ in range(60):
            a.tick_regression(rate=0.95)
        assert abs(a.emotions.valence) < 0.1
        assert abs(a.emotions.arousal) < 0.1
        assert abs(a.emotions.dominance) < 0.1

    def test_regression_is_deterministic(self):
        a1, a2 = _agent(), _agent()
        a1.emotions = a2.emotions = Emotions(0.7, -0.4, 0.2)
        for _ in range(20):
            a1.tick_regression(0.95)
            a2.tick_regression(0.95)
        assert a1.emotions == a2.emotions


class TestPadToEmotion:
    def test_joy(self):
        assert pad_to_emotion(0.7, 0.6, 0.3) == "喜"
    def test_anger(self):
        assert pad_to_emotion(-0.7, 0.7, 0.7) == "怒"
    def test_sadness(self):
        assert pad_to_emotion(-0.6, -0.5, -0.3) == "悲"
    def test_fear(self):
        assert pad_to_emotion(-0.6, 0.7, -0.5) == "恐"
    def test_surprise(self):
        assert pad_to_emotion(0.0, 0.9, -0.2) == "惊"
    def test_thought(self):
        # 思=认知向：低 valence + 低唤醒 + 高支配（pad_to_emotion 的 思 规则需 valence<0）
        assert pad_to_emotion(-0.1, 0.0, 0.7) == "思"
    def test_worry(self):
        assert pad_to_emotion(-0.5, -0.1, -0.2) == "忧"
    def test_emotion_label_high_arousal_override(self):
        assert emotion_label(0.0, 0.9, 0.0) == "惊"


class TestEmotionChangeEvent:
    def test_apply_shocks_emits_event(self, tmp_path):
        writer = JsonlWriter(str(tmp_path / "e.jsonl"))
        bus = EventBus(writer)
        a = _agent()
        a.apply_shocks([EmotionShock(-0.5, 0.6, 0.1, "怒", "insult-human")], current_tick=7, bus=bus)
        writer.close()
        evs = [e for e in iter_events(str(tmp_path / "e.jsonl")) if e.type == EventType.EMOTION_CHANGE]
        assert len(evs) == 1
        p = evs[0].payload
        assert p["agent_id"] == "x"
        assert p["delta_v"] == -0.5 and p["delta_a"] == 0.6 and p["delta_d"] == 0.1
        assert p["source"] == "insult-human"
        assert p["label"] in ("喜", "怒", "忧", "思", "悲", "恐", "惊")
        assert evs[0].tick == 7

    def test_apply_shocks_updates_state(self):
        a = _agent()
        a.apply_shocks([EmotionShock(-0.5, 0.6, 0.1, "怒", "insult")], current_tick=1)
        assert a.emotions.valence == -0.5 and a.emotions.arousal == 0.6 and a.emotions.dominance == 0.1


class TestMoodCongruentMemory:
    def _seed(self, a, desc, tick=0):
        a.memory.add(Memory(description=desc, created_tick=tick, last_access_tick=tick, importance=5.0))

    def test_negative_mood_boosts_negative_memory(self):
        # 用与两条记忆都不相关的中性 query（relevance 均 0），让情绪加权成为唯一区分度。
        # Bower：负面情绪时，负面记忆应排在正面记忆之前。
        a = _agent()
        self._seed(a, "今天天气不错很开心")
        self._seed(a, "那次失败很痛苦")
        a.emotions = Emotions(valence=-0.6, arousal=0.5, dominance=0.0)
        scored = a.retrieve("zzz 无关词", k=2, current_tick=1)
        neg = next(s for s in scored if "痛苦" in s.memory.description)
        pos = next(s for s in scored if "开心" in s.memory.description)
        assert neg.total > pos.total

    def test_below_threshold_no_boost(self):
        # |valence| < 0.4 阈值以下：情绪不加权，得分与零情绪完全一致
        def _totals(v):
            a = _agent()
            self._seed(a, "今天天气不错很开心")
            self._seed(a, "那次失败很痛苦")
            a.emotions = Emotions(valence=v, arousal=0.1, dominance=0.0)
            scored = a.retrieve("心情", k=2, current_tick=1)
            return {s.memory.description: s.total for s in scored}
        assert _totals(0.2) == _totals(0.0)
