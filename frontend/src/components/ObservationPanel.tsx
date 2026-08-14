import { useEffect, useRef, useState } from 'react'
import { fetchAgent, fetchSummary } from '../api'
import type { AgentDetail, LLMResponseEvent, MemoryEntry } from '../api'
import type { Selected } from '../App'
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

/** 好感度 → 关系标签（与后端 relations.relation_label 对齐） */
function relationLabel(affinity: number): string {
  if (affinity < -20) return '厌恶'
  if (affinity < 0) return '冷淡'
  if (affinity >= 40) return '朋友'
  if (affinity > 0) return '认识'
  return '见过'
}

function relationBadgeClass(affinity: number): string {
  if (affinity < -20) return 'bad'
  if (affinity < 0) return 'cold'
  if (affinity >= 40) return 'friend'
  return 'neutral'
}

interface ObservationPanelProps {
  selected: Selected | null
}

const TYPE_LABELS: Record<string, string> = {
  reflection: '反思',
  plan: '计划',
  observation: '观察',
}

const GROUP_ORDER = ['plan', 'observation'] as const

const LLM_RESPONSE_LIMIT = 5

// F-11：观察面板自动刷新周期（ms）——选中期间周期性重新拉取，避免位置/需求/记忆流冻结
const REFRESH_MS = 2500

function evidenceIds(m: MemoryEntry): string[] {
  const raw = m.metadata?.evidence_ids
  if (Array.isArray(raw)) return raw.map((x) => String(x))
  return []
}

function summarize(content: string | null): string {
  const text = (content ?? '').replace(/\s+/g, ' ').trim()
  return text.length > 90 ? text.slice(0, 90) + '…' : text
}

export function ObservationPanel({ selected }: ObservationPanelProps) {
  const [detail, setDetail] = useState<AgentDetail | null>(null)
  const [editing, setEditing] = useState(false)
  const [savedFlash, setSavedFlash] = useState(false)
  const savedTimerRef = useRef<number | null>(null)
  const [llmResponses, setLlmResponses] = useState<LLMResponseEvent[]>([])
  const [error, setError] = useState<string | null>(null)
  const selectedAgentId = selected?.kind === 'agent' ? selected.id : null
  const selectedPlayerId = selected?.kind === 'player' ? selected.id : null
  const selectedAiId = selected?.kind === 'ai' ? selected.id : null

  // F-9：「已保存」提示状态上移到父组件——弹窗保存后立即关闭（卸载），
  // 弹窗内部 flashSaved 的 setState 永不渲染；改由父组件渲染并 2.5s 后清除。
  const flashSaved = (): void => {
    setSavedFlash(true)
    if (savedTimerRef.current !== null) window.clearTimeout(savedTimerRef.current)
    savedTimerRef.current = window.setTimeout(() => setSavedFlash(false), 2500)
  }

  useEffect(() => {
    return () => {
      if (savedTimerRef.current !== null) window.clearTimeout(savedTimerRef.current)
    }
  }, [])

  // F-11：选中期间周期性刷新 detail。EditAgentDialog 用受控表单、state 仅在挂载时从
  // detail 初始化一次，因此刷新只更新面板展示，不会覆盖用户未保存的编辑。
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
    const timer = window.setInterval(() => void load(), REFRESH_MS)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [selectedAgentId])

  // F-11：LLM 响应列表随 detail 一起周期刷新（保持「仅选中时加载」的现有语义）。
  useEffect(() => {
    let cancelled = false
    if (!selectedAgentId) {
      setLlmResponses([])
      return
    }
    const load = async () => {
      try {
        // F-11：只用最近 50 条 LLM 响应，避免 1 万条全量轮询放大请求体。
        const summary = await fetchSummary(50)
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
    const timer = window.setInterval(() => void load(), REFRESH_MS)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [selectedAgentId])

  if (selectedPlayerId) {
    return (
      <section className="observation-panel">
        <h2>观察面板 · 你</h2>
        <div className="obs-empty">
          这是你的玩家角色（{selectedPlayerId}）。点击居民查看其记忆流 / 反思 / 计划 / LLM 调用。
        </div>
      </section>
    )
  }

  if (selectedAiId) {
    return (
      <section className="observation-panel">
        <h2>观察面板 · AI 化身</h2>
        <div className="obs-empty">
          这是 AI 化身（{selectedAiId}）——外部 AI 以实体身份进入小镇，与居民一样会被听到、会被回应。
        </div>
      </section>
    )
  }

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
        <span className="obs-head-actions">
          {savedFlash && <span className="obs-saved">✓ 已保存</span>}
          <button className="obs-edit-btn" onClick={() => setEditing(true)}>
            编辑
          </button>
        </span>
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

        <div className="obs-card obs-section">
          <h3>{zh.relations.title}（{Object.keys(detail.relations ?? {}).length}）</h3>
          <ul>
            {Object.keys(detail.relations ?? {}).length === 0 ? (
              <li className="obs-empty">{zh.relations.empty}</li>
            ) : (
              Object.entries(detail.relations ?? {}).map(([other, rel]) => (
                <li key={other} className="obs-relation">
                  <span className="obs-relation-name">{rel.name}</span>
                  <span className={'obs-relation-badge ' + relationBadgeClass(rel.affinity)}>
                    {relationLabel(rel.affinity)}
                  </span>
                  <span className="obs-relation-meta">
                    {zh.relations.affinity.replace('{v}', String(Math.round(rel.affinity)))}
                    {' · '}
                    {zh.relations.exchanges.replace('{n}', String(rel.exchanges))}
                  </span>
                </li>
              ))
            )}
          </ul>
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

        {((detail.conversation_messages ?? []).length > 0) && (
          <div className="obs-card obs-section">
            <h3>对话（进行中）</h3>
            <ul>
              {detail.conversation_messages!.map((m, i) => (
                <li key={i} className="obs-speech obs-conv-line">
                  <span className="obs-conv-speaker">{m.speaker}：</span>
                  {m.text}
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
            flashSaved()
          }}
        />
      )}
    </section>
  )
}
