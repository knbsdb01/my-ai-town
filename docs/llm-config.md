# LLM 配置与外部体验者记录

> 本文件记录开发所需的 LLM 后端与外部 AI 体验者信息，供 Phase 1+ 使用。
> API Key 不写入本文档，统一从环境变量 / `.env` 读取。

## LLM 后端：DeepSeek

- 协议：OpenAI 兼容（`/chat/completions`、`/embeddings`）
- 参考文档：<https://api-docs.deepseek.com/zh-cn/>
- Base URL：`https://api.deepseek.com`
- 模型：`deepseek-v4-flash`（**非思考模式**）
- 鉴权：`Authorization: Bearer <DEEPSEEK_API_KEY>`
- API Key：存放于 `.env`（`DEEPSEEK_API_KEY`），不入库

### 调用要点

- 使用 OpenAI 兼容协议，`model = "deepseek-v4-flash"`。
- **非思考模式**：请求体必须带 `"thinking": {"type": "disabled"}` 才会关闭思考（实测：不带该参数或 `enable_thinking:false` 均会产生 reasoning_tokens；`thinking:false` 会 400）。开启后 `usage.completion_tokens_details.reasoning_tokens` 消失、token 大减。
- embedding 模型与维度在 Phase 1 接 LLM 时确认（当前 Phase 0 不涉及）。

### 环境变量

| 变量 | 值 |
|---|---|
| `DEEPSEEK_API_KEY` | 见 `.env` |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` |
| `DEEPSEEK_MODEL` | `deepseek-v4-flash` |

## 外部 AI 体验者：AI小镇游者

- 身份：一个可被「召唤」进入世界游玩的角色（对应 Q12/Q17 的外部 AI 体验者）。
- 用途：Phase 4/5 时召唤它读日志 + 以神/NPC 身份进世界体验，产出 `playtester.report`。
- 约定：**每次游玩前清空该 agent 的上下文**，避免上下文污染导致行为失真（对应 Q19 的干净体验）。
