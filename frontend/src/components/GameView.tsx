import { useEffect, useRef } from 'react'
import type { StreamEvent, TownState } from '../api'
import { fetchMap, sendInput, streamEvents } from '../api'
import { TownRenderer } from '../render/town'

const LOCAL_PLAYER = 'player-1'
const KEY_STEP = 0.7
const MOVE_INTERVAL_MS = 200
const DEFAULT_POS = { x: 10, y: 7 }
const WORLD = 20
// 定向聊天：距离 NPC 多近算「走到旁边」（进入可聊距离）
const CHAT_REACH = 1.3

import type { Selected } from '../App'

interface GameViewProps {
  state: TownState | null
  selected: Selected | null
  /** 当前聊天对象（NPC id）：设置后角色自动走向该 NPC */
  chatTargetId: string | null
  onSelect: (id: string, kind: 'agent' | 'player' | 'ai') => void
  onChatAgent: (id: string) => void
}

function clampWorld(v: number): number {
  return Math.min(WORLD - 1, Math.max(0, v))
}

export function GameView({ state, selected, chatTargetId, onSelect, onChatAgent }: GameViewProps) {
  const hostRef = useRef<HTMLDivElement | null>(null)
  const rendererRef = useRef<TownRenderer | null>(null)
  const stateRef = useRef<TownState | null>(null)
  const onSelectRef = useRef(onSelect)
  const onChatAgentRef = useRef(onChatAgent)
  const chatTargetRef = useRef<string | null>(null)
  stateRef.current = state
  onSelectRef.current = onSelect
  onChatAgentRef.current = onChatAgent
  chatTargetRef.current = chatTargetId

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
      onSelectAgent: (id, kind) => onSelectRef.current(id, kind),
      onGroundClick: moveLocal,
      onChatAgent: (id) => onChatAgentRef.current(id),
    })
    // 调试句柄：无头测试可逐层开关定位渲染问题
    ;(window as unknown as Record<string, unknown>).__town = renderer
    rendererRef.current = renderer
    void fetchMap()
      .then((m) => renderer.setMap(m))
      .catch(() => renderer.setMap(null))

    // 修复：玩家初始不可见——挂载时上报一次出生点，把玩家落成世界实体（后端 players 为空时）。
    // 后端 _player_move 幂等（已存在则移动），若服务端已登记玩家位置则只是原地刷新。
    const initial = stateRef.current?.players?.[LOCAL_PLAYER]
    if (!initial) {
      moveLocal(DEFAULT_POS.x, DEFAULT_POS.y)
    }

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
      const s = stateRef.current
      const p = s?.players?.[LOCAL_PLAYER] ?? DEFAULT_POS
      if (dx === 0 && dy === 0) {
        // 定向聊天：自动走到 NPC 旁边（手动按键优先）
        const targetId = chatTargetRef.current
        const npc = targetId ? s?.agents[targetId] : undefined
        if (npc) {
          const d = Math.hypot(npc.x - p.x, npc.y - p.y)
          if (d > CHAT_REACH) {
            moveLocal(p.x + ((npc.x - p.x) / d) * KEY_STEP, p.y + ((npc.y - p.y) / d) * KEY_STEP)
          }
        }
        return
      }
      // 对角移动归一化，保持速度一致
      const len = dx !== 0 && dy !== 0 ? Math.SQRT2 : 1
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
    rendererRef.current?.select(selected)
  }, [selected])

  useEffect(() => {
    rendererRef.current?.setChatTarget(chatTargetId)
  }, [chatTargetId])

  return <div ref={hostRef} className="game-view" />
}
