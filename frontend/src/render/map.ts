/**
 * 程序化矢量小镇布景：从 data/map.json 内容绘制地面 / 道路 / 广场 / 池塘 / 建筑 / 树 / 路灯 / 装饰。
 * 全部用 PixiJS Graphics 在「世界单位」坐标系绘制（1 单位 = 1 格），由调用方对容器整体缩放。
 * 借鉴参考项目的「建筑前景遮挡」概念：每栋建筑拆成背层（墙 + 屋顶）与前景裙边（门所在的下沿），
 * 角色层夹在两者之间做 Y 排序 → 角色走进建筑下沿时被裙边遮住、走到屋顶上方时被背层遮住。
 */
import { Container, Graphics, Text } from 'pixi.js'
import type { MapContent, MapBuilding } from '../api'
import { hexNum, shade } from './ambient'

export interface StaticItem {
  node: Container
  z: number
}

export interface LampRef {
  bulbX: number
  bulbY: number
}

export interface StaticMap {
  ground: Container
  items: StaticItem[]
  lamps: LampRef[]
  windows: Array<{ x: number; y: number; w: number; h: number }>
  chimneys: Array<{ x: number; y: number }>
}

function buildingWindows(b: MapBuilding): Array<{ x: number; y: number; w: number; h: number }> {
  const [x, y, w] = b.rect
  const winW = 0.42
  const winH = 0.48
  const cy = y + b.rect[3] * 0.5
  const out: Array<{ x: number; y: number; w: number; h: number }> = []
  const n = w < 2.4 ? 1 : 2
  for (let i = 0; i < n; i += 1) {
    const cx = x + w * (0.28 + i * 0.44)
    out.push({ x: cx - winW / 2, y: cy - winH / 2, w: winW, h: winH })
  }
  return out
}

function drawBuilding(b: MapBuilding): {
  back: Container
  front: Container
  z: number
  chimney: { x: number; y: number } | null
} {
  const [x, y, w, h] = b.rect
  const wallHex = hexNum(b.wall)
  const roofHex = hexNum(b.roof)
  const back = new Container()
  const g = new Graphics()

  // 墙身
  g.rect(x, y, w, h).fill({ color: wallHex })
  // 墙顶内阴影
  g.rect(x, y, w, h * 0.12).fill({ color: shade(wallHex, -0.06), alpha: 0.6 })
  // 烟囱（id 哈希决定；位置暴露给烟粒子层）
  let hash = 0
  for (let i = 0; i < b.id.length; i += 1) hash = (hash * 31 + b.id.charCodeAt(i)) >>> 0
  let chimney: { x: number; y: number } | null = null
  if (hash % 3 === 0) {
    const cx = x + w * 0.77
    const cy = y - h * 0.14
    g.rect(cx - w * 0.05, cy, w * 0.1, h * 0.34).fill({ color: shade(roofHex, -0.25) })
    chimney = { x: cx, y: cy }
  }
  // 人字屋顶（带挑檐 + 左侧暗面）
  g.poly([x - 0.18, y + h * 0.48, x + w + 0.18, y + h * 0.48, x + w / 2, y - 0.22], true)
    .fill({ color: roofHex })
  g.poly([x - 0.18, y + h * 0.48, x + w / 2, y + h * 0.48, x + w / 2, y - 0.22], true)
    .fill({ color: shade(roofHex, -0.16), alpha: 0.45 })
  // 窗户（白框 + 玻璃 + 十字）
  for (const win of buildingWindows(b)) {
    g.rect(win.x, win.y, win.w, win.h).fill({ color: 0xf6f1e4 })
    g.rect(win.x + 0.05, win.y + 0.05, win.w - 0.1, win.h - 0.1).fill({ color: 0x8fc4e0 })
    g.rect(win.x + win.w / 2 - 0.03, win.y + 0.06, 0.06, win.h - 0.12).fill({ color: 0xf6f1e4 })
    g.rect(win.x + 0.06, win.y + win.h / 2 - 0.03, win.w - 0.12, 0.06).fill({ color: 0xf6f1e4 })
  }
  // 招牌（有 sign 时）
  if (b.sign) {
    const bw = 0.62
    const bh = 0.4
    const bx = x + w / 2 - bw / 2
    const by = y + h * 0.14
    g.roundRect(bx, by, bw, bh, 0.08).fill({ color: shade(wallHex, -0.28) })
    g.roundRect(bx, by, bw, bh, 0.08).stroke({ width: 0.04, color: shade(wallHex, -0.5) })
    const signText = new Text({
      text: b.sign,
      style: { fontSize: 0.3, fill: 0xfff6df },
    })
    signText.anchor.set(0.5)
    signText.position.set(x + w / 2, by + bh / 2)
    back.addChild(signText)
  }
  back.addChild(g)

  // 前景裙边：门 + 底部墙面（遮挡走过门前的角色）
  const front = new Container()
  const fg = new Graphics()
  const skirtTop = y + h * 0.66
  fg.rect(x, skirtTop, w, y + h - skirtTop).fill({ color: wallHex })
  fg.rect(x, skirtTop, w, 0.05).fill({ color: shade(wallHex, -0.1), alpha: 0.7 })
  const doorW = 0.36
  const doorH = (y + h - skirtTop) * 0.82
  const dx = x + w / 2 - doorW / 2
  const dy = y + h - doorH - 0.04
  fg.roundRect(dx, dy, doorW, doorH, 0.06).fill({ color: shade(wallHex, -0.45) })
  fg.circle(dx + doorW - 0.1, dy + doorH / 2, 0.035).fill({ color: 0xf2d06b })
  front.addChild(fg)

  return { back, front, z: y + h, chimney }
}

function drawTree(x: number, y: number): Container {
  const c = new Container()
  const g = new Graphics()
  g.ellipse(x, y + 0.02, 0.3, 0.09).fill({ color: 0x2f5d2f, alpha: 0.25 })
  g.rect(x - 0.07, y - 0.34, 0.14, 0.34).fill({ color: 0x7a5230 })
  g.circle(x - 0.2, y - 0.46, 0.3).fill({ color: 0x5f9e57 })
  g.circle(x + 0.18, y - 0.42, 0.26).fill({ color: 0x6fae63 })
  g.circle(x - 0.02, y - 0.66, 0.32).fill({ color: 0x6fae63 })
  g.circle(x - 0.13, y - 0.76, 0.1).fill({ color: 0x8cc27f, alpha: 0.9 })
  c.addChild(g)
  return c
}

function drawFlower(x: number, y: number): Container {
  const c = new Container()
  const g = new Graphics()
  g.rect(x - 0.02, y - 0.12, 0.04, 0.12).fill({ color: 0x5f8a4a })
  g.circle(x - 0.1, y - 0.16, 0.09).fill({ color: 0xf2d06b })
  g.circle(x + 0.03, y - 0.2, 0.09).fill({ color: 0xe07a9e })
  g.circle(x + 0.12, y - 0.15, 0.09).fill({ color: 0xf6f2e8 })
  c.addChild(g)
  return c
}

function drawWell(x: number, y: number): Container {
  const c = new Container()
  const g = new Graphics()
  g.ellipse(x, y + 0.03, 0.52, 0.14).fill({ color: 0x2f5d2f, alpha: 0.25 })
  g.circle(x, y - 0.12, 0.46).stroke({ width: 0.1, color: 0x8a6a48 })
  g.circle(x, y - 0.12, 0.38).fill({ color: 0x6f9fd8, alpha: 0.85 })
  g.rect(x - 0.44, y - 0.62, 0.09, 0.5).fill({ color: 0x7a5230 })
  g.rect(x + 0.35, y - 0.62, 0.09, 0.5).fill({ color: 0x7a5230 })
  g.rect(x - 0.52, y - 0.66, 1.04, 0.1).fill({ color: 0x8a6a48 })
  c.addChild(g)
  return c
}

function drawBench(x: number, y: number): Container {
  const c = new Container()
  const g = new Graphics()
  g.ellipse(x, y + 0.02, 0.5, 0.12).fill({ color: 0x2f5d2f, alpha: 0.25 })
  g.rect(x - 0.42, y - 0.26, 0.84, 0.11).fill({ color: 0xb98a52 })
  g.rect(x - 0.42, y - 0.42, 0.1, 0.16).fill({ color: 0xa3753f })
  g.rect(x + 0.32, y - 0.42, 0.1, 0.16).fill({ color: 0xa3753f })
  g.rect(x - 0.36, y - 0.15, 0.08, 0.15).fill({ color: 0x7a5230 })
  g.rect(x + 0.28, y - 0.15, 0.08, 0.15).fill({ color: 0x7a5230 })
  c.addChild(g)
  return c
}

function drawLamp(x: number, y: number): { node: Container; z: number; bulb: LampRef } {
  const c = new Container()
  const g = new Graphics()
  g.ellipse(x, y + 0.02, 0.16, 0.05).fill({ color: 0x2f5d2f, alpha: 0.25 })
  g.rect(x - 0.14, y - 0.04, 0.28, 0.08).fill({ color: 0x5b4a3a })
  g.rect(x - 0.035, y - 0.6, 0.07, 0.58).fill({ color: 0x5b4a3a })
  g.rect(x - 0.035, y - 0.68, 0.22, 0.06).fill({ color: 0x5b4a3a })
  g.circle(x + 0.19, y - 0.68, 0.1).fill({ color: 0xf6e3b0 })
  g.circle(x + 0.19, y - 0.68, 0.1).stroke({ width: 0.025, color: 0x5b4a3a })
  c.addChild(g)
  return { node: c, z: y + 0.4, bulb: { bulbX: x + 0.19, bulbY: y - 0.68 } }
}

function drawPond(cx: number, cy: number, r: number): Container {
  const c = new Container()
  const g = new Graphics()
  g.ellipse(cx, cy + 0.02, r + 0.08, r * 0.8 + 0.06).fill({ color: 0x5f9cc4 })
  g.ellipse(cx, cy, r, r * 0.8).fill({ color: 0x7fb8d9 })
  g.ellipse(cx - r * 0.3, cy - r * 0.15, r * 0.16, r * 0.1).fill({ color: 0xa5d3ea, alpha: 0.9 })
  g.circle(cx + r * 0.35, cy + r * 0.1, r * 0.12).fill({ color: 0x8fbf6a, alpha: 0.9 })
  c.addChild(g)
  return c
}

export function drawMap(map: MapContent, worldW: number, worldH: number): StaticMap {
  const ground = new Container()
  const g = new Graphics()
  const p = map.palette

  // 草地基色 + 交错棋盘纹理
  g.rect(0, 0, worldW, worldH).fill({ color: hexNum(p.grass ?? '#7cae6a') })
  const alt = new Graphics()
  for (let y = 0; y < worldH; y += 1) {
    for (let x = 0; x < worldW; x += 1) {
      if ((x + y) % 2 === 0) {
        alt.rect(x + 0.02, y + 0.02, 0.96, 0.96).fill({ color: hexNum(p.grass_alt ?? '#74a561'), alpha: 0.55 })
      }
    }
  }
  ground.addChild(g, alt)

  // 道路
  const roadG = new Graphics()
  for (const r of map.roads) {
    const [rx, ry, rw, rh] = r.rect
    roadG.rect(rx, ry, rw, rh).fill({ color: hexNum(p.road ?? '#d9c9a3') })
    roadG.rect(rx, ry, rw, rh).stroke({ width: 0.06, color: hexNum(p.road_edge ?? '#c5b289') })
    const dash = 0xefe3c2
    if (rh >= rw) {
      for (let y = 0.6; y < rh; y += 1.3) {
        roadG.rect(rx + rw / 2 - 0.05, ry + y, 0.1, 0.5).fill({ color: dash, alpha: 0.9 })
      }
    } else {
      for (let x = 0.6; x < rw; x += 1.3) {
        roadG.rect(rx + x, ry + rh / 2 - 0.05, 0.5, 0.1).fill({ color: dash, alpha: 0.9 })
      }
    }
  }
  ground.addChild(roadG)

  // 池塘
  for (const pond of map.ponds) {
    ground.addChild(drawPond(pond.center[0], pond.center[1], pond.radius))
  }

  // 广场
  if (map.plaza) {
    const [px, py] = map.plaza.center
    const pr = map.plaza.radius
    const plazaG = new Graphics()
    plazaG.circle(px, py, pr).fill({ color: hexNum(p.plaza ?? '#e8d9b2') })
    plazaG.circle(px, py, pr).stroke({ width: 0.12, color: hexNum(p.plaza_edge ?? '#d3c296') })
    plazaG.circle(px, py, pr * 0.55).stroke({ width: 0.05, color: hexNum(p.plaza_edge ?? '#d3c296'), alpha: 0.8 })
    plazaG.circle(px, py, pr * 0.24).stroke({ width: 0.05, color: hexNum(p.plaza_edge ?? '#d3c296'), alpha: 0.8 })
    ground.addChild(plazaG)
  }

  // 可遮挡物：建筑（背层 + 前景裙边）、树、路灯、水井、长椅
  const items: StaticItem[] = []
  const lamps: LampRef[] = []
  const windows: Array<{ x: number; y: number; w: number; h: number }> = []
  const chimneys: Array<{ x: number; y: number }> = []

  for (const b of map.buildings) {
    const { back, front, z, chimney } = drawBuilding(b)
    items.push({ node: back, z })
    items.push({ node: front, z: z + 0.01 })
    windows.push(...buildingWindows(b))
    if (chimney) chimneys.push(chimney)
  }

  for (const d of map.decor) {
    const [x, y] = d.pos
    if (d.kind === 'tree') items.push({ node: drawTree(x, y), z: y + 0.55 })
    else if (d.kind === 'flower') items.push({ node: drawFlower(x, y), z: y + 0.02 })
    else if (d.kind === 'well') items.push({ node: drawWell(x, y), z: y + 0.5 })
    else items.push({ node: drawBench(x, y), z: y + 0.3 })
  }

  for (const lamp of map.lamps) {
    const [x, y] = lamp.pos
    const drawn = drawLamp(x, y)
    items.push({ node: drawn.node, z: drawn.z })
    lamps.push(drawn.bulb)
  }

  items.sort((a, b) => a.z - b.z)
  return { ground, items, lamps, windows, chimneys }
}
