import type { AgentState } from '../api'

interface AgentListProps {
  agents: AgentState[]
  selectedAgentId: string | null
  onSelectAgent: (id: string) => void
}

export function AgentList({ agents, selectedAgentId, onSelectAgent }: AgentListProps) {
  return (
    <aside className="agent-list">
      <h2>居民（{agents.length}）</h2>
      <ul>
        {agents.map((agent) => (
          <li
            key={agent.id}
            className={agent.id === selectedAgentId ? 'agent selected' : 'agent'}
            onClick={() => onSelectAgent(agent.id)}
          >
            <div className="agent-head">
              <span className="agent-name">{agent.name}</span>
              <span className="agent-coord">
                ({agent.x.toFixed(1)}, {agent.y.toFixed(1)})
              </span>
            </div>
            <div className="agent-plan" title={agent.plan}>
              {agent.plan}
            </div>
            <div className="agent-meta">记忆 {agent.memory_count}</div>
          </li>
        ))}
      </ul>
    </aside>
  )
}
