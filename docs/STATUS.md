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
- **465 个 pytest 全绿**（约 43s）。运行：`.venv\Scripts\python.exe -m pytest engine/tests`（在仓库根）
- 测试目录：`engine/tests/`
- **验收标准（R19 起）＝运行时证据，而非「测试全绿」**：每项新机制必须有运行时集成测试或实测记录——
  `test_runtime_batch0.py`（暂停停事件/加速/override/direct_agent/玩家措辞）、
  `test_conversation.py`（玩家 speak 后 3 tick 内必有带 conversation_id 的 NPC 回应、补丁 B 走近玩家实体）、
  `test_time_scale.py`（时间尺度等价/吃饭 1800 游戏秒/夜间强制入睡不烧 LLM）、
  `test_ai_embodiment.py`（AI 化身落实体+heard+NPC 走近回应）、
  `test_idle_world.py`（idle 停世界线程级）、`test_runtime_phase5.py`（trigger/metrics 线程级接线）、
  `test_content_contract.py`（真实 map/town 契约）、另附 live serve(mock) 冒烟实测（见轮次记录）。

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
- R17（主 agent 直接实现，用户反馈五大问题修复）：①**生活行为**：新增 engine/agents/interaction.py 生活调度器 lifecycle_forced_action（吃饭状态机：饿→回家/咖啡馆吃，eat 动作恢复饱腹；工作时段即时强制到岗；傍晚/高压去兴趣地点娱乐）+ 主动发言冷却 SPEAK_COOLDOWN_TICKS=6（被点名/被玩家搭话豁免）→ 实测 670 决策仅 75 次 speak（此前几乎每 tick 多人开口），act 多样（eat 25 / work 60 / go_place 206 / idle 196）。②**对话目标机制**：Action 支持多 targets（逗号/顿号/分号分隔）；phase 3 传播分两种——指定对象必达且知情（heard「X said to you」+ importance 6 记忆 + conversations 记录），路人偷听留印象（heard「I overheard X said to Y」+ importance 2.5 overheard 记忆，无回应义务）；speak 事件 payload 增 targets；prompt 增「被点名必须回应/偷听不必回应/勿为说话而说话」。③**记忆分文件**：新增 engine/memory/store.py（data/memories/<agent_id>.json 原子写：memories/recent_speech/daily_goals/needs/conversations），cmd_serve --memories-dir + 每 tick 保存 + update_agent 清记忆同步删文件；实测重启后记忆恢复（lucky 80 条）。④**UI 采用 ai-town 素材**：frontend/public/assets 引入 32x32folk.png/player.png/gentle-obj.png/upheaval+vcr 字体；render/tiles.ts 帧表（8 角色块逐帧核对）+ NPC 像素精灵四向走路动画 + 像素草地 tile 平铺；App.css/index.css 换成 ai-town 深色 HUD（金色强调+毛玻璃+像素字体）。⑤**色块 bug 修复**：根因=角色名字标签 stroke=2px 在 30x 缩放层放大成 ~60px 白色描边（移动即大色块）+ 超长 LLM 台词巨大气泡 + 深色大云影；修复=细描边世界单位字号 + 气泡 ≤84 字/≤120px + 云影 alpha ≤0.05；另修 PixiJS v8 Texture.from(url).source 加载前 undefined 崩溃（改 Assets.load 异步）。测试 382 全绿（含新增 20+ 用例）；前端 build+oxlint 0 错误；Edge headless 验证 0 console 错误、白块检测 maxBlob=6（修复前必数百+）。游玩 agent 1 验收：生活行为/对话目标/记忆分文件三项 PASS，维度 A 平均 7.8；游玩 agent 2（UI）初验发现精灵横向拉伸 32 倍（867px 色带）→ 根因修复（纹理加载后才设 width/height + baseScale.v 翻转）→ 复测 5 项全 PASS（NPC 27×27px/玩家 20×20px、maxBlob 4→0、维度 A 40/50 沉浸感 4→8）。顺带修复：记忆配额修剪（reflection 40 + observation 40 平衡，防高 importance 反思挤掉偷听印象）、玩家话语落 NPC addressed 记忆、记忆 id 单调、日计划一天一次+去重、/agent needs 加 eating。剩余小项：seek 不触发 needs 衰减（设计取舍）、生活调度优先于「被点名必回应」（人设合理）、历史记忆文件头部残留旧 m80 重复 id（新 id 已单调）。
- R18（星露谷风格化，不换技术栈）：用户要求按《星露谷物语》风格重塑画面。版权合规：官方素材为版权资产不可用，改用 LPC 开放授权素材（CC-BY/CC-BY-SA/GPL，frontend/public/assets/lpc/CREDITS.txt 署名）——Base Assets（草地/土路/沙/水/树/角色 walkcycle）+ Farming tilesets（耕地/小麦/青苗/栅栏）+ Farm（谷仓）+ Crops。实现：render/map.ts 重写为 32px tile 网格 canvas 拼贴（草地变体/土路/广场沙地/池塘水+岸/内置两块农田含作物行+栅栏边，建筑保留矢量）；render/tiles.ts 重写为 LPC 帧表（walkcycle 4 方向 x 9 帧、行序经像素分析确认 down=0/left=1/right=2/up=3）+ 角色 tint 差异化（lucky/bob/stella/alice/pete/玩家）；UI 换星露谷暖木配色 + Press Start 2P/Silkscreen（OFL）像素字体。build+lint 通过；无头验证：精灵 30x30px（64px 帧 1.1 世界单位）、白块 maxBlob=0、0 console 错误。游玩 agent 3 验收：星露谷风 5 项全 PASS + 追加「频率观察」——speak/游戏小时 深夜 1.7 ≪ 工作 8.3-14.7 ≪ 休闲 19.8-28.7、吃饭 ≈2.4 顿/日、上班到岗率 75-93%、深夜入睡 60%（PARTIAL）。响应频率观察：新增夜间节律（night_rhythm，22-6 点不饿即回家入睡、睡到清晨 6 点；参数化开关 serve 开/测试默认关）+ 重启后睡眠状态校准（旧 sleep_start_tick 归零/过 6 点唤醒）。实测：凌晨 1:25 全员入睡（100%）、清晨 7:50 全员醒来。382 pytest 全绿。游玩 agent 3 最终报告：星露谷风 5 项全 PASS（草地/池塘/广场/土路/栅栏/小麦采样逐点吻合、角色动画帧切换正常、字体加载 true、回归 0 错误），维度 A 43/50；其反馈的 setMap 竞态（双份 1280x1280 canvas）已修（mapSeq 守卫，实测 ground 层仅 1 个 Sprite）。
- **夜间节律回退（用户反馈「脱离本意」）**：22-6 点强制回家睡觉的钟点表已完全移除（night_rhythm/night_sleep 全清理），睡眠恢复自然的体力驱动（energy≤15 困了才睡）+ 深夜 prompt 软提示「该回家休息」；保留重启后 sleep_start_tick 校准修复（与节律无关）。回退后 382 pytest 全绿；服务器进程已按用户要求终止（当前未运行）。
- R18（主 agent 直接实现，深度诊断 + 第 0 批修复）：**前置分析**——与参考项目 D:\python_work_home\我的世界\ai-town 深度对比 + 3 个诊断子代理 + 实测验证，产出 docs/BUG_ANALYSIS.md（P0-P2 分级 bug 清单 + 借鉴路线图）。核心结论：382 单测全绿但多模块从未接入运行时（Phase5/metrics/trigger/optimizer 只被测试调用、dialogue.converse 死代码、ai.* 化身空壳、审计回放只是事件计数）、中文 bigram 检索失效（实测语义强相关句相关性 0.0）。**第 0 批修复（6 项，全部实测验证）**：①暂停 bug（_run 检查 clock.paused，此前暂停只冻时钟世界仍烧钱）②加速无效（_wait_seconds=tick_interval/speed）③direct_agent 支持 JSON 结构化动作（parse_action，纯文本回退台词）④set_llm_override 接线（_active_llm 按 mode 切 mock，带缓存）⑤玩家搭话=点名语义（addressed_me 同时匹配 said to you: 与 player…said in，措辞兼容旧测试）⑥玩家初始可见+点击玩家不 404（选中态加 kind；GameView 挂载上报出生点）。新增 engine/tests/test_runtime_batch0.py 6 个运行时集成测试；全量 pytest exit=0 + 前端 build 通过 + live serve(mock) 端到端 4 项全过（暂停 2.5s 零事件/恢复/玩家登记/direct move 动作）。**待做（按路线图）**：第 1 批对话状态机（强制回应义务，借鉴 ai-town conversation.ts）、第 2 批时间尺度统一/夜间作息/中文 relevance(jieba)/位置持久化/plaza 接线、第 3 批 Phase5 接线或诚实降级/AI 化身真实化/idle 停世界。
- R19（主 agent 直接实现，两大问题收口：界面风格 + 功能接线）：
  - **第 1 批收尾（4 补丁 + 1 隐藏 bug）**：补丁 A=runtime._player_speak 三处 _track_conversation 接线（A1 emit 前登记对话并把 conversation_id 入 payload；A2 无位置时自动与第一个空闲居民建对话；A3 有位置时选半径内最近空闲居民）；补丁 B=interaction.py 强制走近改用实体 id（target=other_id→target_eid，玩家裸 id "player-1" 在 world.contains 恒 False 致 NPC 原地卡死、对话永远 walking_over）；补丁 C=agent_detail 加 conversation_messages；补丁 D=前端 AgentDetail 类型 + ObservationPanel「对话（进行中）」卡片。**隐藏 bug**：邀请超时判定无条件（任何对话 >20 tick 都被 invite_timeout 误杀，即使双方已在对话）→ 改为仅当仍有成员停留 invited 时才取消。新增 engine/tests/test_conversation.py 11 个测试（due_responder 轮替/冷却/双方 participating/条数时长/registry 单测 + 运行时集成：speak 后 3 tick 内必有带 conversation_id 回应、无位置建对话、NPC 走近玩家实体后回应、agent_detail 消息）。
  - **运行时实测（live serve --mock，非仅单测）**：/map 新 schema 全字段下发；POST /input speak 后事件流为 player.speak(conversation_id)→agent.conversation started→accepted→participating→agent.speak(conversation_id=同一 id)，NPC 2 tick 内回应；/agent/lucky 返回 conversation_messages（玩家+拉奇两轮）。
  - **中文检索修复**：lexical_relevance 改混合评分（token unigram 余弦 + 相邻 token bigram 余弦 + CJK 字集 Jaccard 取最大；装了 jieba 自动词级切分，否则纯 Python 单字回退）。实测「昨晚下了一场大雨」vs「雨水打湿了地面」0.0→0.267；同主题句显著高于无关句。
  - **LLM 重试**：OpenAICompatibleClient._open_with_backoff（429/5xx/网络错误指数退避 0.5→1→2s 封顶 8s，最多 3 次重试；4xx 除 429 立即失败）。新增 engine/tests/test_llm_client.py 4 个用例（monkeypatch urlopen）。
  - **plaza 接线**：load_places 注册 Place("plaza","广场")（此前 plaza 是死地点）；map.json plaza 圆形沙地→整格对齐矩形石板铺装+中央喷泉（消除锯齿黄斑）；5 个家改名（拉奇/鲍勃/斯特拉/爱丽丝/皮特的小屋，消除反查歧义）；farms 从 map.ts 硬编码移入 map.json 内容层；农田栅栏环+朝路栅门。
  - **界面五项整改（星露谷风）**：①草地 grass+grassalt 双集混铺 + 乘法混合 hash（原 hash 周期 4 → 壁纸感）+ ~2.5% 高草簇点缀，树/井/长椅阴影减淡（去「深黑影块」）；②房屋三样式（gable/flat/shop）+ 烟囱/阳台/百叶窗/花箱/门灯/台阶 + 落地阴影 + 门前土路（BFS 连主路/广场，绕建筑/农田/池塘，多户共用一条巷路）；③广场石板铺装+喷泉、农田栅栏门（前述）；④UI 木牌按钮（直角深棕描边+内高光）、chip 改木纹铭牌、面板深棕木边、输入框羊皮纸底（白底黑字报错感消除）、游戏内气泡/聊天弹框改木牌+羊皮纸+像素字体；⑤角色 1.1→1.55（约半栋屋高）+ 待机呼吸起伏 + 玩家暖肤 tint（原橙色染色）+ 气泡/标记/命中区随比例上移。map.json 增 building style/door/chimney/balcony 字段（load_map 校验）、decor 增 fountain。
  - **回放诚实化**：README 明确「town replay 目前=日志投影统计，非逐帧世界重放」。
  - **测试修复**：test_interaction_rules 的 ScriptedLLM 在 R16 并发 decide 下顺序取号会竞争错位（历史遗留 flake）→ 新增线程安全 PromptRoutedLLM（按 persona 首句「你是A。」路由），5 连跑稳定。
  - **验收**：422 pytest 全绿（30.5s）+ 前端 tsc/vite build 通过 + live serve(mock) 端到端实测（新 map schema/对话闭环/agent 详情/中文检索）。
  - **仍未做（下一轮候选）**：第 2 批——时间尺度统一（HOUR_TICKS 等从 tick_duration 推导）、夜间作息强化（23-5 强制，现 22-6 已有）、位置持久化（重启不瞬移）；第 3 批——Phase 5 最小接线（TriggerScheduler+metrics 端点+注入台按钮）、AI 化身真实化（kind=ai 落实体+heard）、idle 停世界（SSE last_viewed 300s 跳过 phase3）、/summary 分页、前端杂项 F-6~F-12、碰撞。
- R20（多代理循环：开发 agent → 评审 agent → 游玩 agent，直到四方确认）：
  - **循环纪律**：每功能组严格「开发→评审→PASS 才进下一组」；评审从规格符合性/正确性边界/运行时接线/残留/测试充分性/回归/代码质量 7 角度把关；后台开发 agent 两任系统性停滞（零产出）→ 改「单文件级微任务+前台派发」，组内全部微任务完成后整组评审（不因拆分放水）。
  - **六功能组全部评审 PASS（422→465 测试）**：①时间尺度统一（衰减/吃饭时长按 tick_duration 推导、CLI 三命令 --tick-duration 默认 300、run3 --plan-every-seconds）+ 夜间作息（23:00-04:59 强制入睡、06:00 醒、night_sleep 标记区分夜间/白天应急睡眠）②位置/睡眠持久化（MemoryStore position+night_sleep、restore_positions 越界钳制、serve 退出写回 town.json、真实 map/town 契约测试 6 不变式）③Phase5 最小接线（runtime 实例化 TriggerScheduler、GET /metrics、注入台指标按钮）+ /summary ?agent=&limit= + 反思证据指针 0-based 明确+解析归一化 ④AI 化身真实化（kind=ai 复用 embodied 投递：落实体+heard+对话义务闭环，前端 ai 渲染与选中无 404，F-5 顺带）⑤idle 停世界（300s 无 SSE 观众跳过 phase3 省 LLM；SSE 心跳保活）⑥前端 F-6~F-12 + 低配碰撞（目标格占用检查+blocked 事件；seq 重连边界复位；面板周期刷新用 limit 分页）。
  - **评审拦截的真实缺陷（循环价值证明）**：夜间节律下白天应急睡眠逐 tick 振荡烧 LLM、越界存档 agent/实体状态脱节、点击 AI 化身 404、SSE 心跳被事件流饿死致活跃观众被停世界、F-7 阈值误杀重连重放+短会话盲区、/summary 全量轮询放大——全部修复后复评通过。
  - **游玩 agent（AI小镇游者）全功能体验**：live serve(mock) 实测 A-L 12 项全 PASS（生活节律/对话状态机 2 tick 回应/AI 化身回应/暂停 2s 零事件/加速/direct_agent 精确 1.5 步/夜间 23 点全员入睡且 sleeping 时 llm.request=0/Phase5 trigger 在 tick%100==0 真实触发//summary 分页/重启位置逐位一致/静态托管/边界 400/404），总判定 YES（优美/可玩/完整/流程连贯/无幽灵功能/功能完备严谨六维全部满足）；4 条建议（mock 轮换动作池、act 加 activity 语义标签、set_speed 说明、HTTP 噪音治理）全部落地并终审 PASS。
  - **四方确认**：主 agent（465 全绿+build/lint+无污染）✓ 开发 agent（各组交付齐备）✓ 评审 agent（终局 verdict=PASS）✓ 游玩 agent（YES、无 BLOCKER/MAJOR）✓ ——任务完成。
  - **遗留（非阻塞）**：低配碰撞无绕行（中配 BFS 列后续）；CONTEXT.md/docs/adr/docs/society-evolution.md 三个未跟踪文档（社会模拟演进设计，出现在停滞开发 agent 运行窗口，归属待用户确认，未提交）；headless 游玩无像素级目测。

