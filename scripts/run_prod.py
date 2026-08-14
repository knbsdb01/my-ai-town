"""生产运行入口：真实 LLM + 内容文件 + 静态托管，带进程守护与日志轮转（R10）。

- 读 .env（DEEPSEEK_API_KEY 等），用真实 DeepSeek LLM 启动 town serve。
- 复用 engine.cli.cmd_serve 的组装逻辑：TownRuntime + 线程化 HTTP + SSE + 静态托管。
- 外层 while True 守护：serve 主循环抛异常时打印 + sleep 后自动重启（崩溃自愈）。
- 启动时若事件文件超过阈值行数，用 engine.core.snapshot.compact_events 归档旧事件。

用法（仓库根目录）：
    .venv/Scripts/python.exe scripts/run_prod.py
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import traceback
from types import SimpleNamespace

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

DEFAULT_EVENTS = "data/events.jsonl"
DEFAULT_ARCHIVE = "data/archive/events.jsonl.gz"
DEFAULT_ROTATE_THRESHOLD = 50000
RETRY_SLEEP_SECONDS = 2.0


def rotate_if_needed(events_path: str, archive_path: str, threshold: int) -> None:
    """事件文件超过阈值行数时，把最旧的 N - threshold 条事件归档到 gzip。

    compact_events 按 tick 切分：取保留窗口首条的 tick 作为 up_to_tick，
    所有 tick <= 该值的事件被归档（边界同 tick 可能连带归档，属可接受的近似）。
    """
    if not os.path.exists(events_path):
        return
    from engine.core.replay import iter_events
    from engine.core.snapshot import compact_events

    events = list(iter_events(events_path))
    total = len(events)
    if total <= threshold:
        return

    keep = events[total - threshold:]
    up_to_tick = keep[0].tick
    archived, remaining = compact_events(events_path, up_to_tick, archive_path)
    print(f"[run_prod] 日志轮转：归档 {archived} 条旧事件 -> {archive_path}；"
          f"剩余 {remaining} 条", file=sys.stderr)


def build_serve_args(args: argparse.Namespace) -> SimpleNamespace:
    """拼装 cmd_serve 需要的参数（等价于 `town serve ...`，生产默认真实 LLM）。"""
    return SimpleNamespace(
        mock=False,  # 生产强制真实 DeepSeek，不允许 mock
        events=args.events,
        content=args.content,
        map=args.map,
        agents=args.agents,
        tick_interval=args.tick_interval,
        tick_duration=args.tick_duration,
        host=args.host,
        port=args.port,
        static_dir=args.static_dir,
        memories_dir=getattr(args, "memories_dir", None) or os.environ.get("TOWN_MEMORIES_DIR", "data/memories"),
    )


def run_forever(serve_args: SimpleNamespace) -> int:
    """进程守护：serve 主循环崩溃自动重启，Ctrl+C 由 cmd_serve 捕获后正常返回。"""
    from engine.cli.main import cmd_serve

    while True:
        try:
            return cmd_serve(serve_args)
        except KeyboardInterrupt:
            print("[run_prod] 收到中断，退出", file=sys.stderr)
            return 0
        except Exception as e:  # noqa: BLE001 - 生产入口必须兜底所有异常并重启
            print(f"[run_prod] 服务异常退出：{e!r}", file=sys.stderr)
            traceback.print_exc()
            print(f"[run_prod] {RETRY_SLEEP_SECONDS}s 后自动重启...", file=sys.stderr)
            time.sleep(RETRY_SLEEP_SECONDS)


def main(argv: list[str] | None = None) -> int:
    os.chdir(REPO_ROOT)  # 保证 .env / data/ / frontend/dist 相对路径一致

    parser = argparse.ArgumentParser(
        prog="run_prod", description="生产服务入口（真实 LLM + 静态托管 + 守护/轮转）"
    )
    parser.add_argument("--host", default=os.environ.get("TOWN_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("TOWN_PORT", "8080")))
    parser.add_argument("--agents", type=int, default=int(os.environ.get("TOWN_AGENTS", "5")))
    parser.add_argument("--content", default="data/town.json")
    parser.add_argument("--map", default="data/map.json",
                        help="地图布景内容 JSON（纯展示层，缺失回退空地图）")
    parser.add_argument("--events", default=DEFAULT_EVENTS)
    parser.add_argument("--static-dir", default="frontend/dist")
    parser.add_argument("--tick-interval", type=float, default=1.0)
    parser.add_argument("--tick-duration", type=float,
                        default=float(os.environ.get("TOWN_TICK_DURATION", "300.0")),
                        help="每 tick 推进的游戏秒数（默认 300，即一天 ≈ 288 tick）")
    parser.add_argument("--rotate-threshold", type=int, default=DEFAULT_ROTATE_THRESHOLD)
    parser.add_argument("--memories-dir", default=os.environ.get("TOWN_MEMORIES_DIR", "data/memories"),
                        help="每角色记忆/对话文件目录（传空串禁用持久化）")
    args = parser.parse_args(argv)

    # 读 .env → 环境变量（不覆盖已存在项）
    from engine.llm.config import LLMConfig, load_dotenv
    load_dotenv()

    # 生产模式：缺失真实 LLM 密钥直接退出（不进入守护循环，避免空转）
    cfg = LLMConfig.from_env()
    if not cfg.api_key:
        print("error: DEEPSEEK_API_KEY 未设置（请在 .env 或环境变量中配置）", file=sys.stderr)
        return 1

    rotate_if_needed(args.events, DEFAULT_ARCHIVE, args.rotate_threshold)

    return run_forever(build_serve_args(args))


if __name__ == "__main__":
    raise SystemExit(main())
