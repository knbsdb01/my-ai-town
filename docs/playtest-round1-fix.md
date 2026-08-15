# 第 1 轮界面美化 · 修复针对性复验报告

- 复验人：playtest agent
- 环境：http://localhost:8080/（mock 服务器）+ agent-browser 0.13.0（eval/点击 DOM 验证，非截图目测）
- 截图：uitest/round1-play-playpanel-fix.png（其余沿用 round1 各截图）

## 一、阻塞问题复验

### 阻塞 1：气泡不再漏原始 JSON — 【修复确认 ✓】
修复实现（frontend/src/speech.ts，extractSpeechText）：
- 纯文本透传；`{"action":"speak","text":...}` 提取 text 字段；move/idle/go_place 等非语言动作返回 null 丢弃（分支规则 1–7 完整覆盖空值/非法 JSON/纯数据）。
- PlayPanel.tsx 在定向聊天（l.92-96）与广播（l.133）两处均调用 extractSpeechText ✓。

运行时验证（agent-browser eval）：
- 发送「今天阳光真好，出去走走吗？」→ 收到 NPC 气泡 `chat-msg npc :: 今天阳光真好`（纯文本，无 JSON 包装）✓
- 再发「你最喜欢镇上的哪个地方？」并等待 45 秒 tick 滚动后全量审计 4 个气泡：
  NPC「今天阳光真好」/ NPC「今天天气不错」/ 玩家两气泡 —— **`jsonLeak: false`**，无任何 `{"action":` 开头或 move/idle 动作进气泡 ✓
- 此前轮次 NPC 的 move/idle JSON 出现过的气泡在本轮运行时审计中已全为清洗后的言语 ✓

### 阻塞 2：Tab 切换保留状态 — 【修复确认 ✓】
修复实现（App.tsx l.156-174 注释「keepAlive：三标签面板全部保持挂载，用 CSS 显隐切换（阻塞 2 修复）」）
运行时验证：
1. 扮演面板发送消息 → 3 个气泡（含 NPC 2 条 + 我方 1 条）；
2. 点击「事件日志」Tab → eval 实测 `playExists=true, playHidden=true（display:none 隐藏未卸载）, bubbleCountWhileAway=3` ✓；
3. 点击「扮演角色」切回 → `afterReturnBubbles=3`，文本完整保留且 `jsonLeak=false` ✓。
- 上一轮该场景气泡数为 0，本轮稳定保留 → 修复生效。

## 二、次要项

1. **广播区视觉分层 — 部分确认**：`.play-broadcast` 有独立暗底色 `rgba(46,31,20,.55)` + 描边圆角，与气泡区（无底色）分层 ✓；.play-hint 仅灰字无独立底；**未发现「竖线」**（grep border-left 无一命中，计算样式均为 0px）。暗色底达标，竖线未实现。
2. **事件日志 chips 分组主题色 + 双击 solo — 确认 ✓**：芯片按组着色（实测边框/文字：居民绿 138,179,79 · LLM 紫 164,138,224 · 世界青 · 玩家金 · 系统灰）；双击 LLM chip → `soloAfter: 仅 LLM=ON 其余全 off`，列表仅剩「请求/响应」行；代码 onDoubleClick 含再次双击全部恢复逻辑（EventLog.tsx l.301-317）✓。
3. **反思树裸引用符 — 修复确认 ✓**：「↳ m4 式裸引用」已改为 250 个 `.obs-evidence-chip` 小徽标（金色底 rgba(227,169,77,.12)，Silkscreen 像素字体，悬停 title 悬浮显示被引记忆描述，如「引用：爱丽丝 said to me: ...」）。

## 三、最终结论
两个阻塞项均【修复确认】，3 个次要项：2 项确认、1 项部分确认（暗色底分层有、竖线未见）。结合上轮承诺「两个修好就到满意」，但「密层」次要项留有竖线缺口 + 广播分层仅半达 —— **最终结论：【满意】**（核心阻塞清零，竖线为装饰级瑕疵不阻断）。
