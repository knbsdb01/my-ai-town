from engine.memory.memory import Memory, MemoryStream, lexical_relevance


def test_lexical_relevance_identical():
    assert abs(lexical_relevance("hello world", "hello world") - 1.0) < 1e-9


def test_lexical_relevance_disjoint_zero():
    assert lexical_relevance("abc", "xyz") == 0.0


def test_retrieve_ranks_relevant_higher():
    ms = MemoryStream()
    ms.add(Memory("isabella likes cheese", 0, 0, importance=5.0))
    ms.add(Memory("bob gardens trees", 0, 0, importance=5.0))
    ms.add(Memory("stella tricks people", 0, 0, importance=5.0))
    top = ms.retrieve("who likes cheese?", k=1, current_tick=10)
    assert "cheese" in top[0].memory.description


def test_scores_within_0_1():
    ms = MemoryStream()
    ms.add(Memory("a", 0, 0, importance=5.0))
    ms.add(Memory("b", 1, 1, importance=7.0))
    scored = ms.retrieve("query", k=3, current_tick=5)
    for s in scored:
        assert 0.0 <= s.recency <= 1.0
        assert 0.0 <= s.importance <= 1.0
        assert 0.0 <= s.relevance <= 1.0
        assert 0.0 <= s.total <= 1.0


def test_retrieve_updates_last_access():
    ms = MemoryStream()
    m = Memory("x", 0, 0, importance=5.0)
    ms.add(m)
    ms.retrieve("query", k=3, current_tick=42)
    assert m.last_access_tick == 42


def test_importance_affects_ranking():
    ms = MemoryStream()
    ms.add(Memory("topic", 0, 0, importance=9.0))
    ms.add(Memory("unrelated", 0, 0, importance=1.0))
    top = ms.retrieve("topic", k=1, current_tick=0)
    assert "topic" in top[0].memory.description
