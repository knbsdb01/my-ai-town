import type { AgentState } from '../api'
import type { Selected } from '../App'
import { bodyColorFor } from '../render/colors'

interface AgentListProps {
  agents: AgentState[]
  selected: Selected | null
  onSelectAgent: (id: string) => void
}

export function AgentList({ agents, selected, onSelectAgent }: AgentListProps) {
  return (
    <section className="agent-list">
      <h2>
        <span>居民</span>
        <span style={{ color: 'var(--muted)', fontWeight: 400 }}>{agents.length} 人</span>
      </h2>
      <ul>
        {agents.map((agent) => (
          <li
            key={agent.id}
            className={selected?.kind === 'agent' && agent.id === selected.id ? 'agent selected' : 'agent'}
            onClick={() => onSelectAgent(agent.id)}
          >
            <div className="agent-head">
              <span className="agent-dot" style={{ background: bodyColorFor(agent.id) }} />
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
    </section>
  )
}
