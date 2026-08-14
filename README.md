# my-ai-town

可观测优先的 AI 小镇游戏。基于论文《Generative Agents: Interactive Simulacra of Human Behavior》(Park et al., UIST '23) 的核心概念（记忆流 / 反思 / 规划 / 对话 / 涌现行为）从零实现。

**核心理念**：可观测优先——运行时状态全可读、可解释、可回放；外部 AI 能以「神」或「NPC」身份进入世界亲身体验并自动优化。游戏内容其次。

## 文档

| 文件 | 内容 |
|---|---|
| `ARCHITECTURE.md` | 架构设计 + 需求共识（23 项决策 ADR 汇总）+ 可观测四层度 |
| `PLAN.md` | 可执行实施计划（Phase 0–6：任务清单 + 验收标准） |

## 技术栈

- 引擎：Python 3.12（headless）
- 前端：TypeScript + Vite + React + PixiJS
- 日志：append-only JSONL（事件溯源）
- LLM：OpenAI 协议（模型可配）

## 外部游玩者（DSH Agent Preset）

项目已注册一个 DSH agent 预设 **`ai-town-player`（AI 小镇游玩者）**，用于开发完成后以「神」或「NPC」
身份进入世界游玩（Q12/Q17/Q19/Q23）：

- **位置**：`~/.dsh/.agent-presets/ai-town-player/`（Windows: `C:\Users\<你>\.dsh\.agent-presets\ai-town-player\`）
- **用法**：在 DSH Web GUI 新建会话时选择预设「AI 小镇游玩者」，工作目录指向本项目根目录，即可对话式游玩。
- **能力**：读 `data/events.jsonl` 事件日志 → 神视角注入台干预 / NPC 化身互动 → 产出 `playtester.report`
  结构化体验报告与分级优化建议（低风险自动改 + gate，高风险人审）。
- **契约**：游玩手册与报告 schema 在预设目录 `playbook/` 下（`PLAYBOOK.md`、`report-schema.json`）；
  引擎尚未实现，该手册是引擎对接的先行接口契约，引擎实现后按此对接。
- **验收挂钩**：Phase 2 里程碑（"进得去、控得住、可回放"）与 Phase 5（AI 体验报告 + 分级优化闭环）
  可直接用该预设做验收。

## 状态

已完成可玩的最小 AI 小镇：Phase 0–6 全部实现（事件溯源引擎、agent loop、记忆/反思/规划/对话、HTTP 服务、Web 前端四块、扮演角色闭环、优化闭环：客观 gate 指标+optimizer 平行评估+Q13 分级人审+触发、内容 authoring、静态托管单命令部署）。228 pytest 全绿 + 前端 build 通过。运行：`.venv\Scripts\python.exe -m engine.cli.main serve --static-dir frontend/dist`（默认真实 DeepSeek，浏览器开 http://localhost:8080/）。

### 界面重塑（ui-reshape）

前端已重塑为「活的小镇」视觉（程序化矢量自绘，借鉴 Godot 参考项目的动画概念而非照抄）：

- **世界渲染**：地图 authoring 内容 `data/map.json`（建筑/道路/广场/路灯，`GET /map` 提供，纯展示、模拟逻辑零改动）；角色平滑移动 + 朝向 + 行走起伏，Y 排序 + 建筑前景遮挡；头顶对话气泡 / 动作芯片 / LLM 思考指示。
- **氛围**：昼夜环境光（11 关键帧插值）、夜晚路灯/窗光、天气（云影/雨/雪/雷暴闪电）、烟囱烟。
- **布局**：顶栏（游戏时钟 + 天气）+ 中心舞台 + 右侧观察抽屉（居民列表/观察面板）+ 底部三标签控制台（事件日志/扮演角色/注入台）；全程可观测能力（记忆流/反思树/LLM 调用/事件日志/神视角注入）原样保留。
- **操控**：WASD/方向键移动、点击地面行走、面板快捷发言（底层全走 `POST /input`）。
