# scripts

生产运维脚本。

## run_prod.py — 一条命令跑生产服务

生产运行入口：读 `.env` 里的真实 DeepSeek 配置，用 `data/town.json` 内容 +
`frontend/dist` 静态托管启动 `town serve`，并自带进程守护与日志轮转。

### 用法

在仓库根目录执行：

```bash
.venv/Scripts/python.exe scripts/run_prod.py
```

启动后服务在 `http://0.0.0.0:8080`（`TOWN_HOST` / `TOWN_PORT` 可覆盖），
静态资源来自 `frontend/dist`（需先 `pnpm --prefix frontend build` 生成），
事件流写入 `data/events.jsonl`。

### 前置条件

- `.env` 中已配置 `DEEPSEEK_API_KEY`（缺 key 会直接退出，不会空转）。
- `data/town.json` 存在（内容文件，缺省回退内置人设）。
- `frontend/dist` 存在（缺省时纯 API 模式，不托管静态页）。

### 可选参数

```
--host HOST            监听地址（默认 0.0.0.0，可读 TOWN_HOST）
--port PORT            监听端口（默认 8080，可读 TOWN_PORT）
--agents N             agent 数量（默认 5，可读 TOWN_AGENTS）
--content PATH         内容 JSON（默认 data/town.json）
--events PATH          事件文件（默认 data/events.jsonl）
--static-dir PATH      静态资源目录（默认 frontend/dist）
--tick-interval F      tick 间隔秒（默认 1.0）
--rotate-threshold N   事件轮转阈值行数（默认 50000）
```

### 守护与轮转行为

- **进程守护**：外层 `while True` 包住 serve 主循环；任何异常打印堆栈后
  sleep 2s 自动重启（崩溃自愈）。`Ctrl+C` 会被 `cmd_serve` 捕获并正常退出，
  不会进入重启循环。
- **日志轮转**：启动时若 `data/events.jsonl` 行数超过阈值（默认 50000），
  用 `engine.core.snapshot.compact_events` 把最旧的 N - threshold 条事件
  归档到 `data/archive/events.jsonl.gz`（gzip jsonl）。

