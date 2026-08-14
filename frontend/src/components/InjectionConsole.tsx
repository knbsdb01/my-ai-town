import { useState } from 'react'
import { fetchMetrics, sendCommand } from '../api'
import { zh } from '../zh'

const COMMANDS = [
  'set_clock',
  'set_world_state',
  'direct_agent',
  'set_agent_memory',
  'spawn_agent',
  'remove_agent',
  'set_llm_override',
  'submit_report',
] as const

export function InjectionConsole() {
  const [name, setName] = useState<string>(COMMANDS[0])
  const [argsText, setArgsText] = useState<string>('{}')
  const [idem, setIdem] = useState<string>('')
  const [result, setResult] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const run = async (cmd: string, args: Record<string, unknown>, idempotencyKey?: string) => {
    setBusy(true)
    setResult(null)
    setError(null)
    try {
      const res = await sendCommand(cmd, args, idempotencyKey)
      setResult(JSON.stringify(res, null, 2))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const showMetrics = async () => {
    setBusy(true)
    setResult(null)
    setError(null)
    try {
      const data = await fetchMetrics()
      if (data && 'error' in data) {
        setError(String((data as unknown as { error: string }).error))
      } else {
        setResult(JSON.stringify(data, null, 2))
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const submit = () => {
    let args: unknown
    try {
      args = JSON.parse(argsText || '{}')
    } catch (err) {
      setError('args 不是合法 JSON：' + (err instanceof Error ? err.message : String(err)))
      return
    }
    if (typeof args !== 'object' || args === null || Array.isArray(args)) {
      setError('args 必须是 JSON 对象')
      return
    }
    void run(name, args as Record<string, unknown>, idem.trim() || undefined)
  }

  return (
    <section className="injection-console">
      <div className="play-body">
        <div className="console-quick">
          <button className="btn-ghost" onClick={() => void run('set_clock', { action: 'pause' })}>
            ⏸ 暂停
          </button>
          <button className="btn-ghost" onClick={() => void run('set_clock', { action: 'resume' })}>
            ▶️ 继续
          </button>
          <button className="btn-ghost" onClick={() => void run('set_clock', { action: 'set_speed', speed: 5 })}>
            ⏩ 加速 x5
          </button>
          <button className="btn-ghost" onClick={() => void run('set_clock', { action: 'seek', game_seconds: 28800 })}>
            🌅 跳到早晨
          </button>
          <button className="btn-ghost" onClick={() => void run('set_clock', { action: 'seek', game_seconds: 79200 })}>
            🌙 跳到夜晚
          </button>
          <button className="btn-ghost" onClick={() => void run('set_world_state', { key: 'weather', value: 'rainy' })}>
            🌧 天气=雨
          </button>
          <button className="btn-ghost" onClick={() => void run('set_world_state', { key: 'weather', value: 'snowy' })}>
            ❄️ 天气=雪
          </button>
          <button className="btn-ghost" onClick={() => void run('set_world_state', { key: 'weather', value: 'sunny' })}>
            ☀️ 天气=晴
          </button>
          <button className="btn-ghost" onClick={() => void showMetrics()} disabled={busy}>
            📊 客观指标
          </button>
        </div>
        <div className="console-form">
          <label className="console-field">
            <span>命令</span>
            <select value={name} onChange={(e) => setName(e.target.value)}>
              {COMMANDS.map((c) => (
                <option key={c} value={c}>
                  {zh.injection.commandLabels[c] ?? c} ({c})
                </option>
              ))}
            </select>
          </label>
          <label className="console-field">
            <span>args（JSON）</span>
            <textarea
              value={argsText}
              onChange={(e) => setArgsText(e.target.value)}
              rows={3}
              spellCheck={false}
            />
          </label>
          <label className="console-field">
            <span>幂等键（可选）</span>
            <input value={idem} onChange={(e) => setIdem(e.target.value)} placeholder={zh.injection.idemPlaceholder} />
          </label>
          <div className="console-quick">
            <button className="btn" onClick={submit} disabled={busy}>
              {busy ? '提交中…' : '⚡ 提交命令'}
            </button>
          </div>
        </div>
        {result && <pre className="console-result">{result}</pre>}
        {error && <div className="console-error">{error}</div>}
      </div>
    </section>
  )
}
