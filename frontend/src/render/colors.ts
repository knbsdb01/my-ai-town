/** 角色配色（渲染层与列表共用，保证画布内外颜色一致）。 */

export const BODY_COLORS = [
  '#e0a83c',
  '#7fae5c',
  '#d97a9e',
  '#6f9fd8',
  '#9b8adf',
  '#d9c05c',
  '#5cb8b0',
  '#c98a5c',
]

export const PLAYER_BODY = '#ff8c00'

export function hashId(id: string): number {
  let h = 7
  for (let i = 0; i < id.length; i += 1) h = (h * 31 + id.charCodeAt(i)) >>> 0
  return h
}

export function bodyColorFor(id: string): string {
  return BODY_COLORS[hashId(id) % BODY_COLORS.length]
}
