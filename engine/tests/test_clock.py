from engine.core.clock import Clock


def test_tick_advances():
    c = Clock(tick_duration=1.0)
    c.step(3)
    assert c.tick == 3
    assert c.game_seconds == 3.0


def test_pause_noop():
    c = Clock()
    c.pause()
    c.step(5)
    assert c.tick == 0
    c.resume()
    c.step(2)
    assert c.tick == 2


def test_seek_by_tick():
    c = Clock(tick_duration=60.0)
    c.seek(tick=100)
    assert c.tick == 100
    assert c.game_seconds == 6000.0


def test_seek_by_game_seconds():
    c = Clock(tick_duration=1.0)
    c.seek(game_seconds=119700.0)
    assert c.tick == 119700
    assert c.ts_game == "Day 2 09:15:00"


def test_ts_game_format():
    c = Clock()
    c.seek(game_seconds=0.0)
    assert c.ts_game == "Day 1 00:00:00"


def test_speed_validation():
    c = Clock()
    try:
        c.set_speed(0)
        assert False, "should raise"
    except ValueError:
        pass
