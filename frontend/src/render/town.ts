/**
 * TownRenderer：把引擎状态渲染成「活的小镇」。
 *
 * 借鉴参考项目的动画概念（非照抄，程序化矢量自绘）：
 * - 角色平滑移动（位置 tween + 朝向 + 行走起伏）与 Y 排序遮挡（建筑前景裙边）
 * - 头顶对话气泡 / 动作 emoji 芯片 / LLM 思考指示
 * - 昼夜环境光（关键帧插值 multiply 叠加）+ 夜晚路灯/窗光
 * - 天气特效（云影 / 雨 / 雪 / 闪电，输入自 facts.weather）
 * - 点击居民选中（可观测面板联动）、点击地面行走、水波涟漪反馈
 *
 * 渲染层不持有任何游戏逻辑：状态全部来自 /state 与 SSE 事件流。
 */
import { Application, Container, Graphics, Rectangle, Sprite, Text, Texture } from 'pixi.js'
import type { Ticker } from 'pixi.js'
import type { MapContent, StreamEvent, TownState } from '../api'
import {
  ambientColor, clamp, daylightFactor, easeOutCubic, hexNum, makeGlowTexture,
  makeVignetteTexture, mixRgb, rgbToHex, shade,
} from './ambient'
import { drawMap } from './map'
import type { StaticItem } from './map'
import { WeatherFX, weatherFromFacts } from './weather'
import type { WeatherKind } from './weather'

const BODY_COLORS = ['#e0a83c', '#7fae5c', '#d97a9e', '#6f9fd8', '#9b8adf', '#d9c05c', '#5cb8b0', '#c98a5c']
const HAIR_COLORS = ['#5b4636', '#2f2a26', '#7a4a2b', '#3b3b45', '#8a6d3b']
const SKIN_COLORS = ['#f2c99b', '#e8b48a', '#f7d7b8']
const PLAYER_BODY = '#ff8c00'
const TWEEN_MS = 420
const SPEAK_TTL = 4600
const CHIP_TTL = 2600
const THINK_TTL = 12000
const HINT_TEXT = '本地玩家 player-1：WASD / 方向键移动 · 点击地面行走 · 点击居民查看'

const FALLBACK_MAP: MapContent = {
  schema_version: 1,
  world: { width: 20, height:20 },
  palette: {},
  roads: [],
  plaza: { center: [10, 10], radius: 3 },
  ponds: [],
  buildings: [],
  lamps: [],
  decor: [],
}

function hashId(id: string): number {
  let h = 7
  for (let i = 0; i < id.length; i += 1) h = (h * 31 + id.charCodeAt(i)) >>> 0
  return h
}

interface Entity {
  key: string
  id: string
  node: Container
  body: Container
  fromX: number
  fromY: number
  toX: number
  toY: number
  t: number
  moving: boolean
  dir: number
}

interface BubbleItem {
  node: Container
  born: number
  ttl: number
  h: number
}

interface Ripple {
  g: Graphics
  born: number
  x: number
  y: number
}

export interface TownRendererOptions {
  onSelectAgent: (id: string) => void
  onGroundClick: (x: number, y: number) => void
}

export class TownRenderer {
  private app: Application | null = null
  private ready = false
  private disposed = false
  private host: HTMLElement
  private opts: TownRendererOptions

  private ground = new Container()
  private worldLayer = new Container()
  private ambientLayer = new Container()
  private fxLayer = new Container()
  private glowLayer = new Container()
  private overlay = new Container()
  private toast = new Container()

  private ambientRect = new Graphics()
  private vignette = new Sprite()
  private glowTex = Texture.from(makeGlowTexture('#ffc36b'))
  private glowSprites: Sprite[] = []
  private windowGlows: Graphics[] = []
  private staticNodes: Container[] = []

  private weather = new WeatherFX()
  private lastWeather: WeatherKind = 'clear'

  private entities = new Map<string, Entity>()
  private bubbles = new Map<string, BubbleItem[]>()
  private thinking = new Map<string, { node: Container; born: number }>()
  private ripples: Ripple[] = []
  private ring = new Graphics()
  private selectedId: string | null = null

  private lastSeq = -1
  private gameSeconds = 8 * 3600
  private worldW = 20
  private worldH = 20
  private scale = 30
  private ox = 0
  private oy = 0

  constructor(host: HTMLElement, opts: TownRendererOptions) {
    this.host = host
    this.opts = opts
    this.app = new Application()
    this.app
      .init({
        resizeTo: host,
        background: 0x221b2e,
        antialias: true,
        autoDensity: true,
        resolution: Math.min(window.devicePixelRatio || 1, 2),
        preference: 'webgl',
      })
      .then(() => {
        if (this.disposed) {
          this.app?.destroy(true, { children: true })
          return
        }
        this.ready = true
        this.mount()
      })
      .catch((err: unknown) => {
        console.error('TownRenderer init failed', err)
      })
  }

  private mount(): void {
    const app = this.app
    if (!app) return
    this.host.appendChild(app.canvas)

    this.worldLayer.sortableChildren = true
    this.worldLayer.eventMode = 'static'
    this.worldLayer.hitArea = new Rectangle(0, 0, this.worldW, this.worldH)
    this.worldLayer.on('pointerdown', (ev) => {
      const local = this.worldLayer.toLocal(ev.global)
      const wx = local.x
      const wy = local.y
      if (wx < 0 || wy < 0 || wx > this.worldW || wy > this.worldH) return
      this.addRipple(wx, wy)
      this.opts.onGroundClick(Math.round(wx * 10) / 10, Math.round(wy * 10) / 10)
    })

    this.ambientRect.blendMode = 'multiply'
    this.ambientLayer.addChild(this.ambientRect)

    this.vignette.texture = Texture.from(makeVignetteTexture())
    this.vignette.blendMode = 'multiply'
    this.vignette.alpha = 0.85

    this.ring.visible = false
    this.overlay.addChild(this.ring)

    this.fxLayer.addChild(this.weather.container)

    app.stage.addChild(
      this.ground, this.worldLayer, this.ambientLayer,
      this.fxLayer, this.glowLayer, this.vignette, this.overlay, this.toast,
    )

    this.buildToast()
    this.setMap(null)

    app.renderer.on('resize', this.layout)
    app.ticker.add(this.tick)
    this.layout()
  }

  private buildToast(): void {
    const g = new Graphics()
    const label = new Text({ text: HINT_TEXT, style: { fontSize: 12, fill: 0xf6ead2 } })
    const padX = 10
    const padY = 6
    g.roundRect(0, 0, label.width + padX * 2, label.height + padY * 2, 8)
      .fill({ color: 0x2a2236, alpha: 0.72 })
    g.roundRect(0, 0, label.width + padX * 2, label.height + padY * 2, 8)
      .stroke({ width: 1, color: 0xc9a36a, alpha: 0.6 })
    label.position.set(padX, padY)
    this.toast.addChild(g, label)
    this.toast.position.set(12, 12)
  }

  setMap(map: MapContent | null): void {
    const content = map ?? FALLBACK_MAP
    for (const c of this.ground.children.slice()) {
      this.ground.removeChild(c)
      c.destroy({ children: true })
    }
    for (const n of this.staticNodes) {
      this.worldLayer.removeChild(n)
      n.destroy({ children: true })
    }
    this.staticNodes = []
    for (const s of this.glowSprites) {
      this.glowLayer.removeChild(s)
      s.destroy()
    }
    this.glowSprites = []
    for (const w of this.windowGlows) {
      this.glowLayer.removeChild(w)
      w.destroy()
    }
    this.windowGlows = []

    this.worldW = content.world.width
    this.worldH = content.world.height
    const drawn = drawMap(content, this.worldW, this.worldH)
    this.ground.addChild(drawn.ground)
    const items: StaticItem[] = drawn.items
    for (const it of items) {
      it.node.zIndex = it.z
      this.worldLayer.addChild(it.node)
      this.staticNodes.push(it.node)
    }
    for (const lamp of drawn.lamps) {
      const s = new Sprite(this.glowTex)
      s.blendMode = 'add'
      s.anchor.set(0.5)
      s.width = 1.8
      s.height = 1.8
      s.position.set(lamp.bulbX, lamp.bulbY)
      this.glowSprites.push(s)
      this.glowLayer.addChild(s)
    }
    for (const win of drawn.windows) {
      const w = new Graphics()
      w.roundRect(win.x - 0.05, win.y - 0.05, win.w + 0.1, win.h + 0.1, 0.06)
        .fill({ color: 0xffc36b, alpha: 0.5 })
      w.blendMode = 'add'
      this.windowGlows.push(w)
      this.glowLayer.addChild(w)
    }

    this.weather.setSize(this.worldW, this.worldH)
    this.worldLayer.hitArea = new Rectangle(0, 0, this.worldW, this.worldH)
    this.layout()
  }

  setState(state: TownState | null): void {
    if (state) {
      this.gameSeconds = state.clock.game_seconds
      const kind = weatherFromFacts(state.facts as Record<string, unknown> | undefined)
      if (kind !== this.lastWeather) {
        this.lastWeather = kind
        this.weather.setKind(kind)
      }
      this.syncEntities(state)
    }
  }

  select(id: string | null): void {
    this.selectedId = id
  }

  private syncEntities(state: TownState): void {
    const seen = new Set<string>()
    for (const [id, agent] of Object.entries(state.agents)) {
      const key = 'a:' + id
      seen.add(key)
      this.upsertEntity(key, id, agent.name, agent.x, agent.y, false)
    }
    for (const [sid, player] of Object.entries(state.players)) {
      const key = 'p:' + sid
      seen.add(key)
      this.upsertEntity(key, sid, player.name, player.x, player.y, true)
    }
    for (const [key, e] of this.entities) {
      if (!seen.has(key)) {
        this.worldLayer.removeChild(e.node)
        e.node.destroy({ children: true })
        this.entities.delete(key)
        this.bubbles.delete(key)
      }
    }
  }

  private upsertEntity(key: string, id: string, name: string, x: number, y: number, isPlayer: boolean): void {
    const existing = this.entities.get(key)
    if (existing) {
      const cx = this.displayX(existing)
      const cy = this.displayY(existing)
      if (Math.abs(cx - x) > 0.01 || Math.abs(cy - y) > 0.01) {
        existing.fromX = cx
        existing.fromY = cy
        existing.toX = x
        existing.toY = y
        existing.t = 0
        existing.moving = true
      }
      return
    }
    const { node, body } = this.makeCharacter(name, id, isPlayer)
    this.worldLayer.addChild(node)
    const e: Entity = {
      key, id, node, body,
      fromX: x, fromY: y, toX: x, toY: y, t: 1, moving: false, dir: 1,
    }
    this.entities.set(key, e)
  }

  private displayX(e: Entity): number {
    const f = easeOutCubic(e.t)
    return e.fromX + (e.toX - e.fromX) * f
  }

  private displayY(e: Entity): number {
    const f = easeOutCubic(e.t)
    return e.fromY + (e.toY - e.fromY) * f
  }

  private makeCharacter(name: string, id: string, isPlayer: boolean): { node: Container; body: Container } {
    const idx = hashId(id)
    const bodyHex = hexNum(isPlayer ? PLAYER_BODY : BODY_COLORS[idx % BODY_COLORS.length])
    const hairHex = hexNum(HAIR_COLORS[idx % HAIR_COLORS.length])
    const skinHex = hexNum(SKIN_COLORS[idx % SKIN_COLORS.length])

    const node = new Container()
    const body = new Container()

    const g = new Graphics()
    // 影子
    g.ellipse(0, 0.04, 0.26, 0.09).fill({ color: 0x000000, alpha: 0.22 })
    // 腿
    g.roundRect(-0.15, -0.2, 0.12, 0.2, 0.05).fill({ color: shade(bodyHex, -0.35) })
    g.roundRect(0.03, -0.2, 0.12, 0.2, 0.05).fill({ color: shade(bodyHex, -0.35) })
    node.addChild(g)

    // 身体
    const bg = new Graphics()
    bg.roundRect(-0.24, -0.62, 0.48, 0.46, 0.13).fill({ color: bodyHex })
    bg.roundRect(-0.24, -0.62, 0.48, 0.46, 0.13).stroke({ width: 0.03, color: shade(bodyHex, -0.35) })
    if (isPlayer) {
      bg.roundRect(-0.18, -0.56, 0.36, 0.34, 0.1).stroke({ width: 0.03, color: 0xfff2dc })
    }
    body.addChild(bg)

    // 头（头发 + 脸 + 刘海 + 眼睛）
    const head = new Graphics()
    head.circle(0, -0.76, 0.175).fill({ color: hairHex })
    head.circle(0, -0.72, 0.145).fill({ color: skinHex })
    head.circle(0, -0.83, 0.08).fill({ color: hairHex })
    head.circle(-0.05, -0.71, 0.02).fill({ color: 0x33241a })
    head.circle(0.05, -0.71, 0.02).fill({ color: 0x33241a })
    body.addChild(head)

    // 玩家小王冠
    if (isPlayer) {
      const crown = new Graphics()
      crown.poly([-0.09, -0.98, 0.09, -0.98, 0.05, -1.07, 0, -1.0, -0.05, -1.07], true)
        .fill({ color: 0xf2d06b })
      body.addChild(crown)
    }

    node.addChild(body)

    // 名字标签
    const label = new Text({
      text: name,
      style: { fontSize: 0.22, fill: 0x3a2e1f, stroke: { color: 0xfff8e8, width: 2 } },
    })
    label.anchor.set(0.5, 0)
    label.position.set(0, 0.12)
    node.addChild(label)

    // 命中区（点击选中）
    const hit = new Graphics()
    hit.circle(0, -0.42, 0.55).fill({ color: 0xffffff, alpha: 0.001 })
    hit.eventMode = 'static'
    hit.cursor = 'pointer'
    hit.on('pointerdown', (ev) => {
      ev.stopPropagation()
      this.opts.onSelectAgent(id)
    })
    node.addChild(hit)

    return { node, body }
  }

  pushEvent(ev: StreamEvent): void {
    if (typeof ev.seq === 'number' && ev.seq <= this.lastSeq) return
    if (typeof ev.seq === 'number') this.lastSeq = ev.seq
    const payload = (ev.payload ?? {}) as Record<string, unknown>
    const agentKey = ev.agent_id ? 'a:' + String(ev.agent_id) : null
    switch (ev.type) {
      case 'agent.speak': {
        const key = agentKey ?? null
        const text = String(payload.text ?? '')
        if (key && text) this.addBubble(key, text, SPEAK_TTL, 'speak')
        break
      }
      case 'player.speak': {
        const sid = String(payload.source_id ?? '')
        const text = String(payload.text ?? '')
        if (sid && text) this.addBubble('p:' + sid, text, SPEAK_TTL, 'speak')
        break
      }
      case 'agent.act': {
        if (!agentKey) break
        const kind = String(payload.kind ?? '')
        const chip: Record<string, [string, string]> = {
          move: ['👣', '走过去'],
          move_away: ['💨', '避开人群'],
          idle: ['💤', '发呆'],
        }
        const c = chip[kind] ?? ['🌀', kind || '行动']
        this.addBubble(agentKey, c[0] + ' ' + c[1], CHIP_TTL, 'chip')
        break
      }
      case 'agent.decide': {
        if (agentKey && payload.gated_from_speak) {
          this.addBubble(agentKey, '🗣️ 想说话', CHIP_TTL, 'chip-faint')
        }
        break
      }
      case 'llm.request': {
        if (agentKey && !this.thinking.has(agentKey)) {
          const node = new Container()
          const label = new Text({ text: '💭', style: { fontSize: 17, fill: 0xf6ead2 } })
          label.anchor.set(0.5)
          node.addChild(label)
          this.overlay.addChild(node)
          this.thinking.set(agentKey, { node, born: performance.now() })
        }
        break
      }
      case 'llm.response': {
        if (agentKey) this.removeThinking(agentKey)
        break
      }
      default:
        break
    }
  }

  private removeThinking(key: string): void {
    const item = this.thinking.get(key)
    if (item) {
      this.overlay.removeChild(item.node)
      item.node.destroy({ children: true })
      this.thinking.delete(key)
    }
  }

  private addBubble(key: string, text: string, ttl: number, kind: 'speak' | 'chip' | 'chip-faint'): void {
    // 屏幕空间像素气泡：字体可读，不随世界缩放
    const node = new Container()
    const label = new Text({
      text,
      style: kind === 'chip' || kind === 'chip-faint'
        ? { fontSize: 12, fill: 0x4a3a26 }
        : { fontSize: 13, fill: 0x2f2418, wordWrap: true, wordWrapWidth: 150 },
    })
    const w = Math.min(label.width, 150)
    const h = label.height
    const padX = kind === 'speak' ? 9 : 7
    const padY = kind === 'speak' ? 6 : 4
    const bg = new Graphics()
    if (kind === 'speak') {
      bg.roundRect(-padX, -h - padY, w + padX * 2, h + padY * 2, 9)
        .fill({ color: 0xfffaf0, alpha: 0.97 })
      bg.roundRect(-padX, -h - padY, w + padX * 2, h + padY * 2, 9)
        .stroke({ width: 1.5, color: 0xc9a36a })
      bg.poly([-6, -2, 6, -2, 0, 8], true).fill({ color: 0xfffaf0, alpha: 0.97 })
    } else {
      const tint = kind === 'chip-faint' ? 0xe8e2d4 : 0xfdf3e0
      bg.roundRect(-padX, -h - padY, w + padX * 2, h + padY * 2, (h + padY * 2) / 2)
        .fill({ color: tint, alpha: 0.95 })
      bg.roundRect(-padX, -h - padY, w + padX * 2, h + padY * 2, (h + padY * 2) / 2)
        .stroke({ width: 1.2, color: 0xb98a52 })
      if (kind === 'chip-faint') label.alpha = 0.75
    }
    const shadow = new Graphics()
    shadow.roundRect(-padX + 2, -h - padY + 3, w + padX * 2, h + padY * 2, 9)
      .fill({ color: 0x000000, alpha: 0.16 })
    node.addChild(shadow)
    node.addChild(bg)
    label.anchor.set(0, 1)
    label.position.set(0, -padY)
    node.addChild(label)
    this.overlay.addChild(node)

    const items = this.bubbles.get(key) ?? []
    while (items.length >= 3) {
      const old = items.shift()
      if (old) {
        this.overlay.removeChild(old.node)
        old.node.destroy({ children: true })
      }
    }
    items.push({ node, born: performance.now(), ttl, h: h + padY * 2 + 10 })
    this.bubbles.set(key, items)
  }

  private addRipple(x: number, y: number): void {
    const g = new Graphics()
    g.circle(0, 0, 0.1).stroke({ width: 0.06, color: 0xfff6df, alpha: 0.8 })
    g.position.set(x, y)
    this.fxLayer.addChild(g)
    this.ripples.push({ g, born: performance.now(), x, y })
  }

  private layout = (): void => {
    const app = this.app
    if (!app || !this.ready) return
    const w = app.screen.width
    const h = app.screen.height
    const pad = 14
    this.scale = Math.max(4, Math.min((w - pad * 2) / this.worldW, (h - pad * 2) / this.worldH))
    this.ox = (w - this.scale * this.worldW) / 2
    this.oy = (h - this.scale * this.worldH) / 2
    for (const layer of [this.ground, this.worldLayer, this.fxLayer, this.glowLayer]) {
      layer.scale.set(this.scale)
      layer.position.set(this.ox, this.oy)
    }
    this.vignette.width = w
    this.vignette.height = h
  }

  private tick = (ticker: Ticker): void => {
    const dt = ticker.deltaMS
    const now = ticker.lastTime
    const state = this.entities

    // 实体插值 + 朝向 + 行走起伏 + Y 排序
    for (const e of state.values()) {
      e.t = Math.min(1, e.t + dt / TWEEN_MS)
      const x = this.displayX(e)
      const y = this.displayY(e)
      e.node.position.set(x, y)
      e.node.zIndex = y
      const dx = e.toX - e.fromX
      if (Math.abs(dx) > 0.02) e.dir = dx > 0 ? 1 : -1
      e.body.scale.x = e.dir
      const bob = e.moving && e.t < 1 ? Math.abs(Math.sin(now / 85)) * 0.055 : 0
      e.body.position.y = -bob
      if (e.t >= 1) e.moving = false
    }

    // 气泡堆叠与生命周期（屏幕空间像素）
    for (const [key, items] of this.bubbles) {
      const e = state.get(key)
      if (!e) {
        for (const it of items) {
          this.overlay.removeChild(it.node)
          it.node.destroy({ children: true })
        }
        this.bubbles.delete(key)
        continue
      }
      let bottom = this.oy + (e.node.y - 1.02) * this.scale
      let offset = 0
      for (let i = items.length - 1; i >= 0; i -= 1) {
        const it = items[i]
        const age = now - it.born
        if (age > it.ttl) {
          this.overlay.removeChild(it.node)
          it.node.destroy({ children: true })
          items.splice(i, 1)
          continue
        }
        it.node.alpha = clamp(Math.min(age / 140, (it.ttl - age) / 320), 0, 1)
        it.node.position.set(this.ox + e.node.x * this.scale, bottom - offset - it.h)
        offset += it.h + 8
      }
      if (items.length === 0) this.bubbles.delete(key)
    }

    // 思考指示
    for (const [key, item] of this.thinking) {
      const e = state.get(key)
      const age = now - item.born
      if (age > THINK_TTL || !e) {
        this.removeThinking(key)
        continue
      }
      item.node.alpha = 0.55 + 0.45 * Math.abs(Math.sin(now / 170))
      item.node.position.set(this.ox + e.node.x * this.scale, this.oy + (e.node.y - 1.25) * this.scale)
    }

    // 选中环
    const selected = this.selectedId ? state.get('a:' + this.selectedId) : undefined
    if (selected) {
      const sx = this.ox + selected.node.x * this.scale
      const sy = this.oy + (selected.node.y - 0.3) * this.scale
      const r = 0.62 * this.scale
      this.ring.clear()
      this.ring.circle(sx, sy, r).stroke({ width: 2, color: 0xffffff, alpha: 0.95 })
      this.ring.circle(sx, sy, r * 1.12).stroke({ width: 1, color: 0xf2d06b, alpha: 0.5 + 0.3 * Math.sin(now / 260) })
      this.ring.visible = true
    } else {
      this.ring.visible = false
    }

    // 涟漪
    for (let i = this.ripples.length - 1; i >= 0; i -= 1) {
      const r = this.ripples[i]
      const age = now - r.born
      if (age > 520) {
        this.fxLayer.removeChild(r.g)
        r.g.destroy()
        this.ripples.splice(i, 1)
        continue
      }
      r.g.clear()
      const t = age / 520
      r.g.circle(0, 0, 0.12 + t * 0.85).stroke({ width: 0.05 * (1 - t) + 0.015, color: 0xfff6df, alpha: 0.7 * (1 - t) })
      r.g.position.set(r.x, r.y)
    }

    // 昼夜环境光
    let amb = ambientColor(this.gameSeconds)
    if (this.weather.flashGlow > 0.02) {
      amb = mixRgb(amb, { r: 255, g: 252, b: 240 }, this.weather.flashGlow * 0.3)
    }
    const w = this.app ? this.app.screen.width : 1
    const h = this.app ? this.app.screen.height : 1
    this.ambientRect.clear()
    this.ambientRect.rect(0, 0, w, h).fill({ color: rgbToHex(amb) })

    const night = 1 - daylightFactor(ambientColor(this.gameSeconds))
    const glowAlpha = Math.max(night * 1.05, this.weather.flashGlow * 0.4)
    for (const s of this.glowSprites) s.alpha = glowAlpha * 0.85
    for (const wg of this.windowGlows) wg.alpha = glowAlpha * 0.75

    this.weather.update(dt)
  }

  /** 调试：按名取层容器（无头测试逐层开关用）。 */
  debugLayer(name: string): Container | null {
    switch (name) {
      case 'ground':
        return this.ground
      case 'world':
        return this.worldLayer
      case 'ambient':
        return this.ambientLayer
      case 'fx':
        return this.fxLayer
      case 'glow':
        return this.glowLayer
      case 'ui':
        return this.overlay
      case 'vignette':
        return this.vignette
      case 'toast':
        return this.toast
      default:
        return null
    }
  }

  destroy(): void {
    this.disposed = true
    const app = this.app
    if (app && this.ready) {
      app.renderer.off('resize', this.layout)
      app.ticker.remove(this.tick)
      app.destroy(true, { children: true })
    }
    this.app = null
  }
}
