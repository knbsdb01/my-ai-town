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
    <div className="app">
      <header className="topbar">
        <div className="topbar-title">
          <span className="logo">🏘️</span>
          <h1>AI 小镇</h1>
        </div>
        <div className="topbar-clock">
          {state ? (
            <>
              <span className="chip chip-day">{state.clock.ts_game}</span>
              <span className="chip">{zh.tick} {state.clock.tick}</span>
              {weather && <span className="chip chip-weather">🌤️ {weather}</span>}
            </>
          ) : (
            <span className="chip">连接中…</span>
          )}
        </div>
        <div className="topbar-actions">
          <button className="icon-btn" onClick={() => setDockOpen((v) => !v)}>
            {dockOpen ? '▼ 收起控制台' : '▲ 控制台'}
          </button>
          <button className="icon-btn" onClick={() => setSideOpen((v) => !v)}>
            {sideOpen ? '› 收起观察' : '‹ 观察'}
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
        {sideOpen && (
          <aside className="side">
            <AgentList
              agents={agents}
              selected={selected}
              onSelectAgent={(id) => setSelected({ kind: 'agent', id })}
            />
            <ObservationPanel selected={selected} />
          </aside>
        )}
      </main>
      {dockOpen && (
        <div className="dock">
          <nav className="dock-tabs">
            <button className={dockTab === 'log' ? 'active' : ''} onClick={() => setDockTab('log')}>
              📜 事件日志
            </button>
            <button className={dockTab === 'play' ? 'active' : ''} onClick={() => setDockTab('play')}>
              🎭 扮演角色
            </button>
            <button className={dockTab === 'inject' ? 'active' : ''} onClick={() => setDockTab('inject')}>
              ⚡ 注入台
            </button>
          </nav>
          <div className="dock-body">
            {dockTab === 'log' && <EventLog />}
            {dockTab === 'play' && (
              <PlayPanel
                chatTargetId={chatTargetId}
                chatTargetName={chatTargetName}
                onEndChat={() => setChatTargetId(null)}
              />
            )}
            {dockTab === 'inject' && <InjectionConsole />}
          </div>
        </div>
      )}
    </div>
  )
}

export default App
