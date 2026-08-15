import { zh } from './zh'

const DEFAULT_BASE_URL = 'http://localhost:8080'

export interface ClockState {
  tick: number
  game_seconds: number
  ts_game: string
}

/** 生命周期状态（生老病死：年龄/健康/生命阶段/存活） */
export interface BodyState {
  age: number
  health: number
  life_stage: string
  life_stage_cn: string
  alive: boolean
}

/** 情绪状态（L0 PAD 三维 + 七情标签，工程性投射） */
export interface EmotionState {
  valence: number
  arousal: number
  dominance: number
  label: string
}

export interface AgentState {
  id: string
  name: string
  x: number
  y: number
  plan: string
  identity: string
  language: string
  memory_count: number
  /** 情绪（/state 摘要暴露） */
  emotions?: EmotionState
  /** 生命周期（/state 摘要暴露） */
  body?: BodyState
  /** /state 摘要直接给出的需求/状态字段（居民列表状态徽标 + 需求迷你条用） */
  energy?: number
  satiety?: number
  stress?: number
  sleeping?: boolean
  eating?: boolean
  eat_place?: string
  profession?: string
  workplace?: string
  interests?: string[]
}

export interface PlayerState {
  name: string
  x: number
  y: number
  /** 外部输入种类：player（人类玩家）| ai（AI 化身） */
  kind?: string
}

export interface TownState {
  clock: ClockState
  facts: Record<string, unknown>
  agents: Record<string, AgentState>
  players: Record<string, PlayerState>
  event_buffer_len: number
}

export interface ActionEvent {
  tick: number
  agent: string | null
  action: string | null
}

export interface DecisionEvent {
  tick: number
  agent: string | null
  decision: string | null
  memories_used?: unknown
}

export interface SpeakEvent {
  tick: number
  agent: string | null
  text: string | null
}

export interface LLMResponseEvent {
  tick: number
  agent: string | null
  content: string | null
  total_tokens?: number | null
}

export interface Summary {
  total_events: number
  agents: string[]
  type_counts: Record<string, number>
  actions: ActionEvent[]
  decisions: DecisionEvent[]
  speaks: SpeakEvent[]
  llm_responses: LLMResponseEvent[]
  reports: unknown[]
}

export interface MapBuilding {
  id: string
  name: string
  rect: number[]
  roof: string
  wall: string
  sign: string | null
  /** gable（人字顶）| flat（平顶）| shop（雨棚店面） */
  style?: string
  /** 门向：s（南，默认）| n（北）——决定门前小路方向 */
  door?: string
  chimney?: boolean | null
  balcony?: boolean
  /** 是否画门前小路（默认 true） */
  path?: boolean
}

export interface MapContent {
  schema_version: number
  world: { width: number; height: number }
  palette: Record<string, string>
  roads: { rect: number[]; kind: string }[]
  plaza: { rect: number[] } | null
  farms: { rect: number[] }[]
  ponds: { center: number[]; radius: number }[]
  buildings: MapBuilding[]
  lamps: { id: string; pos: number[] }[]
  decor: { kind: string; pos: number[] }[]
}

const envBase = import.meta.env.VITE_API_BASE
const baseUrl = (
  typeof envBase === 'string' && envBase.trim() ? envBase.trim() : DEFAULT_BASE_URL
).replace(/\/+$/, '')

async function getJson<T>(path: string): Promise<T> {
  const res = await fetch(baseUrl + path)
  if (!res.ok) {
    throw new Error(zh.api.getFailed + ' ' + path + zh.api.failed + res.status + ' ' + res.statusText)
  }
  return (await res.json()) as T
}

async function postJson<T>(path: string, payload: unknown): Promise<T> {
  const res = await fetch(baseUrl + path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  let data: T = {} as T
  try {
    data = (await res.json()) as T
  } catch {
    data = {} as T
  }
  if (!res.ok) {
    const msg = (data as { error?: string }).error
    throw new Error(msg || zh.api.postFailed + ' ' + path + zh.api.failed + res.status + ' ' + res.statusText)
  }
  return data
}

async function putJson<T>(path: string, payload: unknown): Promise<T> {
  const res = await fetch(baseUrl + path, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  let data: T = {} as T
  try {
    data = (await res.json()) as T
  } catch {
    data = {} as T
  }
  if (!res.ok) {
    const msg = (data as { error?: string }).error
    throw new Error(msg || zh.api.putFailed + ' ' + path + zh.api.failed + res.status + ' ' + res.statusText)
  }
  return data
}

export function fetchState(): Promise<TownState> {
  return getJson<TownState>('/state')
}

export function fetchMap(): Promise<MapContent> {
  return getJson<MapContent>('/map')
}

export function fetchSummary(limit?: number): Promise<Summary> {
  // F-11：limit 为正数时只取各列表最后 limit 条，避免缓冲 1 万条时全量轮询放大请求体。
  const path = typeof limit === 'number' && limit > 0 ? `/summary?limit=${limit}` : '/summary'
  return getJson<Summary>(path)
}

export interface StreamEvent {
  type: string
  seq?: number
  tick?: number
  agent_id?: string | null
  payload?: Record<string, unknown>
  [key: string]: unknown
}

export function streamEvents(
  onEvent: (event: StreamEvent) => void,
  onError?: (event: Event) => void,
  onReconnect?: () => void,
): () => void {
  const source = new EventSource(baseUrl + '/events')
  let reconnecting = false
  source.onmessage = (msg) => {
    if (typeof msg.data !== 'string') return
    try {
      onEvent(JSON.parse(msg.data) as StreamEvent)
    } catch {
      // 无法解析的数据行忽略（服务端心跳是注释，不会进入 onmessage）
    }
  }
  source.onopen = () => {
    // F-7：断线自动重连后服务端会全量重放缓冲（seq 从 0 起）。在重连边界（此前已因
    // onerror 进入重连态）回调一次 onReconnect，让调用方复位 seq 游标，避免把「重连重放」
    // 误判为「服务端重启」或继续丢弃新事件。首次成功打开（无 onerror）不触发。
    if (reconnecting && onReconnect) {
      reconnecting = false
      onReconnect()
    }
  }
  source.onerror = (ev) => {
    reconnecting = true
    if (onError) onError(ev)
  }
  return () => source.close()
}

export interface MemoryEntry {
  id: string
  description: string
  type: string
  importance: number
  created_tick: number
  last_access_tick: number
  metadata: Record<string, unknown>
}

export interface AgentNeeds {
  /** 六欲/马斯洛：全部需求值（含 social/esteem/meaning 扩展） */
  all?: Record<string, number>
  energy: number
  satiety: number
  stress: number
  max_energy: number
  home: string
  sleeping: boolean
}

/** NPC 对某位他人（居民或玩家）的定向好感 */
export interface RelationState {
  name: string
  affinity: number
  exchanges: number
  first_met_tick: number
}

export interface AgentDetail {
  id: string
  name: string
  identity: string
  language: string
  plan: string
  x: number
  y: number
  directive: string | null
  recent_speech: string[]
  needs: AgentNeeds
  profession: string
  workplace: string
  interests: string[]
  /** 情绪（/agent/<id> 详情暴露） */
  emotions?: EmotionState
  /** 生命周期（/agent/<id> 详情暴露） */
  body?: BodyState
  relations: Record<string, RelationState>
  memories: MemoryEntry[]
  conversation_messages?: ConversationMessage[]
}

/** 活跃对话中的一条消息（后端 messages_of 返回） */
export interface ConversationMessage {
  speaker: string
  text: string
  conversation_id: string
}

export function fetchAgent(id: string): Promise<AgentDetail> {
  return getJson<AgentDetail>('/agent/' + encodeURIComponent(id))
}

export interface UpdateAgentResponse {
  ok?: boolean
  error?: string
  agent?: AgentDetail
}

export interface UpdateAgentFields {
  name?: string
  identity?: string
  language?: string
  max_energy?: number
  home?: string
  profession?: string
  workplace?: string
  interests?: string[]
}

export function updateAgent(
  id: string,
  fields?: UpdateAgentFields,
  reset = false,
  clearMemory = true,
): Promise<UpdateAgentResponse> {
  return putJson<UpdateAgentResponse>('/agent/' + encodeURIComponent(id), {
    fields,
    reset,
    clear_memory: clearMemory,
  })
}

export interface CommandResponse {
  ok?: boolean
  error?: string
  [key: string]: unknown
}

export function sendCommand(
  name: string,
  args: Record<string, unknown>,
  idempotency_key?: string,
): Promise<CommandResponse> {
  return postJson<CommandResponse>('/command', { name, args, idempotency_key })
}

export interface GateMetrics {
  relation_density: number
  diffusion_rate: number
  dialogue_relevance: number
  behavior_consistency: number
  n_agents: number
  interaction_pairs?: number
  speak_hear_edges?: number
  speaks_evaluated?: number
  n_speaks?: number
  n_avoid_agents?: number
}

export function fetchMetrics(): Promise<GateMetrics> {
  return getJson<GateMetrics>('/metrics')
}

export interface InputPayload {
  kind: 'ai' | 'player'
  source_id: string
  action: 'speak' | 'move'
  text?: string
  x?: number
  y?: number
  /** 定向发言对象（NPC 的 agent id）：点 NPC 聊天时带上，NPC 明确知道你在跟它说话 */
  target_id?: string
}

export function sendInput(payload: InputPayload): Promise<CommandResponse> {
  return postJson<CommandResponse>('/input', payload)
}
