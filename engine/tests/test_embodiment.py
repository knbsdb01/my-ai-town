from engine.agents.demo import build_demo_world
from engine.agents.embodiment import AIEmbodiment, ExternalInput, Player
from engine.commands.commands import CommandHandler
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.event_types import EventType
from engine.core.jsonl_writer import JsonlWriter
from engine.core.replay import iter_events
from engine.town import Town


def test_player_and_ai_share_external_input(tmp_path):
    path = str(tmp_path / "e.jsonl")
    world, agents = build_demo_world(2)
    town = Town(world=world, clock=Clock())
    for a in agents:
        town.add_agent(a)
    writer = JsonlWriter(path)
    bus = EventBus(writer)
    cmds = CommandHandler(town, bus)

    player = Player("human", "human1", ExternalInput("human1", "player", cmds.handle))
    ai = AIEmbodiment("AI小镇游者", "ai1", ExternalInput("ai1", "ai", cmds.handle))
    player.speak("hello")
    ai.speak("hello from AI")
    writer.close()

    types = [e.type for e in iter_events(path) if e.type.startswith(("player", "ai"))]
    assert EventType.PLAYER_SPEAK in types
    assert EventType.AI_SPEAK in types
