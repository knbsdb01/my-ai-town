from engine.agents.demo import build_demo_world
from engine.commands.commands import CommandHandler
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.jsonl_writer import JsonlWriter
from engine.core.replay import iter_events
from engine.town import Town


def _setup(tmp_path):
    path = str(tmp_path / "e.jsonl")
    world, agents = build_demo_world(3)
    clock = Clock()
    town = Town(world=world, clock=clock)
    for a in agents:
        town.add_agent(a)
    writer = JsonlWriter(path)
    bus = EventBus(writer)
    cmds = CommandHandler(town, bus)
    return town, bus, cmds, agents, path, writer


def test_command_emits_user_command(tmp_path):
    town, bus, cmds, agents, path, writer = _setup(tmp_path)
    cmds.handle("set_world_state", {"key": "weather", "value": "sunny"})
    writer.close()
    types = [e.type for e in iter_events(path)]
    assert EventType.USER_COMMAND in types
    assert EventType.WORLD_STATE_CHANGE in types
    assert town.facts["weather"] == "sunny"


def test_idempotency_skips_duplicate(tmp_path):
    town, bus, cmds, agents, path, writer = _setup(tmp_path)
    cmds.handle("set_world_state", {"key": "a", "value": 1}, idempotency_key="k1")
    cmds.handle("set_world_state", {"key": "a", "value": 2}, idempotency_key="k1")
    writer.close()
    assert town.facts["a"] == 1
    dup = [e for e in iter_events(path) if e.type == EventType.USER_COMMAND and e.payload.get("duplicate")]
    assert len(dup) == 1


def test_direct_agent_sets_directive(tmp_path):
    town, bus, cmds, agents, path, writer = _setup(tmp_path)
    cmds.handle("direct_agent", {"agent_id": agents[0].agent_id, "action": "go to fountain"})
    assert agents[0].directive == "go to fountain"
    writer.close()


def test_spawn_and_remove(tmp_path):
    town, bus, cmds, agents, path, writer = _setup(tmp_path)
    n0 = len(town.agents)
    cmds.handle("spawn_agent", {"agent_id": "g", "name": "Guest", "identity": "", "plan": "", "x": 5.0, "y": 5.0})
    assert len(town.agents) == n0 + 1
    cmds.handle("remove_agent", {"agent_id": "g"})
    assert len(town.agents) == n0
    writer.close()


def test_submit_report(tmp_path):
    town, bus, cmds, agents, path, writer = _setup(tmp_path)
    cmds.handle("submit_report", {"report": {"verdict": "ok"}})
    writer.close()
    reports = [e for e in iter_events(path) if e.type == EventType.PLAYTESTER_REPORT]
    assert len(reports) == 1
    assert reports[0].payload["report"]["verdict"] == "ok"


def test_set_clock_seek(tmp_path):
    town, bus, cmds, agents, path, writer = _setup(tmp_path)
    cmds.handle("set_clock", {"action": "seek", "game_seconds": 3600.0})
    assert town.clock.game_seconds == 3600.0
    writer.close()
