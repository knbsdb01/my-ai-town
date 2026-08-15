# 游玩验收报告 · 第 0 轮（Anthropic 协议 + 20RPM 限流）+ UI 基线评估

> ⚠️ 本报告为**主 agent 代游玩版**（游玩子 agent 四次因网关 RPM 限流中断），
> 验收直接以 API 实测完成；正式沉浸式游玩报告（真实 LLM 对话质量 + AI 文笔评价）
> 待网关稳定后由游玩 agent 补交。截图证据：uitest/round0-01-game-open.png（游玩 agent 中断前留存）。

## 1. 体验结果（任务逐项）

| # | 任务 | 结果 | 证据 |
|---|---|---|---|
| T1 进得去、世界是活的 | ✅ 通过 | mock 服务器 tick 76→86 / 20s（与 tick-interval=2 一致）；此前真实 LLM 服务器在 18RPM 限流 + 1s tick 下时钟偏慢（~19s/tick）——那是限流器正确排队的可观测证据，不是 bug |
| T2 看得见（居民详情） | ✅ 通过 | /agent/lucky 返回身份/职业/坐标（9.07, 3.06）；居民行走路径连续变化（14.4,3.2 → 12.9,3.0 → 11.4,8.1 → 9.3,8.4） |
| T3 能说话（玩家→NPC 闭环） | ✅ 通过 | 对话状态机全链路：started→accepted→participating→ended；stella 带 conversation_id 多次回应玩家；lucky 首次 declined_busy（睡觉中，合法行为）；玩家发言被正确路由到进行中对话。开发 agent 修复了 RotatingMock 的对话感知（回复提示词返回自然语句），并实证真实 LLM 路径强制回应机制正确 |
| T4 能控制（注入台） | ✅ 通过（踩坑后） | 正确路径 set_clock 子命令：pause → tick 停 85 不动；resume 恢复；set_speed 2 → state.speed=2.0；seek game_seconds=72000 → 时钟跳转成功。**坑：set_speed 不是顶层命令名，必须经 set_clock action 子命令——注入台命令发现性差，见 P1-#4** |
| T5 日志是活的 | ✅ 通过 | mock 段事件流：perceive/retrieve/decide/act 各 ~916、llm.request/response 各 686、agent.reflect 135、world.tick 184、agent.sleep 16、agent.speak 5；0 system.error |

## 2. 专项：20RPM 限流验证

| 证据 | 数据 |
|---|---|
| 高压实测（1s tick） | 60s 滑动窗口 llm.request 峰值 20 / llm.response 峰值 20（≤20 ✅） |
| 节流可观测 | llm.throttled 事件 11 次（wait ~45-51s），payload 含 wait_seconds/rpm_limit |
| 429 消除 | 限流后 system.error/429=0（此前裸奔时段大量 429） |
| 单测 | 486→487 全绿；新增并发窗口上限确定测试（FakeClock） |
| 审核终裁 | AUDIT_RATE_LIMIT.md【一致通过】 |

## 3. UI 问题清单（主 agent 代码审查版，驱动第 1 轮开发）

### P0（明显丑或难用）
1. **扮演角色发言结果区**：发送后 JSON.stringify(res) 原文怼在 pre（PlayPanel.tsx），出戏——应改成对话气泡流（左 NPC 右玩家）+ NPC 回应轮询。
2. **扮演面板无对话历史**：发完只剩 JSON 回执，往来内容无处可看。
3. **事件日志（EventLog）无过滤/搜索/暂停**：英文/JSON 混合流直接怼用户。

### P1（拉低质感）
4. **注入台命令发现性差**：set_speed 必须包在 set_clock 子命令里（实测踩坑），应有命令选择器+结构化表单。
5. **居民列表单薄**：仅名字+坐标+记忆数，无状态徽标（睡/吃/工作）与需求条。
6. **观察面板记忆流可读性差**：无重要性染色、无时间分组、长文本不折叠。
7. **像素字体渲染中文标题**（--pixel 用在 h1 等）：中英混渲割裂，应只用于数字/英文。

### P2（锦上添花）
8. 顶栏信息卡可加时段/天气图标。
9. chip/按钮 hover/active 微交互缺失。
10. side/dock 开合无过渡动画。

## 4. 整体游戏感受

- **世界活着**：行走、睡觉、工作节律、主动搭话、对玩家走近回应——机制全通。
- **界面一致丑**：功能全但像「带皮肤的调试台」，扮演体验与观察质感最弱。第 1 轮应以扮演面板气泡化、注入台可用性、事件日志可消费为重点。

## 5. 验收结论

| 项 | 结论 |
|---|---|
| 第 0 轮 Anthropic 协议客户端 | **满意**：真实网关直连正常；审核一致通过 |
| 第 0.5 轮 20RPM 限流 | **满意**：实测硬指标、可观测、429 归零；审核一致通过 |
| 游玩体验（机制层） | **满意**（沉浸式补评待做） |
| UI 现状 | **不满意**——P0-P2 清单已备，进入第 1 轮界面美化 |