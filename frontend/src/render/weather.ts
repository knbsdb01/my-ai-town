/**
 * 天气特效（借鉴参考项目的天气概念：云影 / 雨丝 / 雪花 / 闪电，参数自定）：
 * - 雨/雪用 sprite 池循环下落（风向倾斜），
 * - 云影是漂移的半透明暗斑，
 * - 雷暴随机触发全屏闪电闪光。
 * 输入来自引擎 facts.weather 字符串（神视角注入台可改），映射为内部天气档位。
 */
import { Container, Graphics, Sprite, Texture } from 'pixi.js'

export type WeatherKind = 'clear' | 'cloudy' | 'light_rain' | 'rain' | 'storm' | 'snow'

export function weatherFromFacts(facts: Record<string, unknown> | undefined): WeatherKind {
  const raw = String(facts?.weather ?? '')
  const w = raw.toLowerCase()
  if (w.includes('storm') || w.includes('雷') || w.includes('暴')) return 'storm'
  if (w.includes('snow') || w.includes('雪')) return 'snow'
  if (w.includes('rain') || w.includes('雨')) return w.includes('小') ? 'light_rain' : 'rain'
  if (w.includes('cloud') || w.includes('阴')) return 'cloudy'
  return 'clear'
}

interface RainDrop {
  sprite: Sprite
  speed: number
}

interface SnowFlake {
  sprite: Sprite
  speed: number
  phase: number
}

function makeLineTexture(): Texture {
  const c = document.createElement('canvas')
  c.width = 2
  c.height = 14
  const ctx = c.getContext('2d')
  if (ctx) {
    ctx.fillStyle = 'rgba(255,255,255,1)'
    ctx.fillRect(0, 0, 2, 14)
  }
  return Texture.from(c)
}

function makeDotTexture(): Texture {
  const c = document.createElement('canvas')
  c.width = 6
  c.height = 6
  const ctx = c.getContext('2d')
  if (ctx) {
    ctx.fillStyle = 'rgba(255,255,255,1)'
    ctx.beginPath()
    ctx.arc(3, 3, 3, 0, Math.PI * 2)
    ctx.fill()
  }
  return Texture.from(c)
}

export class WeatherFX {
  container = new Container()
  flashGlow = 0 // 0..1：闪电强度（驱动环境补光）

  private kind: WeatherKind = 'clear'
  private cloudAlpha = 0
  private cloudSpeed = 0
  private clouds = new Graphics()
  private cloudXs = [0, 0, 0]
  private rainLayer = new Container()
  private drops: RainDrop[] = []
  private snowLayer = new Container()
  private flakes: SnowFlake[] = []
  private flash = new Graphics()
  private flashAlpha = 0
  private lineTex: Texture | null = null
  private dotTex: Texture | null = null
  private worldW = 20
  private worldH = 20
  private time = 0

  constructor() {
    this.flash.blendMode = 'add'
    this.container.addChild(this.clouds, this.rainLayer, this.snowLayer, this.flash)
  }

  setSize(w: number, h: number): void {
    this.worldW = w
    this.worldH = h
    this.rebuildClouds()
  }

  setKind(kind: WeatherKind): void {
    if (kind === this.kind) return
    this.kind = kind
    const cfg: Record<WeatherKind, { cloud: number; rain: number; snow: number; wind: number }> = {
      clear: { cloud: 0, rain: 0, snow: 0, wind: 0 },
      cloudy: { cloud: 0.55, rain: 0, snow: 0, wind: 0.6 },
      light_rain: { cloud: 0.6, rain: 0.35, snow: 0, wind: 0.7 },
      rain: { cloud: 0.8, rain: 0.62, snow: 0, wind: 0.9 },
      storm: { cloud: 1, rain: 0.85, snow: 0, wind: 1.4 },
      snow: { cloud: 0.55, rain: 0, snow: 0.75, wind: 0.4 },
    }
    const c = cfg[kind]
    this.cloudAlpha = c.cloud
    this.cloudSpeed = 0.1 + c.wind * 0.12
    this.rebuildClouds()
    this.rebuildRain(c.rain, c.wind)
    this.rebuildSnow(c.snow)
    this.flashAlpha = 0
  }

  private rebuildClouds(): void {
    this.clouds.clear()
    const w = this.worldW
    const h = this.worldH
    if (this.cloudAlpha <= 0) return
    // 修复问题 5：旧云影 alpha 0.12-0.16 的深色大椭圆在阴雨天像「移动的大色块」；
    // 改为更淡（≤0.05）且更小的多层云斑，保留氛围但不再显眼。
    const base = 0x1c2430
    const spots: Array<[number, number, number]> = [
      [w * 0.2, h * 0.22, 2.6],
      [w * 0.62, h * 0.12, 3.2],
      [w * 0.85, h * 0.7, 2.8],
    ]
    spots.forEach(([x, y, r], i) => {
      this.clouds.ellipse(x, y, r, r * 0.4).fill({ color: base, alpha: 0.05 * this.cloudAlpha })
      this.clouds.ellipse(x + r * 0.7, y - r * 0.18, r * 0.55, r * 0.28).fill({ color: base, alpha: 0.04 * this.cloudAlpha })
      this.cloudXs[i] = x
    })
  }

  private rebuildRain(intensity: number, wind: number): void {
    for (const d of this.drops) d.sprite.destroy()
    this.drops = []
    this.rainLayer.removeChildren()
    if (intensity <= 0) return
    if (!this.lineTex) this.lineTex = makeLineTexture()
    const count = Math.round(60 + intensity * 150)
    for (let i = 0; i < count; i += 1) {
      const s = new Sprite(this.lineTex)
      s.tint = 0xa9c4e0
      s.alpha = 0.35 + intensity * 0.4
      // 容器按世界单位缩放：显式指定世界单位尺寸（否则 2x14px 贴图会被放大 ~scale 倍）
      s.width = 0.07
      s.height = 0.55
      s.position.set(Math.random() * this.worldW, Math.random() * this.worldH)
      this.rainLayer.addChild(s)
      this.drops.push({ sprite: s, speed: (14 + intensity * 10) * (0.7 + Math.random() * 0.6) })
    }
    this.rainLayer.x = 0
    void wind
  }

  private rebuildSnow(intensity: number): void {
    for (const f of this.flakes) f.sprite.destroy()
    this.flakes = []
    this.snowLayer.removeChildren()
    if (intensity <= 0) return
    if (!this.dotTex) this.dotTex = makeDotTexture()
    const count = Math.round(intensity * 150)
    for (let i = 0; i < count; i += 1) {
      const s = new Sprite(this.dotTex)
      s.tint = 0xffffff
      s.alpha = 0.5 + Math.random() * 0.4
      // 世界单位尺寸（0.06~0.16 格）
      const sc = 0.06 + Math.random() * 0.1
      s.width = sc
      s.height = sc
      s.position.set(Math.random() * this.worldW, Math.random() * this.worldH)
      this.snowLayer.addChild(s)
      this.flakes.push({ sprite: s, speed: 0.9 + Math.random() * 1.4, phase: Math.random() * Math.PI * 2 })
    }
  }

  update(dtMs: number): void {
    const dt = dtMs / 1000
    this.time += dt

    // 云影漂移（循环回绕）
    if (this.cloudAlpha > 0) {
      this.clouds.x = (this.clouds.x + this.cloudSpeed * dt * 0.35) % 6
      if (this.clouds.x > 3) this.clouds.x -= 6
    }

    // 雨
    for (const d of this.drops) {
      d.sprite.y += d.speed * dt
      d.sprite.x += d.speed * dt * 0.12
      if (d.sprite.y > this.worldH + 1) {
        d.sprite.y = -0.5 - Math.random() * 2
        d.sprite.x = Math.random() * (this.worldW + 2) - 1
      }
    }

    // 雪（左右摇摆）
    for (const f of this.flakes) {
      f.sprite.y += f.speed * dt
      f.sprite.x += Math.sin(this.time * 1.6 + f.phase) * dt * 0.5
      if (f.sprite.y > this.worldH + 0.5) {
        f.sprite.y = -0.5
        f.sprite.x = Math.random() * this.worldW
      }
    }

    // 闪电
    this.flash.clear()
    this.flashAlpha *= Math.exp(-dt / 0.09)
    if (this.kind === 'storm' && Math.random() < dt / 2.6) {
      this.flashAlpha = 0.55 + Math.random() * 0.35
    } else if (this.flashAlpha > 0.25 && Math.random() < dt / 0.06) {
      this.flashAlpha = Math.min(1, this.flashAlpha + 0.3)
    }
    this.flashGlow = this.flashAlpha
    if (this.flashAlpha > 0.02) {
      this.flash.rect(0, 0, this.worldW, this.worldH).fill({ color: 0xe8f0ff, alpha: this.flashAlpha * 0.55 })
    }
  }

  destroy(): void {
    this.container.destroy({ children: true })
  }
}
