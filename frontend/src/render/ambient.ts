/**
 * 昼夜环境光：借鉴参考项目的「一天关键帧插值」概念，用自定的色板与时刻实现。
 * 环境色作为整屏 multiply 叠加层：白天接近白色（几乎不变暗），夜晚为深蓝紫色。
 */

export interface Rgb {
  r: number
  g: number
  b: number
}

export function hexToRgb(hex: string): Rgb {
  const h = hex.replace('#', '')
  const n = parseInt(h.length === 3 ? h.split('').map((c) => c + c).join('') : h, 16)
  return { r: (n >> 16) & 0xff, g: (n >> 8) & 0xff, b: n & 0xff }
}

export function rgbToHex(c: Rgb): number {
  return ((c.r & 0xff) << 16) | ((c.g & 0xff) << 8) | (c.b & 0xff)
}

export function rgbToCss(c: Rgb): string {
  const h = (v: number) => v.toString(16).padStart(2, '0')
  return `#${h(c.r)}${h(c.g)}${h(c.b)}`
}

/** 一天的环境色关键帧：[game_seconds, 颜色]。86400 秒 = 一天。 */
const KEYFRAMES: Array<[number, string]> = [
  [0, '#44536e'], // 深夜
  [5 * 3600, '#4a5a78'],
  [6 * 3600, '#6f6178'], // 破晓前
  [7 * 3600, '#b57a6b'], // 日出
  [8.5 * 3600, '#fff2d8'], // 早晨
  [12 * 3600, '#fffdf2'], // 正午
  [17 * 3600, '#ffe9c8'], // 午后
  [18.5 * 3600, '#ec9e6f'], // 黄昏
  [20 * 3600, '#6a5f88'], // 入夜
  [21.5 * 3600, '#4a5a78'],
  [24 * 3600, '#44536e'], // 回到深夜
]

export function ambientColor(gameSeconds: number): Rgb {
  const day = 86400
  const s = ((gameSeconds % day) + day) % day
  let i = 0
  while (i < KEYFRAMES.length - 1 && KEYFRAMES[i + 1][0] <= s) i += 1
  const [t0, c0] = KEYFRAMES[i]
  const [t1, c1] = KEYFRAMES[i + 1]
  const span = t1 - t0 || 1
  const f = Math.min(1, Math.max(0, (s - t0) / span))
  const a = hexToRgb(c0)
  const b = hexToRgb(c1)
  const mix = (x: number, y: number) => Math.round(x + (y - x) * f)
  return { r: mix(a.r, b.r), g: mix(a.g, b.g), b: mix(a.b, b.b) }
}

/** 0..1：1 = 白天（环境色接近白），0 = 深夜。驱动路灯/窗光/夜景亮度。 */
export function daylightFactor(c: Rgb): number {
  const lum = (c.r * 0.299 + c.g * 0.587 + c.b * 0.114) / 255
  return Math.min(1, Math.max(0, (lum - 0.32) / 0.6))
}

export function mixRgb(a: Rgb, b: Rgb, f: number): Rgb {
  const mix = (x: number, y: number) => Math.round(x + (y - x) * f)
  return { r: mix(a.r, b.r), g: mix(a.g, b.g), b: mix(a.b, b.b) }
}

export const easeOutCubic = (t: number): number => 1 - Math.pow(1 - t, 3)

export function clamp(v: number, lo: number, hi: number): number {
  return Math.min(hi, Math.max(lo, v))
}

export function hexNum(hex: string): number {
  return parseInt(hex.replace('#', ''), 16)
}

/** 变亮/变暗一个 0xRRGGBB 数字色（f>0 变亮，f<0 变暗）。 */
export function shade(hex: number, f: number): number {
  const r = (hex >> 16) & 0xff
  const g = (hex >> 8) & 0xff
  const b = hex & 0xff
  const apply = (v: number) => {
    const n = f >= 0 ? v + (255 - v) * f : v * (1 + f)
    return Math.round(Math.min(255, Math.max(0, n)))
  }
  return (apply(r) << 16) | (apply(g) << 8) | apply(b)
}

/** 生成暖色径向光晕纹理（canvas → Texture 用）。 */
export function makeGlowTexture(hex: string, size = 64): HTMLCanvasElement {
  const canvas = document.createElement('canvas')
  canvas.width = size
  canvas.height = size
  const ctx = canvas.getContext('2d')
  if (ctx) {
    const c = hexToRgb(hex)
    const rgba = (a: number) => `rgba(${c.r},${c.g},${c.b},${a})`
    const grad = ctx.createRadialGradient(size / 2, size / 2, 1, size / 2, size / 2, size / 2)
    grad.addColorStop(0, rgba(0.95))
    grad.addColorStop(0.35, rgba(0.35))
    grad.addColorStop(1, rgba(0))
    ctx.fillStyle = grad
    ctx.fillRect(0, 0, size, size)
  }
  return canvas
}

/** 生成暗角纹理。 */
export function makeVignetteTexture(size = 256): HTMLCanvasElement {
  const canvas = document.createElement('canvas')
  canvas.width = size
  canvas.height = size
  const ctx = canvas.getContext('2d')
  if (ctx) {
    const grad = ctx.createRadialGradient(size / 2, size / 2, size * 0.35, size / 2, size / 2, size * 0.72)
    grad.addColorStop(0, 'rgba(0,0,0,0)')
    grad.addColorStop(1, 'rgba(20,10,30,0.55)')
    ctx.fillStyle = grad
    ctx.fillRect(0, 0, size, size)
  }
  return canvas
}
