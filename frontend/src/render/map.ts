/**
 * 星露谷风 tile 网格小镇布景：从 data/map.json 内容绘制。
 * 地面层为 LPC 32px tile 拼贴（草地/土路/广场铺装/池塘水面/农田作物），
 * 建筑/树/路灯等遮挡物保留程序化矢量（配色与 LPC 暖色统一）。
 * 世界单位 1 = 1 tile。由调用方对容器整体缩放。
 *
 * 界面修复（本轮）：
 * - 草地：grass + grassalt 双 tile 集混铺 + 强随机 hash（消除 4x4 周期壁纸感），
 *   稀疏撒草丛点缀破规律；
 * - 广场：圆形沙地 → 整格对齐的矩形石板铺装（无锯齿边）+ 中央喷泉；
 * - 农田：内容层驱动（map.farms）+ 栅栏环 + 朝路栅门；
 * - 房屋：落地阴影、门前小路（BFS 连到主路/广场）、三种样式（人字顶/平顶/店面雨棚）、
 *   烟囱/阳台/百叶窗/花箱等细节差异化；
 * - 树/井/长椅阴影减淡（去掉「深黑影块」）。
 */
import { Container, Graphics, Sprite, Text, Texture } from 'pixi.js'
import type { MapContent, MapBuilding } from '../api'
import { hexNum, shade } from './ambient'
import {
  DIRT2_TILES, DIRT_TILES, FENCE_TILES, GRASS_ALT_TILES, GRASS_TILES,
  SOIL_TILES, TALLGRASS_TILES, WATER_TILES, WHEAT_TILES, YOUNG_WHEAT_TILES,
} from './tiles'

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

/** 强随机哈希：乘法混合，32 位输出——消除小周期 tile 重复。 */
function hash2(x: number, y: number, salt = 0): number {
  let h = (x * 374761393 + y * 668265263 + salt * 1274126177) >>> 0
  h = (h ^ (h >>> 13)) >>> 0
  h = (h * 1274126177) >>> 0
  return (h ^ (h >>> 16)) >>> 0
}

/** 从 Pixi Texture 取底层 HTMLImageElement（canvas 拼贴用）。 */
function texImage(t: Texture): CanvasImageSource | null {
  const res = t.source.resource as unknown as { resource?: CanvasImageSource }
  return (res?.resource as CanvasImageSource) ?? (t.source.resource as unknown as CanvasImageSource) ?? null
}

function drawTile(ctx: CanvasRenderingContext2D, tex: Texture, col: number, row: number, x: number, y: number, cell: number): void {
  const img = texImage(tex)
  if (!img) return
  ctx.drawImage(img, col * 32, row * 32, 32, 32, x * cell, y * cell, cell, cell)
}

/** 在 cell 网格上铺一类 tile（变体按强随机 hash 轮换）。 */
function paintRegion(
  ctx: CanvasRenderingContext2D,
  tex: Texture | undefined,
  tiles: Array<[number, number]>,
  worldW: number,
  worldH: number,
  cell: number,
  inRegion: (x: number, y: number) => boolean,
  salt = 0,
): void {
  if (!tex || tiles.length === 0) return
  for (let y = 0; y < worldH; y += 1) {
    for (let x = 0; x < worldW; x += 1) {
      if (!inRegion(x, y)) continue
      const [tc, tr] = tiles[hash2(x, y, salt) % tiles.length]
      drawTile(ctx, tex, tc, tr, x, y, cell)
    }
  }
}

interface RectRegion {
  x0: number
  y0: number
  x1: number
  y1: number
}

function rectRegion(rect: number[] | undefined): RectRegion | null {
  if (!rect || rect.length < 4) return null
  const [x, y, w, h] = rect
  return { x0: x, y0: y, x1: x + w, y1: y + h }
}

const inRect = (r: RectRegion | null) => (x: number, y: number): boolean =>
  r !== null && x >= r.x0 && x < r.x1 && y >= r.y0 && y < r.y1

/** 门前小路（修复问题 3）：BFS 找从门口到最近主路/广场格的路径，铺土路。 */
function paintBuildingPaths(
  ctx: CanvasRenderingContext2D,
  map: MapContent,
  tileSets: Record<string, Texture>,
  worldW: number,
  worldH: number,
  cell: number,
): void {
  const tex = tileSets.dirt
  if (!tex) return
  const roads = map.roads ?? []
  const plaza = rectRegion(map.plaza?.rect)
  const farms = (map.farms ?? []).map((f) => rectRegion(f.rect)).filter((r): r is RectRegion => r !== null)
  const buildings = map.buildings ?? []
  const ponds = map.ponds ?? []

  const inRoad = (x: number, y: number): boolean =>
    roads.some((r) => {
      const [rx, ry, rw, rh] = r.rect
      return x >= rx && x < rx + rw && y >= ry && y < ry + rh
    })
  const inPlaza = inRect(plaza)
  const inFarm = (x: number, y: number): boolean => farms.some((f) => f && x >= f.x0 && x < f.x1 && y >= f.y0 && y < f.y1)
  // 建筑障碍：rect 触碰到的所有 cell（自身除外）
  const inBuilding = (x: number, y: number, selfId: string): boolean =>
    buildings.some((b) => {
      if (b.id === selfId) return false
      const [bx, by, bw, bh] = b.rect
      return x >= Math.floor(bx) && x < Math.ceil(bx + bw) && y >= Math.floor(by) && y < Math.ceil(by + bh)
    })
  // 池塘障碍：水面 + 岸缘（留 0.3 格余量，路不贴着水）
  const inPond = (x: number, y: number): boolean =>
    ponds.some((p) => {
      const [px, py] = p.center
      return Math.hypot(x + 0.5 - px, y + 0.5 - py) <= p.radius + 0.3
    })
  const isTarget = (x: number, y: number): boolean => inRoad(x, y) || inPlaza(x, y)

  const bfs = (sx: number, sy: number, selfId: string): Array<[number, number]> => {
    const key = (x: number, y: number): string => `${x},${y}`
    const parent = new Map<string, string | null>()
    const start = key(sx, sy)
    parent.set(start, null)
    const q: Array<[number, number]> = [[sx, sy]]
    let found: [number, number] | null = null
    while (q.length > 0) {
      const [x, y] = q.shift()!
      if (isTarget(x, y) && !(x === sx && y === sy)) {
        found = [x, y]
        break
      }
      for (const [nx, ny] of [[x + 1, y], [x - 1, y], [x, y + 1], [x, y - 1]] as Array<[number, number]>) {
        if (nx < 0 || ny < 0 || nx >= worldW || ny >= worldH) continue
        const k = key(nx, ny)
        if (parent.has(k)) continue
        if (!isTarget(nx, ny) && (inBuilding(nx, ny, selfId) || inFarm(nx, ny) || inPond(nx, ny))) continue
        parent.set(k, key(x, y))
        q.push([nx, ny])
      }
    }
    if (!found) return []
    const path: Array<[number, number]> = [found]
    let cur = key(found[0], found[1])
    while (true) {
      const p = parent.get(cur)
      if (!p) break
      const [px, py] = p.split(',').map(Number)
      path.push([px, py])
      cur = p
    }
    path.reverse()
    return path.slice(1) // 去掉起点
  }

  for (const b of buildings) {
    if (b.path === false) continue
    const [bx, by, bw, bh] = b.rect
    const dx = Math.floor(bx + bw / 2)
    const doorN = (b.door ?? 's') === 'n'
    const oy = doorN ? Math.floor(by) - 1 : Math.ceil(by + bh)
    if (oy < 0 || oy >= worldH) continue
    if (isTarget(dx, oy)) continue // 门口即主路/广场：无需小路
    const path = bfs(dx, oy, b.id)
    if (path.length === 0) continue
    for (const [cx, cy] of path) {
      if (isTarget(cx, cy)) break // 不覆盖主路/广场铺装
      const [tc, tr] = DIRT_TILES[hash2(cx, cy, 7) % DIRT_TILES.length]
      drawTile(ctx, tex, tc, tr, cx, cy, cell)
    }
  }
}

function buildGround(
  map: MapContent,
  worldW: number,
  worldH: number,
  tileSets: Record<string, Texture>,
): Container {
  const cell = 64 // 每 tile 64px（2x 放大保证缩小时平滑）
  const canvas = document.createElement('canvas')
  canvas.width = worldW * cell
  canvas.height = worldH * cell
  const ctx = canvas.getContext('2d')
  const ground = new Container()

  const roads = map.roads ?? []
  const plazaR = rectRegion(map.plaza?.rect)
  const farms = (map.farms ?? []).map((f) => rectRegion(f.rect)).filter((r): r is RectRegion => r !== null)
  const ponds = map.ponds ?? []

  const inAnyRoad = (x: number, y: number): boolean =>
    roads.some((r) => {
      const [rx, ry, rw, rh] = r.rect
      return x >= rx && x < rx + rw && y >= ry && y < ry + rh
    })
  const inPlaza = inRect(plazaR)
  const inFarm = (x: number, y: number): boolean =>
    farms.some((f) => x >= f.x0 && x < f.x1 && y >= f.y0 && y < f.y1)
  const inPond = (x: number, y: number): boolean =>
    ponds.some((p) => {
      const [px, py] = p.center
      return Math.hypot(x + 0.5 - px, y + 0.5 - py) <= p.radius
    })
  const nearPond = (x: number, y: number): boolean =>
    ponds.some((p) => {
      const [px, py] = p.center
      const d = Math.hypot(x + 0.5 - px, y + 0.5 - py)
      return d > p.radius && d <= p.radius + 1
    })

  if (!ctx) {
    // canvas 不可用：回退纯色
    ground.addChild(
      new Graphics().rect(0, 0, worldW, worldH).fill({ color: hexNum(map.palette.grass ?? '#74a561') }),
    )
    return ground
  }

  const open = (x: number, y: number): boolean =>
    !inAnyRoad(x, y) && !inPlaza(x, y) && !inFarm(x, y) && !inPond(x, y)

  // 1) 草地底：grass/grassalt 双集混铺（75/25），消除单一 tile 壁纸感
  paintRegion(ctx, tileSets.grass, GRASS_TILES, worldW, worldH, cell, open, 1)
  if (tileSets.grassalt) {
    paintRegion(ctx, tileSets.grassalt, GRASS_ALT_TILES, worldW, worldH, cell,
      (x, y) => open(x, y) && hash2(x, y, 2) % 4 === 0, 2)
  }
  // 草丛点缀：稀疏（~2.5%）撒高草簇，破规律
  if (tileSets.tallgrass) {
    paintRegion(ctx, tileSets.tallgrass, TALLGRASS_TILES, worldW, worldH, cell,
      (x, y) => open(x, y) && hash2(x, y, 3) % 40 === 0, 3)
  }
  // 2) 土路
  paintRegion(ctx, tileSets.dirt, DIRT_TILES, worldW, worldH, cell, inAnyRoad, 4)
  // 3) 广场：矩形石板铺装（内圈 dirt 混铺 + 一圈 dirt2 深色镶边）
  if (plazaR) {
    const px0 = Math.floor(plazaR.x0)
    const py0 = Math.floor(plazaR.y0)
    const px1 = Math.ceil(plazaR.x1)
    const py1 = Math.ceil(plazaR.y1)
    paintRegion(ctx, tileSets.dirt, DIRT_TILES, worldW, worldH, cell, inPlaza, 5)
    if (tileSets.dirt2) {
      paintRegion(ctx, tileSets.dirt2, DIRT2_TILES, worldW, worldH, cell,
        (x, y) => inPlaza(x, y) && (x === px0 || x === px1 - 1 || y === py0 || y === py1 - 1), 6)
    }
  }
  // 4) 池塘：水面 + 岸过渡
  paintRegion(ctx, tileSets.water, WATER_TILES, worldW, worldH, cell, inPond, 8)
  if (tileSets.watergrass) {
    paintRegion(ctx, tileSets.watergrass, [[1, 0], [2, 0], [1, 1], [2, 1]], worldW, worldH, cell, nearPond, 9)
  }
  // 5) 农田：耕地底 + 麦田/青苗（行式混种 + 格级随机缺株）+ 栅栏环 + 朝路栅门
  for (const f of farms) {
    const fx0 = Math.floor(f.x0)
    const fy0 = Math.floor(f.y0)
    const fx1 = Math.ceil(f.x1)
    const fy1 = Math.ceil(f.y1)
    paintRegion(ctx, tileSets.plowedSoil, SOIL_TILES, worldW, worldH, cell, inRect(f), 10)
    const isRing = (x: number, y: number): boolean =>
      x === fx0 || x === fx1 - 1 || y === fy0 || y === fy1 - 1
    // 栅门：朝最近道路/广场的一边，取中间两格开路（铺深色土）
    const gateSide = farmGateSide(f, roads, plazaR)
    const isGate = (x: number, y: number): boolean => {
      const mid = Math.floor((fx0 + fx1) / 2)
      const midY = Math.floor((fy0 + fy1) / 2)
      if (gateSide === 'w') return x === fx0 && (y === midY - 1 || y === midY)
      if (gateSide === 'e') return x === fx1 - 1 && (y === midY - 1 || y === midY)
      if (gateSide === 'n') return y === fy0 && (x === mid - 1 || x === mid)
      if (gateSide === 's') return y === fy1 - 1 && (x === mid - 1 || x === mid)
      return false
    }
    if (tileSets.dirt2) {
      paintRegion(ctx, tileSets.dirt2, DIRT2_TILES, worldW, worldH, cell,
        (x, y) => inRect(f)(x, y) && isRing(x, y) && isGate(x, y), 11)
    }
    if (tileSets.fence) {
      paintRegion(ctx, tileSets.fence, FENCE_TILES, worldW, worldH, cell,
        (x, y) => inRect(f)(x, y) && isRing(x, y) && !isGate(x, y), 12)
    }
    // 作物：栅栏内侧，行式 wheat / youngwheat 交替 + 缺株
    const cropZone = (x: number, y: number): boolean =>
      inRect(f)(x, y) && !isRing(x, y)
    if (tileSets.wheat) {
      paintRegion(ctx, tileSets.wheat, WHEAT_TILES, worldW, worldH, cell,
        (x, y) => cropZone(x, y) && y % 2 === 0 && hash2(x, y, 13) % 6 !== 0, 13)
    }
    if (tileSets.youngWheat) {
      paintRegion(ctx, tileSets.youngWheat, YOUNG_WHEAT_TILES, worldW, worldH, cell,
        (x, y) => cropZone(x, y) && y % 2 === 1 && hash2(x, y, 14) % 6 !== 0, 14)
    }
  }
  // 6) 门前小路（最后铺：接到主路/广场）
  paintBuildingPaths(ctx, map, tileSets, worldW, worldH, cell)

  const tex = Texture.from(canvas)
  const sprite = new Sprite(tex)
  sprite.width = worldW
  sprite.height = worldH
  ground.addChild(sprite)
  return ground
}

/** 农田栅门朝向：离农田中心最近的道路/广场格所在方向。 */
function farmGateSide(f: RectRegion, roads: MapContent['roads'], plazaR: RectRegion | null): 'n' | 's' | 'w' | 'e' | null {
  const cx = (f.x0 + f.x1) / 2
  const cy = (f.y0 + f.y1) / 2
  let best: 'n' | 's' | 'w' | 'e' | null = null
  let bestD = Infinity
  const roadCells: Array<[number, number]> = []
  for (const r of roads) {
    const [rx, ry, rw, rh] = r.rect
    for (let y = Math.floor(ry); y < Math.ceil(ry + rh); y += 1) {
      for (let x = Math.floor(rx); x < Math.ceil(rx + rw); x += 1) roadCells.push([x + 0.5, y + 0.5])
    }
  }
  if (plazaR) roadCells.push([(plazaR.x0 + plazaR.x1) / 2, (plazaR.y0 + plazaR.y1) / 2])
  for (const [px, py] of roadCells) {
    const d = Math.hypot(px - cx, py - cy)
    if (d >= bestD) continue
    const dx = px - cx
    const dy = py - cy
    bestD = d
    best = Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? 'e' : 'w') : (dy > 0 ? 's' : 'n')
  }
  return best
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
  const style = b.style ?? 'gable'
  const doorN = (b.door ?? 's') === 'n'
  const wallHex = hexNum(b.wall)
  const roofHex = hexNum(b.roof)
  const roofDark = shade(roofHex, -0.24)
  const wallDark = shade(wallHex, -0.38)
  const back = new Container()
  const g = new Graphics()

  // 落地阴影（修复：房子不再「贴」在草地上）
  g.ellipse(x + w / 2, y + h + 0.07, w * 0.62, 0.16).fill({ color: 0x1c3a22, alpha: 0.22 })
  // 地基裙边
  g.rect(x - 0.08, y + h - 0.1, w + 0.16, 0.14).fill({ color: shade(wallHex, -0.3) })

  // 墙身
  g.rect(x, y, w, h).fill({ color: wallHex })
  // 墙板纹理：flat=横向板条 / shop=店面条纹
  if (style === 'flat' || style === 'shop') {
    const strips = style === 'flat' ? 6 : 4
    for (let i = 1; i < strips; i += 1) {
      g.rect(x + 0.04, y + (h * i) / strips - 0.015, w - 0.08, 0.03)
        .fill({ color: shade(wallHex, -0.07), alpha: 0.5 })
    }
  }

  // 烟囱（map.json 显式指定，缺省按 id hash 决定；位置暴露给烟粒子层）
  let hash = 0
  for (let i = 0; i < b.id.length; i += 1) hash = (hash * 31 + b.id.charCodeAt(i)) >>> 0
  let chimney: { x: number; y: number } | null = null
  const hasChimney = b.chimney ?? hash % 3 === 0
  if (hasChimney) {
    const cx = x + w * 0.74
    const cy = y - h * 0.16
    g.rect(cx - w * 0.055, cy, w * 0.11, h * 0.38).fill({ color: roofDark })
    g.rect(cx - w * 0.07, cy - 0.05, w * 0.14, 0.08).fill({ color: shade(roofHex, -0.32) })
    chimney = { x: cx, y: cy }
  }

  // 屋顶：gable/shop 人字顶（挑檐 + 左暗面 + 脊线）；flat 平顶檐板
  if (style === 'gable' || style === 'shop') {
    const eaves = 0.16
    g.poly([x - eaves, y + h * 0.5, x + w + eaves, y + h * 0.5, x + w / 2, y - 0.24], true)
      .fill({ color: roofHex })
    g.poly([x - eaves, y + h * 0.5, x + w / 2, y + h * 0.5, x + w / 2, y - 0.24], true)
      .fill({ color: shade(roofHex, -0.14), alpha: 0.5 })
    g.poly([x - eaves, y + h * 0.5, x + w + eaves, y + h * 0.5], true)
      .stroke({ width: 0.05, color: roofDark })
    g.poly([x + w / 2, y - 0.22, x + w / 2 + 0.1, y - 0.14], true)
      .stroke({ width: 0.035, color: shade(roofHex, 0.2), alpha: 0.8 })
  } else {
    g.rect(x - 0.12, y - 0.12, w + 0.24, 0.17).fill({ color: roofDark })
    g.rect(x - 0.12, y - 0.12, w + 0.24, 0.05).fill({ color: shade(roofHex, 0.15) })
  }

  // 窗户（白框 + 玻璃 + 十字；gable 加百叶窗与窗台花箱）
  for (const win of buildingWindows(b)) {
    g.rect(win.x - 0.06, win.y - 0.06, win.w + 0.12, win.h + 0.12).fill({ color: shade(wallHex, -0.14) })
    g.rect(win.x, win.y, win.w, win.h).fill({ color: 0xf6f1e4 })
    g.rect(win.x + 0.05, win.y + 0.05, win.w - 0.1, win.h - 0.1).fill({ color: 0x8fc4e0 })
    g.rect(win.x + win.w / 2 - 0.03, win.y + 0.06, 0.06, win.h - 0.12).fill({ color: 0xf6f1e4 })
    g.rect(win.x + 0.06, win.y + win.h / 2 - 0.03, win.w - 0.12, 0.06).fill({ color: 0xf6f1e4 })
    if (style === 'gable') {
      g.rect(win.x - 0.13, win.y, 0.07, win.h).fill({ color: wallDark })
      g.rect(win.x + win.w + 0.06, win.y, 0.07, win.h).fill({ color: wallDark })
      g.rect(win.x - 0.04, win.y + win.h, win.w + 0.08, 0.1).fill({ color: 0x7a5230 })
      g.circle(win.x + 0.05, win.y + win.h - 0.03, 0.05).fill({ color: 0xd96a8a })
      g.circle(win.x + win.w - 0.05, win.y + win.h - 0.03, 0.05).fill({ color: 0xf2d06b })
    }
  }

  // 店面雨棚（shop）
  if (style === 'shop') {
    const aw = w + 0.24
    const ah = 0.3
    const ax = x - 0.12
    const ay = y + h * 0.1
    const stripes = 5
    for (let i = 0; i < stripes; i += 1) {
      const sx = ax + (aw * i) / stripes
      g.rect(sx, ay, aw / stripes, ah).fill({ color: i % 2 === 0 ? roofHex : 0xf6f1e4 })
    }
    g.rect(ax, ay + ah, aw, 0.045).fill({ color: roofDark })
  }

  // 阳台（gable 可选）：木平台 + 栏杆 + 支撑柱
  if (style === 'gable' && b.balcony) {
    const bw = w * 0.6
    const bx = x + w / 2 - bw / 2
    const by = y + h * 0.4
    g.rect(bx, by, bw, 0.09).fill({ color: 0x8a5a35 })
    g.rect(bx, by - 0.17, bw, 0.05).fill({ color: 0xa5764a })
    for (let i = 0; i <= 5; i += 1) {
      const px = bx + (bw * i) / 5
      g.rect(px - 0.016, by - 0.17, 0.032, 0.17).fill({ color: 0x7a5230 })
    }
    g.rect(bx + 0.08, by + 0.06, 0.045, h * 0.22).fill({ color: 0x7a5230 })
    g.rect(bx + bw - 0.12, by + 0.06, 0.045, h * 0.22).fill({ color: 0x7a5230 })
  }

  // 招牌（有 sign 时：木牌 + 挂钩）
  if (b.sign) {
    const bw = 0.62
    const bh = 0.4
    const bx = x + w / 2 - bw / 2
    const by = y + h * 0.14
    g.rect(bx, by - 0.05, 0.04, 0.08).fill({ color: 0x5b4a3a })
    g.rect(bx + bw - 0.04, by - 0.05, 0.04, 0.08).fill({ color: 0x5b4a3a })
    g.roundRect(bx, by, bw, bh, 0.06).fill({ color: shade(wallHex, -0.28) })
    g.roundRect(bx, by, bw, bh, 0.06).stroke({ width: 0.045, color: shade(wallHex, -0.5) })
    const signText = new Text({
      text: b.sign,
      style: { fontSize: 0.3, fill: 0xfff6df },
    })
    signText.anchor.set(0.5)
    signText.position.set(x + w / 2, by + bh / 2)
    back.addChild(signText)
  }
  back.addChild(g)

  // 前景：门侧墙裙（南门遮挡走过门前的角色）+ 门/台阶/脚垫/门灯
  const front = new Container()
  const fg = new Graphics()
  const doorW = 0.38
  const doorH = h * 0.34
  if (!doorN) {
    const skirtTop = y + h * 0.64
    fg.rect(x, skirtTop, w, y + h - skirtTop).fill({ color: wallHex })
    fg.rect(x, skirtTop, w, 0.05).fill({ color: shade(wallHex, -0.1), alpha: 0.7 })
    const dx = x + w / 2 - doorW / 2
    const dy = y + h - doorH - 0.05
    fg.rect(dx, dy, doorW, doorH).fill({ color: shade(wallHex, -0.48) })
    fg.rect(dx + 0.03, dy + 0.03, doorW - 0.06, doorH - 0.06).fill({ color: shade(wallHex, -0.4) })
    fg.circle(dx + doorW - 0.12, dy + doorH / 2, 0.04).fill({ color: 0xf2d06b })
    // 台阶 + 脚垫 + 门灯
    fg.rect(dx - 0.08, y + h - 0.06, doorW + 0.16, 0.1).fill({ color: 0x8a8f98 })
    fg.rect(dx - 0.03, y + h + 0.02, doorW + 0.06, 0.12).fill({ color: 0x9a5f3a })
    fg.rect(dx - 0.24, dy + 0.02, 0.09, 0.16).fill({ color: 0x5b4a3a })
    fg.circle(dx - 0.2, dy + 0.1, 0.06).fill({ color: 0xf6e3b0, alpha: 0.9 })
  } else {
    // 北门：画在背墙上部 + 外侧台阶
    const dx = x + w / 2 - doorW / 2
    const dy = y + 0.02
    fg.rect(dx, dy, doorW, doorH).fill({ color: shade(wallHex, -0.48) })
    fg.rect(dx + 0.03, dy + 0.03, doorW - 0.06, doorH - 0.06).fill({ color: shade(wallHex, -0.4) })
    fg.circle(dx + doorW - 0.12, dy + doorH / 2, 0.04).fill({ color: 0xf2d06b })
    fg.rect(dx - 0.08, y - 0.08, doorW + 0.16, 0.1).fill({ color: 0x8a8f98 })
    fg.rect(dx - 0.03, y - 0.16, doorW + 0.06, 0.12).fill({ color: 0x9a5f3a })
  }
  front.addChild(fg)

  return { back, front, z: y + h, chimney }
}

function drawTree(x: number, y: number): Container {
  const c = new Container()
  const g = new Graphics()
  g.ellipse(x, y + 0.02, 0.28, 0.08).fill({ color: 0x2f5d2f, alpha: 0.18 })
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
  g.ellipse(x, y + 0.03, 0.52, 0.14).fill({ color: 0x2f5d2f, alpha: 0.18 })
  g.circle(x, y - 0.12, 0.46).stroke({ width: 0.1, color: 0x8a6a48 })
  g.circle(x, y - 0.12, 0.38).fill({ color: 0x6f9fd8, alpha: 0.85 })
  g.rect(x - 0.44, y - 0.62, 0.09, 0.5).fill({ color: 0x7a5230 })
  g.rect(x + 0.35, y - 0.62, 0.09, 0.5).fill({ color: 0x7a5230 })
  g.rect(x - 0.52, y - 0.66, 1.04, 0.1).fill({ color: 0x8a6a48 })
  c.addChild(g)
  return c
}

function drawFountain(x: number, y: number): Container {
  const c = new Container()
  const g = new Graphics()
  g.ellipse(x, y + 0.05, 0.62, 0.16).fill({ color: 0x1c3a22, alpha: 0.2 })
  g.ellipse(x, y - 0.02, 0.62, 0.2).fill({ color: 0x8a8f98 })
  g.ellipse(x, y - 0.06, 0.54, 0.17).fill({ color: 0xa9aeb6 })
  g.ellipse(x, y - 0.08, 0.4, 0.13).fill({ color: 0x7fb8d9 })
  g.ellipse(x - 0.12, y - 0.1, 0.16, 0.05).fill({ color: 0xaad2ea, alpha: 0.8 })
  g.rect(x - 0.035, y - 0.34, 0.07, 0.27).fill({ color: 0x9fd0e8, alpha: 0.9 })
  g.circle(x, y - 0.36, 0.09).fill({ color: 0xbfe2f2, alpha: 0.85 })
  g.circle(x - 0.1, y - 0.3, 0.05).fill({ color: 0xbfe2f2, alpha: 0.8 })
  g.circle(x + 0.1, y - 0.3, 0.05).fill({ color: 0xbfe2f2, alpha: 0.8 })
  c.addChild(g)
  return c
}

function drawBench(x: number, y: number): Container {
  const c = new Container()
  const g = new Graphics()
  g.ellipse(x, y + 0.02, 0.5, 0.12).fill({ color: 0x2f5d2f, alpha: 0.18 })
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
  g.ellipse(x, y + 0.02, 0.16, 0.05).fill({ color: 0x2f5d2f, alpha: 0.18 })
  g.rect(x - 0.14, y - 0.04, 0.28, 0.08).fill({ color: 0x5b4a3a })
  g.rect(x - 0.035, y - 0.6, 0.07, 0.58).fill({ color: 0x5b4a3a })
  g.rect(x - 0.035, y - 0.68, 0.22, 0.06).fill({ color: 0x5b4a3a })
  g.circle(x + 0.19, y - 0.68, 0.1).fill({ color: 0xf6e3b0 })
  g.circle(x + 0.19, y - 0.68, 0.1).stroke({ width: 0.025, color: 0x5b4a3a })
  c.addChild(g)
  return { node: c, z: y + 0.4, bulb: { bulbX: x + 0.19, bulbY: y - 0.68 } }
}

export async function drawMap(
  map: MapContent,
  worldW: number,
  worldH: number,
  tileSets?: Record<string, Texture>,
): Promise<StaticMap> {
  // 地面 tile 拼贴（素材缺失时回退纯色草地）
  const ground = tileSets && Object.keys(tileSets).length > 0
    ? buildGround(map, worldW, worldH, tileSets)
    : (() => {
        const c = new Container()
        c.addChild(
          new Graphics()
            .rect(0, 0, worldW, worldH)
            .fill({ color: hexNum(map.palette.grass ?? '#74a561') }),
        )
        return c
      })()

  // 可遮挡物：建筑（背层 + 前景裙边）、树、路灯、水井、喷泉、长椅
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
    else if (d.kind === 'fountain') items.push({ node: drawFountain(x, y), z: y + 0.4 })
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
