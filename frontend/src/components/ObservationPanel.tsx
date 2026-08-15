import { useEffect, useRef, useState } from 'react'
import { fetchAgent, fetchSummary } from '../api'
import type { AgentDetail, ClockState, LLMResponseEvent, MemoryEntry } from '../api'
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

/** 需求元数据（与后端 engine/agents/needs.py NEED_REGISTRY 对齐）：马斯洛分层展示用 */
const NEEDS_META: { key: string; name: string; tier: number; inverse?: boolean }[] = [
  { key: 'energy', name: '体力', tier: 1 },
  { key: 'satiety', name: '饱腹', tier: 1 },
  { key: 'stress', name: '压力', tier: 2, inverse: true },
  { key: 'social', name: '社交', tier: 3 },
  { key: 'esteem', name: '尊重', tier: 4 },
  { key: 'meaning', name: '自我实现', tier: 5 },
]
const TIER_NAMES: Record<number, string> = { 1: '生理', 2: '安全', 3: '归属', 4: '尊重', 5: '自我实现' }
const TIER_ICONS: Record<number, string> = { 1: '🍞', 2: '🛡️', 3: '💬', 4: '🏅', 5: '🌟' }

/** 七情标签 → 表情（工程性投射） */
const EMOTION_EMOJI: Record<string, string> = {
  喜: '😊', 怒: '😠', 忧: '😟', 思: '🤔', 悲: '😢', 恐: '😨', 惊: '😲', 平静: '😌',
}

/** PAD 单维拉条：-1..+1 映射到 0..100%，中线为 0 */
function PadBar({ label, value, color }: { label: string; value: number; color: string }) {
  const pct = Math.round(((value + 1) / 2) * 100)
  return (
    <div className="obs-row pad-row">
      <span className="obs-label">{label}</span>
      <span className="pad-bar">
        <span className="pad-zero" />
        <span className="pad-fill" style={{ width: pct + '%', background: color }} />
      </span>
      <span className="need-value">{value >= 0 ? '+' : ''}{value.toFixed(2)}</span>
    </div>
  )
}

/** 生命阶段 → 图标（生老病死） */
const LIFE_STAGE_ICON: Record<string, string> = {
  infant: '👶', child: '🧒', youth: '🧑', adult: '🧔', elderly: '👴',
}

/** 生命周期卡：年龄/生命阶段/健康（读 /agent/<id> 的 body 字段） */
function LifecycleCard({ body }: { body?: import('../api').BodyState }) {
  if (!body) return null
  const icon = LIFE_STAGE_ICON[body.life_stage] ?? '🧑'
  return (
    <div className="obs-needs obs-lifecycle">
      <div className="obs-needs-head">
        <span>生命</span>
        <span className="lifecycle-label">
          {icon} {body.life_stage_cn} · {body.age.toFixed(1)} 岁{body.alive ? '' : ' · 已故'}
        </span>
      </div>
      <div className="obs-row pad-row">
        <span className="obs-label">健康</span>
        <span className="need-bar">
          <span className="need-fill" style={{ width: Math.max(0, Math.min(100, body.health)) + '%', background: body.health >= 60 ? '#7f9c4e' : body.health >= 30 ? '#d9a03f' : '#b54b3a' }} />
        </span>
        <span className="need-value">{body.health.toFixed(0)}/100</span>
      </div>
    </div>
  )
}

/** 情绪卡：PAD 三维拉条 + 七情标签（读 /agent/<id> 的 emotions 字段） */
function EmotionCard({ emotions }: { emotions?: import('../api').EmotionState }) {
  if (!emotions) return null
  const emoji = EMOTION_EMOJI[emotions.label] ?? '🙂'
  return (
    <div className="obs-needs obs-emotions">
      <div className="obs-needs-head">
        <span>情绪</span>
        <span className="emotion-label">{emoji} {emotions.label}</span>
      </div>
      <PadBar label="愉悦" value={emotions.valence} color="#7f9c4e" />
      <PadBar label="唤醒" value={emotions.arousal} color="#d9a03f" />
      <PadBar label="支配" value={emotions.dominance} color="#5a6988" />
    </div>
  )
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
  /** 当前时钟（与顶栏同源）：把记忆的 created_tick 外推成游戏时间分组 */
  clock?: ClockState | null
}

/** 重要性 → 染色档位：>=7 金边高亮 / 4-6 正常 / <4 灰 */
function impClass(v: number): string {
  if (v >= 7) return 'imp-high'
  if (v < 4) return 'imp-low'
  return 'imp-mid'
}

/** 由当前时钟外推某 tick 所属游戏日（假设 tick 时长均匀），用于记忆流按游戏时间分组 */
function dayOf(clock: ClockState | null | undefined, createdTick: number): number | null {
  if (!clock || clock.tick <= 0) return null
  const secPerTick = clock.game_seconds / clock.tick
  const secs = clock.game_seconds - (clock.tick - createdTick) * secPerTick
  if (!Number.isFinite(secs) || secs < 0) return null
  return Math.floor(secs / 86400) + 1
}

/** 可折叠长文本：默认 line-clamp 3 行，「展开全文」切换 */
function ClampedDesc({
  id,
  text,
  expandedIds,
  onToggle,
}: {
  id: string
  text: string
  expandedIds: Set<string>
  onToggle: (id: string) => void
}) {
  const long = text.length > 72
  const open = expandedIds.has(id)
  return (
    <div className="mem-main">
      <span className={'obs-desc mem-desc' + (long && !open ? ' clamped' : '')}>{text}</span>
      {long && (
        <button type="button" className="mem-toggle" onClick={() => onToggle(id)}>
          {open ? '收起' : '展开全文'}
        </button>
      )}
    </div>
  )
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

export function ObservationPanel({ selected, clock }: ObservationPanelProps) {
  const [detail, setDetail] = useState<AgentDetail | null>(null)
  const [editing, setEditing] = useState(false)
  // 记忆流长文本的展开状态（默认 line-clamp 3 行折叠）
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  const toggleExpand = (id: string): void => {
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(id)) {
        next.delete(id)
      } else {
        next.add(id)
      }
      return next
    })
  }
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
      <section className="box observation-panel">
        <h2>观察面板 · 你</h2>
        <div className="obs-empty">
          这是你的玩家角色（{selectedPlayerId}）。点击居民查看其记忆流 / 反思 / 计划 / LLM 调用。
        </div>
      </section>
    )
  }

  if (selectedAiId) {
    return (
      <section className="box observation-panel">
        <h2>观察面板 · AI 化身</h2>
        <div className="obs-empty">
          这是 AI 化身（{selectedAiId}）——外部 AI 以实体身份进入小镇，与居民一样会被听到、会被回应。
        </div>
      </section>
    )
  }

  if (!selectedAgentId) {
    return (
      <section className="box observation-panel">
        <h2>观察面板</h2>
        <div className="obs-empty">点击居民查看其记忆流 / 反思 / 计划 / LLM 调用。</div>
      </section>
    )
  }

  if (error) {
    return (
      <section className="box observation-panel">
        <h2>观察面板</h2>
        <div className="obs-error">{error}</div>
      </section>
    )
  }

  if (!detail) {
    return (
      <section className="box observation-panel">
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
    <section className="box observation-panel">
      <h2>
        观察面板 · {detail.name}
        <span className="obs-head-actions">
          {savedFlash && <span className="obs-saved">✓ 已保存</span>}
          <button className="button btn-sm obs-edit-btn" onClick={() => setEditing(true)}>
            <span>编辑</span>
          </button>
        </span>
      </h2>
      <div className="obs-body">
        <div className="obs-card">
          <div className="obs-identity">{detail.identity}</div>
          <div className="obs-needs">
            <div className="obs-needs-head">
              <span>需求（马斯洛）</span>
              {detail.needs.sleeping && <span className="obs-sleeping">{zh.needs.sleeping}</span>}
            </div>
            {[1, 2, 3, 4, 5].map((tier) => {
              const items = NEEDS_META.filter((m) => m.tier === tier)
              if (items.length === 0) return null
              const all = detail.needs.all ?? {}
              return (
                <div key={tier} className="needs-tier">
                  <div className="needs-tier-head">
                    {TIER_ICONS[tier]} {TIER_NAMES[tier]}
                  </div>
                  {items.map((m) => {
                    const raw = m.key === 'energy' ? detail.needs.energy : m.key === 'satiety' ? detail.needs.satiety : m.key === 'stress' ? detail.needs.stress : (all[m.key] ?? 50)
                    const shown = m.inverse ? 100 - raw : raw
                    const max = m.key === 'energy' ? detail.needs.max_energy : 100
                    return <NeedBar key={m.key} label={m.name} value={shown} max={max} />
                  })}
                </div>
              )
            })}
            <div className="obs-row">
              <span className="obs-label">{zh.needs.home}</span>
              <span>{homeLabel(detail.needs.home)}</span>
            </div>
          </div>
          <EmotionCard emotions={detail.emotions} />
          <LifecycleCard body={detail.body} />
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
                <li key={m.id} className={'obs-reflection ' + impClass(m.importance)}>
                  <div className="mem-line">
                    <span className="obs-importance" title={'重要性 ' + m.importance}>
                      {m.importance.toFixed(1)}
                    </span>
                    <ClampedDesc id={m.id} text={m.description} expandedIds={expanded} onToggle={toggleExpand} />
                  </div>
                  {evidenceIds(m).length > 0 && (
                    // 次要残留 3：裸「↳ m4↳ m5」改为可读的引用 chip 小徽标；
                    // 能解析出描述时悬停 chip 显示对应的记忆描述（title tooltip）。
                    <div className="obs-evidence" aria-label="证据引用">
                      {evidenceIds(m).map((eid) => (
                        <span
                          key={eid}
                          className="obs-evidence-chip"
                          title={byId[eid] ? '引用：' + byId[eid] : '引用记忆 ' + eid}
                        >
                          {eid}
                        </span>
                      ))}
                    </div>
                  )}
                </li>
              ))
            )}
          </ul>
        </div>

        {GROUP_ORDER.map((t) => {
          // 记忆流按游戏日分组小标题（每个分组独立重置游标；时间未知时全组一个「时间未知」标题）
          let lastDay: number | null | undefined
          return (
          <div className="obs-card obs-section" key={t}>
            <h3>
              {TYPE_LABELS[t]}（{groups[t].length}）
            </h3>
            <ul>
              {groups[t].length === 0 ? (
                <li className="obs-empty">（无）</li>
              ) : (
                // 记忆流按游戏日分组小标题；重要性 >=7 金边高亮 / <4 灰；长文默认折叠 3 行
                groups[t].map((m) => {
                  const day = dayOf(clock, m.created_tick)
                  const showDay = day !== lastDay
                  lastDay = day
                  return (
                    <li key={m.id} className={'obs-memory ' + impClass(m.importance)}>
                      {showDay && <div className="mem-day">{day === null ? '时间未知' : 'Day ' + day}</div>}
                      <div className="mem-line">
                        <span className="obs-importance" title={'重要性 ' + m.importance}>
                          {m.importance.toFixed(1)}
                        </span>
                        <ClampedDesc id={m.id} text={m.description} expandedIds={expanded} onToggle={toggleExpand} />
                      </div>
                    </li>
                  )
                })
              )}
            </ul>
          </div>
          )
        })}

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
