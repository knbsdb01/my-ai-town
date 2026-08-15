import { useEffect, useState } from 'react'
import { fetchState } from './api'
import type { TownState } from './api'
import { AgentList } from './components/AgentList'
import { EventLog } from './components/EventLog'
import { GameView } from './components/GameView'
import { InjectionConsole } from './components/InjectionConsole'
import { ObservationPanel } from './components/ObservationPanel'
import { PlayPanel } from './components/PlayPanel'
import { zh } from './zh'
import './App.css'

const STATE_INTERVAL_MS = 250

type DockTab = 'log' | 'play' | 'inject'

/** ts_game（例 "Day 2 02:15:00"）→ 时段图标：清晨/白天/黄昏/夜晚 */
function periodIcon(tsGame: string): string {
  const m = /(\d{1,2}):(\d{2}):(\d{2})/.exec(tsGame)
  if (!m) return '🕒'
  const hour = Number(m[1])
  if (hour >= 5 && hour < 8) return '🌅'
  if (hour >= 8 && hour < 17) return '☀️'
  if (hour >= 17 && hour < 20) return '🌇'
  return '🌙'
}

/** 天气字段（facts.weather）→ 图标化 chip：晴/雨/雪/雷 */
function weatherChip(weather: string): { icon: string; label: string } {
  const w = weather.toLowerCase()
  if (w.includes('rain') || weather.includes('雨')) return { icon: '🌧️', label: '雨' }
  if (w.includes('snow') || weather.includes('雪')) return { icon: '❄️', label: '雪' }
  if (w.includes('thunder') || w.includes('storm') || weather.includes('雷')) return { icon: '⛈️', label: '雷' }
  if (w.includes('sun') || weather.includes('晴')) return { icon: '☀️', label: '晴' }
  return { icon: '🌤️', label: weather }
}

// 选中类型区分居民/玩家/AI 化身（修复：点击玩家小人曾导致观察面板 404；
// AI 化身也需单独区分，点击后不再被当作 agent 去 fetchAgent 导致 404）
export type Selected = { kind: 'agent' | 'player' | 'ai'; id: string }

function App() {
  const [state, setState] = useState<TownState | null>(null)
  const [selected, setSelected] = useState<Selected | null>(null)
  const [chatTargetId, setChatTargetId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [sideOpen, setSideOpen] = useState(true)
  const [dockOpen, setDockOpen] = useState(true)
  const [dockTab, setDockTab] = useState<DockTab>('log')

  useEffect(() => {
    let cancelled = false
    const loadState = async () => {
      try {
        const next = await fetchState()
        if (!cancelled) {
          setState(next)
          setError(null)
        }
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err))
      }
    }
    void loadState()
    const id = window.setInterval(loadState, STATE_INTERVAL_MS)
    return () => {
      cancelled = true
      window.clearInterval(id)
    }
  }, [])

  const agents = state ? Object.values(state.agents) : []
  const weather = state ? String(state.facts.weather ?? '晴') : null
  const chatTargetName = chatTargetId ? state?.agents[chatTargetId]?.name ?? null : null

  // 点 NPC 弹框「聊天」：进入/退出定向聊天，并把控制台切到扮演角色页便于直接输入
  const toggleChat = (id: string): void => {
    setChatTargetId((prev) => {
      const next = prev === id ? null : id
      if (next) {
        setSelected({ kind: 'agent', id: next })
        setDockTab('play')
      }
      return next
    })
  }

  return (
    <div className="app game-frame">
      <header className="topbar">
        <div className="topbar-title">
          <span className="logo">🏘️</span>
          <h1 className="game-title">AI 小镇</h1>
        </div>
        <div className="topbar-clock">
          {state ? (
            <>
              <span className="chip chip-day">
                {periodIcon(state.clock.ts_game)} {state.clock.ts_game}
              </span>
              <span className="chip">
                {zh.tick} {state.clock.tick}
              </span>
              {weather && (
                <span className="chip chip-weather">
                  {weatherChip(weather).icon} {weatherChip(weather).label}
                </span>
              )}
            </>
          ) : (
            <span className="chip">连接中…</span>
          )}
        </div>
        <div className="topbar-actions">
          <button className="button icon-btn" onClick={() => setDockOpen((v) => !v)}>
            <span>{dockOpen ? '▼ 收起控制台' : '▲ 控制台'}</span>
          </button>
          <button className="button icon-btn" onClick={() => setSideOpen((v) => !v)}>
            <span>{sideOpen ? '› 收起观察' : '‹ 观察'}</span>
          </button>
        </div>
      </header>
      {error && <div className="error-bar">{error}</div>}
      <main className="app-main">
        <div className="stage">
          <GameView
            state={state}
            selected={selected}
            chatTargetId={chatTargetId}
            onSelect={(id, kind) => setSelected({ kind, id })}
            onChatAgent={toggleChat}
          />
        </div>
        <aside className={sideOpen ? 'side' : 'side closed'} aria-hidden={!sideOpen}>
          <AgentList
            agents={agents}
            selected={selected}
            onSelectAgent={(id) => setSelected({ kind: 'agent', id })}
          />
          <ObservationPanel selected={selected} clock={state?.clock ?? null} />
        </aside>
      </main>
      <div className={dockOpen ? 'dock' : 'dock closed'} aria-hidden={!dockOpen}>
          <nav className="dock-tabs">
            <button className={dockTab === 'log' ? 'button active' : 'button'} onClick={() => setDockTab('log')}>
              <span>📜 事件日志</span>
            </button>
            <button className={dockTab === 'play' ? 'button active' : 'button'} onClick={() => setDockTab('play')}>
              <span>🎭 扮演角色</span>
            </button>
            <button className={dockTab === 'inject' ? 'button active' : 'button'} onClick={() => setDockTab('inject')}>
              <span>⚡ 注入台</span>
            </button>
          </nav>
          <div className="dock-body">
            {/* keepAlive：三标签面板全部保持挂载，用 CSS 显隐切换（阻塞 2 修复）——
                扮演面板的对话历史、事件日志的滚动位置/缓冲、注入台的表单都不再因切 Tab 丢失。
                PlayPanel 带 2s/3s 轮询，用 active 门避免隐藏时轮询空转；
                EventLog 是 SSE 推送（非轮询）且保持事件流新鲜，有意保持挂载常连；
                InjectionConsole 无定时器，无需额外处理。 */}
            <div className={dockTab === 'log' ? 'dock-pane' : 'dock-pane dock-pane-hidden'}>
              <EventLog />
            </div>
            <div className={dockTab === 'play' ? 'dock-pane' : 'dock-pane dock-pane-hidden'}>
              <PlayPanel
                chatTargetId={chatTargetId}
                chatTargetName={chatTargetName}
                onEndChat={() => setChatTargetId(null)}
                tsGame={state?.clock.ts_game ?? null}
                agents={agents}
                active={dockTab === 'play'}
              />
            </div>
            <div className={dockTab === 'inject' ? 'dock-pane' : 'dock-pane dock-pane-hidden'}>
              <InjectionConsole agents={agents} />
            </div>
          </div>
        </div>
    </div>
  )
}

export default App
