import { useEffect, useRef, useState } from 'react'
import { Application, Container, Graphics, Text } from 'pixi.js'
import { fetchSummary } from '../api'
import type { SpeakEvent, TownState } from '../api'

const WORLD_SIZE = 20
const PAD = 28
const DOT_RADIUS = 7
const PLAYER_RADIUS = 7
const PLAYER_COLOR = 0xff8c00
const SPEECH_INTERVAL_MS = 2000
const BUBBLE_LIMIT = 2

interface GameViewProps {
  state: TownState | null
  selectedAgentId: string | null
  onSelectAgent: (id: string) => void
}

function colorForId(id: string): number {
  let h = 7
  for (let i = 0; i < id.length; i += 1) {
    h = (h * 31 + id.charCodeAt(i)) >>> 0
  }
  return h & 0xffffff
}

function makeBubble(text: string): Container {
  const bubble = new Container()
  const label = new Text({
    text,
    style: { fontSize: 11, fill: 0x0b1220, wordWrap: true, wordWrapWidth: 150 },
  })
  label.anchor.set(0.5, 1)
  const w = label.width
  const h = label.height
  const padX = 6
  const padY = 5
  const bg = new Graphics()
  bg
    .roundRect(-w / 2 - padX, -h - padY * 2, w + padX * 2, h + padY * 2, 6)
    .fill({ color: 0xf8fafc, alpha: 0.95 })
  label.position.set(0, -padY)
  bubble.addChild(bg, label)
  return bubble
}

export function GameView({ state, selectedAgentId, onSelectAgent }: GameViewProps) {
  const hostRef = useRef<HTMLDivElement | null>(null)

  const stateRef = useRef<TownState | null>(state)
  const selectedRef = useRef<string | null>(selectedAgentId)
  const onSelectRef = useRef(onSelectAgent)
  const speaksRef = useRef<SpeakEvent[]>([])
  const drawRef = useRef<() => void>(() => {})

  const [speaks, setSpeaks] = useState<SpeakEvent[]>([])

  stateRef.current = state
  selectedRef.current = selectedAgentId
  onSelectRef.current = onSelectAgent
  speaksRef.current = speaks

  useEffect(() => {
    let cancelled = false
    const load = async () => {
      try {
        const summary = await fetchSummary()
        if (cancelled) return
        const sorted = [...summary.speaks].sort((a, b) => a.tick - b.tick)
        setSpeaks(sorted.slice(-BUBBLE_LIMIT))
      } catch {
        // 气泡获取失败静默处理
      }
    }
    void load()
    const id = window.setInterval(load, SPEECH_INTERVAL_MS)
    return () => {
      cancelled = true
      window.clearInterval(id)
    }
  }, [])

  useEffect(() => {
    const host = hostRef.current
    if (!host) return

    let disposed = false
    let ready = false
    const app = new Application()
    let grid: Graphics
    let agents: Container
    let players: Container
    let bubbles: Container

    const draw = () => {
      if (!app.renderer || !grid || !agents || !players || !bubbles) return
      const w = app.screen.width
      const h = app.screen.height
      const scale = Math.max(
        1,
        Math.min((w - PAD * 2) / WORLD_SIZE, (h - PAD * 2) / WORLD_SIZE),
      )
      const ox = (w - scale * WORLD_SIZE) / 2
      const oy = (h - scale * WORLD_SIZE) / 2

      grid.clear()
      grid
        .rect(ox, oy, scale * WORLD_SIZE, scale * WORLD_SIZE)
        .fill({ color: 0x0b1220, alpha: 0.9 })
      for (let i = 0; i <= WORLD_SIZE; i += 1) {
        const px = ox + i * scale
        const py = oy + i * scale
        grid
          .moveTo(px, oy)
          .lineTo(px, oy + scale * WORLD_SIZE)
          .stroke({ width: 1, color: 0x2b3a55, alpha: 0.6 })
        grid
          .moveTo(ox, py)
          .lineTo(ox + scale * WORLD_SIZE, py)
          .stroke({ width: 1, color: 0x2b3a55, alpha: 0.6 })
      }

      agents.removeChildren().forEach((child) => child.destroy({ children: true }))
      players.removeChildren().forEach((child) => child.destroy({ children: true }))
      bubbles.removeChildren().forEach((child) => child.destroy({ children: true }))

      const current = stateRef.current
      if (!current) return
      const selected = selectedRef.current

      for (const id of Object.keys(current.agents)) {
        const agent = current.agents[id]
        const node = new Container()

        const dot = new Graphics()
        dot.circle(0, 0, DOT_RADIUS).fill(colorForId(id))
        if (id === selected) {
          dot.circle(0, 0, DOT_RADIUS + 4).stroke({ width: 2, color: 0xffffff })
        }
        dot.eventMode = 'static'
        dot.cursor = 'pointer'
        dot.on('pointerdown', () => onSelectRef.current(id))

        const label = new Text({ text: agent.name, style: { fontSize: 12, fill: 0xf8fafc } })
        label.anchor.set(0.5, 0)
        label.position.set(0, DOT_RADIUS + 3)
        label.eventMode = 'none'

        node.addChild(dot, label)
        node.position.set(ox + agent.x * scale, oy + agent.y * scale)
        agents.addChild(node)
      }

      for (const id of Object.keys(current.players)) {
        const player = current.players[id]
        const node = new Container()

        const diamond = new Graphics()
        diamond
          .poly([0, -PLAYER_RADIUS, PLAYER_RADIUS, 0, 0, PLAYER_RADIUS, -PLAYER_RADIUS, 0], true)
          .fill(PLAYER_COLOR)

        const label = new Text({ text: player.name, style: { fontSize: 12, fill: 0xfdba74 } })
        label.anchor.set(0.5, 0)
        label.position.set(0, PLAYER_RADIUS + 3)
        label.eventMode = 'none'

        node.addChild(diamond, label)
        node.position.set(ox + player.x * scale, oy + player.y * scale)
        players.addChild(node)
      }

      for (const speak of speaksRef.current) {
        const owner = speak.agent ?? ''
        const agent = current.agents[owner]
        const player = current.players[owner]
        let px: number | null = null
        let py: number | null = null
        if (agent) {
          px = agent.x
          py = agent.y
        } else if (player) {
          px = player.x
          py = player.y
        }
        if (px === null || py === null) continue
        const bubble = makeBubble(speak.text ?? '')
        bubble.position.set(ox + px * scale, oy + py * scale - DOT_RADIUS - 8)
        bubbles.addChild(bubble)
      }
    }

    drawRef.current = draw

    app
      .init({
        resizeTo: host,
        backgroundColor: 0x0f172a,
        antialias: true,
        autoDensity: true,
        resolution: Math.min(window.devicePixelRatio || 1, 2),
        preference: 'webgl',
      })
      .then(() => {
        if (disposed) {
          app.destroy(true, { children: true })
          return
        }
        ready = true
        host.appendChild(app.canvas)
        grid = new Graphics()
        agents = new Container()
        players = new Container()
        bubbles = new Container()
        app.stage.addChild(grid, agents, players, bubbles)
        app.renderer.on('resize', draw)
        draw()
      })
      .catch((err: unknown) => {
        console.error('PixiJS init failed', err)
      })

    return () => {
      disposed = true
      if (ready) {
        app.renderer.off('resize', draw)
        app.destroy(true, { children: true })
      }
    }
  }, [])

  useEffect(() => {
    drawRef.current()
  }, [state, selectedAgentId, speaks])

  return <div ref={hostRef} className="game-view" />
}
