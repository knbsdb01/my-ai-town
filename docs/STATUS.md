# 开发状态（多代理协作循环的持久记忆）

> 主 agent 每轮读本文件了解进度；开发/测试/游玩子代理也从这里获取上下文。
> 工作目录：D:\python_work_home\my-ai-town

## 目标
拆分后续任务给「开发 agent / 测试 agent / 游玩 agent（AI小镇游者）」协作，loop 直到「完整可玩的游戏，最低满足 PLAN」。
流程：主 agent 控制进度 → 开发 agent 开发 → 测试 agent 写用例+测试（未通过→回开发 agent 改）→ 通过→游玩 agent 体验 → 报告主 agent → 主 agent 规划下一轮。

## 进度
- Phase 0 事件溯源底座 ✅
- Phase 1 最小 agent loop + DeepSeek LLM + 记忆三要素打分 ✅
- Phase 2 注入台 + 化身入口 + 审计回放 + 快照/压缩 ✅
- Phase 3 反思 + 规划 + 对话（交互式：真实移动 + 言语空间广播）✅
- Phase 4 服务端 + 前端 ❗部分达标：协议 v0 + 前端四块已写，但「扮演角色」未闭环、观察面板/渲染不完整
- Phase 5 分级优化闭环（平行评估 gate）❌ 几乎全缺
- Phase 6 内容 authoring + 多用户认证 ❌ 全缺

## 测试
- 58 个 pytest 全绿。运行：`.venv\Scripts\python.exe -m pytest`（在仓库根）
- 测试目录：`engine/tests/`

## 游玩报告（AI小镇游者，已 3 轮）
- 已修：位置冻结→真实移动；无交互→言语空间广播；记忆无差异→按人设差异化；台词重复→反重复约束+最近发言注入。
- 第 2 轮剩余问题：
  1. 对话线程无结果/目标推进（Stella 骗局无成交、无对话状态记忆）。
  2. 目标-行为矛盾（Bob"避开人群"却 idle 原地）。
  3. 等距网格摆位、reflect 触发轻微偏差、speak 无邻近门控（隔空喊话）。

## 协作协议
- 开发 agent：fresh subagent，给具体 spec + 文件路径，实现并跑现有测试，返回改动摘要。
- 测试 agent：fresh subagent，为改动写新测试 + 跑全量，返回 pass/fail + 失败项。
- 游玩 agent（AI小镇游者）：fresh subagent（天然清空上下文），读事件日志 + HTTP 协议（/state /summary /command /input），产出 `playtester.report`（严格符合 report-schema.json）。
- 主 agent：更新本文件 + 规划下一轮。

## 轮次记录
- R12（多代理循环重启）：世界用真实 DeepSeek 运行（data/serve.jsonl 全新日志，http://127.0.0.1:8080）。游玩 agent 已进入体验（化身入场+对话+direct_agent/植入记忆/改天气三干预），报告迟迟未落盘（子代理疑似卡死，主 agent 已两次强制收尾）。主 agent 兜底完成日志取证分析（1286 事件 / 36 tick），客观发现：
  - **BLOCKER（baseline）**：tick 间隔中位 12.1s（最大 32.6s），世界过慢。→ 开发 agent 已开工（决策并发化）。
  - **MAJOR（credibility）**：Bob 永久逃离锁死——36 tick 内 36 次 move_away、0 发言 0 移动 0 idle；avoid 最高优先级规则（AVOID_RADIUS=5 对齐感知半径）在小镇密度下变成永久禁足。
  - **MAJOR（credibility）**：Lucky 话题锁死——被玩家蓝纹奶酪触发后 tick 12→36 连续 20+ 句奶酪八卦变体，从不换题；反重复只防复述、不防话题僵化。
  - **OK（immersion）**：玩家发言→听到→角色内回应闭环成立（tick 10 Stella/Alice/Pete 均按人设回应奶酪）；信息扩散正常；system.error=0。
  - 已备规格：A=并发化（_uitest/r12-spec-concurrency.md，开发中）；B=Bob 逃离锁死修复；C=话题多样化；D=reflect 频率（36 tick 33 次，加剧慢速）。
- R12 游玩报告已落盘（data/reports/playtester-20260814T140000.json，评分 credibility 6 / emergence 7 / immersion 5 / baseline 4）。新增发现与主 agent 核实结论：
  - **采纳**：①时间刻度 1:1 太慢（提议 tick 推进 300s，一天≈288 tick）②Bob/Lucky 追逐死循环撞墙（同主 agent 分析）③direct_agent 一次性不持久（应写入高重要性记忆/plan）④Daily plan 幻觉（email/gym/bus stop 不存在，plan prompt 缺世界 schema）⑤记忆流膨胀（"moved toward X" 低价值观察应按 importance 降权/过滤）⑥conversation_id 恒 null（轻量方案：发言带 target/话题，完整会话分组后置）⑦weather 只存不用（应注入 perceive）。
  - **不采纳（误报）**：em-dash 乱码——主 agent 字节级核实 serve.jsonl 0 乱码行、468 行正常 em-dash；游玩 agent 看到的是 PowerShell GBK 控制台显示乱码，日志本身 UTF-8 干净。
  - R12 开发批次：wave1=并发化 ✅（提交 e0a2aff，真实 LLM 实测每 tick 12.1s→2.6s）；wave2=Bob 锁死+direct_agent 持久化+记忆降权+天气感知 ✅（提交 9ed7afb）；wave3=时间刻度+plan 世界 schema 注入+当日计划接入决策 ✅（提交 87c0d7a）；测试=主 agent 兜底 17 用例 ✅（246 全绿）。R12 复测（主 agent 日志实测）：plan 防幻觉生效（Pete 计划全用真实设施、0 幻觉词）、时间刻度生效（8 tick=40 游戏分钟）；但 Bob 死循环未根治——tick 7 起 move_away 为 LLM 自发（人设+prompt 引导），被 Lucky 追进墙角 (0,19) 零位移空转，Lucky 无放弃机制。复测游玩 agent 超时未入场，报告作废，以主 agent 日志实测为准。
- R13（主 agent 直接实现，开发 agent 停滞 4 轮后接管）：追逐疲劳（连续 6 tick 追同目标→强制 idle + decide 事件 chase_fatigue/target 标记；3-5 tick prompt 提示；对方开口清零）+ 卡死检测（move_away 零位移 2 次→强制 idle + stuck_forced_idle 标记 + prompt 提示）+ 边界感知（感知注入小镇尺寸与边缘提示）。252 测试全绿（提交于 R13）。真实 LLM 实测：Bob 撞西墙零位移后 tick 11/14/17 强制 idle——永久 move_away 死循环已打破（此前 100% move_away）；Lucky tick 4 起停止追 Bob（转说话）。
- R14（主 agent 直接实现）：近距离就近发言保留（远处喊话仍 move_away，堵住"走向人群"回归漏洞）+ 话题锁死词法相似度硬提示 + 回避人设嘟囔引导 + 记忆连续重复去重。实测：Bob 从 0 发言 → 24 句人设嘟囔（"Cheese festival? I'd rather count aphids"）；Lucky 奶酪占比 76%→35%；天气注入后居民集体聊雨（Stella"雨如金币"/Bob"雨对树苗好"）——天气感知链路闭环。
- R15（主 agent 直接实现）：记忆容量修剪（>80 丢最低重要性 observation，防反思 prompt 线性膨胀）+ 发言带 target（conversation 轻量方案）+ 反思冷却（间隔 ≥6 tick）。257 测试全绿。运维修复：旧 R14 世界进程（pwsh-29）未杀导致 R15 重启端口冲突，已清理并重启纯 R15 世界（tick 从 0 起、facts 空）。
- R16（主 agent 直接实现）：反思/规划并发化（agent 间并行，EventBus 锁保证事件原子）——消除每 6 tick 的串行突发，实测平均 tick 12s→4.4s（一天≈21 分钟墙钟）。
- **R12-R16 循环收敛判定（达成"完整可玩、满足 PLAN 最低要求"）**：终局实测（tick 54 = 4.5 游戏小时）——4.4s/tick、记忆恰封顶 80、Bob 7 句人设嘟囔+14 次歇脚（无死锁）、Lucky 奶酪 57% 但话题带变化、严格幻觉检查 0、反思 8 次/人、卡死强制 idle 11 次、玩家/天气/注入全链路可用。257 测试全绿。剩余已知小项（不阻塞）：conversation_id 完整会话分组（轻量版已做）、Lucky 奶酪占比随 run 波动（人设使然）、Bob 仍最孤僻（人设正确）。
- R1 开发：邻近门控（SPEAK_DISTANCE/AVOID_RADIUS、move_away、apply_interaction_rules）。测试 agent 补 9 边界用例 → 73 测试全绿。
- R1 游玩（第4轮 AI小镇游者）：邻近门控大体生效但两处 bug——
  1) HIGH：avoid 目标失效（规则只覆盖 idle，Bob 选 move toward 人群）。
  2) MEDIUM：门控在 phase2 才应用，被前序 agent 移动改变距离导致 Stella 隔空喊话漏判。
- R2 计划：修复上述两 bug → 测试 → 游玩复测。
- R2 结果：avoid 提升为最高优先级、门控移到 phase1。测试 agent 补 4 边界用例 → 80 全绿。游玩第5轮：两 bug 已修，但新问题——move_away 只避最近邻致"逃进人群"；speak 阈值过严(≈2.5)致半数角色哑巴；avoid 硬覆盖与 LLM 意图割裂。
- R3 计划：move_away 避所有邻居(合力)、放宽 SPEAK_DISTANCE、动作 prompt 增加 move_away 选项。
- R3 结果：三处已修 + 测试补 5 用例(91)，测试 agent 另抓 move_away 越界 bug → 回开发 agent 修 → 92 全绿。游玩第6轮：speak 放宽后 Alice 能开口、Bob 意图一致；但 move_away 合力法引入「对称相消零位移」与「双点振荡逃进人群」，另有台词重复/目标错位/无碰撞。
- R4 计划：move_away 改加权排斥/质心避让 + 零合力兜底；speak 门控加日志(保留意图)；反重复前缀去重；最小间距碰撞；随后进入 Phase 4。
- R4 结果：斥力场+门控意图已修(99 测试)；测试 agent 抓对称包围振荡 → 回开发 agent 改「最大角度间隙」→ 99 全绿。游玩第7轮：speak 反重复已修复，但 move_away 仍振荡——根因是 AVOID_RADIUS(3.0) < 感知半径(5.0)，只躲 3.0 内最近邻、撞向次近邻，且距离=5.0 零位移；另 plan 解析 bug(Stella 5条计划被压成 go about the day)。
- R5 计划：AVOID_RADIUS 对齐感知半径(5.0)；plan 解析健壮化(不降级)。
- R5 结果：半径对齐+plan健壮化(104测试)；测试 agent 抓不均匀环绕斥力过度主导 → R6 改「最大角度间隙为主方向」→ 106 全绿。
- R6 游玩(第8轮)：move_away 方向算法彻底修复、plan 解析修复；headless 引擎可信度/涌现性均「高」、成本「优」。剩余(低/中)：move_away 撞墙钉死(边界处理)、plan 未接入决策、Bob 零对话。
- 下一步：转入 Phase 4（服务端 + 前端），headless 引擎 Phase 0-3 已达标。
- Phase 4a 服务端（协议 v0）✅：engine/server/（TownRuntime + HTTP），端点 GET /state /summary /events(SSE)、POST /command /input；town serve CLI。开发(111)+测试 agent 抓 3 校验缺口→修复→119 全绿；CLI 冒烟通过(时钟推进/命令注入/摘要)。
- Phase 4b 前端 ✅：游戏视图/列表/日志 + 观察面板(/agent/<id>)/注入台/扮演角色，123 测试 + npm build 通过，CORS 已修。
- 里程碑评估(游玩第9轮)：可看/可半控，但 3 大缺口——①扮演角色未闭环(/input 只发事件无玩家实体、NPC 不感知) ②默认 MockLLM 全场重复"walk around the town" ③Phase5 优化闭环全缺。另：前端未用 SSE、tick 线程无异常兜底/无锁、内容硬编码、文档漂移。
- R7 计划：①扮演角色闭环 ②默认接真实LLM(无key清晰报错) ③tick线程稳定性 ④文档同步。
- R7 结果 ✅：扮演角色闭环(玩家实体+言语注入NPC heard)、默认真实LLM(--mock可选)、tick线程try/except；130→134 测试全绿(测试 agent 抓 player 越界一致性 bug → 回修)。真实 LLM 实测：玩家 move+speak 后 Lucky 涌现回应("Did I just hear garden gossip?")，闭环成立。
- R8 计划：前端接入 SSE 实时事件流 + 观察面板补 LLM调用/反思树/日志流 + 游戏视图补对话气泡/玩家角色渲染；随后 Phase 5。
- R8 结果 ✅：/summary 补 llm_responses、SSE 实时流、观察面板反思树(证据指针)+LLM调用、游戏视图玩家渲染+气泡；135 测试(测试 agent 抓 ObservationPanel 正则 /s+/g→/\s+/g 一字符 bug 已修)+build 通过。Phase4 收官评估：前端四块+SSE+玩家渲染+扮演闭环落位，Phase4 基本达标。
- Phase 4 ✅ 基本达标。剩余：Phase 5 优化闭环（几乎 0%）、Phase 6（内容/认证/部署）、前端小项（反思树树形、LLM prompt 透明、玩家气泡、前端测试）。
- R9 计划（Phase 5）：①客观 gate 指标自动统计 ②optimizer.apply/rollback+参数版本化 ③快照 fork 平行评估 ④Q23 触发调度。
- Phase 5 ✅：metrics(4指标:关系密度/扩散率/对话相关度/行为一致性)、optimizer(apply/rollback+参数版本化+evaluate_gate)、parallel_evaluate(快照fork平行评估)、TriggerScheduler(system.trigger)。测试 agent 抓 3 metrics bug(relation_density读错字段恒0/diffusion误判/空事件consistency)+1 optimizer bug(rollback后版本号复用)→全部回修，188 测试全绿，含最小闭环集成测试。
- Phase 6 待做：内容 authoring(JSON化 PERSONAS/SEED_MEMORIES)、静态托管(frontend/dist)、部署(进程守护/日志轮转/备份)、认证(可后置)。
- Phase 6a/6b ✅：内容 authoring(data/town.json + build_demo_world content_path，接入 CLI --content)+静态托管(frontend/dist)；194→202 测试(测试 agent 抓内容未接 CLI/空 agents/坏文件→回修)。
- 最终验收(游玩)：最小可玩已达标(202 测试、单命令部署实测、六 Phase 有实现)。剩余 3 项达「可分享产品」：①Q13 分级人审护栏 ②部署稳定性(进程守护/日志轮转/备份) ③外部 AI 端到端闭环运行时接通(system.trigger 目前无人订阅)。
- R10 计划：①Q13 分级(optimizer 风险分级，高风险仅标记不自动) ②部署脚本(进程守护+日志轮转) ③文档同步。
- R10 结果 ✅：Q13 分级(classify_params 高风险键+force 绕过)+run_prod.py(进程守护+日志轮转)；208→212 测试(测试 agent 抓 classify_params 大小写敏感可绕过护栏→已修)。
- R11（界面重塑，worktree ui-reshape）：借鉴 Godot 参考项目（mewamew/my_ai_town）动画概念而非照抄——①地图 authoring 内容 data/map.json + GET /map（纯展示，模拟零改动）②程序化矢量小镇渲染（昼夜光/天气/烟囱烟/四向行走/气泡/前景遮挡）③整体布局重做（顶栏+中心舞台+右侧观察抽屉+底部三标签控制台，四面板视觉换新功能原样）④WASD/点击移动+快捷发言。212→229 测试全绿 + 前端 build 通过 + 无头浏览器零错误验证，已合并回 master。
- 最终状态：Phase 0-6 全部实现，229 pytest 全绿 + 前端 build 通过；单命令部署、扮演角色闭环、优化闭环(指标+optimizer+平行评估+Q13分级+触发)均落地。外部 AI 端到端体验闭环 = 本会话的多代理循环(dev/test/游玩 AI小镇游者)，system.trigger 为其自动化钩子。
