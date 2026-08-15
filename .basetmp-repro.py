
from engine.agents.demo import build_demo_world
from engine.agents.interaction import world_tick_interactive
from engine.core.clock import Clock
from engine.core.event_bus import EventBus
from engine.core.jsonl_writer import JsonlWriter
from engine.llm.client import LLMResponse

class ScriptedLLM:
    def __init__(self, replies):
        self.replies = list(replies); self.i = 0
    def chat(self, messages, **params):
        r = self.replies[self.i % len(self.replies)]; self.i += 1
        return LLMResponse(content=r, model='mock', total_tokens=10)

world, agents = build_demo_world(2)
agents[1].plan = 'relax'
clock = Clock()
clock.advance()
llm = ScriptedLLM(['{"action":"speak","text":"hi bob"}', '{"action":"idle"}'])
import tempfile, os
path = os.path.join(tempfile.mkdtemp(), 'e.jsonl')
with JsonlWriter(path) as w:
    bus = EventBus(w)
    world_tick_interactive(agents, world, bus, llm, clock)
print('lucky pos:', agents[0].x, agents[0].y)
print('lucky heard:', agents[0].heard)
print('bob heard:', agents[1].heard)
print('bob pos:', agents[1].x, agents[1].y)
from engine.core.replay import iter_events
for e in iter_events(path):
    print(e.type, e.agent_id, e.payload.get('kind') or e.payload.get('action_kind') or e.payload.get('text'))
