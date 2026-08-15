import { useEffect, useRef } from 'react'
import type { StreamEvent, TownState } from '../api'
import { fetchMap, sendInput, streamEvents } from '../api'
import { TownRenderer } from '../render/town'

const LOCAL_PLAYER = 'player-1'
const KEY_STEP = 0.7
const MOVE_INTERVAL_MS = 200
// F-12：地图世界尺寸的兜底值（/map 返回前或加载失败时使用；与 town.ts 默认 worldW/worldH=20 一致）。
const FALLBACK_WORLD = { width: 20, height: 20 }
// 定向聊天：距离 NPC 多近算「走到旁边」（进入可聊距离）
const CHAT_REACH = 1.3

// 把单轴坐标夹到 [0, size-1]（世界网格索引范围）
function clampAxis(size: number, v: number): number {
  return Math.min(size - 1, Math.max(0, v))
}

// 世界中心出生点（地图未加载时用 20x20 兜底 → (10, 10)）
function worldCenter(world: { width: number; height: number }): { x: number; y: number } {
  return { x: world.width / 2, y: world.height / 2 }
}

import type { Selected } from '../App'

interface GameViewProps {
  state: TownState | null
  selected: Selected | null
  /** 当前聊天对象（NPC id）：设置后角色自动走向该 NPC */
  chatTargetId: string | null
  onSelect: (id: string, kind: 'agent' | 'player' | 'ai') => void
  onChatAgent: (id: string) => void
}

export function GameView({ state, selected, chatTargetId, onSelect, onChatAgent }: GameViewProps) {
  const hostRef = useRef<HTMLDivElement | null>(null)
  const rendererRef = useRef<TownRenderer | null>(null)
  const stateRef = useRef<TownState | null>(null)
  const onSelectRef = useRef(onSelect)
  const onChatAgentRef = useRef(onChatAgent)
  const chatTargetRef = useRef<string | null>(null)
  // F-12：真实地图世界尺寸（/map 成功后写入；此前用 20x20 兜底）
  const worldRef = useRef(FALLBACK_WORLD)
  // F-12：出生点是否已上报（StrictMode 双挂载 + fetchMap 竞态下只上报一次）
  const reportedSpawnRef = useRef(false)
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
        x: Math.round(clampAxis(worldRef.current.width, x) * 10) / 10,
        y: Math.round(clampAxis(worldRef.current.height, y) * 10) / 10,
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
      .then((m) => {
        worldRef.current = { width: m.world.width, height: m.world.height }
        renderer.setMap(m).catch((e: unknown) => console.warn('setMap(real) failed:', e))
        // F-12：出生点上报移到地图尺寸已知之后——非 20x20 地图若先按兜底中心 (10,10)
        // 出生可能越界被后端 in_bounds 拒绝。reportedSpawnRef 防 StrictMode 双挂载/竞态重复上报。
        if (!reportedSpawnRef.current) {
          reportedSpawnRef.current = true
          const initial = stateRef.current?.players?.[LOCAL_PLAYER]
          if (!initial) {
            const c = worldCenter(worldRef.current)
            moveLocal(c.x, c.y)
          }
        }
      })
      .catch((e: unknown) => {
        console.warn('fetchMap failed, 使用兜底空地图:', e)
        renderer.setMap(null).catch((e2: unknown) => console.warn('setMap(null) failed:', e2))
      })

    const closeStream = streamEvents(
      (ev: StreamEvent) => renderer.pushEvent(ev),
      undefined,
      // F-7：SSE 重连边界复位 seq 游标，避免全量重放被误判为重启或丢弃新事件。
      () => renderer.resetSeq(),
    )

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
      const p = s?.players?.[LOCAL_PLAYER] ?? worldCenter(worldRef.current)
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
