import { useEffect, useRef, useState } from 'react'
import { fetchAgent, fetchSummary, sendInput } from '../api'
import type { AgentState, InputPayload } from '../api'
import { extractSpeechText } from '../speech'
import { zh } from '../zh'

const LOCAL_PLAYER = 'player-1'
const BROADCAST_KEY = '__broadcast__' // 无聊天对象时的公共频道线程 key
const CHAT_POLL_MS = 2000 // 定向对话轮询周期
const BROADCAST_POLL_MS = 3000 // 广播频道轮询周期
const THREAD_CAP = 200 // 单条线程最多保留的消息数
const TYPING_HINT_MS = 15000 // 发出定向发言后「typing...」提示的兜底时长

/** 对话流中的一条消息：me/npc 进气泡（ai-town Messages 结构），sys 走居中成员消息 */
interface ChatMsg {
  key: string
  from: 'me' | 'npc' | 'sys'
  name: string
  text: string
  /** 展示时间：定向对话用入库时刻的游戏时间，广播条目用回合号 */
  time: string
}

interface PlayPanelProps {
  /** 当前聊天对象（NPC id），来自点击 NPC 弹框的「聊天」；null = 广播频道 */
  chatTargetId: string | null
  chatTargetName: string | null
  onEndChat: () => void
  /** 当前游戏时间（与顶栏同源），用于给新入库的消息盖时间戳 */
  tsGame: string | null
  /** 居民列表（广播频道把发言者 id 显示成名字用） */
  agents: AgentState[]
  /** dock 三标签保持挂载（keepAlive，round1 阻塞 2 修复）；false 时暂停轮询避免隐藏面板空转 */
  active?: boolean
}

export function PlayPanel({ chatTargetId, chatTargetName, onEndChat, tsGame, agents, active = true }: PlayPanelProps) {
  // 输入改成 ai-town MessageInput 风：气泡内 contentEditable，回车发送
  const inputRef = useRef<HTMLParagraphElement | null>(null)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  // 高级模式（AI 化身 / 指定玩家）：保留调试用途的 JSON 回执
  const [advanced, setAdvanced] = useState(false)
  const [kind, setKind] = useState<'player' | 'ai'>('player')
  const [sourceId, setSourceId] = useState('')
  const [action, setAction] = useState<'speak' | 'move'>('speak')
  const [advText, setAdvText] = useState('')
  const [x, setX] = useState('')
  const [y, setY] = useState('')

  // 会话内对话历史：key = 聊天对象 id（广播频道用 BROADCAST_KEY），切换对象互不串台
  const [threads, setThreads] = useState<Record<string, ChatMsg[]>>({})
  const threadKey = chatTargetId ?? BROADCAST_KEY
  const thread = threads[threadKey] ?? []

  // tsGame / agents 的最新值经 ref 供给轮询闭包读取（不随其变化重启轮询）
  const tsRef = useRef<string>('')
  const nameRef = useRef<Record<string, string>>({})
  useEffect(() => {
    tsRef.current = tsGame ?? ''
  }, [tsGame])
  useEffect(() => {
    const m: Record<string, string> = {}
    for (const a of agents) m[a.id] = a.name
    nameRef.current = m
  }, [agents])

  // 成员消息 key 去重计数器
  const memberSeq = useRef(0)

  // 向某条线程追加消息（按 key 去重 + 定长截断）；对话结束后后端不再返回旧消息，
  // 已入库的消息保留在本地线程里，实现会话内的历史持久展示。
  const appendMsgs = (key: string, msgs: ChatMsg[]): void => {
    if (msgs.length === 0) return
    setThreads((prev) => {
      const cur = prev[key] ?? []
      const have = new Set(cur.map((m) => m.key))
      const fresh = msgs.filter((m) => !have.has(m.key))
      if (fresh.length === 0) return prev
      return { ...prev, [key]: [...cur, ...fresh].slice(-THREAD_CAP) }
    })
  }

  const appendMember = (key: string, text: string): void => {
    memberSeq.current += 1
    appendMsgs(key, [
      {
        key: 'member:' + memberSeq.current,
        from: 'sys',
        name: '',
        text,
        time: tsRef.current || '—',
      },
    ])
  }

  // 定向聊天：轮询 /agent/<id> 的 conversation_messages（带 conversation_id 的对话记录），
  // 玩家的上一条发言与 NPC 的回应都在其中，逐条并入对话流。
  // active=false（标签页被切走但未卸载）时暂停轮询，避免隐藏面板空转。
  useEffect(() => {
    if (!chatTargetId || !active) return
    let cancelled = false
    const load = async () => {
      try {
        const detail = await fetchAgent(chatTargetId)
        if (cancelled) return
        // 阻塞 1 修复：只把「真正的言语」放进气泡——extractSpeechText 从 speak JSON 提取 text，
        // 并丢弃 move/idle/go_place 等非 speak 动作 JSON（分支规则见 speech.ts 注释）。
        const msgs = (detail.conversation_messages ?? [])
          .map((m, i): ChatMsg | null => {
            const speech = extractSpeechText(m.text)
            if (!speech) return null
            return {
              key: 'conv:' + m.conversation_id + ':' + i,
              from: m.speaker === LOCAL_PLAYER ? 'me' : 'npc',
              name: m.speaker === LOCAL_PLAYER ? zh.chat.you : m.speaker,
              text: speech,
              time: tsRef.current || '—',
            }
          })
          .filter((m): m is ChatMsg => m !== null)
        appendMsgs(chatTargetId, msgs)
      } catch {
        // 轮询瞬时失败静默（网络抖动不影响输入）
      }
    }
    void load()
    const timer = window.setInterval(() => void load(), CHAT_POLL_MS)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chatTargetId, active])

  // 广播频道：轮询 /summary 的公开发言（听到的 NPC 公开发言），自己的发言在发送时本地入流
  useEffect(() => {
    if (chatTargetId || !active) return
    let cancelled = false
    const load = async () => {
      try {
        const summary = await fetchSummary(30)
        if (cancelled) return
        const msgs: ChatMsg[] = []
        for (const s of summary.speaks) {
          const agentId = s.agent ?? '?'
          // 广播频道同样只收言语类：speak JSON 提取 text，move/idle 等动作 JSON 丢弃
          const speech = extractSpeechText(s.text)
          if (!speech) continue
          msgs.push({
            key: 'spk:' + s.tick + ':' + agentId + ':' + speech,
            from: 'npc',
            name: nameRef.current[agentId] ?? agentId,
            text: speech,
            time: zh.eventLog.tick + ' ' + s.tick,
          })
        }
        appendMsgs(BROADCAST_KEY, msgs)
      } catch {
        // 轮询瞬时失败静默
      }
    }
    void load()
    const timer = window.setInterval(() => void load(), BROADCAST_POLL_MS)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chatTargetId, active])

  // 成员消息（ai-town Messages.tsx 风）：进入定向聊天补「xxx 加入了对话。」，
  // 切换对象/结束聊天时往旧线程补「xxx 离开了对话。」（历史可追溯）。
  const prevChat = useRef<{ id: string; name: string } | null>(null)
  useEffect(() => {
    const prev = prevChat.current
    const cur = chatTargetId
      ? { id: chatTargetId, name: chatTargetName ?? nameRef.current[chatTargetId] ?? chatTargetId }
      : null
    if (prev && (!cur || cur.id !== prev.id)) {
      appendMember(prev.id, zh.chat.left.replace('{name}', prev.name))
    }
    if (cur && (!prev || prev.id !== cur.id)) {
      appendMember(cur.id, zh.chat.joined.replace('{name}', cur.name))
    }
    prevChat.current = cur
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chatTargetId])

  // 「typing...」提示：发出定向发言后等待 NPC 回应期间显示；轮询带回了新的 NPC
  // 消息即结束（否则兜底超时熄灭）。重渲染由 bumpTyping 触发。
  const typingSentRef = useRef<{ key: string; npcCount: number } | null>(null)
  const [, bumpTyping] = useState(0)
  const typingActive =
    typingSentRef.current !== null &&
    typingSentRef.current.key === threadKey &&
    thread.filter((m) => m.from === 'npc').length <= (typingSentRef.current.npcCount ?? 0)
  useEffect(() => {
    if (typingSentRef.current === null) return
    const timer = window.setTimeout(() => {
      typingSentRef.current = null
      bumpTyping((n) => n + 1)
    }, TYPING_HINT_MS)
    return () => window.clearTimeout(timer)
  }, [threads, threadKey])
  useEffect(() => {
    if (!typingActive && typingSentRef.current !== null) typingSentRef.current = null
  }, [threads, threadKey]) // eslint-disable-line react-hooks/exhaustive-deps

  // 新消息到底部自动跟随（对话流常规行为）
  const scrollRef = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    const el = scrollRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [threads, threadKey, typingActive])

  const speak = async (): Promise<void> => {
    const content = (inputRef.current?.innerText ?? '').trim()
    if (!content || busy) return
    setBusy(true)
    setResult(null)
    setError(null)
    try {
      // 定向聊天：带上 target_id，NPC 明确知道你在跟它说话（必回应强提示）；
      // 广播：不带 target_id，6 格内居民都能听到。
      await sendInput({
        kind: 'player',
        source_id: LOCAL_PLAYER,
        action: 'speak',
        text: content,
        target_id: chatTargetId ?? undefined,
      })
      // 发送成功后自己的话直接进对话流（右侧气泡-mine），不再显示 JSON 回执
      appendMsgs(threadKey, [
        {
          key: 'me:' + Date.now() + ':' + content,
          from: 'me',
          name: '你',
          text: content,
          time: tsRef.current || '—',
        },
      ])
      if (inputRef.current) inputRef.current.innerText = ''
      // 定向对话：挂起「typing...」等待 NPC 回应
      if (chatTargetId) {
        typingSentRef.current = {
          key: threadKey,
          npcCount: (threads[threadKey] ?? []).filter((m) => m.from === 'npc').length,
        }
        bumpTyping((n) => n + 1)
      }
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

  const typingName = chatTargetName ?? (chatTargetId ? (nameRef.current[chatTargetId] ?? chatTargetId) : '')

  return (
    <section className="box play-panel">
      <div className="play-body">
        {chatTargetId && chatTargetName ? (
          <div className="play-chat-bar">
            <span className="play-chat-name">💬 {zh.chat.chattingWith.replace('{name}', chatTargetName)}</span>
            <button className="button btn-sm" onClick={onEndChat}>
              <span>{zh.chat.endChat}</span>
            </button>
          </div>
        ) : (
          <div className="play-chat-bar broadcast">
            <span className="play-chat-name">
              📢 小镇广播 · 你以 <b>{LOCAL_PLAYER}</b> 的身份游玩（WASD / 方向键移动 ·
              点击地面行走）：发言可被 6 格内的居民听到并回应，NPC 的公开发言也会汇入下面。
            </span>
          </div>
        )}

        {/* ai-town Messages.tsx 结构：.chats 框 + 羊皮纸内层 + bubble 9-slice。
            长文本由 .bubble > p 的 overflow-wrap/word-break 换行兜住，不再超出气泡。 */}
        <div className="chats chat-frame">
          <div className="chat-body" ref={scrollRef}>
            {thread.length === 0 && !typingActive ? (
              <div className="chat-empty">
                {chatTargetId ? '还没有记录——对 TA 说点什么吧。' : '还没有动静——说点什么，让小镇听见。'}
              </div>
            ) : (
              thread.map((m) =>
                m.from === 'sys' ? (
                  <div key={m.key} className="chat-member">
                    <p>{m.text}</p>
                  </div>
                ) : (
                  <div key={m.key} className={'chat-line ' + m.from}>
                    <div className="chat-meta">
                      <span className="chat-name">{m.name}</span>
                      <span className="chat-time">{m.time}</span>
                    </div>
                    <div className={m.from === 'me' ? 'bubble bubble-mine' : 'bubble'}>
                      <p>{m.text}</p>
                    </div>
                  </div>
                ),
              )
            )}
            {typingActive && (
              <div className="chat-line npc">
                <div className="chat-meta">
                  <span className="chat-name">{typingName}</span>
                  <span className="chat-time">{tsRef.current || '—'}</span>
                </div>
                <div className="bubble">
                  <p>
                    <i className="chat-typing">typing...</i>
                  </p>
                </div>
              </div>
            )}
          </div>
          {/* 输入行：bubble-mine 气泡输入框（contentEditable，回车发送）+ 木牌发送钮 */}
          <div className="chat-input-row">
            <div className="bubble bubble-mine">
              <p
                ref={inputRef}
                contentEditable
                tabIndex={0}
                data-placeholder={chatTargetName ? '对 ' + chatTargetName + ' 说点什么…' : '说点什么，让小镇听见…'}
                onKeyDown={(e) => {
                  e.stopPropagation()
                  if (e.key === 'Enter') {
                    e.preventDefault()
                    void speak()
                  }
                }}
              />
            </div>
            <button className="button chat-send" onClick={() => void speak()} disabled={busy}>
              <span>{busy ? '发送中…' : '发言'}</span>
            </button>
          </div>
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
              <button className="button" onClick={() => void submitAdvanced()} disabled={busy}>
                <span>{busy ? '提交中…' : '提交输入'}</span>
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
