import { useEffect, useRef, useState } from 'react'
import { fetchSummary, streamEvents } from '../api'
import type { StreamEvent, Summary } from '../api'
import { zh } from '../zh'

/** 事件分组：与过滤器的多选组一一对应 */
type Group = 'agent' | 'llm' | 'world' | 'player' | 'system'

interface LogEntry {
  group: Group
  type: string
  tick: number
  actor: string
  /** 摘要行（默认展示） */
  summary: string
  /** 完整 payload JSON（默认折叠，点击展开） */
  detail: string | null
  key: string
}

const GROUP_LABEL: Record<Group, string> = {
  agent: '🧑 居民',
  llm: '🤖 LLM',
  world: '🌍 世界',
  player: '🎮 玩家',
  system: '⚙️ 系统',
}

// 每组主题色见 App.css 的 .log-filter.g-* 规则（居民绿/LLM蓝紫/世界青/玩家金/系统灰）；
// 单击开关本组、双击 solo（再次双击恢复全部）——见下方渲染逻辑。
const ALL_GROUPS = Object.keys(GROUP_LABEL) as Group[]
const ENTRY_CAP = 150

// 高频低信息量的类型不进日志（感知/检索逐 tick 每人一条，会淹没有效事件）
const SKIP_TYPES = new Set(['agent.perceive', 'agent.retrieve'])

function groupOf(type: string): Group {
  if (type.startsWith('agent.')) return 'agent'
  if (type.startsWith('llm.')) return 'llm'
  if (type.startsWith('world.')) return 'world'
  if (type.startsWith('player.') || type.startsWith('ai.')) return 'player'
  return 'system'
}

const TYPE_LABEL: Record<string, string> = {
  'agent.act': '行动',
  'agent.speak': '说话',
  'agent.decide': '决策',
  'agent.plan': '计划',
  'agent.reflect': '反思',
  'agent.sleep': '睡眠',
  'agent.conversation': '对话',
  'player.speak': '说话',
  'player.move': '移动',
  'ai.speak': '说话',
  'ai.move': '移动',
  'llm.request': '请求',
  'llm.response': '响应',
  'llm.throttled': '限流',
  'world.tick': '时钟',
  'world.state_change': '状态变更',
  'system.error': '错误',
  'system.trigger': '触发',
  'user.command': '注入命令',
  'playtester.report': '游玩报告',
}

function typeLabel(type: string): string {
  return TYPE_LABEL[type] ?? (type.includes('.') ? type.split('.')[1] : type)
}

// 各类型 → 摘要行（尽量人性化；长 JSON 一律进 detail 折叠区）
function summarize(type: string, p: Record<string, unknown>): string {
  switch (type) {
    case 'agent.act': {
      const act = String(p.action ?? '')
      if (act) return '行动 · ' + act
      if (typeof p.x === 'number' && typeof p.y === 'number') return '移动到 (' + p.x + ', ' + p.y + ')'
      return '行动'
    }
    case 'agent.speak':
    case 'player.speak':
    case 'ai.speak':
      return '「' + String(p.text ?? '') + '」'
    case 'player.move':
    case 'ai.move':
      return '移动到 (' + String(p.x ?? '?') + ', ' + String(p.y ?? '?') + ')'
    case 'agent.decide':
      return '决策 · ' + String(p.decision ?? '')
    case 'agent.plan':
      return '计划 · ' + String(p.plan ?? p.description ?? '')
    case 'agent.reflect':
      return '反思 · ' + String(p.description ?? p.reflection ?? '')
    case 'agent.sleep':
      return p.sleeping === false ? '醒来了' : '睡着了'
    case 'agent.conversation': {
      const cid = p.conversation_id ? ' #' + String(p.conversation_id).slice(0, 8) : ''
      return '对话 ' + String(p.status ?? '') + cid
    }
    case 'llm.request':
      return 'LLM 请求（详情点开查看）'
    case 'llm.response': {
      const content = String(p.content ?? '').replace(/\s+/g, ' ')
      return 'LLM 响应 · ' + content.slice(0, 60) + (content.length > 60 ? '…' : '')
    }
    case 'llm.throttled':
      return '限流等待 ~' + String(p.wait_seconds ?? '?') + 's（上限 ' + String(p.rpm_limit ?? '?') + ' RPM）'
    case 'world.tick':
      return String(p.ts_game ?? '')
    case 'world.state_change':
      return '状态变更 · ' + (Object.keys(p).join('、') || '（空）')
    case 'user.command':
      return '注入命令 · ' + String(p.name ?? '?')
    case 'system.error':
      return String(p.error ?? '未知错误')
    case 'system.trigger':
      return String(p.description ?? p.message ?? '系统触发')
    case 'playtester.report':
      return '收到游玩报告'
    default: {
      // 未特判类型：取 payload 第一个非空字符串字段做摘要
      for (const v of Object.values(p)) {
        if (typeof v === 'string' && v) return v.slice(0, 60) + (v.length > 60 ? '…' : '')
      }
      return ''
    }
  }
}

function detailOf(p: Record<string, unknown>): string | null {
  if (Object.keys(p).length === 0) return null
  const json = JSON.stringify(p, null, 2)
  // 短 payload 直接可见于摘要时无需展开块；长 JSON 默认折叠
  return json.length > 40 ? json : null
}

function toEntry(ev: StreamEvent): LogEntry | null {
  if (SKIP_TYPES.has(ev.type)) return null
  const payload = (ev.payload ?? {}) as Record<string, unknown>
  const tick = typeof ev.tick === 'number' ? ev.tick : 0
  // player/ai 事件无 agent_id，用 payload.source_id 兜底
  const actor = String(ev.agent_id ?? payload.source_id ?? '—')
  const summary = summarize(ev.type, payload)
  return {
    group: groupOf(ev.type),
    type: ev.type,
    tick,
    actor,
    summary,
    detail: detailOf(payload),
    key: ev.type + '|' + tick + '|' + actor + '|' + summary,
  }
}

function fromSummary(summary: Summary): LogEntry[] {
  const list: LogEntry[] = []
  for (const a of summary.actions) {
    const e = toEntry({ type: 'agent.act', tick: a.tick, agent_id: a.agent, payload: { action: a.action } })
    if (e) list.push(e)
  }
  for (const s of summary.speaks) {
    const e = toEntry({ type: 'agent.speak', tick: s.tick, agent_id: s.agent, payload: { text: s.text } })
    if (e) list.push(e)
  }
  for (const d of summary.decisions) {
    const e = toEntry({ type: 'agent.decide', tick: d.tick, agent_id: d.agent, payload: { decision: d.decision } })
    if (e) list.push(e)
  }
  for (const r of summary.llm_responses) {
    const e = toEntry({
      type: 'llm.response',
      tick: r.tick,
      agent_id: r.agent,
      payload: { content: r.content, total_tokens: r.total_tokens },
    })
    if (e) list.push(e)
  }
  list.sort((a, b) => a.tick - b.tick)
  return list
}

export function EventLog() {
  const [entries, setEntries] = useState<LogEntry[]>([])
  const [groups, setGroups] = useState<Record<Group, boolean>>({
    agent: true,
    llm: true,
    world: true,
    player: true,
    system: true,
  })
  const [query, setQuery] = useState('')
  const [paused, setPaused] = useState(false) // 暂停滚动：新事件进缓冲，恢复后合流
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  const [reconnecting, setReconnecting] = useState(false)
  const seenRef = useRef<Set<string>>(new Set())
  const pendingRef = useRef<LogEntry[]>([])
  const pausedRef = useRef(false)
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const stickRef = useRef(true) // 用户停留在接近底部时才自动跟随

  useEffect(() => {
    pausedRef.current = paused
  }, [paused])

  useEffect(() => {
    let cancelled = false
    let close: (() => void) | undefined

    const accept = (entry: LogEntry) => {
      if (seenRef.current.has(entry.key)) return
      seenRef.current.add(entry.key)
      if (pausedRef.current) {
        pendingRef.current.push(entry)
        return
      }
      setEntries((prev) => [...prev, entry].slice(-ENTRY_CAP))
    }

    const connect = () => {
      close = streamEvents(
        (ev) => {
          if (cancelled) return
          const entry = toEntry(ev)
          if (!entry) return
          setReconnecting(false)
          accept(entry)
        },
        () => {
          if (!cancelled) setReconnecting(true)
        },
      )
    }

    const load = async () => {
      // 先回填历史（/summary），再挂 SSE 追加新事件；SSE 重放的历史靠 key 去重。
      try {
        const summary = await fetchSummary()
        if (cancelled) return
        const list = fromSummary(summary)
        seenRef.current = new Set(list.map((e) => e.key))
        setEntries(list.slice(-ENTRY_CAP))
      } catch {
        // 回填失败不阻断：SSE 自身会重放缓冲。
      }
      if (!cancelled) connect()
    }

    void load()
    return () => {
      cancelled = true
      close?.()
    }
  }, [])

  // 恢复滚动：把暂停期缓冲的事件合并进来
  useEffect(() => {
    if (paused || pendingRef.current.length === 0) return
    const backlog = pendingRef.current
    pendingRef.current = []
    setEntries((prev) => [...prev, ...backlog].slice(-ENTRY_CAP))
  }, [paused])

  const filtered = entries.filter((e) => {
    if (!groups[e.group]) return false
    const q = query.trim().toLowerCase()
    if (!q) return true
    return (e.summary + ' ' + e.actor + ' ' + e.type + ' ' + (e.detail ?? '')).toLowerCase().includes(q)
  })

  // 自动滚动到底（暂停时不滚动）
  useEffect(() => {
    if (paused) return
    const el = scrollRef.current
    if (el && stickRef.current) el.scrollTop = el.scrollHeight
  }, [filtered.length, paused])

  const toggleRow = (key: string) => {
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(key)) {
        next.delete(key)
      } else {
        next.add(key)
      }
      return next
    })
  }

  const allGroupsOn = Object.values(groups).every(Boolean)

  return (
    <section className="box event-log">
      <div className="log-toolbar">
        <div className="log-filters">
          {ALL_GROUPS.map((g) => (
            <button
              key={g}
              className={'chip log-filter g-' + g + (groups[g] ? ' on' : ' off')}
              title="单击开关本组；双击只看本组（再次双击恢复全部）"
              onClick={() => setGroups((prev) => ({ ...prev, [g]: !prev[g] }))}
              onDoubleClick={() =>
                setGroups((prev) => {
                  const soloed = ALL_GROUPS.every((x) => (x === g ? prev[x] : !prev[x]))
                  // 已 solo 本组 → 双击恢复全部；否则双击 solo 到本组
                  if (soloed) {
                    return { agent: true, llm: true, world: true, player: true, system: true }
                  }
                  const next: Record<Group, boolean> = {
                    agent: false,
                    llm: false,
                    world: false,
                    player: false,
                    system: false,
                  }
                  next[g] = true
                  return next
                })
              }
            >
              {GROUP_LABEL[g]}
            </button>
          ))}
        </div>
        <input
          className="log-search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="🔍 搜索事件…"
          spellCheck={false}
        />
        <button className={'chip log-filter' + (paused ? ' on' : '')} onClick={() => setPaused((v) => !v)}>
          {paused ? '▶ 继续滚动' : '⏸ 暂停滚动'}
        </button>
        {reconnecting && <span className="event-reconnect">SSE 重连中…</span>}
      </div>
      <div
        className="event-log-scroll"
        ref={scrollRef}
        onScroll={(e) => {
          const el = e.currentTarget
          stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40
        }}
      >
        {filtered.length === 0 ? (
          <div className="event-empty">{query || !allGroupsOn ? '没有匹配的事件' : '等待事件…'}</div>
        ) : (
          filtered.map((entry, i) => {
            const open = expanded.has(entry.key)
            return (
              <div key={entry.key + ':' + i} className="event-row">
                <div
                  className={'event-line' + (entry.detail ? ' expandable' : '')}
                  onClick={() => entry.detail && toggleRow(entry.key)}
                >
                  <span className="event-tick">
                    {zh.eventLog.tick} {entry.tick}
                  </span>
                  <span className="event-agent" title={entry.actor}>
                    {entry.actor}
                  </span>
                  <span className={'event-kind g-' + entry.group}>{typeLabel(entry.type)}</span>
                  <span className="event-text">{entry.summary}</span>
                  {entry.detail && <span className="event-expand">{open ? '▾' : '▸'}</span>}
                </div>
                {open && entry.detail && <pre className="event-detail">{entry.detail}</pre>}
              </div>
            )
          })
        )}
      </div>
    </section>
  )
}
