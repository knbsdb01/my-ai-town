import { useEffect, useState } from 'react'
import { fetchAgent, fetchSummary } from '../api'
import type { AgentDetail, LLMResponseEvent, MemoryEntry } from '../api'

interface ObservationPanelProps {
  selectedAgentId: string | null
}

const TYPE_LABELS: Record<string, string> = {
  reflection: '反思',
  plan: '计划',
  observation: '观察',
}

const GROUP_ORDER = ['plan', 'observation'] as const

const LLM_RESPONSE_LIMIT = 5

function evidenceIds(m: MemoryEntry): string[] {
  const raw = m.metadata?.evidence_ids
  if (Array.isArray(raw)) return raw.map((x) => String(x))
  return []
}

function summarize(content: string | null): string {
  const text = (content ?? '').replace(/\s+/g, ' ').trim()
  return text.length > 90 ? text.slice(0, 90) + '…' : text
}

export function ObservationPanel({ selectedAgentId }: ObservationPanelProps) {
  const [detail, setDetail] = useState<AgentDetail | null>(null)
  const [llmResponses, setLlmResponses] = useState<LLMResponseEvent[]>([])
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    if (!selectedAgentId) {
      setDetail(null)
      setError(null)
      setLlmResponses([])
      return
    }
    const load = async () => {
      try {
        const next = await fetchAgent(selectedAgentId)
        if (!cancelled) {
          setDetail(next)
          setError(null)
        }
      } catch (err) {
        if (!cancelled) {
          setDetail(null)
          setError(err instanceof Error ? err.message : String(err))
        }
      }
    }
    void load()
    return () => {
      cancelled = true
    }
  }, [selectedAgentId])

  useEffect(() => {
    let cancelled = false
    if (!selectedAgentId) {
      setLlmResponses([])
      return
    }
    const load = async () => {
      try {
        const summary = await fetchSummary()
        if (!cancelled) {
          setLlmResponses(
            summary.llm_responses
              .filter((r) => r.agent === selectedAgentId)
              .slice(-LLM_RESPONSE_LIMIT),
          )
        }
      } catch {
        if (!cancelled) setLlmResponses([])
      }
    }
    void load()
    return () => {
      cancelled = true
    }
  }, [selectedAgentId])

  if (!selectedAgentId) {
    return (
      <section className="observation-panel">
        <h2>观察面板</h2>
        <div className="obs-empty">点击居民查看其记忆流 / 反思 / 计划 / LLM 调用。</div>
      </section>
    )
  }

  if (error) {
    return (
      <section className="observation-panel">
        <h2>观察面板</h2>
        <div className="obs-error">{error}</div>
      </section>
    )
  }

  if (!detail) {
    return (
      <section className="observation-panel">
        <h2>观察面板</h2>
        <div className="obs-empty">加载中…</div>
      </section>
    )
  }

  const byId: Record<string, string> = {}
  for (const m of detail.memories) byId[m.id] = m.description

  const reflections = detail.memories.filter((m) => m.type === 'reflection')
  const groups: Record<string, MemoryEntry[]> = { plan: [], observation: [] }
  for (const m of detail.memories) {
    if (m.type === 'reflection') continue
    const key = m.type === 'plan' ? 'plan' : 'observation'
    groups[key].push(m)
  }

  return (
    <section className="observation-panel">
      <h2>观察面板 · {detail.name}</h2>
      <div className="obs-body">
        <div className="obs-card">
          <div className="obs-identity">{detail.identity}</div>
          <div className="obs-row">
            <span className="obs-label">计划</span>
            <span>{detail.plan}</span>
          </div>
          <div className="obs-row">
            <span className="obs-label">位置</span>
            <span>
              ({detail.x.toFixed(1)}, {detail.y.toFixed(1)})
            </span>
          </div>
          {detail.directive && (
            <div className="obs-row">
              <span className="obs-label">指令</span>
              <span>{detail.directive}</span>
            </div>
          )}
        </div>

        {detail.recent_speech.length > 0 && (
          <div className="obs-card obs-section">
            <h3>最近发言</h3>
            <ul>
              {detail.recent_speech.map((s, i) => (
                <li key={i} className="obs-speech">
                  「{s}」
                </li>
              ))}
            </ul>
          </div>
        )}

        <div className="obs-card obs-section">
          <h3>反思树（{reflections.length}）</h3>
          <ul>
            {reflections.length === 0 ? (
              <li className="obs-empty">（无）</li>
            ) : (
              reflections.map((m) => (
                <li key={m.id} className="obs-reflection">
                  <div className="obs-desc">{m.description}</div>
                  {evidenceIds(m).length > 0 && (
                    <ul className="obs-evidence">
                      {evidenceIds(m).map((eid) => (
                        <li key={eid} className="obs-evidence-item">
                          ↳ {byId[eid] ?? eid}
                        </li>
                      ))}
                    </ul>
                  )}
                </li>
              ))
            )}
          </ul>
        </div>

        {GROUP_ORDER.map((t) => (
          <div className="obs-card obs-section" key={t}>
            <h3>
              {TYPE_LABELS[t]}（{groups[t].length}）
            </h3>
            <ul>
              {groups[t].length === 0 ? (
                <li className="obs-empty">（无）</li>
              ) : (
                groups[t].map((m) => (
                  <li key={m.id} className="obs-memory">
                    <span className="obs-importance" title={'重要性 ' + m.importance}>
                      {m.importance.toFixed(1)}
                    </span>
                    <span className="obs-desc">{m.description}</span>
                  </li>
                ))
              )}
            </ul>
          </div>
        ))}

        <div className="obs-card obs-section">
          <h3>LLM 调用（{llmResponses.length}）</h3>
          <ul>
            {llmResponses.length === 0 ? (
              <li className="obs-empty">（无）</li>
            ) : (
              llmResponses.map((r, i) => (
                <li key={r.tick + ':' + i} className="obs-llm">
                  <span className="obs-llm-tokens">{r.total_tokens ?? 0} tok</span>
                  <span className="obs-desc">{summarize(r.content)}</span>
                </li>
              ))
            )}
          </ul>
        </div>
      </div>
    </section>
  )
}
