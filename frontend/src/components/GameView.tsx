import { useEffect, useRef } from 'react'
import type { StreamEvent, TownState } from '../api'
import { fetchMap, sendInput, streamEvents } from '../api'
import { TownRenderer } from '../render/town'

const LOCAL_PLAYER = 'player-1'
const KEY_STEP = 0.7
const MOVE_INTERVAL_MS = 200
const DEFAULT_POS = { x: 10, y: 10 }
const WORLD = 20

interface GameViewProps {
  state: TownState | null
  selectedAgentId: string | null
  onSelectAgent: (id: string) => void
}

function clampWorld(v: number): number {
  return Math.min(WORLD - 1, Math.max(0, v))
}

export function GameView({ state, selectedAgentId, onSelectAgent }: GameViewProps) {
  const hostRef = useRef<HTMLDivElement | null>(null)
  const rendererRef = useRef<TownRenderer | null>(null)
  const stateRef = useRef<TownState | null>(null)
  const onSelectRef = useRef(onSelectAgent)
  stateRef.current = state
  onSelectRef.current = onSelectAgent

  useEffect(() => {
    const host = hostRef.current
    if (!host) return

    const moveLocal = (x: number, y: number): void => {
      void sendInput({
        kind: 'player',
        source_id: LOCAL_PLAYER,
        action: 'move',
        x: Math.round(clampWorld(x) * 10) / 10,
        y: Math.round(clampWorld(y) * 10) / 10,
      }).catch(() => {
        // 移动失败（如越界）静默处理，下一拍状态会纠正显示
      })
    }

    const renderer = new TownRenderer(host, {
      onSelectAgent: (id) => onSelectRef.current(id),
      onGroundClick: moveLocal,
    })
    // 调试句柄：无头测试可逐层开关定位渲染问题
    ;(window as unknown as Record<string, unknown>).__town = renderer
    rendererRef.current = renderer
    void fetchMap()
      .then((m) => renderer.setMap(m))
      .catch(() => renderer.setMap(null))

    const closeStream = streamEvents((ev: StreamEvent) => renderer.pushEvent(ev))

    const held = new Set<string>()
    const KEYMAP: Record<string, string> = {
      arrowup: 'up',
      w: 'up',
      arrowdown: 'down',
      s: 'down',
      arrowleft: 'left',
      a: 'left',
      arrowright: 'right',
      d: 'right',
    }
    const isEditable = (t: EventTarget | null): boolean =>
      t instanceof HTMLInputElement || t instanceof HTMLTextAreaElement || t instanceof HTMLSelectElement

    const onKeyDown = (e: KeyboardEvent) => {
      const dir = KEYMAP[e.key.toLowerCase()]
      if (!dir || isEditable(e.target)) return
      held.add(dir)
      e.preventDefault()
    }
    const onKeyUp = (e: KeyboardEvent) => {
      held.delete(KEYMAP[e.key.toLowerCase()] ?? '')
    }

    const timer = window.setInterval(() => {
      let dx = 0
      let dy = 0
      if (held.has('left')) dx -= 1
      if (held.has('right')) dx += 1
      if (held.has('up')) dy -= 1
      if (held.has('down')) dy += 1
      if (dx === 0 && dy === 0) return
      // 对角移动归一化，保持速度一致
      const len = dx !== 0 && dy !== 0 ? Math.SQRT2 : 1
      const s = stateRef.current
      const p = s?.players?.[LOCAL_PLAYER] ?? DEFAULT_POS
      moveLocal(p.x + (dx * KEY_STEP) / len, p.y + (dy * KEY_STEP) / len)
    }, MOVE_INTERVAL_MS)

    window.addEventListener('keydown', onKeyDown)
    window.addEventListener('keyup', onKeyUp)

    return () => {
      window.removeEventListener('keydown', onKeyDown)
      window.removeEventListener('keyup', onKeyUp)
      window.clearInterval(timer)
      closeStream()
      renderer.destroy()
      rendererRef.current = null
    }
  }, [])

  useEffect(() => {
    rendererRef.current?.setState(state)
  }, [state])

  useEffect(() => {
    rendererRef.current?.select(selectedAgentId)
  }, [selectedAgentId])

  return <div ref={hostRef} className="game-view" />
}
