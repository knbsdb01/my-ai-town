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

已完成可玩的最小 AI 小镇：Phase 0–6 全部实现（事件溯源引擎、agent loop、记忆/反思/规划/对话、HTTP 服务、Web 前端四块、扮演角色闭环、优化闭环：客观 gate 指标+optimizer 平行评估+Q13 分级人审+触发、内容 authoring、静态托管单命令部署）。**422 pytest 全绿**（含运行时集成测试：暂停停事件/玩家发言必有带 conversation_id 的回应等）+ 前端 build 通过。运行：`.venv\Scripts\python.exe -m engine.cli.main serve --static-dir frontend/dist`（默认真实 DeepSeek，浏览器开 http://localhost:8080/）。

> **倍速说明**：`set_speed` 只缩放每拍墙钟间隔，不缩短 LLM/检索处理耗时；要跳过游戏内时间请用注入台「跳到早晨/夜晚」或 `set_clock` 的 `seek`。

**生活模拟**：NPC 有吃饭/睡觉/工作/娱乐/休息节律（确定性调度器）+ 主动发言冷却；**对话状态机**（第 1 批修复）：玩家与 NPC 的对话从「概率有回应」升级为「义务闭环」——玩家发言自动与空闲居民建立对话（invited→walking_over→participating），NPC 被强制走近并轮替回应，事件带 conversation_id，`/agent/<id>` 暴露对话消息；**对话目标**：speak 可指定 1 或多个对象（被指定者必达且知情、会针对回应），路人偷听留下低重要性印象（overheard 记忆）；**记忆持久化**：每角色独立文件 `data/memories/<agent_id>.json`（`--memories-dir` 可配，重启自动恢复）；**中文检索**：lexical_relevance 改为 token 级混合评分（unigram/词序 bigram/CJK 字集 Jaccard 取最大，可选 jieba 词级切分）——此前中文语义相关句相关性恒 0 已修复；**LLM 重试**：chat 对 429/5xx/网络错误指数退避重试（照搬 ai-town retryWithBackoff）。

### 界面重塑（ui-reshape）

前端已重塑为「活的小镇」视觉（程序化矢量自绘，借鉴 Godot 参考项目的动画概念而非照抄）：

- **世界渲染**：地图 authoring 内容 `data/map.json`（建筑/道路/广场/路灯，`GET /map` 提供，纯展示、模拟逻辑零改动）；角色平滑移动 + 朝向 + 行走起伏，Y 排序 + 建筑前景遮挡；头顶对话气泡 / 动作芯片 / LLM 思考指示。
- **氛围**：昼夜环境光（11 关键帧插值）、夜晚路灯/窗光、天气（云影/雨/雪/雷暴闪电）、烟囱烟。
- **布局**：顶栏（游戏时钟 + 天气）+ 中心舞台 + 右侧观察抽屉（居民列表/观察面板）+ 底部三标签控制台（事件日志/扮演角色/注入台）；全程可观测能力（记忆流/反思树/LLM 调用/事件日志/神视角注入）原样保留。
- **操控**：WASD/方向键移动、点击地面行走、面板快捷发言（底层全走 `POST /input`）。

### 视觉升级（ai-town 素材）

界面元素直接采用参考项目 `D:\python_work_home\ai-town` 的像素素材：NPC/玩家四向走路精灵（32x32folk.png / player.png）、像素草地 tile（gentle-obj.png）、Upheaval/VCR 像素字体、深色 HUD 面板风格；并修复了「角色移动时出现大块色块」的渲染 bug（名字标签描边在缩放层放大 + 超长台词气泡 + 深色云影）。

### 星露谷风格化（Stardew Valley-like，开放授权素材）

画面整体换成《星露谷物语》同类 16-bit 暖色农场像素风（**未使用星露谷官方版权素材**，全部为 LPC 开放授权：CC-BY/CC-BY-SA/GPL，署名见 `frontend/public/assets/lpc/CREDITS.txt`）：

- **地面 tile 化**：LPC 32px tile 网格拼贴——草地 grass/grassalt 双集混铺 + 强随机 hash（消除壁纸感重复）+ 稀疏草丛点缀、土路、广场整格对齐石板铺装 + 中央喷泉（不再有锯齿状沙地圆斑）、池塘水面+岸过渡；
- **农田**：内容层驱动（`map.json` 的 `farms`）——耕地 + 成熟小麦/青苗混种 + 栅栏环 + 朝路栅门；
- **房屋**：三种样式（人字顶/平顶/店面雨棚）+ 烟囱/阳台/百叶窗/花箱差异化 + 落地阴影 + 门前小路（BFS 自动连到主路/广场）；
- **角色**：LPC walkcycle 精灵（4 方向 × 9 帧走路动画 + 待机呼吸起伏）+ tint 差异化（lucky/bob/stella/alice/pete/玩家各具配色），比例放大到约半栋屋高；
- **UI**：星露谷暖木配色（木棕面板/金色边框/红棕强调）+ 木牌按钮 + 羊皮纸对话框 + Press Start 2P / Silkscreen 像素字体（OFL）。
- 技术栈不变（Python 引擎 + TS/Vite/React/PixiJS）。

> **回放诚实说明**：`town replay` 目前是「日志投影统计」（从 JSONL 重建事件计数与投影状态），
> 不是逐帧世界重放（不能重建 LLM 决策过程或渲染画面）。
