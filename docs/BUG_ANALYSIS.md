# ai-town 对比与 my-ai-town 问题诊断报告

> **修复进度**：第 0 批 ✅ 已完成（2026-06 月，见"修复记录"章）；第 1-3 批待做。

> 生成方式：主 agent 深度阅读两个项目核心代码 + 3 个分析子代理并行诊断 + 真实运行验证。
> 结论先行：my-ai-town 的"功能多但不好用"不是错觉。**382 个单测全绿，但多个模块从未接入运行时主循环（只在测试里"可用"），另有数个交互断链和参数错配**。本文按 P0-P2 分级列出，附 ai-town 对应机制与修复建议。

---

## 一、深度对比（两项目本质差异）

| 维度 | ai-town（a16z 原版） | my-ai-town |
|---|---|---|
| 定位 | 可分享的多人聊天沙盒 | 可观测优先的社会模拟 + 外部 AI 体验优化 |
| 后端 | Convex（托管函数式后端：事务/向量搜索/cron/乐观并发） | Python 3.12 headless 引擎 + 事件溯源 JSONL + HTTP/SSE |
| 前端 | React 18 + PixiJS 7 + pixi-viewport | React 19 + PixiJS 8 + 自写 TownRenderer（712 行） |
| 论文机制 | 部分（记忆嵌入检索 + 对话；无反思树/规划） | 完整（记忆流三要素打分/反思树+证据指针/日计划/对话） |
| NPC 生活 | 无节律，只有游荡/聊天/活动 emoji | 吃饭/睡觉/工作/娱乐节律 + 需求三维 + 主动发言冷却 |
| 对话 | **状态机强制回应**（invited→walkingOver→participating→typing→message，invite 80% 概率接受、人类必接受、cooldown 轮替、超时告别） | **广播 + 概率回应**（prompt 提示"you should reply"，无状态机、无回应义务） |
| 记忆 | 真实 embedding 向量搜索（Ollama mxbai-embed-large） | 字符 bigram 词法相似度（**对中文基本失效，实测语义强相关句相关性=0**） |
| 移动 | A* 寻路 + 碰撞 + 面对面转向 | 直线移动 + 无碰撞（会穿模） |
| 时间 | 真实时间；引擎 tick 16ms、step 1s；历史时间回放缓冲 | 可调时钟（实时/加速/暂停/步进/seek）——**但暂停有 bug（见下）** |
| 生命周期 | heartbeat + idle 5 分钟自动停世界 + 死引擎 cron 踢动 | 无：关掉页面后 tick 线程仍每秒烧 LLM token |
| 可观测性 | 弱（LLM 决策黑盒） | 碾压（每次 LLM 调用/记忆检索全量 prompt+打分进 JSONL，反思树带证据指针） |
| 测试 | 6 个测试文件 | 39 个测试文件、382 个测试函数、全绿 |
| 部署 | 4 套方案（Convex 云/Docker/Fly/Vercel） | 本地单命令 serve + 进程守护脚本 |

---

## 二、BUG 清单（已实证）

### P0-1【已实测】注入台"暂停"只冻结时钟，世界仍在运转

- 位置：`engine/server/runtime.py:126-148`（`_run`）
- 现象：`Clock.advance()` 在 paused 时 no-op，但 `_run` 无条件继续 `emit world.tick` + `run_phase3_tick`。实测：暂停后 1.2 秒内产生 **124 个新事件（20 次 agent.act、4 次 world.tick，tick 恒为 76）**——NPC 继续移动/说话，LLM 继续烧钱。
- 根因：paused 只被 `advance` 消费，`_run` 没检查。
- 修复：`_run` 开头 `if self.clock.paused: self._stop_event.wait(self.tick_interval); continue`。补测试：暂停后 `recent_events()` 长度不变。

### P0-2【静态确认】Phase 5 "优化闭环"从未接入运行时

- 位置：`engine/triggers/triggers.py`、`engine/optimizer/optimizer.py`、`engine/metrics/metrics.py`
- 现象：grep 证明 `TriggerScheduler.maybe_trigger`、`Optimizer`、`compute_metrics` **只被测试文件调用**。`runtime._run` 里没有 trigger 调度、没有 metrics 统计、没有 optimizer。
- 结论：STATUS.md 声称"Phase 5 ✅ 优化闭环落地"，实际是"库函数 + 单测存在，运行时零接线"。`system.trigger` 事件永远不可能产生（除非外部手动 inject_event）。
- 修复：在 `TownRuntime` 里加 `trigger_scheduler` + `metrics_collector`（可选开关），`_run` 每 tick 调 `maybe_trigger`，或明确降级文档说明"Phase 5 仅库级可用"。

### P0-3【静态确认】注入台 `set_llm_override` 切换 LLM 零效果

- 位置：`engine/commands/commands.py:142-144`、`engine/town.py:18`
- 现象：设置 `town.llm_override` 后，**没有任何代码读取它**（runtime 的 `self.llm` 在启动时选定）。用户点"切换 LLM"只改了一个死字段。
- 修复：要么让 `_decide` 按 `llm_override` 选客户端，要么从注入台 UI 移除该命令。

### P0-4【静态确认】"AI 化身"（kind=ai）发言对世界零影响

- 位置：`engine/server/runtime.py:352-361`（`submit_input`）、`engine/commands/commands.py:48-51`
- 现象：`kind=ai` 的 speak 走 `cmds.handle("ai.speak")` → 只 emit `ai.speak` 事件，**不注入任何 agent.heard**。只有 `kind=player` 有 `_player_speak` 特殊处理。前端 PlayPanel 高级模式的"AI 化身"发言后 NPC 完全无感知——"外部 AI 进世界体验"的核心入口是假的。
- 修复：`ai.speak` 复用 `_player_speak` 的投递逻辑（或抽公共 `_deliver_speech`），且 `ai.move` 同样应落世界实体。

### P1-1【静态确认】`dialogue.converse` 多轮对话是死代码

- 位置：`engine/agents/dialogue.py:33`（只有 `tests/test_dialogue.py` 调用）
- 现象：真实世界用 `interaction.py` 的广播 speak，`converse` 的"多轮 + 记忆条件生成"从未运行。"多轮对话"功能不存在于运行时。
- 修复：删除或改造为 P0 级"对话状态机"的核心（见第四部分）。

### P1-2【静态确认】run3 子命令的日计划节奏错 100 倍

- 位置：`engine/cli/main.py`（`cmd_run3` 硬编码 `Clock(tick_duration=1.0)`；run3 parser 无 `--tick-duration` 参数）、`engine/agents/needs.py:52`（`HOUR_TICKS=12` 假设 300s/tick）
- 现象：`plan_every=288` 注释写"≈ 一天（300s/tick）"，但 run3 里 288 tick 只有 288 游戏秒 = **4.8 分钟**——NPC 每 4.8 分钟做一次"日计划"；needs 衰减同理 12 秒一次。serve 模式正常（tick_duration=300），run3/simulate/demo 全错。
- 修复：给 run3/simulate/demo 加 `--tick-duration`（默认 300），或让 `HOUR_TICKS`/plan 节奏基于 `game_seconds` 而非 tick 数。

### P1-3【静态确认】"审计回放"只能重建事件计数，不能重建世界

- 位置：`engine/core/replay.py`（26 行）、`engine/core/event_bus.py:31-40`（`fold_state` 只累计 counts）
- 现象：`rebuild_state` 产出的 `State` 只有 tick/game_seconds/seq/counts。回放不能重建 agent/记忆/位置——"回放"实际是"日志统计"。STATUS.md 声称的"审计回放（同参数离线复现崩溃/调试）"不存在。
- 修复：明确降级文档（当前阶段回放=日志统计），或实现真正的 event-sourced 投影（fold 世界状态）。

### P1-4【已实测】记忆检索 relevance 对中文基本失效

- 位置：`engine/memory/memory.py:29-44`（`_bigrams` 字符级）、`engine/llm/client.py:104`（`embed()` 抛 NotImplementedError，DeepSeek 无公开 embedding 端点）
- 现象：实测"昨晚下了一场大雨" vs "雨水打湿了地面"相关性 **0.0000**（英文同义句 0.2352）。中文词不共享字符即零相关，retrieve 的 top-k 对中文近似随机——**这是"NPC 记不住事/答非所问"的根因之一**。
- 修复：三选一（按成本）：a) 换用支持 embedding 的模型（如硅基流动/Qwen embedding，OpenAI 协议）；b) 中文分词（jieba）+ 词级 bigram；c) 用 LLM 打分 relevance（贵但准）。同时给 `retrieve` 加权（当前 1:1:1，relevance 失效等于砍掉 1/3 权重）。

### P1-5【静态确认】玩家说话"无回应"是概率性的，无强制回应义务

- 位置：`engine/agents/interaction.py`（`build_action_prompt` 只注入 "You should reply" 提示词）
- 现象：NPC 是否回应完全靠 LLM 自由裁量 + 冷却豁免（player_talked 只豁免冷却，不强制回应）。玩家喊三句没人理是设计使然。
- 修复：见第四部分 P0（对话状态机）。

### P2-1【静态确认】无碰撞：NPC 直线移动穿模

- 位置：`engine/agents/interaction.py`（`move_toward`/move_away 只 clamp 边界）
- ai-town 对比：A* 寻路 + `blocked` 判定 + COLLISION_THRESHOLD。
- 修复：低配——移动到目标前检查目标格子是否有其他实体；中配——BFS 绕行。

### P2-2【静态确认】LLM 调用无重试、无降级

- 位置：`engine/llm/logged.py`（`chat` 直接转发）、`engine/llm/client.py:120`（超时 120s）
- 现象：网络错误/5xx 直接抛 → 该 tick 该 agent 无动作；120s 超时会把整个 tick 线程卡 2 分钟（其它 agent 已并发完，但 tick 时长被拉长）。ai-town 有 `retryWithBackoff([1000,10000,20000]+抖动)` 且只重试 429/5xx。
- 修复：在 `OpenAICompatibleClient.chat` 加 backoff 重试（429/5xx/超时），重试次数写入 `llm.response` payload。

### P2-3【静态确认】无人观看时世界空转烧钱

- 位置：`engine/server/runtime.py:_run`（无条件每秒 run_phase3_tick）
- ai-town 对比：heartbeat + `stopInactiveWorlds` cron（5 分钟无观众停世界）+ `restartDeadWorlds`（60s 巡检死引擎）。
- 修复：在 `_stream_events` 里刷新 `last_viewed`；`_run` 里超过 IDLE_TIMEOUT 且无 SSE 连接时跳过 phase3（只保时钟/或完全 sleep）。

### P2-4【静态确认】/summary 全量返回大 JSON

- 位置：`engine/server/http.py:_build_summary`——把 10000 条缓冲的 actions/decisions/speaks/llm_responses 全量列表返回；前端每次切换观察面板拉全量再 filter 5 条。
- 修复：加 `?agent=&limit=` 参数，或按 agent 分桶后按需取最近 N 条。

### P2-5【静态确认】玩家未移动过时发言，自己的气泡不显示

- 位置：`frontend/src/render/town.ts`（bubbles tick 里 `state.get(key)` 不存在即销毁气泡；玩家实体要 move 后才注册）
- 修复：`player.speak` 事件到达时若玩家无实体，先临时建实体（或延迟到实体出现）。

### P2-6【静态确认】HTTP 线程与 tick 线程共享 `agent.heard` 列表

- 位置：`runtime._player_speak`（HTTP 线程 append）vs `Agent.perceive`（tick 线程 clear）
- 现象：极小概率玩家发言被 clear 吞掉或留到下一 tick 重复听到。GIL 单操作原子，但组合序列无锁。
- 修复：用 `threading.Lock` 包住 heard 的 append/clear，或改成每 tick 开始时交换快照。

### P2-7【静态确认】SSE 无 Last-Event-ID，慢客户端丢事件

- 位置：`engine/server/http.py:_stream_events`（缓冲 10000 条，客户端消费慢时中间 gap 静默丢失）
- 修复：客户端重连带 `Last-Event-ID`，服务端从 seq 起回放；或把缓冲换成按客户端游标的环形文件读取。

---

## 三、前端/渲染层问题清单

### 前端专项（子代理 f8e3ee2b 报告合并）

#### 功能可用性 bug

**F-1 玩家角色初始不可见**（首次移动前地图上无玩家）
- `frontend/src/render/town.ts:281-285` + `frontend/src/components/GameView.tsx:9`（DEFAULT_POS 只用于本地计算，从不主动上报）
- 根因：后端 `self.players={}` 初始为空，只有 `_player_move` 才注册。前端应初始化时主动上报一次出生点 move。
- 严重度：中（参考项目 ai-town 玩家常驻可见）

**F-2 点击玩家小人 → 观察面板 404**
- `town.ts:390-398`：命中区对所有实体无条件 `onSelectAgent(id)`；选中态无 kind 区分。
- 修复：像 ai-town `Game.tsx` 用 `{kind:'player'|'agent', id}` 区分选中类型。

**F-3 "AI 化身"（kind=ai）在 UI 上完全不可见**
- 后端 `ai.speak/ai.move` 是纯事件（不落实体），前端 `pushEvent`/EventLog 无 `ai.*` 分支——与 P0-4（后端零影响）叠加，此功能双端全断。

**F-4 自定义 source_id 玩家发言气泡不显示**
- `town.ts:591-599`：气泡生命周期依赖实体存在，未移动的自定义玩家发言气泡下一帧被清。

**F-5 玩家自身言行不进事件日志**
- `EventLog.tsx` KIND_BY_TYPE 无 player.* 类型。

#### 渲染层 bug

**F-6 destroy/init 竞态（StrictMode 泄漏 WebGL 上下文）**
- `town.ts:129-149` + `702-711`：卸载发生在 `app.init()` resolve 之前时 `this.app=null` 使 then 回调无法清理孤儿 Application。
- 修复：destroy 时若 init 未完成，记 `disposed` 标志并在 then 里调 `app.destroy`（已有 disposed 字段但 app 引用被置 null 导致失效）。

**F-7 服务端重启后气泡/思考指示永久停摆**
- `town.ts:405-406`：seq 去重用 `lastSeq`，后端重启 seq 归零后所有新事件被丢弃，直到整页刷新。
- 修复：检测到 `ev.seq < lastSeq` 且差值巨大时重置 lastSeq。

**F-8 setMap 双调用（mount fallback + fetchMap）**
- `town.ts:187` 与 `GameView.tsx:53-55` 并发各画一次，fallback 草地与真实地图都挂在 ground。无可见错误，冗余节点。

#### 交互/体验断链

**F-9 编辑居民"已保存"提示死反馈**
- `EditAgentDialog.tsx:68-69` flashSaved 在 `ObservationPanel.tsx:309-312` 关闭弹窗（卸载）后执行，永不渲染。

**F-10 高级模式 move 空坐标 → Number('')=0 → 瞬移 (0,0)**
- `PlayPanel.tsx:52` 缺输入校验。

**F-11 观察面板数据不自动刷新（快照语义）**
- `ObservationPanel.tsx:78-131`：fetchAgent/fetchSummary 只在 selectedAgentId 变化时触发；选中后位置/需求/记忆流冻结，与 AgentList 的实时位置不一致。

**F-12 硬编码 WORLD=20 与后端世界尺寸耦合（隐患）**
- `GameView.tsx:10,18-20`、`town.ts:36-46`：当前与 town.json/map.json 一致故不触发；内容换尺寸即失效。

#### 后端措辞不一致（跨前后端，加深"回应非强制"）

- `runtime.py:438` 玩家话语注入措辞 `"{source_id} said in {marker}: ..."`，而 `interaction.py:325` 的 `addressed_me` 检查 `"said to you:"`——**玩家发言永远不会命中"有人点名你"的强提示分支**，只靠 `player_talked` 豁免冷却 + 检索记忆让 LLM 自行决定回应。agent→agent 点名（interaction.py:869 的 "said to you"）才触发强提示。
- 修复：`_player_speak` 注入措辞改为 `"{source_id} said to you: ..."`（保留语言标记另放），或让 `addressed_me` 同时匹配两种措辞。

#### 前端契约核对结论（子代理逐字段核对）

- /state /map /summary /agent/<id> /command /input /events 的字段名与类型**全部对齐**，无硬性 404/白屏。
- SSE 事件类型名与 event_types.py 完全一致；heartbeat 注释不触发 onmessage；重连全量回放缓冲（无重复、窗口内不丢，但浪费带宽）。
- App.css 无大块死样式；PixiJS v8 API 用法正确（`Sprite.texture=undefined` 有 EMPTY 兜底不崩溃）。
- App 每 250ms 轮询 /state 且 `setState` 恒新对象 → 全树每 250ms 重渲染（性能隐患，建议浅比较或改 SSE 驱动）。



---


### 引擎专项（子代理 72ca3adc 报告合并，与主 agent 实测互证）

**B1/B2/B4 与主 agent P0-1/P0-3 一致**（暂停无效/加速无效/llm_override 无消费者），另有新增：

- **B2 加速 x5 无效**：`runtime._run` 固定 `_stop_event.wait(tick_interval)`，从不读 `clock.speed`（speed 只在 cmd_run 的 sleep 里用过）。
- **B3 direct_agent 把指令当台词**：`interaction.py` `_decide` 里 `Action(kind="speak", text=directive)`——注入"go to the cafe"会被 agent 原样**说**出来而非执行。"直接注入动作"功能从未真正执行过动作。
- **B5 plaza 是死地点映射**：`data/map.json` 的 plaza 是独立圆形布景字段，不是 building；`load_places` 只提取 buildings → "广场"永不可导航，LLM 输出 go_place plaza 命中"未知地点"原地 idle。测试用合成 places 塞了 plaza building，掩盖了内容错配。
- **B6 需求衰减 tick_duration 耦合**（同主 agent P1-2，更全）：simulate/demo/run3 用 tick_duration=1.0，吃饭 6 tick=6 秒、衰减 12 tick=12 秒，与"1 游戏小时"差 25 倍。
- **B7 reflect 证据指针 0/1-based 错位风险**：prompt 用 "Statement {i}"（0-based），LLM 常按 1-based 返回 statementIds → 反思树证据指针整体错一位。
- **B8 被拦截的 speak 仍写回 recent_speech**：repetition_blocked/cooldown_blocked 的台词被 `gated_from_speak` 分支重新 append → 反重复窗口被同一句填满（最多 10 条全是它），"换话题"判断失效。
- **B9 5 个家同名"小屋"**：map.json home_01..05 全叫"小屋"，LLM prompt 列出 5 个同名地点无法区分，名称反查总命中 home_01。
- **B10 记忆持久化不含坐标**：memory store 与 `_persist_town` 都不写 x/y → 重启后角色瞬移回种子位置，与记忆矛盾。
- **B11 玩家实体 id 不一致**：世界实体是 `"player:"+source_id`，heard 文本与记忆里又是裸 `source_id`，感知/听到/记忆三处 id 不统一。
- **B12 simulate/demo 走旧 loop**：这两个子命令用 `world_tick` 老路径（无结构化动作/生活/对话传播），产出与 serve 完全不同，无法用于预览。
- **B13 metrics 多 target 发言把 "t1,t2" 当单个 pair**：relation_density 失真（且 metrics 本身未接入产品）。

**设计缺陷 D 系列（与主 agent 结论一致）：**
- D1 Phase 5 全是库代码：无 /metrics 端点、无 CLI 子命令、无前端 UI。
- D2 system.trigger 无触发方、无订阅者。
- D3 dialogue.converse 死代码（conversation_id 恒 null）。
- D4 RecordingClient/ReplayClient（审计回放）未接线。
- D5 AI 化身（ai.*）空壳——"接管居民或 spawn 访客"从未实现。
- D6 快照/压缩只在 demo CLI 与 run_prod 轮转用，serve 主循环无快照。
- D7 reset 从内置 PERSONAS 还原而非 town.json → 内容文件改了人设后"重置"得到不一致值。
- D8 "睡觉"无夜间作息：只有 energy≤15 的应急睡眠；深夜靠 prompt 提示，多数情况永不触发。生活节律里"睡觉"名不副实。

## 四、从 ai-town 借鉴的改进路线图（按 ROI 排序）

### 第 0 批（半天工作量，修"点了没反应"——体感提升最大）

1. **暂停**：`_run` 循环开头 `if self.clock.paused: wait; continue` + 测试（暂停后事件数不变）
2. **加速**：`_run` 的 wait 时间改为 `self.tick_interval / self.clock.speed`
3. **direct_agent**：`_decide` 里把 directive 交给 `parse_action`（失败回退 speak）+ 测试
4. **llm_override**：让 `_decide` 按 `town.llm_override` 选客户端（或从注入台 UI 删除该命令）
5. **玩家发言措辞**：`_player_speak` 注入改 `"{source_id} said to you: ..."`（语言标记另附），命中"点名回应"强提示分支
6. **玩家初始可见**：GameView 初始化时主动 `sendInput(move, 出生点)` 一次；**点击玩家不再 404**（选中态加 kind）

### 第 1 批（1-2 天，补上真正的"对话闭环"——项目最大短板）

照搬 ai-town 的对话状态机（`convex/aiTown/conversation.ts` + `convex/constants.ts` 的参数体系）：

1. 新建 `engine/agents/conversation.py`：`Conversation(status: invited|walking_over|participating, last_message_tick, num_messages)`
2. 玩家 /input speak 命中 NPC → 建对话、walking_over → `move_toward` 走近
3. `world_tick_interactive` 确定性段加 `conversation_tick`：participating 且过 `MESSAGE_COOLDOWN` **强制生成回应**（调用 LLM 但绕过 decide 自由裁量）——回应从概率变义务
4. `AWKWARD_TIMEOUT`（发起者先开口）/ `MAX_CONVERSATION_DURATION` / `MAX_MESSAGES` + 结束总结成高 importance 记忆
5. 稳定 `conversation_id`（修复恒 null）+ typing 事件 + 前端对话面板（替代 4.6s 消失的气泡；顺手修 F-1/F-4 玩家气泡）
6. 把 `dialogue.py::converse` 的多轮生成逻辑复用为状态机的"回应生成器"（消灭死代码）

### 第 2 批（1 天，让"生活"名实相符 + 记忆可信）

1. **时间尺度统一**：`TimeConfig` dataclass；`HOUR_TICKS`/吃饭/睡眠时长从 `clock.tick_duration` 推导；run3/simulate/demo 加 `--tick-duration`（默认 300）
2. **夜间作息**：23-5 点强制回家 + 入睡（现在只有 energy≤15 应急睡眠，"睡觉"名不副实）
3. **中文 relevance**：jieba 分词词级 bigram（零新依赖），或接 embedding 端点；把失效的 1/3 检索权重救回来
4. **位置持久化**：memory store 加 x/y（重启不瞬移）；**玩家 id 统一**（world 实体/听到/记忆三处一致）
5. **plaza 接线**：`load_places` 支持圆形 plaza 字段（或把 plaza 改造成 building rect）；5 个家改名（小屋→拉奇家/鲍勃家…）
6. **LLM 重试**：`OpenAICompatibleClient.chat` 加 backoff（429/5xx/超时），重试次数进 llm.response

### 第 3 批（1-2 天，把"幽灵功能"变成真实可用或诚实降级）

1. **Phase 5 最小接线**：`/summary` 内联 `compute_metrics`（或加 /metrics 端点）；`_run` 实例化 `TriggerScheduler.maybe_trigger`；注入台加"提交优化提议"入口。或者明确在 README/STATUS 标注"库级实现，未接入运行时"
2. **AI 化身真实化**：`ai.speak/move` 复用 `_player_speak/_player_move` 的投递（落实体 + 注入 heard）；前端补 `ai.*` 渲染分支。或者从 UI 隐藏该入口
3. **回放诚实化**：README 明确"当前回放=日志统计投影"；或实现真正的世界状态 fold
4. **idle 停世界**：SSE 连接刷新 `last_viewed`，超时跳过 phase3（省 DeepSeek 成本）
5. **/summary 分页**：`?agent=&limit=`，避免全量大 JSON
6. **杂项前端**：F-6 destroy 竞态、F-7 seq 复位、F-9 已保存提示、F-10 输入校验、F-11 面板自动刷新、F-12 WORLD 动态化、事件日志补 player.*/ai.* 类型
7. **移动质量**：目标格占用检查（低配）或 BFS 绕行（中配，用 map.json 建筑 rect 做障碍）
8. **反思证据指针**：prompt 明确 1-based 或解析时归一化

### 持续（工程质量，防止"测试全绿却不好用"复发）

- **运行时集成测试**：启动 TownRuntime 后断言——pause 停事件、trigger 每 N tick 出现、ai.speak 后目标 heard 非空、玩家 speak 后 N tick 内出现回应 speak。这条测试线现在完全缺失，是本次所有 P0/P1 的根因防线。
- **STATUS.md 验收标准改为"运行时证据"**（如 serve 日志出现 system.trigger），而非"单测全绿"。
- **内容-逻辑契约测试**：用真实 `data/map.json`+`data/town.json` 做加载测试（当前合成 places 掩盖了 plaza 错配）。

---

## 五、方法论教训：为什么"测试全绿"却"不好用"

1. **单测只覆盖库函数，不覆盖接线**。TriggerScheduler/Optimizer/metrics/dialogue.converse 每个都有绿色单测，但没有任何"运行时集成测试"证明它们被主循环调用。→ 加一条"运行时冒烟测试"：启动 TownRuntime，断言 pause 后事件停止、trigger 每 N tick 出现、ai.speak 后目标 agent 的 heard 非空。
2. **参数默认值跨模块漂移**（tick_duration=1.0 vs 300 的魔法数耦合）→ 统一 `TimeConfig` dataclass，`HOUR_TICKS`/`plan_every` 从 `clock.tick_duration` 推导。
3. **STATUS.md 夸大现状**（"Phase 5 ✅"实为库级）→ 验收标准应写"运行时证据"（如 system.trigger 事件在 serve 日志中出现），而非"测试全绿"。

---

（本报告由深度对比 + 实测验证 + 3 个子代理并行诊断合并而成。修复实施前建议先读子代理的引擎/前端专项报告，其中包含逐文件的细节。）

---

## 六、修复记录

### 第 0 批 ✅ 已完成（6 项，全部实测验证）

| 修复 | 文件 | 验证 |
|---|---|---|
| 暂停真正生效（`_run` 检查 `clock.paused` 跳过整拍） | `engine/server/runtime.py` | 单测 + 端到端：暂停 2.5s 内 tick 冻结、0 新事件 |
| 加速倍速生效（`_wait_seconds() = tick_interval / speed`） | `engine/server/runtime.py` | 单测（speed=5 → 0.01s） |
| `direct_agent` 支持 JSON 结构化动作（`parse_action` 解析；纯文本仍回退台词） | `engine/agents/interaction.py` | 端到端：注入 `{"action":"move","target":"bob"}` 产生 move 动作 |
| `set_llm_override` 接线（`_active_llm()` 按 mode 切 mock/默认，带缓存） | `engine/server/runtime.py` | 单测：mock 切换 + 缓存 + 清除 |
| 玩家搭话=点名语义（`addressed_me` 同时匹配 `said to you:` 与 `player … said in`，措辞保持兼容旧测试） | `engine/agents/interaction.py` | 单测：玩家 obs 触发点名强提示；偷听不触发 |
| 玩家初始可见 + 点击玩家不再 404（选中态加 kind；GameView 挂载时上报出生点） | `frontend/src/App.tsx`、`GameView.tsx`、`render/town.ts`、`AgentList.tsx`、`ObservationPanel.tsx` | 前端 build 通过 + 端到端：move 后 players 登记 |

**回归证据**：全量 pytest exit=0（382 旧 + 6 新，末尾 ConnectionAbortedError 为 Windows 测试收尾噪音）；`npm run build` 通过；live serve（mock）端到端 4 项全过。

**新增测试**：`engine/tests/test_runtime_batch0.py`（6 个运行时集成测试——暂停/加速/override/directive/措辞/点名提示）。

### 第 1 批（对话状态机）——待做

### 第 2 批（时间尺度/夜间作息/中文 relevance/位置持久化/plaza）——待做

### 第 3 批（Phase 5 接线/AI 化身/回放诚实化/idle 停世界/杂项前端）——待做
