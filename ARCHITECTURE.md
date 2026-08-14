# AI 小镇（可观测优先）架构设计

> 基于论文《Generative Agents: Interactive Simulacra of Human Behavior》(Park et al., UIST '23)
> 的核心概念（记忆流 / 反思 / 规划 / 对话 / 涌现行为）从零实现一个 AI 小镇游戏。
> **首要目标：可观测 + 可被 AI 体验与优化；其次才是游戏内容。**

---

## 0. 需求共识（ADR 汇总，5 轮 grilling 产出）

这是本文档的"宪法"。所有后续设计都由此推导，未经你确认不改。

| # | 决策 | 结论 |
|---|---|---|
| Q1 | 游戏性质 | **c**：沙盒为底座，后期加轻量游戏机制（引擎/内容严格分层） |
| Q2 | 最终形态 | **b**：可分享的产品（UI 完善度、部署、稳定性是硬需求） |
| Q3 | 调优方式 | **b**：自动化调优 loop（= AI 体验式优化，见 Q12） |
| Q4 | 游玩姿态 | **c**：上帝视角 + 扮演角色，两者都要 |
| Q5 | LLM 后端 | **b**：云端 API（OpenAI 协议） |
| Q6 | 技术栈 | Python 3.12 引擎 + TypeScript 前端 |
| Q7 | 优化器形态 | **a**：独立自动优化器（= 外部 AI 体验者，见 Q12/Q17） |
| Q8 | 评估信号 | **d**：可量化指标为主 + 人类抽查（经 Q20 修正） |
| Q9 | 部署形态 | **c**：本地 Web 起步、可迁云端；**多用户**（他人操控角色与 NPC 交互） |
| Q10 | 规模 | 起步 5–8 agent、小地图；最终对齐论文 25 |
| Q11 | 扮演体验 | **c**：先文本对话视角（inner voice 式），后第一人称走图 |
| Q12 | "优化"的本质 | **AI 代替用户**，以「神」或「NPC」身份进入世界游玩、体会效果、不断优化 |
| Q13 | 优化安全边界 | **c**：分级——低风险参数自动改+gate，高风险（prompt/模型/人格）人审 |
| Q14 | 多用户形态 | 玩家 = 访客角色 + 实时同屏 + 玩家行为入事件日志 |
| Q15 | 时间系统 | **c**：可调（实时/加速/暂停/步进/跳转） |
| Q16 | LLM 选型 | OpenAI 协议；后端定为 DeepSeek（`deepseek-v4-flash` 非思考模式），配置见 `docs/llm-config.md` |
| Q17 | 体验者边界 | **c**：接口为主 + 内置轻量演示；**外部 AI（reasonix）读日志分析是否符合预期** |
| Q18 | 化身机制 | **c**：接管居民 + spawn 访客；AI 化身与人类玩家共用同一「外部输入 agent」机制 |
| Q19 | 体验固化 | **A**：AI 体验报告作为事件（`playtester.report`）进日志；执行按 Q13 分级 |
| Q20 | 评估维度 | **d**：可信度 + 涌现性 + 沉浸感 + 客观底线指标（成本/性能/异常） |
| Q21 | 多用户身份 | **c**：先单机（切多角色），认证系统后置到产品化阶段 |
| Q22 | 世界模型 | **a**：单世界——所有玩家 + AI 居民实时共存 |
| Q23 | AI 介入触发 | **b**：定时/事件自动触发外部 AI 体验/分析 |
| Q24 | 事件流 vs 运行日志 | **a**：单一 JSONL 通道；`severity` 仅消费端过滤，写入端 100% 落盘（状态事件不可丢） |
| Q25 | 回放语义边界 | **a**：审计回放（同参数离线复现）与优化对照（快照 fork 平行评估）分离；改参优化不做「确定性重放」 |
| Q26 | 事件 schema 演进 | **a**：事件带 `schema_version`；数值时间 `tick`/`game_seconds` 权威，`ts_game` 字符串仅展示 |

---

## 1. 目标与非目标

### 目标

1. **可观测优先**：运行时任何状态、任何决策都能被读取、解释、回放。**日志是外部 AI 进入这个世界的"眼睛"**。
2. **AI 体验式调优**：外部 AI（reasonix）能以「神」或「NPC」身份进入世界亲身游玩、体会效果，产出结构化体验报告并据此优化——这是本项目区别于"纯做游戏"的核心。
3. **忠实论文核心**：记忆流 / 检索 / 反思 / 规划 / 对话五大机制，让小镇涌现可信社会行为。
4. **可分享产品**：最终是可部署、可多人游玩的产品，而非仅调试工具。
5. **内容可迭代**：地图、人物、轻量游戏机制与引擎解耦。

### 非目标（本阶段不做）

- 不追求画面精美 / 大规模性能 / 分布式（可观测底座阶段）
- 不预设具体剧情与人物（内容优化在 Phase 5 之后）
- 多用户认证系统（Q21 后置）

---

## 2. 设计原则

1. **事件溯源（Event Sourcing）为地基**：所有状态变化都表现为不可变事件，写入 append-only 日志；当前状态 = 事件流的折叠。
2. **日志即接口**：结构化日志（JSONL）同时是「给人看 / 给 AI 分析 / 前端订阅」的唯一数据通道。没有第二条并行通道。`severity` 只用于消费端过滤，写入端 100% 落盘（Q24）。
3. **决策透明**：每次 LLM 调用、每次记忆检索都记录完整 prompt、候选记忆与打分，杜绝黑盒。
4. **AI 可进入世界**：神视角与 NPC 视角两个标准入口，AI 化身与人类玩家走同一套机制（Q18）。
5. **引擎 headless、回放有边界**：引擎不依赖 GUI；LLM 响应纳入事件流。审计回放（同参数 + 同 LLM 记录，离线复现崩溃/调试）保证确定性；优化对照用「快照 fork 平行评估」，不承诺改参后的确定性重放（Q25）。
6. **优化有护栏**：自动改参分级 + gate + 版本化回滚，保证"产品稳定"与"自动调优"共存（Q13）。
7. **可观测优先于内容**：先"看得见、进得去、控得住"，再谈"好不好玩"。

---

## 3. 技术栈选型

| 层 | 选型 | 说明 |
|---|---|---|
| 模拟引擎 | **Python 3.12**（headless，纯逻辑） | 论文同源；LLM/分析生态强；本机已装 `openai`、`pandas` |
| 事件日志 | **append-only JSONL** | 结构化、分类、可 `jq`/pandas 分析、可直接喂给外部 AI |
| 前端 | **TypeScript + Vite + React + PixiJS** | 游戏渲染 + 观察面板 + 注入台 + 扮演角色 |
| 通信 | 引擎经 **JSON 事件流 + 命令协议** 对外；前端/外部 AI 经 WebSocket/HTTP 连接 | 语言差异被 JSON 协议抹平 |
| LLM | **OpenAI 协议客户端**（模型可配，Q16） | 云端 API |

> 架构与语言解耦：事件溯源 + JSON 协议使引擎语言可替换；外部 AI 只依赖协议，不依赖实现语言。

---

## 4. 总体架构

```
┌──────────────────────────────────────────────────────────────────┐
│            前端 (TS)：游戏视图 · 观察面板 · 注入台 · 扮演角色      │
└──────────────▲───────────────────────────┬───────────────────────┘
               │ 事件流订阅                   │ 命令（注入/化身输入）
               │ JSON events                 │ JSON commands
┌──────────────┴───────────────────────────▼───────────────────────┐
│                     模拟引擎 (Python, headless)                   │
│  ┌─────────┐  ┌──────────────┐  ┌──────────────────────────────┐ │
│  │ 时钟/世界 │  │  Agent 循环   │  │ 可观测层                     │ │
│  │ Clock   │─▶│ perceive     │  │ · EventBus → JSONL 日志        │ │
│  │ World   │  │ retrieve     │  │ · 事件溯源 store + 快照/回放   │ │
│  │ (单世界) │  │ decide/act   │  │ · 命令处理(神视角注入台)        │ │
│  │         │  │ reflect      │  │ · 外部输入 agent(玩家/AI 化身)  │ │
│  │         │  │ plan         │  │ · 触发调度(Q23 自动通知外部AI)  │ │
│  │         │  │ dialogue     │  │                              │ │
│  └─────────┘  └──────────────┘  └──────────────────────────────┘ │
│                          │                                       │
│                    ┌─────▼──────┐                                │
│                    │ LLM 接入层  │  OpenAI 协议(模型可配)          │
│                    └────────────┘                                │
└──────────────────────────────────────────────────────────────────┘
                │                              ▲
                ▼                              │ 读日志分析(Q17)
         events.jsonl ◄──────────────── 外部 AI (reasonix)
         (append-only 唯一事实来源)      神视角/NPC 视角体验 → 优化
```

**三条腿**：前端只观察+遥控（零游戏逻辑）；引擎产出唯一事件流；外部 AI 通过**读日志 + 进世界**两种方式介入并优化。

---

## 5. 领域模型

### 核心实体

| 实体 | 说明 |
|---|---|
| `World` | 单世界：地图（区域/物体树）、全局状态、时钟 |
| `Clock` | 游戏时钟，可实时/加速/暂停/步进/跳转（Q15）；数值时间 `tick`/`game_seconds` 权威 |
| `Agent` | 居民：身份描述、位置、状态、记忆流 |
| `Player` | 人类玩家 = 访客角色（独立于 AI 居民，Q14） |
| `AIEmbodiment` | AI 化身：接管居民 或 spawn 访客（Q18） |
| `MemoryStream` | agent 完整记忆序列 |
| `Memory` | 记忆对象：`Observation` / `Reflection` / `Plan` |
| `Conversation` | 多轮对话（`conversation_id` 贯穿） |
| `PlaytestReport` | 体验报告（`playtester.report` 事件，Q19） |

> **关键统一（Q18）**：`Player` 与 `AIEmbodiment` 都实现同一个「外部输入 agent」接口——
> 它们的输入进入同一事件流、同一对话/行动机制。这样"你玩"和"AI 替你玩"完全同构，天然可观测、可回放。

### 记忆检索三要素（论文 §4.1）

每条 `Memory` 带 `description` / `created_at` / `last_accessed_at` + 三分数：
`recency`（指数衰减 0.995）、`importance`（LLM 打 1–10）、`relevance`（embedding 余弦），
min-max 归一化后加权求和取 top-k。**检索打分明细全量进日志**。

---

## 6. 可观测层（核心）

### 6.1 层度一：结构化运行日志

统一事件 schema（JSONL 每行一个）：

```json
{
  "schema_version": 1, "seq": 12345, "ts_wall": "…Z",
  "tick": 987, "game_seconds": 119700.0, "ts_game": "Day 2 09:15:00",
  "type": "agent.retrieve", "agent_id": "isabella",
  "conversation_id": null, "correlation_id": "8f2a…",
  "severity": "debug", "payload": { }
}
```

> `schema_version` 支持跨版本解析/迁移（Q26）；`tick`/`game_seconds` 为数值权威（seek/排序/时间旅行），
> `ts_game` 仅作人类可读展示。

**分类体系（`type` 命名空间）**：

| 命名空间 | 事件 | 关键 payload |
|---|---|---|
| `world.*` | `world.tick` / `world.state_change` | 时间推进、物体状态 |
| `agent.perceive` | 感知 | 感知内容、位置 |
| `agent.retrieve` | 记忆检索 | 查询、候选记忆、**三分数与总分** |
| `agent.reflect` | 反思 | 候选问题、反思、**证据指针** |
| `agent.plan` | 规划/更新 | 计划、分解层级 |
| `agent.decide` | 反应决策 | 是否偏离计划、理由 |
| `agent.act` | 动作执行 | 动作、emoji、目标位置 |
| `agent.speak` | 对话 | 说话人、内容、conversation_id |
| `llm.request` / `llm.response` | LLM 调用 | **完整 prompt/输出/token/延迟/模型** |
| `player.*` | 玩家行为 | 玩家移动/对话/干预（Q14 要求入日志） |
| `ai.embody` / `ai.observe` | AI 化身/神视角介入 | AI 进入世界、观察行为 |
| `playtester.report` | AI 体验报告 | 问题清单 + 归因 + 建议（Q19） |
| `optimizer.apply` / `optimizer.rollback` | 优化动作 | 改了什么参数、gate 结果（Q13） |
| `user.command` | 注入命令 | 命令类型、参数 |
| `system.*` | 系统 | 启动、快照、错误 |

**日志分级**：`trace` → `debug` → `info` → `warn` → `error`，默认 `info`，事件均带完整结构化 payload。**`severity` 只作用于消费端过滤（Q24）**：写入端无条件 100% 落盘所有事件——状态事件流不可丢失，否则回放/快照重建残缺。前端与外部 AI 按 severity 过滤只决定「看多少」，不影响「记多少」。

**消费方式**：人用 `jq` / CLI（`town log --agent isabella --type retrieve`）；**外部 AI 直接读 JSONL 分析**（Q17）。

### 6.2 层度二：事件溯源 + 回放

事件流本身**驱动状态**：状态 = `fold(events)`。天然支持回放、时间旅行、审计、崩溃恢复。
快照每 N tick 存一次加速 seek。

**两种回放，边界分明（Q25）**：

| 模式 | 场景 | 条件 | 性质 |
|---|---|---|---|
| **审计回放** | 离线复现崩溃 / 调试 / 演示 | 同参数、同 seed、同 LLM 记录（`ReplayClient` 按 prompt hash 回放） | 确定性 ✅ |
| **优化对照（平行评估）** | 改参数后对比行为/指标 | 从同一快照 fork N 个平行世界，各自参数 + 同 seed + 同 LLM 向前跑 | 非确定（真实 LLM）⚠️ |

改检索权重/top-k/反思阈值会改变 prompt 内容 → prompt hash 无法命中记录 → 「改参确定性重放」不成立。因此**优化对照一律用平行评估**：从快照 fork、同 seed、同 LLM（仅在 prompt 完全一致的片段复用记录）、比客观指标（见 6.5）。

### 6.3 层度三：两个"进入世界"的入口

| 入口 | 机制 | 用途 |
|---|---|---|
| **神视角** | 读全量日志 + 状态快照 + 注入台命令（`inject_event` / `set_world_state` / `set_clock` …） | 全局观察、干预 |
| **NPC 视角** | 外部输入 agent（接管居民 或 spawn 访客），走正常感知/对话/行动循环 | 亲身体验互动（Q12） |

注入台命令（与 `user.command` 同一协议）：`inject_event` / `set_agent_memory` / `direct_agent` /
`set_world_state` / `set_clock` / `spawn_agent` / `remove_agent` / `set_llm_override`。

### 6.4 层度四：AI 体验者机制（Q17/Q19/Q23）

- **接口为主**：项目暴露「进世界 / 读日志 / 产出报告 / 应用优化」的标准协议；外部 AI（reasonix）走此协议，另内置一个轻量体验者做默认演示。
- **体验报告**：AI 游玩后产出 `playtester.report` 事件进日志——问题清单 + 归因到具体 agent/记忆/prompt + 优化建议（Q19）。
- **触发**：定时 / 事件自动触发（跑到某 tick、或某事件发生）→ 通知外部 AI 介入（Q23）。

### 6.5 评估维度（Q20）

| 维度 | 信号 | 来源 |
|---|---|---|
| 可信度 | 行为像真人、前后一致 | AI 体验报告（主观）+ 指标 |
| 涌现性 | 信息扩散/关系/协作自然发生 | 可量化指标（扩散率、关系密度） |
| 沉浸感 | 作为 NPC 交互自然、不出戏 | AI 体验报告（主观） |
| 客观底线 | token 成本、性能、异常率 | 日志自动统计（护栏） |

**自动 gate 只吃客观数值**：主观报告无法触发确定性回滚。因此为「涌现性/可信度」定义可计算代理指标
（信息扩散率、关系密度、行为一致性检查、对话相关度），Phase 5 前定稿并随日志自动统计；
主观报告用于人工审阅与趋势观察，不直接驱动回滚。

---

## 7. AI 体验式优化闭环（Q3/Q7/Q13/Q19 的落地）

```
[运行中的世界] ──事件流──▶ [外部 AI 读日志 / 进世界体验]
      ▲                              │
      │                        playtester.report
      │                              ▼
      │                    分级优化执行 (Q13)
      │                    ├─ 低风险参数(α/阈值/top-k/时间): 自动改 + gate + 版本化
      │                    └─ 高风险(prompt/模型/人格): 提议 → 人审
      └────────────── 应用 → 快照 fork 平行评估 → 客观 gate 达标则发布 / 不达标回滚
```

- **优化对象**：检索权重 α、反思阈值(150)、top-k、prompt 模板、模型/温度、人格（人格属高风险）。
- **护栏**：参数版本化 + 平行评估客观指标 gate（见 6.5）+ 自动回滚，保证 Q2=b 的产品稳定性不被自动调优破坏。

---

## 8. 模拟引擎

headless 确定性 tick loop（伪代码）：

```python
for tick in clock:                          # clock 可实时/加速/暂停/步进/跳转
    world.advance_time(dt)                  # -> world.tick
    for agent in world.agents:
        obs   = agent.perceive(world)       # -> agent.perceive
        mems  = agent.retrieve(obs)         # -> agent.retrieve (打分明细)
        d     = agent.decide(obs, mems)     # -> agent.decide
        act   = agent.act(d)                # -> agent.act
        if d.is_conversation: run_dialogue(...)  # -> agent.speak
        if agent.should_reflect(): agent.reflect()  # -> agent.reflect（逐 agent 判定）
    world.maybe_start_new_day_plan()        # 日界触发 -> agent.plan
    dispatch_players_and_embodiments()      # 玩家/AI 化身输入 -> player.* / ai.*
    maybe_trigger_external_ai()             # -> Q23 自动通知外部 AI
```

- **EventBus**：`emit(event)` → (a) 折叠进内存状态 (b) 推给订阅者 (c) 异步缓冲写 JSONL。三件事共享一条事件流；落盘不阻塞 tick，写入端 100% 落盘（Q24）。
- **确定性**：随机源固定 seed；LLM 经 `LLMClient` 抽象，可真实/mock/重放（审计回放，见 6.2）。
- **单进程 + LLM 并发**：引擎单进程；agent 间 LLM 调用异步并发、单 agent 内串行保序，避免 tick 被 LLM 延迟串行拖垮。
- **外部输入时序**：玩家/AI 化身输入进每 tick 输入队列、下一 tick 消费；命令带幂等键、按到达顺序入流。

---

## 9. LLM 接入层

```python
class LLMClient(Protocol):
    def chat(self, prompt, **params) -> LLMResponse: ...
    def embed(self, text) -> list[float]: ...
```

- 实现：`OpenAICompatibleClient`（模型可配，Q16）；本机 `openai` 库已就绪。
- 每次调用自动产生 `llm.request` / `llm.response` 事件（完整 prompt/输出/token/延迟/模型）。
- `RecordingClient`（记录响应供回放）+ `ReplayClient`（按 prompt hash 回放）保证**同参数审计回放**的确定性与离线调试（Q25）。
- token 用量进日志 → 支撑 Q20 的成本护栏。内置**成本模型**：每 tick/每天 token 预算、超限降级；importance 打分批量 + 缓存控制成本。

---

## 10. 多用户单世界（Q14/Q21/Q22）

- **单世界**：所有玩家 + AI 居民实时同屏共存（Q22）。
- **玩家身份**：访客角色，独立于 AI 居民；行为全量进 `player.*` 事件（Q14）。
- **AI 化身与玩家同构**：共用「外部输入 agent」机制（Q18）。
- **认证后置**：起步单机（你切换多角色）；账号系统留到产品化阶段（Q21）。
- **并发命令**：多用户命令作为事件入流、按到达时间排序；命令带幂等键，重复提交不重复生效；冲突写后写覆盖 + 事件审计。
- **输入时序**：外部输入进每 tick 输入队列、下一 tick 消费（见 §8）；输入延迟随 tick 快慢变化，但不乱序。

---

## 11. 存储与数据模型

- 事件日志：`data/events.jsonl`（append-only，唯一事实来源）
- 快照：`data/snapshots/<tick>.json`（定期，加速 seek）
- 压缩归档：快照 tick 之前的旧事件裁剪归档到 `data/archive/`（compaction，策略 Phase 2 定稿）
- 投影状态：内存折叠，从快照 + 增量事件重建
- 导出：`town export`（pandas 直读 JSONL）
- embedding 缓存（内存 + 磁盘）

---

## 12. 前端与观察面板

前端零游戏逻辑，分四块：

1. **游戏视图**（PixiJS）：地图、agent 精灵、对话气泡、emoji 动作、玩家角色
2. **观察面板**（React）：agent 状态、记忆流、反思树、LLM 调用、日志流、体验报告
3. **注入台**（React/CLI）：神视角命令 + NPC 化身入口
4. **扮演角色**：先文本对话视角（inner voice 式），后第一人称走图（Q11）

---

## 13. 目录结构（草案）

```
observable-ai-town/
├── engine/                 # Python 引擎（headless）
│   ├── core/               # clock, event_bus, world(最小空间模型), state, snapshot
│   ├── agents/             # perceive, retrieve, reflect, plan, act, dialogue
│   ├── memory/             # memory stream, 检索打分, embedding
│   ├── llm/                # OpenAICompatibleClient, recording/replay
│   ├── commands/           # 注入命令 + 外部输入 agent + 化身
│   ├── optimizer/          # 分级优化执行 + gate + 版本回滚 (Q13)
│   ├── triggers/           # Q23 定时/事件触发外部 AI
│   ├── cli/                # town run / log / inject / export
│   └── tests/              # 引擎单测 + 重放一致性 + 优化 gate 测试
├── frontend/               # TS + Vite + React + PixiJS
├── data/                   # events.jsonl, snapshots/, archive/
└── docs/
```

---

## 14. 分阶段实施路线

| 阶段 | 内容 | 验收标准 |
|---|---|---|
| **Phase 0** | 事件溯源底座 + JSONL 日志 + EventBus + 可调时钟 + 最小空间模型 | 能记录/回放任意事件流；schema 版本化 + 数值时间 |
| **Phase 1** | 最小 agent loop（perceive→retrieve→act）+ 异步 LLM + 成本模型 | 每个动作能从日志还原"为什么"；token 成本可统计可限额 |
| **Phase 2** | 注入台 + 时间控制 + 快照/压缩 + 玩家/AI 化身入口 + 外部 AI 协议 v0 | 神视角可干预、NPC 视角可进入、可步进/跳转；外部 AI 可接入 |
| **Phase 3** | 反思 + 规划 + 对话（论文三件套） | 涌现行为可观测、可归因 |
| **Phase 4** | 前端观察面板 + 游戏渲染 + 扮演角色 | 人可视化地玩 + 看 + 控 |
| **Phase 5** | 体验报告 + 分级优化闭环（平行评估 + 客观 gate）+ 外部 AI 触发 | AI 能读日志→体验→报告→分级优化；客观指标可自动 gate |
| **Phase 6** | 内容 authoring + 地图/人物/轻量机制 + 多用户认证 + 部署稳定性 | 内容迭代不动引擎；产品可部署稳定运行 |

**核心里程碑是 Phase 2**：此时"进得去、控得住、可回放"的可观测闭环已成立；Phase 5 让外部 AI 能自动化地体验与优化。
