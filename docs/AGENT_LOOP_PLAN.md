# 多代理循环计划（开发 → 评审 → 游玩 → 迭代）

> 本文件是主 agent 编排「开发 agent / 评审 agent / 游玩 agent」循环的持久计划。
> 每个功能组严格串行：开发 agent 实现 → 评审 agent 多角度评审+测试 → 不通过打回修复
> → 通过后进入下一功能组。全部功能组通过后，游玩 agent 全功能体验并提出改进意见，
> 重复迭代直到主/开发/评审/游玩四方都认为任务完成。

## 循环规则（不可违反）

1. 严禁一步完成多个功能；一次只开发一个功能组，评审通过后才继续。
2. 一切代码验收交给评审 agent：评审从多个角度判断（规格符合性/正确性/运行时接线/
   测试充分性/回归/风险），评审结论是唯一准入门槛。
3. 每个新机制必须伴随运行时集成测试（不允许「只被单测调用、运行时不存在」的幽灵功能）。
4. 验收标准 = 运行时证据（pytest 全绿 + 前端 build + live serve 实测），不是「测试全绿」。
5. 开发 agent 不得 git commit/reset；只改本功能组相关文件；全量 pytest 必须自己跑通。

## 进展记录（R20 多代理循环）

| 功能组 | 内容 | 评审结果 | 提交 |
|---|---|---|---|
| 1 | 时间尺度统一 + 夜间作息（23-5/6 醒 + night_sleep 标记防振荡） | PASS（435） | c6d72f5 |
| 2 | 位置/睡眠持久化 + town.json 写回 + 真实内容契约测试 | PASS（446） | c6d72f5 |
| 3 | Phase5 最小接线（TriggerScheduler+/metrics+注入台按钮）+ /summary 分页 + 反思证据指针归一化 | PASS（454） | c6d72f5 |
| 4 | AI 化身真实化（落实体+heard+对话闭环+前端渲染+点击无 404；F-5 顺带） | PASS（458） | 8209474 |
| 5 | idle 停世界（SSE 心跳保活；修「事件流饿死心跳」） | PASS（461） | 0f814d3 |
| 6 | 前端 F-6~F-12 + 低配碰撞（占用检查+blocked 事件+重连边界 seq 复位+summary 分页轮询） | PASS（464） | be73f82 |

- 评审拦截的真实缺陷（多角度评审的价值证明）：夜间节律下白天应急睡眠逐 tick 振荡烧 LLM（组 1）、
  越界存档导致 agent 字段与世界实体脱节（组 2）、点击 AI 化身 404（组 4）、
  SSE 心跳被事件流饿死→活跃观众被停世界（组 5）、F-7 阈值误杀重连重放与短会话盲区（组 6）、
  /summary 全量轮询放大（组 6）。
- 微任务策略：后台模式开发 agent 系统性停滞（两任零产出）→ 改为「单文件级微任务、前台派发」，
  每个 5-25 分钟必完成；组内全部微任务完成后整组交评审，不因拆分放水。
- 未归属文件（暂不提交、待用户确认）：CONTEXT.md、docs/adr/、docs/society-evolution.md
  （出现在停滞开发 agent 运行窗口，内容为社会模拟演进设计，超出本轮任务书）。

## 终局
- 游玩 agent（全功能 A-L 清单体验）进行中；报告出来后按意见迭代，直到四方确认。
- 评审 O2 遗留：终局前补 _run 线程级接线测试（trigger/idle 的手动 tick 测试改为真实线程）。

## 基线

- 基线 commit：51dc5b0（R19：422 pytest 全绿 + 前端 build 通过）。
- 评审 agent 用 `git diff 51dc5b0`（或后续基线）审查当前工作树。
- 环境：Windows；venv Python `.venv\Scripts\python.exe`；
  全量测试 `.\.venv\Scripts\python.exe -m pytest engine/tests -q -p no:cacheprovider`；
  前端 `npm run build`（在 frontend/）。

## 功能组清单

### 组 1：时间尺度统一 + 夜间作息（进行中）
- needs.py HOUR_TICKS → 按 clock.tick_duration 推导（3600/tick_duration）；
- interaction.py EATING_TICKS_PER_MEAL=6 → EATING_SECONDS_PER_MEAL=1800 推导；
- cli main.py simulate/demo/run3 硬编码 Clock(tick_duration=1.0) → 加 --tick-duration 默认 300；
- run3 --plan-every（tick）→ --plan-every-seconds（默认 86400）换算；
- 夜间作息 22-6「不饿即回」→ 23:00-05:00 强制回家入睡、06:00 醒；night_rhythm 默认 False 不变。
- 测试：时间等价性（300 vs 1.0）、吃饭时长等价、夜间强制、CLI 冒烟；全量回归。

### 组 2：位置持久化 + 真实内容契约测试
- MemoryStore.save 加 position{x,y}；restore 恢复并在 cmd_serve 里 clamp 到世界边界后
  world.move_entity；cmd_serve 退出时把 x/y 写回 content（town.json，原子写、保留其他字段）。
- 契约测试：用真实 data/map.json + data/town.json 断言
  agent home/workplace ∈ buildings（或空）、位置在世界边界内、两文件世界尺寸一致、
  建筑互不重叠等不变式。

### 组 3：Phase5 最小接线 + /summary 分页 + 反思证据指针
- runtime 实例化 TriggerScheduler（engine/triggers/triggers.py）+ GET /metrics 端点
  （engine/metrics/metrics.py）+ 注入台 optimizer 按钮（前端 InjectionConsole）；
- /summary 支持 ?agent=&limit= 分页；
- 反思证据指针：reflect prompt 明确 0-based 索引或解析时归一化（防指针失效）。
- 测试：trigger 事件真实出现、/metrics 返回四项指标、分页契约。

### 组 4：AI 化身真实化
- kind=ai 复用 _player_speak/_player_move 投递：落世界实体（ai:<id>）+ 注入 NPC heard；
- 前端补 ai.* 渲染与事件日志条目；或从 UI 隐藏入口（二选一，评审确认）。

### 组 5：idle 停世界（省 DeepSeek 钱）
- SSE 连接刷新 runtime.last_viewed；300s 无观众跳过 phase3（只推进时钟/不调 LLM）。

### 组 6：前端杂项 F-5~F-12 + 碰撞
- F-5 EventLog 补 player.*/ai.* 类型；F-6 destroy/init 竞态（disposed 时 app 引用丢失）；
- F-7 服务端重启 seq 归零 → 检测大回退复位 lastSeq；F-9 编辑已保存提示在卸载后 flash（改为父组件持有）；
- F-10 高级模式 move 空坐标校验（NaN/空串拒绝）；F-11 观察面板随 /state 周期刷新；
- F-12 WORLD 硬编码 → 从 /map 或 /state 动态取世界尺寸；
- 碰撞：低配——移动前目标格占用检查（同格不重叠）。

### 组 7（终局）：游玩 agent 全功能体验
- 游玩 agent 读本计划 + README + 事件日志，用 /state /summary /command /input 协议
  体验全部功能（生活节律/对话状态机/扮演角色/注入台/观察面板/地图渲染）→ 产出改进意见
  → 开发/评审按意见迭代 → 四方确认完成。

## 四方确认标准
- 主 agent：所有功能组评审 PASS、全量测试绿、无已知幽灵功能。
- 开发 agent：交付说明齐备、无未修问题。
- 评审 agent：最终评审报告 verdict=PASS（逐组）。
- 游玩 agent：体验报告无 BLOCKER/MAJOR 未闭环项，整体「优美、可玩、完整、流程连贯」。
