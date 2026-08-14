import { useState } from 'react'
import { sendInput } from '../api'
import type { InputPayload } from '../api'

export function PlayPanel() {
  const [kind, setKind] = useState<'player' | 'ai'>('player')
  const [sourceId, setSourceId] = useState('')
  const [action, setAction] = useState<'speak' | 'move'>('speak')
  const [text, setText] = useState('')
  const [x, setX] = useState('')
  const [y, setY] = useState('')
  const [result, setResult] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const submit = async () => {
    if (!sourceId.trim()) {
      setError('请填写 source_id')
      return
    }
    setBusy(true)
    setResult(null)
    setError(null)
    try {
      const payload: InputPayload =
        action === 'speak'
          ? { kind, source_id: sourceId, action, text }
          : { kind, source_id: sourceId, action, x: Number(x), y: Number(y) }
      const res = await sendInput(payload)
      setResult(JSON.stringify(res, null, 2))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="play-panel">
      <h2>扮演角色</h2>
      <div className="console-form play-form">
        <label className="console-field">
          <span>kind</span>
          <select value={kind} onChange={(e) => setKind(e.target.value as 'player' | 'ai')}>
            <option value="player">player</option>
            <option value="ai">ai</option>
          </select>
        </label>
        <label className="console-field">
          <span>source_id</span>
          <input
            value={sourceId}
            onChange={(e) => setSourceId(e.target.value)}
            placeholder="lucky / player-1"
          />
        </label>
        <label className="console-field">
          <span>动作</span>
          <select value={action} onChange={(e) => setAction(e.target.value as 'speak' | 'move')}>
            <option value="speak">speak</option>
            <option value="move">move</option>
          </select>
        </label>
        {action === 'speak' ? (
          <label className="console-field">
            <span>text</span>
            <input value={text} onChange={(e) => setText(e.target.value)} placeholder="说点什么…" />
          </label>
        ) : (
          <div className="play-coords">
            <label className="console-field">
              <span>x</span>
              <input value={x} onChange={(e) => setX(e.target.value)} inputMode="decimal" />
            </label>
            <label className="console-field">
              <span>y</span>
              <input value={y} onChange={(e) => setY(e.target.value)} inputMode="decimal" />
            </label>
          </div>
        )}
        <button onClick={submit} disabled={busy}>
          {busy ? '提交中…' : '提交输入'}
        </button>
      </div>
      {result && <pre className="console-result">{result}</pre>}
      {error && <div className="console-error">{error}</div>}
    </section>
  )
}
