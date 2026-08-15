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
  ambientColor, clamp, daylightFactor, easeOutCubic, makeGlowTexture,
  makeVignetteTexture, mixRgb, rgbToHex,
} from './ambient'
import { drawMap } from './map'
import {
  characterFor, ensureTexture, loadTileSets, lpcWalkFrames, type LpcDir,
} from './tiles'
import type { StaticItem } from './map'
import { SmokeFX } from './smoke'
import { WeatherFX, weatherFromFacts } from './weather'
import type { WeatherKind } from './weather'
import { zh } from '../zh'

const TWEEN_MS = 420
const SPEAK_TTL = 4600
const CHIP_TTL = 2600
const THINK_TTL = 12000

const FALLBACK_MAP: MapContent = {
  schema_version: 1,
  world: { width: 20, height:20 },
  palette: {},
  roads: [],
  plaza: { rect: [8, 8, 4, 4] },
  farms: [],
  ponds: [],
  buildings: [],
  lamps: [],
  decor: [],
}

interface Entity {
  key: string
  id: string
  node: Container
  body: Container
  sprite: Sprite
  baseScale: { v: number }
  fromX: number
  fromY: number
  toX: number
  toY: number
  t: number
  moving: boolean
  dir: number
  animDir: LpcDir
  frames: Record<LpcDir, Texture[]>
  animFrame: number
  animT: number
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

// 点击/选中类型：居民 | 人类玩家 | AI 化身（AI 化身不是居民，点击不能走 fetchAgent）
export type SelectKind = 'agent' | 'player' | 'ai'

export interface TownRendererOptions {
  onSelectAgent: (id: string, kind: SelectKind) => void
  onGroundClick: (x: number, y: number) => void
  /** 点击 NPC 旁弹框的「聊天」按钮（App 层进入/退出定向聊天） */
  onChatAgent: (id: string) => void
}

// 选中目标（结构与 App.Selected 兼容，避免渲染层反向依赖 React 组件）
export interface SelTarget {
  kind: SelectKind
  id: string
}

export class TownRenderer {
  private app: Application | null = null
  private ready = false
  private disposed = false
  // app.init 完成前到达的 setMap 在此停放：Pixi Application 初始化前的素材加载
  // 续体在 headless 环境下可能永久挂起，导致真实地图始终不落地（round15 修复续）
  private readyResolvers: Array<() => void> = []
  private host: HTMLElement
  private opts: TownRendererOptions

  private ground = new Container()
  private worldLayer = new Container()
  private ambientLayer = new Container()
  private fxLayer = new Container()
  private glowLayer = new Container()
  private overlay = new Container()

  private ambientRect = new Graphics()
  private vignette = new Sprite()
  private glowTex = Texture.from(makeGlowTexture('#ffc36b'))
  private glowSprites: Sprite[] = []
  private windowGlows: Graphics[] = []
  private staticNodes: Container[] = []

  private weather = new WeatherFX()
  private lastWeather: WeatherKind = 'clear'
  private smoke = new SmokeFX()

  private entities = new Map<string, Entity>()
  private bubbles = new Map<string, BubbleItem[]>()
  private thinking = new Map<string, { node: Container; born: number }>()
  private ripples: Ripple[] = []
  private ring = new Graphics()
  private selected: SelTarget | null = null

  // NPC 旁弹框（选中时出现「💬 聊天」按钮）+ 聊天对象头顶的聊天标记
  private popup: Container | null = null
  private popupKey: string | null = null
  private popupLabel: Text | null = null
  private popupBg: Graphics | null = null
  private chatTargetKey: string | null = null
  private chatMark: Container | null = null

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
    // F-6：把 Application 存到局部变量——init() 是异步的，destroy() 可能在 resolve 前
    // 把 this.app 置 null；then 回调必须用局部 app 才能销毁孤儿 Application（否则泄漏 WebGL 上下文）。
    const app = new Application()
    this.app = app
    app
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
          app.destroy(true, { children: true })
          this.app = null
          return
        }
        this.ready = true
        this.mount()
      })
      .catch((err: unknown) => {
        console.error('TownRenderer init failed', err)
        // F-6：init reject 且此时已被 destroy（disposed）→ 用构造时的局部 app 销毁孤儿
        // Application 并把 this.app 置空，避免 WebGL 上下文泄漏（与 .then 的 disposed 分支对称）。
        if (this.disposed) {
          app.destroy(true, { children: true })
          this.app = null
        }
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
    this.fxLayer.addChild(this.smoke.container)

    app.stage.addChild(
      this.ground, this.worldLayer, this.ambientLayer,
      this.fxLayer, this.glowLayer, this.vignette, this.overlay,
    )

    void this.setMap(null)

    app.renderer.on('resize', this.layout)
    app.ticker.add(this.tick)
    this.layout()
    // 放行 app.init 前到达的 setMap（此时渲染管线已就绪，素材可以正常加载）
    for (const resolve of this.readyResolvers.splice(0)) resolve()
  }

  private mapSeq = 0
  // 最近一次真实地图调用的 seq（>0 表示真实地图已入场或在途）；
  // mount() 在 app.init 异步完成后调用的兜底 setMap(null) 不得覆盖真实地图。
  private realMapSeq = 0

  async setMap(map: MapContent | null): Promise<void> {
    // 竞态守卫（游玩 agent 反馈 + round15 修复）：绘制分「等待阶段」与「提交阶段」，
    // 一切突变（清旧节点 / 写 worldW / worldH / addChild）都挪到 seq 守卫通过后的
    // 提交段同步完成——旧实现先 eager 写 worldW 再 await，后到的兜底调用会盖掉
    // 已在途/已应用的真实地图；另外真实地图始终压过兜底空图。
    // 真实地图已就位或在途时，兜底空图直接放弃——且必须在不翻动 mapSeq 的前提下
    // 放弃（seq 作废会连带杀死停放着等待的就绪态真实调用）。
    if (map === null && this.realMapSeq > 0) return
    const seq = ++this.mapSeq
    if (map !== null) {
      this.realMapSeq = Math.max(this.realMapSeq, seq)
    }
    const content = map ?? FALLBACK_MAP
    const w = content.world.width
    const h = content.world.height

    // app.init 未完成时先停放：此时创建的素材加载续体可能不兑现（见 readyResolvers 注释）
    if (!this.ready) {
      await new Promise<void>((resolve) => {
        this.readyResolvers.push(resolve)
      })
      if (this.disposed || seq !== this.mapSeq) return
    }

    // 等待阶段（无副作用）：异步加载 LPC tile 素材（失败则回退纯色草地）
    let tileSets: Record<string, Texture> | undefined
    try {
      tileSets = await loadTileSets()
    } catch {
      tileSets = undefined
    }
    if (this.disposed || seq !== this.mapSeq) return  // 已销毁或已有更新的 setMap，放弃
    const drawn = await drawMap(content, w, h, tileSets)
    if (this.disposed || seq !== this.mapSeq) return

    // 提交阶段（全部同步，不可被打断）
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
    for (const wgi of this.windowGlows) {
      this.glowLayer.removeChild(wgi)
      wgi.destroy()
    }
    this.windowGlows = []

    this.worldW = w
    this.worldH = h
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
    this.smoke.setChimneys(drawn.chimneys)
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

  select(sel: SelTarget | null): void {
    this.selected = sel
    // 选中居民 → 在 NPC 旁弹操作框（💬 聊天）；选中玩家/取消 → 收起弹框
    if (sel?.kind === 'agent') {
      this.ensurePopup('a:' + sel.id)
    } else {
      this.destroyPopup()
    }
  }

  /** 设置聊天对象：NPC 头顶显示 💬 标记，弹框按钮切换为「结束聊天」。 */
  setChatTarget(id: string | null): void {
    const key = id ? 'a:' + id : null
    this.chatTargetKey = key
    this.syncChatMark()
    if (this.popup && this.popupKey) this.refreshPopupLabel()
    else if (key) this.ensurePopup(key)
  }

  private destroyPopup(): void {
    if (this.popup) {
      this.overlay.removeChild(this.popup)
      this.popup.destroy({ children: true })
    }
    this.popup = null
    this.popupKey = null
    this.popupLabel = null
    this.popupBg = null
  }

  private ensurePopup(key: string): void {
    if (this.popupKey === key && this.popup) return
    this.destroyPopup()
    const node = new Container()
    const label = new Text({
      text: key === this.chatTargetKey ? zh.chat.end : zh.chat.start,
      style: { fontSize: 13, fill: 0xfdf3d8, fontFamily: 'Silkscreen, monospace' },
    })
    label.anchor.set(0.5)
    const bg = new Graphics()
    bg.eventMode = 'static'
    bg.cursor = 'pointer'
    bg.on('pointerdown', (ev) => {
      ev.stopPropagation()
      this.opts.onChatAgent(key.slice(2))
    })
    node.addChild(bg)
    node.addChild(label)
    this.overlay.addChild(node)
    this.popup = node
    this.popupKey = key
    this.popupLabel = label
    this.popupBg = bg
    this.redrawPopup()
  }

  private refreshPopupLabel(): void {
    if (!this.popupLabel || !this.popupKey) return
    this.popupLabel.text = this.popupKey === this.chatTargetKey ? zh.chat.end : zh.chat.start
    this.redrawPopup()
  }

  private redrawPopup(): void {
    if (!this.popupBg || !this.popupLabel) return
    const padX = 12
    const padY = 7
    const w = this.popupLabel.width + padX * 2
    const h = this.popupLabel.height + padY * 2
    this.popupBg.clear()
    // 木牌按钮（修复问题 4）：圆角白框 → 木底深棕描边
    this.popupBg.roundRect(-w / 2, -h / 2, w, h, 4).fill({ color: 0xa5713f, alpha: 0.98 })
    this.popupBg.roundRect(-w / 2, -h / 2, w, h, 4).stroke({ width: 2, color: 0x5a3a1f })
    this.popupBg.roundRect(-w / 2 + 2, -h / 2 + 2, w - 4, h - 4, 3)
      .stroke({ width: 1, color: 0xc9955a, alpha: 0.7 })
  }

  private syncChatMark(): void {
    if (this.chatMark) {
      this.overlay.removeChild(this.chatMark)
      this.chatMark.destroy({ children: true })
      this.chatMark = null
    }
    if (!this.chatTargetKey) return
    const node = new Container()
    const label = new Text({ text: '💬', style: { fontSize: 15, fill: 0xf6ead2 } })
    label.anchor.set(0.5)
    node.addChild(label)
    this.overlay.addChild(node)
    this.chatMark = node
  }

  private syncEntities(state: TownState): void {
    const seen = new Set<string>()
    for (const [id, agent] of Object.entries(state.agents)) {
      const key = 'a:' + id
      seen.add(key)
      this.upsertEntity(key, id, agent.name, agent.x, agent.y, 'agent')
    }
    for (const [sid, player] of Object.entries(state.players)) {
      const key = 'p:' + sid
      seen.add(key)
      // AI 化身不画金色三角玩家标记，但仍可点击选中、有名字标签；点击上报 kind='ai'
      this.upsertEntity(key, sid, player.name, player.x, player.y, player.kind === 'ai' ? 'ai' : 'player')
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

  private upsertEntity(key: string, id: string, name: string, x: number, y: number, kind: SelectKind): void {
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
    const { node, body, sprite, frames, baseScale } = this.makeCharacter(name, id, kind)
    this.worldLayer.addChild(node)
    const e: Entity = {
      key, id, node, body, sprite, baseScale,
      fromX: x, fromY: y, toX: x, toY: y, t: 1, moving: false, dir: 1,
      animDir: 'down', frames, animFrame: 4, animT: 0,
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

  private makeCharacter(name: string, id: string, kind: SelectKind): {
    node: Container
    body: Container
    sprite: Sprite
    frames: Record<LpcDir, Texture[]>
    baseScale: { v: number }
  } {
    const isPlayer = kind === 'player'
    const node = new Container()
    const body = new Container()

    // 影子（角色放大后同步加宽）
    const shadow = new Graphics()
    shadow.ellipse(0, 0.03, 0.4, 0.12).fill({ color: 0x000000, alpha: 0.25 })
    node.addChild(shadow)

    // LPC 像素精灵（星露谷同类 16-bit 角色，64px 帧、4 方向 x 9 帧走路动画）。
    // 纹理异步加载：先建空 Sprite，加载完成后再设置尺寸与帧——
    // width/height setter 依赖纹理实际像素，空纹理时设置会产生错误的 scale。
    const frames: Record<LpcDir, Texture[]> = { down: [], left: [], up: [], right: [] }
    const baseScale = { v: 1 }
    const look = characterFor(id, isPlayer)
    const sprite = new Sprite()
    sprite.anchor.set(0.5, 1)
    sprite.width = 0
    sprite.height = 0
    body.addChild(sprite)
    void ensureTexture(look.url)
      .then((base) => {
        for (const d of ['down', 'left', 'up', 'right'] as const) {
          frames[d] = lpcWalkFrames(base, d)
        }
        if (!sprite.destroyed && frames.down.length > 0) {
          sprite.texture = frames.down[4]
          sprite.width = look.size
          sprite.height = look.size
          sprite.tint = look.tint
          baseScale.v = sprite.scale.x
        }
      })
      .catch(() => {
        // 素材加载失败：保留空精灵（影子 + 名字标签仍可见，不阻塞渲染）
      })

    // 玩家标记（金色三角，随角色放大上移）
    if (isPlayer) {
      const badge = new Graphics()
      badge.poly([-0.15, -1.5, 0.15, -1.5, 0, -1.66], true).fill({ color: 0xf2d06b })
      badge.poly([-0.15, -1.5, 0.15, -1.5, 0, -1.66], true)
        .stroke({ width: 0.03, color: 0x8a6a1f })
      body.addChild(badge)
    }

    node.addChild(body)

    // 名字标签（修复问题 5：旧描边 width=2 在 30 倍缩放层里被放大成 ~60px 白色描边，
    // 随角色移动即「一大块色块移动」；改为世界单位字号 + 细描边 + 半透明衬底）
    const label = new Text({
      text: name,
      style: {
        fontSize: 0.3,
        fill: 0x2a1a08,
        fontFamily: 'Silkscreen, monospace',
        stroke: { color: 0xf3e5c4, width: 0.06 },
      },
    })
    label.anchor.set(0.5, 0)
    label.position.set(0, 0.1)
    node.addChild(label)

    // 命中区（点击选中；随角色放大）
    const hit = new Graphics()
    hit.circle(0, -0.65, 0.8).fill({ color: 0xffffff, alpha: 0.001 })
    hit.eventMode = 'static'
    hit.cursor = 'pointer'
    hit.on('pointerdown', (ev) => {
      ev.stopPropagation()
      // 修复：点击实体按真实身份上报 kind——居民 'agent'、玩家 'player'、AI 化身 'ai'，
      // 避免 AI 化身被当作 agent 选中（曾致观察面板 404）
      this.opts.onSelectAgent(id, kind)
    })
    node.addChild(hit)

    return { node, body, sprite, frames, baseScale }
  }

  /** F-7：SSE 重连边界复位 seq 游标（重连后服务端全量重放缓冲、seq 从 0 起）。 */
  resetSeq(): void {
    this.lastSeq = -1
  }

  pushEvent(ev: StreamEvent): void {
    if (typeof ev.seq === 'number') {
      // F-7：seq 去重只做单调递增判断。服务端重启 / SSE 重连导致的 seq 回退，由 GameView
      // 在重连边界调用 resetSeq() 复位游标兜底，不再用 1000 阈值启发式（那会误杀正常
      // 重连重放，又漏掉缓冲 <1000 的短会话重启）。若仍有乱序重放，重连复位同样兜底。
      if (ev.seq <= this.lastSeq) return
      this.lastSeq = ev.seq
    }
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
      case 'ai.speak': {
        const sid = String(payload.source_id ?? '')
        const text = String(payload.text ?? '')
        if (sid && text) this.addBubble('p:' + sid, text, SPEAK_TTL, 'speak')
        break
      }
      case 'ai.move': {
        // AI 化身移动：实体位置由 /state 的 players 同步（syncEntities），事件侧无需气泡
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
        const c = chip[kind] ?? ['🌀', zh.render.action]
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
    // 屏幕空间像素气泡：字体可读，不随世界缩放。
    // 修复问题 5 + 长发言溢出：先粗切（≤200 字）→ wordWrap 自动换行 →
    // 换行后仍超过高度上限时逐段缩短加省略号，直到文字完全装进气泡，
    // 不再出现「文字撑破气泡 / 巨大白色色块」。
    const MAX_TEXT = 200
    const MAX_WIDTH = 150
    const MAX_HEIGHT = 120
    let displayText = text.length > MAX_TEXT ? text.slice(0, MAX_TEXT) + '…' : text
    const node = new Container()
    const label = new Text({
      text: displayText,
      style: kind === 'chip' || kind === 'chip-faint'
        ? { fontSize: 12, fill: 0xfdf3d8, fontFamily: 'Silkscreen, monospace' }
        : { fontSize: 13, fill: 0x2f2418, wordWrap: true, wordWrapWidth: MAX_WIDTH, fontFamily: 'Silkscreen, monospace' },
    })
    if (kind === 'speak') {
      let guard = 0
      while (label.height > MAX_HEIGHT && displayText.length > 16 && guard < 40) {
        displayText = displayText.slice(0, Math.max(16, displayText.length - 8)) + '…'
        label.text = displayText
        guard += 1
      }
    }
    const w = Math.min(label.width, MAX_WIDTH)
    const h = Math.min(label.height, MAX_HEIGHT)
    const padX = kind === 'speak' ? 9 : 7
    const padY = kind === 'speak' ? 6 : 4
    const bg = new Graphics()
    if (kind === 'speak') {
      // 羊皮纸气泡：直角 + 深棕木边（修复问题 4：去现代圆角白框）
      bg.roundRect(-padX, -h - padY, w + padX * 2, h + padY * 2, 3)
        .fill({ color: 0xf2e4c8, alpha: 0.97 })
      bg.roundRect(-padX, -h - padY, w + padX * 2, h + padY * 2, 3)
        .stroke({ width: 2, color: 0x6b4a2a })
      bg.poly([-6, -2, 6, -2, 0, 8], true).fill({ color: 0xf2e4c8, alpha: 0.97 })
      bg.poly([-6, -2, 6, -2], true).stroke({ width: 2, color: 0x6b4a2a })
    } else {
      // 木牌芯片（星露谷木牌按钮感）
      const tint = kind === 'chip-faint' ? 0x8a6a48 : 0xa5713f
      bg.roundRect(-padX, -h - padY, w + padX * 2, h + padY * 2, 3)
        .fill({ color: tint, alpha: 0.96 })
      bg.roundRect(-padX, -h - padY, w + padX * 2, h + padY * 2, 3)
        .stroke({ width: 2, color: 0x5a3a1f })
      if (kind === 'chip-faint') label.alpha = 0.8
    }
    const shadow = new Graphics()
    shadow.roundRect(-padX + 2, -h - padY + 3, w + padX * 2, h + padY * 2, 3)
      .fill({ color: 0x000000, alpha: 0.18 })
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
      const dy = e.toY - e.fromY
      const movingNow = e.moving && e.t < 1
      if (Math.abs(dx) >= Math.abs(dy) && Math.abs(dx) > 0.02) {
        e.dir = dx > 0 ? 1 : -1
        e.animDir = 'left' // 向右走用 left 帧 + 水平镜像
      } else if (Math.abs(dy) > 0.02) {
        e.animDir = dy > 0 ? 'down' : 'up'
      }
      // 方向切换时换帧组（LPC walkcycle：9 帧/方向；帧 4 为站立）
      const set = e.frames[e.animDir] ?? e.frames.down
      const want = movingNow ? set[e.animFrame % 9] : set[4]
      if (e.sprite.texture !== want) e.sprite.texture = want
      // 走路帧循环（1..7 循环，~130ms/帧）
      if (movingNow) {
        e.animT += dt
        if (e.animT > 130) {
          e.animT = 0
          e.animFrame = ((e.animFrame - 1 + 1) % 7) + 1
        }
      } else {
        e.animFrame = 4
        e.animT = 0
      }
      e.sprite.scale.x = e.dir * e.baseScale.v
      e.sprite.scale.y = e.baseScale.v
      const bob = movingNow ? Math.abs(Math.sin(now / 85)) * 0.04 : 0
      e.body.position.y = -bob
      // 待机呼吸（修复问题 5：静止角色死板 → 轻微起伏），走路时归位
      const breathe = movingNow ? 0 : Math.sin(now / 520) * 0.018
      e.body.scale.y = 1 + breathe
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
      let bottom = this.oy + (e.node.y - 1.48) * this.scale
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
      item.node.position.set(this.ox + e.node.x * this.scale, this.oy + (e.node.y - 1.72) * this.scale)
    }

    // 选中环（仅居民；玩家选中由 UI 侧处理）
    const selected =
      this.selected?.kind === 'agent' ? state.get('a:' + this.selected.id) : undefined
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

    // NPC 旁操作弹框：跟随角色，浮在头顶上方
    if (this.popup && this.popupKey) {
      const e = state.get(this.popupKey)
      if (!e) {
        this.destroyPopup()
      } else {
        this.popup.position.set(
          this.ox + e.node.x * this.scale,
          this.oy + (e.node.y - 2.0) * this.scale,
        )
      }
    }

    // 聊天对象标记：头顶跳动的 💬
    if (this.chatMark && this.chatTargetKey) {
      const e = state.get(this.chatTargetKey)
      if (!e) {
        this.syncChatMark()
      } else {
        this.chatMark.alpha = 0.75 + 0.25 * Math.sin(now / 140)
        this.chatMark.position.set(
          this.ox + e.node.x * this.scale,
          this.oy + (e.node.y - 1.66) * this.scale,
        )
      }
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
    this.smoke.update(dt, now)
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
      this.app = null
      return
    }
    // F-6：init 尚未完成（未 ready）时不置空 this.app——保留引用，
    // 由 init().then 回调里的局部 app 负责销毁孤儿 Application 并把 this.app 置 null。
  }
}
