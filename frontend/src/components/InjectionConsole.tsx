import { useState } from 'react'
import { fetchMetrics, sendCommand } from '../api'
import type { AgentState } from '../api'
import { zh } from '../zh'

type FieldKind = 'text' | 'textarea' | 'number' | 'select' | 'json' | 'agent'

interface FieldDef {
  key: string
  label: string
  kind: FieldKind
  required?: boolean
  options?: { value: string; label: string }[]
  placeholder?: string
  hint?: string
  /** 仅当 values[when[0]] 命中 when[1..] 中任一取值时渲染 */
  when?: string[]
}

interface CommandSpec {
  /** 实际发往 /command 的命令名（seek / set_speed 是 set_clock 的快捷入口） */
  cmd: string
  label: string
  desc: string
  fields: FieldDef[]
  /** 表单值之外的固定 args（如 seek 的 action） */
  fixed?: Record<string, unknown>
  /** 自定义组装 args（未提供时按字段类型自动组装） */
  build?: (v: Record<string, string>) => { args?: Record<string, unknown>; error?: string }
}

// 命令语义对齐 engine/commands/commands.py 的 CommandHandler：
// - set_clock：action∈pause/resume/seek/set_speed（seek 要 tick/game_seconds，set_speed 要 speed）
// - set_agent_memory：agent_id/description（importance 默认 5、memory_type 默认 observation）
// - direct_agent：agent_id/action（自然语言指令，另附高重要性记忆）
// - inject_event：type/payload/fields（fields 覆盖 tick/game_seconds/ts_game）
// - set_world_state：key/value 原样写入 town.facts
// - spawn_agent：agent_id/name/x/y 必填（identity/plan 可选）
// - remove_agent：agent_id
// - set_llm_override：mode（null = 清除覆盖）
// - submit_report：report
const SPECS: CommandSpec[] = [
  {
    cmd: 'set_clock',
    label: '设置时钟（暂停 / 继续）',
    desc: 'action=pause|resume 控制世界时钟停走/恢复。跳转时间、调倍速请改用「跳转时间」「调整流速」命令。',
    fields: [
      {
        key: 'action',
        label: '子动作',
        kind: 'select',
        required: true,
        options: [
          { value: 'pause', label: 'pause · 暂停世界' },
          { value: 'resume', label: 'resume · 继续世界' },
        ],
      },
    ],
  },
  {
    cmd: 'set_clock',
    label: '跳转时间（seek）',
    desc: 'set_clock action=seek 的快捷入口：把游戏时间跳到指定 tick 或游戏秒（两者至少填一个）。',
    fixed: { action: 'seek' },
    fields: [
      {
        key: 'game_seconds',
        label: '游戏秒 game_seconds',
        kind: 'number',
        placeholder: '例：28800 = 早 8:00',
        hint: '28800=08:00 · 43200=正午 · 79200=22:00',
      },
      { key: 'tick', label: 'tick（可选）', kind: 'number', placeholder: '与游戏秒二选一' },
    ],
    build: (v) => {
      const args: Record<string, unknown> = {}
      const gs = (v.game_seconds ?? '').trim()
      const tk = (v.tick ?? '').trim()
      if (!gs && !tk) return { error: 'game_seconds 与 tick 至少填一个' }
      if (gs) {
        const n = Number(gs)
        if (Number.isNaN(n)) return { error: 'game_seconds 必须是数字' }
        args.game_seconds = n
      }
      if (tk) {
        const n = Number(tk)
        if (Number.isNaN(n)) return { error: 'tick 必须是数字' }
        args.tick = n
      }
      return { args }
    },
  },
  {
    cmd: 'set_clock',
    label: '调整流速（set_speed）',
    desc: 'set_clock action=set_speed 的快捷入口：speed 为游戏时间倍率（1 常速，5 五倍速）。',
    fixed: { action: 'set_speed' },
    fields: [
      { key: 'speed', label: '倍速 speed', kind: 'number', required: true, placeholder: '例：5 = 五倍速' },
    ],
  },
  {
    cmd: 'set_agent_memory',
    label: '设置记忆',
    desc: '向指定居民的记忆流追加一条记忆（默认观察类、重要性 5）。',
    fields: [
      { key: 'agent_id', label: '居民', kind: 'agent', required: true },
      {
        key: 'description',
        label: '记忆描述',
        kind: 'textarea',
        required: true,
        placeholder: '用居民视角的一句话描述这段记忆…',
      },
      { key: 'importance', label: '重要性 1-10（可选）', kind: 'number', placeholder: '默认 5' },
      {
        key: 'memory_type',
        label: '记忆类型',
        kind: 'select',
        options: [
          { value: 'observation', label: 'observation · 观察' },
          { value: 'reflection', label: 'reflection · 反思' },
          { value: 'plan', label: 'plan · 计划' },
        ],
      },
    ],
  },
  {
    cmd: 'direct_agent',
    label: '指令居民',
    desc: '给居民下达自然语言指令：覆盖其当前目标，并以高重要性记忆影响后续决策。',
    fields: [
      { key: 'agent_id', label: '居民', kind: 'agent', required: true },
      { key: 'action', label: '指令内容', kind: 'textarea', required: true, placeholder: '例：去咖啡馆坐一会儿' },
    ],
  },
  {
    cmd: 'inject_event',
    label: '注入事件',
    desc: '向事件总线直接写入一条自定义事件；fields 可覆盖时间戳（tick/game_seconds/ts_game）。',
    fields: [
      { key: 'type', label: '事件类型 type', kind: 'text', required: true, placeholder: '例：agent.speak / system.trigger' },
      { key: 'payload', label: '事件载荷 payload（JSON，可选）', kind: 'json', placeholder: '{"text":"…"}' },
      { key: 'fields', label: '时间字段覆盖 fields（JSON，可选）', kind: 'json', placeholder: '{"game_seconds":43200}' },
    ],
  },
  {
    cmd: 'set_world_state',
    label: '设置世界状态',
    desc: '写入一条全局事实 key=value；天气用预设下拉，其它事实选「自定义 key」。',
    fields: [
      {
        key: 'topic',
        label: '目标',
        kind: 'select',
        required: true,
        options: [
          { value: 'weather', label: '☀️ 天气 weather' },
          { value: 'custom', label: '➕ 自定义 key' },
        ],
      },
      {
        key: 'weather',
        label: '天气值',
        kind: 'select',
        when: ['topic', 'weather'],
        options: [
          { value: 'sunny', label: '☀️ sunny 晴' },
          { value: 'rainy', label: '🌧️ rainy 雨' },
          { value: 'snowy', label: '❄️ snowy 雪' },
        ],
      },
      { key: 'key_custom', label: '自定义 key', kind: 'text', when: ['topic', 'custom'], required: true, placeholder: '例：festival' },
      { key: 'value_custom', label: '自定义 value', kind: 'text', when: ['topic', 'custom'], required: true },
    ],
    build: (v) => {
      if (v.topic === 'custom') {
        const key = (v.key_custom ?? '').trim()
        const value = (v.value_custom ?? '').trim()
        if (!key) return { error: '请填写自定义 key' }
        if (!value) return { error: '请填写自定义 value' }
        return { args: { key, value } }
      }
      return { args: { key: 'weather', value: v.weather || 'sunny' } }
    },
  },
  {
    cmd: 'spawn_agent',
    label: '生成居民',
    desc: '在坐标 (x, y) 处创建一位新居民（id / 名字 / 坐标必填，背景与计划可选）。',
    fields: [
      { key: 'agent_id', label: '新居民 id', kind: 'text', required: true, placeholder: '英文小写，例：nora' },
      { key: 'name', label: '名字', kind: 'text', required: true },
      { key: 'identity', label: '背景 identity（可选）', kind: 'textarea' },
      { key: 'plan', label: '计划 plan（可选）', kind: 'text' },
      { key: 'x', label: 'X', kind: 'number', required: true },
      { key: 'y', label: 'Y', kind: 'number', required: true },
    ],
  },
  {
    cmd: 'remove_agent',
    label: '移除居民',
    desc: '把指定居民从世界中移除（不可撤销，谨慎使用）。',
    fields: [{ key: 'agent_id', label: '居民', kind: 'agent', required: true }],
  },
  {
    cmd: 'set_llm_override',
    label: '覆盖模型',
    desc: '强制指定 LLM 模式（如 mock 离线回复）；选「清除覆盖」传 null 恢复默认模型。',
    fields: [
      {
        key: 'mode',
        label: '模式',
        kind: 'select',
        required: true,
        options: [
          { value: '', label: '清除覆盖（恢复默认）' },
          { value: 'mock', label: 'mock · 离线模拟回复' },
          { value: 'custom', label: '➕ 手填模式名' },
        ],
      },
      { key: 'mode_custom', label: '自定义模式名', kind: 'text', when: ['mode', 'custom'], required: true },
    ],
    build: (v) => {
      if (v.mode === 'custom') {
        const mode = (v.mode_custom ?? '').trim()
        if (!mode) return { error: '请填写自定义模式名' }
        return { args: { mode } }
      }
      return { args: { mode: v.mode === '' ? null : v.mode } }
    },
  },
  {
    cmd: 'submit_report',
    label: '提交报告',
    desc: '提交一条游玩者报告事件（playtester.report），进入事件流供验收使用。',
    fields: [{ key: 'report', label: '报告内容', kind: 'textarea', required: true }],
  },
]

// 切命令时的表单初值：select 预填第一项，agent 留空强制人工选择
function defaultsOf(spec: CommandSpec): Record<string, string> {
  const v: Record<string, string> = {}
  for (const f of spec.fields) {
    if (f.kind === 'select' && f.options && f.options.length > 0) v[f.key] = f.options[0].value
  }
  return v
}

function fieldVisible(f: FieldDef, v: Record<string, string>): boolean {
  if (!f.when) return true
  const cur = v[f.when[0]] ?? ''
  return f.when.slice(1).includes(cur)
}

interface InjectionConsoleProps {
  /** 居民列表（agent 类字段做下拉选择，杜绝手填 id） */
  agents?: AgentState[]
}

export function InjectionConsole({ agents = [] }: InjectionConsoleProps) {
  const [specIdx, setSpecIdx] = useState(0)
  const [values, setValues] = useState<Record<string, string>>(() => defaultsOf(SPECS[0]))
  const [idem, setIdem] = useState<string>('')
  const [result, setResult] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const spec = SPECS[specIdx]

  const setVal = (key: string, val: string) => setValues((prev) => ({ ...prev, [key]: val }))

  const switchSpec = (i: number) => {
    setSpecIdx(i)
    setValues(defaultsOf(SPECS[i]))
    setError(null)
    setResult(null)
  }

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

  /** 当前表单 → args（出错返回 error 文案） */
  const buildArgs = (): { args?: Record<string, unknown>; error?: string } => {
    if (spec.build) return spec.build(values)
    const args: Record<string, unknown> = { ...(spec.fixed ?? {}) }
    for (const f of spec.fields) {
      if (!fieldVisible(f, values)) continue
      const raw = (values[f.key] ?? '').trim()
      if (!raw) {
        if (f.required) return { error: '请填写「' + f.label + '」' }
        continue
      }
      if (f.kind === 'number') {
        const n = Number(raw)
        if (Number.isNaN(n)) return { error: '「' + f.label + '」必须是数字' }
        args[f.key] = n
      } else if (f.kind === 'json') {
        try {
          args[f.key] = JSON.parse(raw)
        } catch {
          return { error: '「' + f.label + '」不是合法 JSON' }
        }
      } else {
        args[f.key] = raw
      }
    }
    return { args }
  }

  const submit = () => {
    const built = buildArgs()
    if (built.error || !built.args) {
      setError(built.error ?? '无法组装命令参数')
      return
    }
    void run(spec.cmd, built.args, idem.trim() || undefined)
  }

  // args 预览（静默组装：校验错误不影响预览显示）
  const previewBuilt = buildArgs()
  const preview = previewBuilt.args ? JSON.stringify(previewBuilt.args) : previewBuilt.error ?? '—'

  const renderField = (f: FieldDef) => {
    if (!fieldVisible(f, values)) return null
    const val = values[f.key] ?? ''
    return (
      <label key={f.key} className="console-field">
        <span>
          {f.label}
          {f.required ? ' *' : ''}
        </span>
        {f.kind === 'textarea' || f.kind === 'json' ? (
          <textarea
            value={val}
            onChange={(e) => setVal(f.key, e.target.value)}
            rows={f.kind === 'json' ? 2 : 3}
            placeholder={f.placeholder}
            spellCheck={false}
            className={f.kind === 'json' ? 'cmd-json' : undefined}
          />
        ) : f.kind === 'select' ? (
          <select value={val} onChange={(e) => setVal(f.key, e.target.value)}>
            {(f.options ?? []).map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        ) : f.kind === 'agent' ? (
          agents.length > 0 ? (
            <select value={val} onChange={(e) => setVal(f.key, e.target.value)}>
              <option value="" disabled>
                请选择居民…
              </option>
              {agents.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}（{a.id}）
                </option>
              ))}
            </select>
          ) : (
            <input value={val} onChange={(e) => setVal(f.key, e.target.value)} placeholder="居民 id" />
          )
        ) : (
          <input
            value={val}
            onChange={(e) => setVal(f.key, e.target.value)}
            placeholder={f.placeholder}
            inputMode={f.kind === 'number' ? 'decimal' : undefined}
            spellCheck={false}
          />
        )}
        {f.hint && <span className="field-hint">{f.hint}</span>}
      </label>
    )
  }

  return (
    <section className="box injection-console">
      <div className="play-body">
        <div className="console-quick">
          <button className="button" onClick={() => void run('set_clock', { action: 'pause' })}>
            ⏸ 暂停
          </button>
          <button className="button" onClick={() => void run('set_clock', { action: 'resume' })}>
            ▶️ 继续
          </button>
          <button className="button" onClick={() => void run('set_clock', { action: 'set_speed', speed: 5 })}>
            ⏩ 加速 x5
          </button>
          <button className="button" onClick={() => void run('set_clock', { action: 'seek', game_seconds: 28800 })}>
            🌅 跳到早晨
          </button>
          <button className="button" onClick={() => void run('set_clock', { action: 'seek', game_seconds: 79200 })}>
            🌙 跳到夜晚
          </button>
          <button className="button" onClick={() => void run('set_world_state', { key: 'weather', value: 'rainy' })}>
            🌧 天气=雨
          </button>
          <button className="button" onClick={() => void run('set_world_state', { key: 'weather', value: 'snowy' })}>
            ❄️ 天气=雪
          </button>
          <button className="button" onClick={() => void run('set_world_state', { key: 'weather', value: 'sunny' })}>
            ☀️ 天气=晴
          </button>
          <button className="button" onClick={() => void showMetrics()} disabled={busy}>
            📊 客观指标
          </button>
        </div>
        <div className="console-form">
          <label className="console-field">
            <span>命令</span>
            <select value={specIdx} onChange={(e) => switchSpec(Number(e.target.value))}>
              {SPECS.map((s, i) => (
                <option key={s.label} value={i}>
                  {zh.injection.commandLabels[s.cmd] ? s.label + '（' + s.cmd + '）' : s.label}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="cmd-desc">{spec.desc}</div>
        <div className="console-form">
          {spec.fields.map(renderField)}
          <label className="console-field">
            <span>幂等键（可选）</span>
            <input value={idem} onChange={(e) => setIdem(e.target.value)} placeholder={zh.injection.idemPlaceholder} />
          </label>
        </div>
        <div className="cmd-preview">
          args 预览：<code>{preview}</code>
        </div>
        <div className="console-quick">
          <button className="button" onClick={submit} disabled={busy}>
            <span>{busy ? '提交中…' : '⚡ 提交命令'}</span>
          </button>
        </div>
        {result && <pre className="console-result">{result}</pre>}
        {error && <div className="console-error">{error}</div>}
      </div>
    </section>
  )
}
