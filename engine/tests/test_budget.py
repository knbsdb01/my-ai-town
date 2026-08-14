from engine.llm.budget import TokenBudget


def test_tick_limit():
    b = TokenBudget(tick_limit=100)
    assert b.can_call()
    b.record(60)
    assert b.can_call()
    b.record(50)
    assert b.exhausted


def test_total_limit():
    b = TokenBudget(total_limit=50)
    b.record(30)
    assert b.can_call()
    b.record(30)
    assert b.exhausted


def test_reset_tick_keeps_total():
    b = TokenBudget(tick_limit=10)
    b.record(10)
    assert b.exhausted
    b.reset_tick()
    assert b.can_call()
    assert b.total_used == 10
