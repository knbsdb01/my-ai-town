import type { AgentState } from '../api'
import type { Selected } from '../App'
import { bodyColorFor } from '../render/colors'
import { zh } from '../zh'

/** 七情标签 → 表情（工程性投射，与 ObservationPanel 一致） */
const EMOTION_EMOJI: Record<string, string> = {
  喜: '😊', 怒: '😠', 忧: '😟', 思: '🤔', 悲: '😢', 恐: '😨', 惊: '😲', 平静: '😌',
}

interface AgentListProps {
  agents: AgentState[]
  selected: Selected | null
  onSelectAgent: (id: string) => void
}

/** /state 摘要的状态字段 → 状态徽标（优先级：睡觉 > 吃饭 > 工作 > 活动） */
function statusBadge(a: AgentState): { cls: string; label: string } {
  if (a.sleeping) return { cls: 'sleeping', label: zh.agentStatus.sleeping }
  if (a.eating) return { cls: 'eating', label: zh.agentStatus.eating }
  if (a.workplace) {
    // 有固定工作地的居民醒着时默认在通勤/工作
    return { cls: 'working', label: zh.agentStatus.working + ' · ' + (zh.workplaceNames[a.workplace] ?? a.workplace) }
  }
  return { cls: 'idle', label: zh.agentStatus.idle }
}

/** 需求值 → 三色刻度（体力/饱腹越高越好；压力 invert，越高越差） */
function needColor(v: number, invert = false): string {
  if (invert) {
    if (v >= 60) return '#b54b3a'
    if (v >= 30) return '#d9a03f'
    return '#7f9c4e'
  }
  if (v >= 35) return '#7f9c4e'
  if (v >= 20) return '#d9a03f'
  return '#b54b3a'
}

function MiniBar({ label, value, invert = false }: { label: string; value: number; invert?: boolean }) {
  const pct = Math.max(0, Math.min(100, value))
  return (
    <span className="mini-need" title={label + ' ' + value.toFixed(0)}>
      <span className="mini-need-label">{label}</span>
      <span className="mini-bar">
        <i style={{ width: pct + '%', background: needColor(value, invert) }} />
      </span>
    </span>
  )
}

export function AgentList({ agents, selected, onSelectAgent }: AgentListProps) {
  return (
    <section className="box agent-list">
      <h2>
        <span>居民</span>
        <span style={{ color: 'var(--muted)', fontWeight: 400 }}>{agents.length} 人</span>
      </h2>
      <ul>
        {agents.map((agent) => {
          const badge = statusBadge(agent)
          return (
            <li
              key={agent.id}
              className={selected?.kind === 'agent' && agent.id === selected.id ? 'agent selected' : 'agent'}
              onClick={() => onSelectAgent(agent.id)}
            >
              <div className="agent-head">
                <span className="agent-dot" style={{ background: bodyColorFor(agent.id) }} />
                <span className="agent-name">{agent.name}</span>
                {agent.emotions && (
                  <span className="agent-emoji" title={'情绪：' + agent.emotions.label}>
                    {EMOTION_EMOJI[agent.emotions.label] ?? '🙂'}
                  </span>
                )}
                <span className={'agent-badge ' + badge.cls}>{badge.label}</span>
              </div>
              <div className="agent-plan" title={agent.plan}>
                {agent.plan}
              </div>
              <div className="agent-needs">
                <MiniBar label={zh.miniNeeds.energy} value={agent.energy ?? 0} />
                <MiniBar label={zh.miniNeeds.satiety} value={agent.satiety ?? 0} />
                <MiniBar label={zh.miniNeeds.stress} value={agent.stress ?? 0} invert />
              </div>
              <div className="agent-meta">
                记忆 {agent.memory_count} · ({agent.x.toFixed(1)}, {agent.y.toFixed(1)})
              </div>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
