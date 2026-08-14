/**
 * LPC（Liberated Pixel Cup）素材渲染支持（星露谷同类 16-bit 暖色农场像素风）。
 * 授权：CC-BY 3.0 / CC-BY-SA 3.0 / GPL 3.0（署名见 public/assets/lpc/CREDITS.txt）。
 * 素材来自 OpenGameArt 的 LPC 系列包（Base Assets / Farming tilesets / Farm / Crops）。
 *
 * - 角色：male_walkcycle.png / female_walkcycle.png / male_pants.png
 *   576x256 = 9 帧 x 4 行（64px/帧）。行序（经像素分析确认）：down=0, left=1, right=2, up=3。
 * - 地图 tile：32x32 px，各 PNG 的 tile 布局经像素分析确认（见下方常量）。
 */
import { Assets, Rectangle, Texture } from 'pixi.js'

export const LPC_BASE = '/assets/lpc/'

export const MALE_WALK_URL = LPC_BASE + 'male_walkcycle.png'
export const FEMALE_WALK_URL = LPC_BASE + 'female_walkcycle.png'
export const MALE_PANTS_URL = LPC_BASE + 'male_pants.png'

export type LpcDir = 'down' | 'left' | 'up' | 'right'

const _cache = new Map<string, Promise<Texture>>()

export function ensureTexture(url: string): Promise<Texture> {
  if (!_cache.has(url)) {
    _cache.set(url, Assets.load(url))
  }
  return _cache.get(url)!
}

/** 从已加载纹理取 32px tile 子纹理。 */
export function tileTex(base: Texture, col: number, row: number, size = 32): Texture {
  return new Texture({ source: base.source, frame: new Rectangle(col * size, row * size, size, size) })
}

/** walkcycle 帧：行序 down=0 / left=1 / right=2 / up=3（9 帧 x 4 行，64px）。 */
const WALK_ROWS: Record<LpcDir, number> = { down: 0, left: 1, right: 2, up: 3 }

export function lpcWalkFrames(base: Texture, dir: LpcDir): Texture[] {
  const row = WALK_ROWS[dir]
  const out: Texture[] = []
  for (let i = 0; i < 9; i += 1) {
    out.push(new Texture({ source: base.source, frame: new Rectangle(i * 64, row * 64, 64, 64) }))
  }
  return out
}

// ---------- 地图 tile 索引（经像素分析确认的实心 tile，scripts/analyze_lpc.py 可复核） ----------

/**
 * 草地 base（grass.png 3x6）：深浅交替的绿色实心/高覆盖变体。
 * 混铺 + 强随机 hash 打破「壁纸感」重复（修复问题 1：草地 tile 重复）。
 */
export const GRASS_TILES: Array<[number, number]> = [
  [1, 0], [2, 0], [1, 1], [2, 1], [1, 3], [0, 5], [1, 5], [2, 5],
]
/** 备用草地（grassalt.png 3x6）：与 grass.png 混铺增加纹理多样性。 */
export const GRASS_ALT_TILES: Array<[number, number]> = [
  [1, 0], [2, 0], [1, 1], [2, 1], [1, 3],
]
/** 草丛点缀（tallgrass.png）：低密度撒在草地上，破规律。 */
export const TALLGRASS_TILES: Array<[number, number]> = [
  [1, 0], [2, 0], [1, 1], [2, 1], [0, 3], [1, 3], [2, 3], [1, 4], [2, 4],
]
/** 土路 tile（dirt.png）：暖棕实心变体（路/门前小路/广场铺装）。 */
export const DIRT_TILES: Array<[number, number]> = [
  [1, 0], [2, 0], [1, 1], [2, 1], [1, 3], [0, 5], [1, 5], [2, 5],
]
/** 深色土 tile（dirt2.png）：广场边/农田边过渡用。 */
export const DIRT2_TILES: Array<[number, number]> = [
  [1, 0], [2, 0], [1, 1], [2, 1], [1, 3], [0, 5], [1, 5], [2, 5],
]
/** 沙地/广场 tile（sand.png）：金色沙变体。 */
export const SAND_TILES: Array<[number, number]> = [[2, 0], [2, 1], [1, 3]]
/** 水面 tile（water.png）：蓝色纯水变体。 */
export const WATER_TILES: Array<[number, number]> = [[1, 0], [2, 0], [1, 1], [2, 1]]
/** 耕地 tile（plowed_soil.png）：棕色垄沟变体。 */
export const SOIL_TILES: Array<[number, number]> = [
  [1, 0], [2, 0], [1, 1], [2, 1], [1, 2], [1, 3], [1, 4], [1, 5], [2, 5],
]
/** 成熟麦田 tile（wheat.png）：金黄变体。 */
export const WHEAT_TILES: Array<[number, number]> = [
  [1, 0], [2, 0], [1, 1], [2, 1], [0, 3], [1, 3], [2, 3],
]
/** 青苗 tile（youngwheat.png）：嫩绿变体。 */
export const YOUNG_WHEAT_TILES: Array<[number, number]> = [
  [1, 0], [2, 0], [1, 1], [2, 1], [0, 3], [1, 3], [2, 3],
]
/** 栅栏 tile（fence.png）：高覆盖木桩变体（农田四边）。 */
export const FENCE_TILES: Array<[number, number]> = [[1, 5], [2, 5], [1, 4], [0, 5]]

/** 素材 URL 表。 */
export const TILE_URLS = {
  grass: LPC_BASE + 'grass.png',
  grassalt: LPC_BASE + 'grassalt.png',
  dirt: LPC_BASE + 'dirt.png',
  dirt2: LPC_BASE + 'dirt2.png',
  sand: LPC_BASE + 'sand.png',
  water: LPC_BASE + 'water.png',
  watergrass: LPC_BASE + 'watergrass.png',
  plowedSoil: LPC_BASE + 'plowed_soil.png',
  wheat: LPC_BASE + 'wheat.png',
  youngWheat: LPC_BASE + 'youngwheat.png',
  crops: LPC_BASE + 'crops.png',
  fence: LPC_BASE + 'fence.png',
  tallgrass: LPC_BASE + 'tallgrass.png',
  plants: LPC_BASE + 'plants.png',
  farmingFishing: LPC_BASE + 'farming_fishing.png',
  treetop: LPC_BASE + 'treetop.png',
  trunk: LPC_BASE + 'trunk.png',
  barrel: LPC_BASE + 'barrel.png',
  signs: LPC_BASE + 'signs.png',
} as const

/** 一次加载全部地图 tile 素材（返回 [key, texture] 映射；个别失败降级跳过）。 */
export async function loadTileSets(): Promise<Record<string, Texture>> {
  const keys = Object.keys(TILE_URLS) as Array<keyof typeof TILE_URLS>
  const entries = await Promise.all(
    keys.map(async (k) => {
      try {
        return [k, await ensureTexture(TILE_URLS[k])] as const
      } catch {
        return null
      }
    }),
  )
  const out: Record<string, Texture> = {}
  for (const e of entries) {
    if (e) out[e[0]] = e[1]
  }
  return out
}

// ---------- 角色分配（星露谷风：同套 walkcycle + tint 差异化，类似村民换装） ----------

export interface LpcCharacter {
  url: string
  tint: number
  size: number
}

const AGENT_LOOK: Record<string, { url: string; tint: number }> = {
  lucky: { url: MALE_WALK_URL, tint: 0xffffff },
  bob: { url: MALE_PANTS_URL, tint: 0xffffff },
  stella: { url: FEMALE_WALK_URL, tint: 0xffe4dc },
  alice: { url: FEMALE_WALK_URL, tint: 0xc8dcff },
  pete: { url: MALE_WALK_URL, tint: 0xe8dcc0 },
}

export function characterFor(agentId: string, isPlayer: boolean): LpcCharacter {
  if (isPlayer) {
    // 修复问题 5：玩家比例过小且肤色偏橙——放大到 1.55（约半栋屋高），
    // tint 用暖肤色替换原橙色染色。
    return { url: FEMALE_WALK_URL, tint: 0xffe8d0, size: 1.55 }
  }
  const look = AGENT_LOOK[agentId]
  if (look) return { ...look, size: 1.55 }
  // 未知名角色：按名字 hash 从三套中轮换
  let h = 0
  for (let i = 0; i < agentId.length; i += 1) h = (h * 31 + agentId.charCodeAt(i)) >>> 0
  const pool = [
    { url: MALE_WALK_URL, tint: 0xffffff },
    { url: MALE_PANTS_URL, tint: 0xd8f0d8 },
    { url: FEMALE_WALK_URL, tint: 0xffe4dc },
  ]
  return { ...pool[h % pool.length], size: 1.55 }
}
