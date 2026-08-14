/**
 * 烟囱烟粒子：借鉴参考项目的烟囱烟概念，用程序化径向纹理 puff 实现。
 * 每个烟囱周期性冒出灰白色 puff：上升 + 左右摇摆 + 扩散 + 淡出。
 */
import { Container, Sprite, Texture } from 'pixi.js'

interface Puff {
  sprite: Sprite
  baseX: number
  baseY: number
  born: number
  phase: number
}

const PUFF_LIFE_MS = 2600
const SPAWN_INTERVAL_MS = 750
const RISE_SPEED = 0.28 // 世界单位/秒

function makePuffTexture(): Texture {
  const size = 32
  const c = document.createElement('canvas')
  c.width = size
  c.height = size
  const ctx = c.getContext('2d')
  if (ctx) {
    const grad = ctx.createRadialGradient(size / 2, size / 2, 1, size / 2, size / 2, size / 2)
    grad.addColorStop(0, 'rgba(255,255,255,0.9)')
    grad.addColorStop(0.6, 'rgba(255,255,255,0.35)')
    grad.addColorStop(1, 'rgba(255,255,255,0)')
    ctx.fillStyle = grad
    ctx.fillRect(0, 0, size, size)
  }
  return Texture.from(c)
}

export class SmokeFX {
  container = new Container()
  private puffs: Puff[] = []
  private chimneys: Array<{ x: number; y: number }> = []
  private tex: Texture | null = null
  private lastSpawn = 0
  private chimneyIndex = 0

  setChimneys(list: Array<{ x: number; y: number }>): void {
    this.chimneys = list
  }

  update(dtMs: number, now: number): void {
    void dtMs
    if (this.chimneys.length === 0) return

    // 轮流冒烟
    if (now - this.lastSpawn > SPAWN_INTERVAL_MS && this.puffs.length < this.chimneys.length * 3) {
      this.lastSpawn = now
      if (!this.tex) this.tex = makePuffTexture()
      const ch = this.chimneys[this.chimneyIndex % this.chimneys.length]
      this.chimneyIndex += 1
      const s = new Sprite(this.tex)
      s.tint = 0xd8d2c8
      s.anchor.set(0.5)
      s.width = 0.14
      s.height = 0.14
      s.position.set(ch.x, ch.y)
      this.container.addChild(s)
      this.puffs.push({ sprite: s, baseX: ch.x, baseY: ch.y, born: now, phase: Math.random() * Math.PI * 2 })
    }

    // 更新 puff
    for (let i = this.puffs.length - 1; i >= 0; i -= 1) {
      const p = this.puffs[i]
      const age = now - p.born
      if (age > PUFF_LIFE_MS) {
        this.container.removeChild(p.sprite)
        p.sprite.destroy()
        this.puffs.splice(i, 1)
        continue
      }
      const t = age / PUFF_LIFE_MS
      const rise = t * RISE_SPEED * (PUFF_LIFE_MS / 1000)
      const sway = Math.sin(now / 320 + p.phase) * 0.16 * t
      const size = 0.14 + t * 0.26
      p.sprite.position.set(p.baseX + sway + t * 0.18, p.baseY - rise)
      p.sprite.width = size
      p.sprite.height = size
      p.sprite.alpha = 0.3 * (1 - t) * (1 - t)
    }
  }

  destroy(): void {
    this.container.destroy({ children: true })
  }
}
