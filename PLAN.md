# AI 小镇（可观测优先）— 实施计划

> 配套 `ARCHITECTURE.md`（共识 ADR 见其 §0，架构详见正文）。本文件是**可执行计划**：
> 每阶段给出目标、任务清单、验收标准。

## 一、当前共识摘要

- **一句话**：可分享的产品，底座是事件溯源 + 结构化 JSONL 日志（可观测），让外部 AI（reasonix）
  能通过「读日志 + 以神/NPC 身份进入世界」亲身体验并自动优化；多人单世界实时共存；云端 OpenAI 协议 LLM；Python 引擎 + TS 前端。
- **关键决策**（完整见 `ARCHITECTURE.md` §0）：
  - Q2 可分享产品；Q3/Q7/Q12/Q17 外部 AI 体验式自动优化；Q13 分级优化（低风险自动+gate、高风险人审）
  - Q14/Q22 单世界多用户、玩家行为入日志；Q21 认证后置
  - Q15 可调时间；Q16 OpenAI 协议模型后定；Q23 定时/事件自动触发 AI 介入
  - Q10 起步 5–8 agent → 最终 25
  - Q24 单一 JSONL 通道：severity 仅消费端过滤，写入端 100% 落盘
  - Q25 审计回放与优化对照分离：改参优化用快照 fork 平行评估，不做「确定性重放」
  - Q26 事件带 `schema_version`；数值时间（`tick`/`game_seconds`）权威，`ts_game` 字符串仅展示

## 二、实施路线总览

| 阶段 | 主题 | 里程碑意义 |
|---|---|---|
| **Phase 0** | 事件溯源底座 + JSONL 日志 + 可调时钟 + 最小空间模型 | 地基：一切可观测/回放的起点 |
| **Phase 1** | 最小 agent loop（perceive→retrieve→act）+ 异步 LLM + 成本模型 | 每个动作可归因 |
| **Phase 2** | 注入台 + 时间控制 + 玩家/AI 化身入口 + 外部 AI 协议 v0 | **核心里程碑**：进得去、控得住、可回放 |
| **Phase 3** | 反思 + 规划 + 对话 | 论文三件套、涌现行为 |
| **Phase 4** | 前端观察面板 + 渲染 + 扮演角色 | 人可视化玩/看/控 |
| **Phase 5** | 体验报告 + 分级优化闭环（平行评估）+ AI 触发 | AI 自动化体验与优化 |
| **Phase 6** | 内容优化 + 多用户认证 + 部署稳定性 | 产品化收尾 |

## 三、各阶段详细任务

### Phase 0 — 事件溯源底座（下一步立即开工）

**目标**：跑通「记录一切 → 可回放」的最小闭环，无任何 agent 逻辑。

**任务清单**：
1. 初始化 `engine/` 项目骨架：`pyproject.toml` + `pytest`（单测放 `engine/tests/`）
2. 定义 `Event` 数据模型（dataclass/pydantic）：`schema_version / seq / ts_wall / tick / game_seconds / ts_game / type / agent_id / conversation_id / correlation_id / severity / payload`（Q26：`tick`/`game_seconds` 数值权威，`ts_game` 仅展示）
3. 定义 `type` 命名空间常量（`world.* / agent.* / llm.* / player.* / ai.* / playtester.* / optimizer.* / user.* / system.*`）
4. 定义最小空间模型：`World` + 坐标/区域/邻近查询（grid 即可；具体地图内容后置 Phase 6，引擎不动）
5. 实现 `EventBus`：`emit(event)` → (a) 折叠进内存状态 (b) 推给订阅者 (c) 异步缓冲写 JSONL（落盘不阻塞 tick；写入端 100% 落盘，severity 仅消费端过滤 Q24）
6. 实现 JSONL writer：append-only、原子写（每行一条）、可 `jq` 消费
7. 实现 `Clock`：实时 / 加速（倍速）/ 暂停 / 步进（step）/ 跳转（seek）
8. 实现回放：从 JSONL 读回事件序列、重建状态（空态 + fold）
9. CLI 骨架：`town run / log / replay`
10. 单测：事件写入/回放一致性、时钟步进、快照/恢复、schema 版本读写

**验收标准**：
- 任意事件流能被记录并逐条回放，回放重建的状态与运行态一致
- `town log --type agent.retrieve --agent isabella` 能正确过滤（severity 过滤不影响落盘）
- 时钟可暂停/步进/跳转，事件带正确 `tick`、`game_seconds` 与 `ts_game`
- 所有事件带 `schema_version`，旧版本日志可被识别

### Phase 1 — 最小 agent loop

**任务**：实现 `perceive → retrieve → act`，接入 `LLMClient`（OpenAI 协议）。
- `Agent` 基础结构、`MemoryStream` + 记忆三要素打分（recency/importance/relevance）
- `agent.retrieve` 事件带打分明细；`llm.request/response` 事件带完整 prompt/输出/token
- 异步 LLM 调度：agent 间并发、单 agent 内串行保序（tick 内因果顺序）
- 成本模型 v0：每 tick/每天 token 预算、超限降级；importance 批量打分 + 缓存
- 单测：检索打分计算、LLM 事件完整性、预算超限降级

**验收**：每个动作能从日志还原「为什么做」（查到了哪几条记忆、各打多少分、prompt 长什么样）；token 成本可统计、可限额。

### Phase 2 — 注入台 + 时间控制 + 化身入口（核心里程碑）

**任务**：
- 命令处理层：`inject_event / set_agent_memory / direct_agent / set_world_state / set_clock / spawn_agent / remove_agent / set_llm_override`（全走 `user.command` 事件）；命令带幂等键、按到达时间排序
- 外部输入 agent 接口：`Player` 与 `AIEmbodiment` 共用（Q18）；输入进每 tick 队列、下一 tick 消费
- 快照机制（每 N tick）+ seek + 旧事件压缩归档（compaction，见 ARCHITECTURE §11）
- 审计回放：`RecordingClient` / `ReplayClient`（LLM 响应入事件流；同参数离线复现，Q25）
- **外部 AI 协议 v0**：读事件流 / 进世界（神/NPC）/ 写报告 / 提交优化提议四个原语的接口定义（HTTP/WS）

**验收**：神视角可干预、NPC 视角可进入、可步进/跳转；用 mock LLM 能确定性审计回放；外部 AI 能按协议接入。

### Phase 3 — 反思 + 规划 + 对话

**任务**：实现论文三件套——反思（阈值触发 + 反思树 + 证据指针）、规划（日计划递归分解）、对话（多轮 + 记忆条件生成）。事件覆盖 `agent.reflect / agent.plan / agent.speak`。

**验收**：涌现行为（信息扩散/关系形成）可观测、可归因。

### Phase 4 — 前端观察面板 + 渲染 + 扮演角色

**任务**：TS + Vite + React + PixiJS。游戏视图、观察面板（记忆流/反思树/LLM 调用/日志流）、注入台、扮演角色（先文本对话视角 Q11）。

**验收**：人可视化地玩 + 看 + 控。

### Phase 5 — 体验报告 + 分级优化闭环 + AI 触发

**任务**：
- `playtester.report` 事件类型；神/NPC 两入口的体验协议
- 客观 gate 指标定稿：信息扩散率、关系密度、行为一致性、对话相关度等可计算代理指标随日志自动统计
- 分级优化执行（Q13）：参数版本化 + **平行评估**（从快照 fork N 个世界、同 seed 对照跑）+ 客观指标 gate + 回滚；`optimizer.apply/rollback` 事件
- 触发调度（Q23）：定时/事件自动通知外部 AI

**验收**：外部 AI 能读日志 → 进世界体验 → 产出报告 → 分级优化；低风险参数改动经平行评估 + 客观指标 gate 决定发布或回滚，全程有护栏。

### Phase 6 — 内容优化 + 多用户认证 + 产品化

**任务**：
- 内容 authoring 格式（JSON/DSL 定义地图/人物/轻量机制），再填具体内容（Q1 的"后期机制"）
- 多用户账号系统（Q21）
- 部署与运行稳定性：打包、进程守护、日志轮转/归档、备份（Q2 硬需求）

**验收**：内容迭代不动引擎；多用户稳定；可部署、可升级，长期运行不出磁盘/稳定性问题。

## 四、下一步

已按评审意见增补 Q24–Q26 并修订各阶段任务（事件流/日志分离、回放语义边界、平行评估、异步 LLM、外部 AI 协议 v0 等）；确认后立即开工 **Phase 0**。
