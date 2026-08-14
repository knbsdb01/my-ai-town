import { useEffect, useState } from 'react'
import { fetchAgent, fetchSummary } from '../api'
import type { AgentDetail, LLMResponseEvent, MemoryEntry } from '../api'
import { EditAgentDialog } from './EditAgentDialog'
import { zh } from '../zh'

const LANGUAGE_LABELS: Record<string, string> = {
  zh: '中文',
  en: '英文',
}

function languageLabel(lang: string | undefined): string {
  return LANGUAGE_LABELS[lang ?? ''] ?? lang ?? '未知'
}

function needColor(value: number): string {
  if (value >= 35) return '#7f9c4e' // 充足（绿）
  if (value >= 20) return '#d9a03f' // 偏低（黄）
  return '#b54b3a' // 危急（红）
}

function NeedBar({ label, value, max }: { label: string; value: number; max: number }) {
  const pct = max > 0 ? Math.max(0, Math.min(100, (value / max) * 100)) : 0
  return (
    <div className="obs-row">
      <span className="obs-label">{label}</span>
      <span className="need-bar">
        <span className="need-fill" style={{ width: pct + '%', background: needColor(value) }} />
      </span>
      <span className="need-value">
        {value.toFixed(0)}/{max.toFixed(0)}
      </span>
    </div>
  )
}

function homeLabel(home: string): string {
  if (!home) return zh.needs.noHome
  return home.startsWith('home_') ? zh.needs.hut + '（' + home + '）' : home
}

function workplaceLabel(workplace: string): string {
  if (!workplace) return ''
  return zh.workplaceNames[workplace] ?? workplace
}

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
  const [editing, setEditing] = useState(false)
  const [llmResponses, setLlmResponses] = useState<LLMResponseEvent[]>([])
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    if (!selectedAgentId) {
      setDetail(null)
      setEditing(false)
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
      <h2>
        观察面板 · {detail.name}
        <button className="obs-edit-btn" onClick={() => setEditing(true)}>
          编辑
        </button>
      </h2>
      <div className="obs-body">
        <div className="obs-card">
          <div className="obs-identity">{detail.identity}</div>
          <div className="obs-needs">
            <div className="obs-needs-head">
              <span>需求</span>
              {detail.needs.sleeping && <span className="obs-sleeping">{zh.needs.sleeping}</span>}
            </div>
            <NeedBar label={zh.needs.energy} value={detail.needs.energy} max={detail.needs.max_energy} />
            <NeedBar label={zh.needs.satiety} value={detail.needs.satiety} max={100} />
            <NeedBar label={zh.needs.stress} value={detail.needs.stress} max={100} />
            <div className="obs-row">
              <span className="obs-label">{zh.needs.home}</span>
              <span>{homeLabel(detail.needs.home)}</span>
            </div>
          </div>
          <div className="obs-row">
            <span className="obs-label">语言</span>
            <span>{languageLabel(detail.language)}</span>
          </div>
          <div className="obs-row">
            <span className="obs-label">职业</span>
            <span>
              {detail.profession
                ? detail.profession + (detail.workplace ? ' · ' + workplaceLabel(detail.workplace) : '')
                : '（无业）'}
            </span>
          </div>
          <div className="obs-row">
            <span className="obs-label">兴趣</span>
            <span>{detail.interests.length > 0 ? detail.interests.join('、') : zh.editAgent.noInterests}</span>
          </div>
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
                  <span className="obs-llm-tokens">{r.total_tokens ?? 0} {zh.observation.tokens}</span>
                  <span className="obs-desc">{summarize(r.content)}</span>
                </li>
              ))
            )}
          </ul>
        </div>
      </div>

      {editing && (
        <EditAgentDialog
          detail={detail}
          onClose={() => setEditing(false)}
          onSaved={(d) => {
            setDetail(d)
            setEditing(false)
          }}
        />
      )}
    </section>
  )
}
