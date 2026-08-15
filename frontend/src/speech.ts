// 发言文本提取：区分「真正的言语」与「非语言动作 JSON」。
//
// 背景（round1 阻塞 1）：mock/真实 LLM 的产出并不总是纯文本——agent.speak 事件的 payload.text
// 有时会带上一段动作 JSON（如 {"action":"speak","target":"lucky","text":"今天天气不错"}），
// 甚至 move/idle 这类纯动作 JSON 也会混进 speaks 流。若把它们原样塞进聊天气泡，玩家会看到
// 一堆 {"action":"move","target":"bob"} 的原始 JSON，极出戏。
//
// 分支规则（无前端测试框架，分支约定如下，改规则请同步本注释）：
//  1. 空值（null/undefined/空白）→ null（不进气泡）；
//  2. 非 JSON 外观的普通文本（不以 { 开头）→ 原样透传；
//  3. 以 { 开头但 JSON 解析失败 → 原样透传（可能是玩家在文本里敲了大括号，按言语对待）；
//  4. 解析成功且 action === 'speak' → 取 text 字段（text 缺失/非字符串 → null）；
//  5. 解析成功且 action 是其他动作（move/idle/go_place…）→ null（非言语，丢弃）；
//  6. 解析成功、无 action 但有字符串 text 字段 → 取 text（宽容对待缺 action 的言语 JSON）；
//  7. 解析成功、既无 action 也无 text → null（纯数据，不是言语）。
export function extractSpeechText(raw: string | null | undefined): string | null {
  if (raw == null) return null
  const text = String(raw).trim()
  if (text === '') return null
  if (!text.startsWith('{')) return text
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    return text // 分支 3：非法 JSON 按普通文本透传
  }
  if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) return null
  const obj = parsed as Record<string, unknown>
  if (typeof obj.action === 'string') {
    if (obj.action === 'speak' && typeof obj.text === 'string' && obj.text.trim() !== '') {
      return obj.text.trim()
    }
    return null // 分支 5：非 speak 动作一律丢弃
  }
  if (typeof obj.text === 'string' && obj.text.trim() !== '') {
    return obj.text.trim() // 分支 6：缺 action 但有 text
  }
  return null // 分支 7：纯数据
}
