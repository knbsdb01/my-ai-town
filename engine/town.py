"""Town：模拟容器 = World + Clock + agents + facts + llm_override（神视角操作对象）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from engine.agents.agent import Agent
from engine.core.clock import Clock
from engine.core.world import World


@dataclass
class Town:
    world: World
    clock: Clock
    agents: dict[str, Agent] = field(default_factory=dict)
    facts: dict[str, Any] = field(default_factory=dict)
    llm_override: Any = None  # 非 None 时 runner 应据此切换 LLM

    def add_agent(self, agent: Agent) -> None:
        self.agents[agent.agent_id] = agent
        if not self.world.contains(agent.agent_id):
            self.world.add_entity(agent.agent_id, agent.x, agent.y)

    def remove_agent(self, agent_id: str) -> None:
        self.agents.pop(agent_id, None)
        try:
            self.world.remove_entity(agent_id)
        except KeyError:
            pass

    def agent_list(self) -> list[Agent]:
        return list(self.agents.values())

    def to_dict(self) -> dict[str, Any]:
        return {
            "tick": self.clock.tick,
            "game_seconds": self.clock.game_seconds,
            "facts": dict(self.facts),
            "llm_override": self.llm_override,
            "agents": {
                aid: {
                    "name": a.name,
                    "identity": a.identity,
                    "language": a.language,
                    "plan": a.plan,
                    "x": a.x,
                    "y": a.y,
                    "memory_count": len(a.memory.memories),
                    "directive": a.directive,
                }
                for aid, a in self.agents.items()
            },
        }
