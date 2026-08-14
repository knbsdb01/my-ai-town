from engine.core.event import Event, SCHEMA_VERSION


def test_event_roundtrip():
    e = Event(
        type="world.tick",
        tick=5,
        game_seconds=10.0,
        ts_game="Day 1 00:00:10",
        agent_id="isabella",
        correlation_id="abc",
        payload={"x": 1},
    )
    e2 = Event.from_dict(e.to_dict())
    assert e2.type == "world.tick"
    assert e2.tick == 5
    assert e2.game_seconds == 10.0
    assert e2.agent_id == "isabella"
    assert e2.correlation_id == "abc"
    assert e2.payload == {"x": 1}


def test_schema_version_present():
    d = Event(type="world.tick").to_dict()
    assert d["schema_version"] == SCHEMA_VERSION


def test_reject_unknown_schema_version():
    d = Event(type="world.tick").to_dict()
    d["schema_version"] = 999
    try:
        Event.from_dict(d)
        assert False, "should raise"
    except ValueError:
        pass


def test_unknown_fields_ignored():
    d = Event(type="world.tick").to_dict()
    d["extra_field"] = 123
    e = Event.from_dict(d)
    assert e.type == "world.tick"
