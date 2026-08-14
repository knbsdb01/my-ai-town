import { useState } from 'react'
import { sendInput } from '../api'
import type { InputPayload } from '../api'
import { zh } from '../zh'

const LOCAL_PLAYER = 'player-1'

interface PlayPanelProps {
  /** 当前聊天对象（NPC id），来自点击 NPC 弹框的「聊天」；null = 普通广播发言 */
  chatTargetId: string | null
  chatTargetName: string | null
  onEndChat: () => void
}

export function PlayPanel({ chatTargetId, chatTargetName, onEndChat }: PlayPanelProps) {
  // 本地玩家快捷发言
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  // 高级模式（AI 化身 / 指定玩家）
  const [advanced, setAdvanced] = useState(false)
  const [kind, setKind] = useState<'player' | 'ai'>('player')
  const [sourceId, setSourceId] = useState('')
  const [action, setAction] = useState<'speak' | 'move'>('speak')
  const [advText, setAdvText] = useState('')
  const [x, setX] = useState('')
  const [y, setY] = useState('')

  const speak = async (): Promise<void> => {
    if (!text.trim() || busy) return
    setBusy(true)
    setResult(null)
    setError(null)
    try {
      // 定向聊天：带上 target_id，NPC 明确知道你在跟它说话（必回应强提示）
      const res = await sendInput({
        kind: 'player',
        source_id: LOCAL_PLAYER,
        action: 'speak',
        text: text.trim(),
        target_id: chatTargetId ?? undefined,
      })
      setResult(JSON.stringify(res, null, 2))
      setText('')
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const submitAdvanced = async (): Promise<void> => {
    if (!sourceId.trim()) {
      setError(zh.playPanel.errSourceId)
      return
    }
    // F-10：move 必须给出有效数字坐标；空串经 Number('') 会变成 0，导致瞬移 (0,0)
    if (action === 'move') {
      const xText = x.trim()
      const yText = y.trim()
      if (xText === '' || yText === '' || Number.isNaN(Number(xText)) || Number.isNaN(Number(yText))) {
        setError(zh.playPanel.errCoord)
        return
      }
    }
    setBusy(true)
    setResult(null)
    setError(null)
    try {
      const payload: InputPayload =
        action === 'speak'
          ? { kind, source_id: sourceId.trim(), action, text: advText }
          : { kind, source_id: sourceId.trim(), action, x: Number(x), y: Number(y) }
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
      <div className="play-body">
        {chatTargetId && chatTargetName ? (
          <div className="play-chat-bar">
            <span className="play-chat-name">💬 {zh.chat.chattingWith.replace('{name}', chatTargetName)}</span>
            <button className="btn-ghost" onClick={onEndChat}>
              {zh.chat.endChat}
            </button>
          </div>
        ) : (
          <div className="play-hint">
            🎮 以 <b>{LOCAL_PLAYER}</b> 的身份游玩：WASD / 方向键移动 · 点击地面行走 ·
            发言可被 6 格内的居民听到并回应。点击居民选「💬 聊天」可走到 TA 身旁定向聊天。
          </div>
        )}
        <div className="play-speak-row">
          <input
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') void speak()
            }}
            placeholder={
              chatTargetName
                ? `对 ${chatTargetName} 说点什么…`
                : '说点什么，让小镇听见…'
            }
          />
          <button className="btn" onClick={() => void speak()} disabled={busy}>
            {busy ? '发送中…' : '发言'}
          </button>
        </div>

        <button className="play-advanced-toggle" onClick={() => setAdvanced((v) => !v)}>
          {advanced ? '▾ 收起高级模式' : '▸ 高级模式：AI 化身 / 指定玩家'}
        </button>

        {advanced && (
          <div className="console-form">
            <label className="console-field">
              <span>{zh.playPanel.kind}</span>
              <select value={kind} onChange={(e) => setKind(e.target.value as 'player' | 'ai')}>
                <option value="player">{zh.playPanel.player}</option>
                <option value="ai">{zh.playPanel.ai}</option>
              </select>
            </label>
            <label className="console-field">
              <span>{zh.playPanel.sourceId}</span>
              <input value={sourceId} onChange={(e) => setSourceId(e.target.value)} placeholder="lucky / ai-1" />
            </label>
            <label className="console-field">
              <span>动作</span>
              <select value={action} onChange={(e) => setAction(e.target.value as 'speak' | 'move')}>
                <option value="speak">{zh.playPanel.speak}</option>
                <option value="move">{zh.playPanel.move}</option>
              </select>
            </label>
            {action === 'speak' ? (
              <label className="console-field">
                <span>{zh.playPanel.text}</span>
                <input value={advText} onChange={(e) => setAdvText(e.target.value)} placeholder="说点什么…" />
              </label>
            ) : (
              <>
                <label className="console-field">
                  <span>{zh.playPanel.x}</span>
                  <input value={x} onChange={(e) => setX(e.target.value)} inputMode="decimal" />
                </label>
                <label className="console-field">
                  <span>{zh.playPanel.y}</span>
                  <input value={y} onChange={(e) => setY(e.target.value)} inputMode="decimal" />
                </label>
              </>
            )}
            <div className="console-quick">
              <button className="btn" onClick={() => void submitAdvanced()} disabled={busy}>
                {busy ? '提交中…' : '提交输入'}
              </button>
            </div>
          </div>
        )}

        {result && <pre className="console-result">{result}</pre>}
        {error && <div className="console-error">{error}</div>}
      </div>
    </section>
  )
}
