import { useEffect, useRef, useState } from 'react'
import { fetchSummary, streamEvents } from '../api'
import type { StreamEvent, Summary } from '../api'
import { zh } from '../zh'

type EntryKind = 'action' | 'speak' | 'decision'

interface LogEntry {
  kind: EntryKind
  tick: number
  agent: string
  text: string
  key: string
}

const KIND_BY_TYPE: Record<string, EntryKind> = {
  'agent.act': 'action',
  'agent.speak': 'speak',
  'agent.decide': 'decision',
  // F-5：玩家/AI 化身自身言行也进入事件日志
  'player.speak': 'speak',
  'player.move': 'action',
  'ai.speak': 'speak',
  'ai.move': 'action',
}

function toEntry(ev: StreamEvent): LogEntry | null {
  const kind = KIND_BY_TYPE[ev.type]
  if (!kind) return null
  const payload = (ev.payload ?? {}) as Record<string, unknown>
  // player/ai 事件无 agent_id，用 payload.source_id 兜底（否则显示 '?'）
  const agent = ev.agent_id ?? String(payload.source_id ?? '?')
  const tick = typeof ev.tick === 'number' ? ev.tick : 0
  let text = ''
  if (kind === 'action') {
    const action = String(payload.action ?? '')
    if (action) {
      text = action
    } else if (typeof payload.x === 'number' && typeof payload.y === 'number') {
      text = '移动到 (' + String(payload.x) + ', ' + String(payload.y) + ')'
    }
  } else if (kind === 'speak') {
    text = '「' + String(payload.text ?? '') + '」'
  } else {
    text = String(payload.decision ?? '')
  }
  return { kind, tick, agent, text, key: kind + '|' + tick + '|' + agent + '|' + text }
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
  list.sort((a, b) => a.tick - b.tick)
  return list
}

const KIND_LABEL: Record<EntryKind, string> = {
  action: '行动',
  speak: '说话',
  decision: '决策',
}

export function EventLog() {
  const [entries, setEntries] = useState<LogEntry[]>([])
  const [reconnecting, setReconnecting] = useState(false)
  const seenRef = useRef<Set<string>>(new Set())

  useEffect(() => {
    let cancelled = false
    let close: (() => void) | undefined

    const connect = () => {
      close = streamEvents(
        (ev) => {
          if (cancelled) return
          const entry = toEntry(ev)
          if (!entry || seenRef.current.has(entry.key)) return
          seenRef.current.add(entry.key)
          setReconnecting(false)
          setEntries((prev) => [...prev, entry].slice(-100))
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
        setEntries(list.slice(-100))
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

  return (
    <section className="event-log">
      <div className="event-log-scroll">
        {entries.length === 0 ? (
          <div className="event-empty">等待事件…</div>
        ) : (
          entries.map((entry, i) => (
            <div key={entry.key + ':' + i} className={'event-row ' + entry.kind}>
              <span className="event-tick">{zh.eventLog.tick} {entry.tick}</span>
              <span className="event-agent">{entry.agent}</span>
              <span className="event-kind">{KIND_LABEL[entry.kind]}</span>
              <span className="event-text">{entry.text}</span>
              {reconnecting && i === 0 && <span className="event-reconnect">· SSE 重连中…</span>}
            </div>
          ))
        )}
      </div>
    </section>
  )
}
