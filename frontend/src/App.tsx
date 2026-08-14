import { useEffect, useState } from 'react'
import { fetchState } from './api'
import type { TownState } from './api'
import { AgentList } from './components/AgentList'
import { EventLog } from './components/EventLog'
import { GameView } from './components/GameView'
import { InjectionConsole } from './components/InjectionConsole'
import { ObservationPanel } from './components/ObservationPanel'
import { PlayPanel } from './components/PlayPanel'
import './App.css'

const STATE_INTERVAL_MS = 500

function App() {
  const [state, setState] = useState<TownState | null>(null)
  const [selectedAgentId, setSelectedAgentId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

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

  return (
    <div className="app">
      <header className="app-header">
        <h1>AI 小镇</h1>
        <div className="clock">
          {state ? (
            <>
              <span>tick {state.clock.tick}</span>
              <span>游戏秒 {state.clock.game_seconds.toFixed(1)}</span>
              <span>{state.clock.ts_game}</span>
            </>
          ) : (
            <span>连接中…</span>
          )}
        </div>
      </header>
      {error && <div className="error-bar">{error}</div>}
      <main className="app-main">
        <GameView
          state={state}
          selectedAgentId={selectedAgentId}
          onSelectAgent={setSelectedAgentId}
        />
        <div className="app-sidebar">
          <AgentList
            agents={agents}
            selectedAgentId={selectedAgentId}
            onSelectAgent={setSelectedAgentId}
          />
          <ObservationPanel selectedAgentId={selectedAgentId} />
        </div>
      </main>
      <div className="app-bottom">
        <PlayPanel />
        <InjectionConsole />
      </div>
      <EventLog />
    </div>
  )
}

export default App
