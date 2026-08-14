"""线程化 HTTP 服务：把 TownRuntime 暴露为外部 AI 协议 v0（JSON + SSE）。"""
from __future__ import annotations

import json
import mimetypes
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from engine.core.event_types import EventType


def _build_summary(runtime: Any, agent: str | None = None, limit: int | None = None) -> dict[str, Any]:
    """仿照 cli export：事件类型计数 + 最近 actions/decisions/speaks/llm_responses/reports。

    agent 非空时：actions/decisions/speaks/llm_responses 只保留该 agent 的条目（reports 不过滤）；
    limit 为正整数时：每条列表截取最后 limit 条。type_counts/total_events/agents 保持全量统计。
    """
    events = runtime.recent_events()
    actions = [{"tick": e.get("tick"), "agent": e.get("agent_id"),
                "action": e.get("payload", {}).get("action")}
               for e in events if e.get("type") == EventType.AGENT_ACT]
    decisions = [{"tick": e.get("tick"), "agent": e.get("agent_id"),
                  "decision": e.get("payload", {}).get("decision"),
                  "memories_used": e.get("payload", {}).get("memories_used")}
                 for e in events if e.get("type") == EventType.AGENT_DECIDE]
    speaks = [{"tick": e.get("tick"), "agent": e.get("agent_id"),
               "text": e.get("payload", {}).get("text")}
              for e in events if e.get("type") == EventType.AGENT_SPEAK]
    llm_responses = [{"tick": e.get("tick"), "agent": e.get("agent_id"),
                      "content": e.get("payload", {}).get("content"),
                      "total_tokens": e.get("payload", {}).get("total_tokens")}
                     for e in events if e.get("type") == EventType.LLM_RESPONSE]
    reports = [e.get("payload", {}).get("report")
               for e in events if e.get("type") == EventType.PLAYTESTER_REPORT]

    if agent:
        actions = [item for item in actions if item.get("agent") == agent]
        decisions = [item for item in decisions if item.get("agent") == agent]
        speaks = [item for item in speaks if item.get("agent") == agent]
        llm_responses = [item for item in llm_responses if item.get("agent") == agent]
    if limit is not None and limit > 0:
        actions = actions[-limit:]
        decisions = decisions[-limit:]
        speaks = speaks[-limit:]
        llm_responses = llm_responses[-limit:]
        reports = reports[-limit:]

    summary: dict[str, Any] = {
        "total_events": len(events),
        "agents": sorted({e.get("agent_id") for e in events if e.get("agent_id")}),
        "type_counts": {},
        "actions": actions,
        "decisions": decisions,
        "speaks": speaks,
        "llm_responses": llm_responses,
        "reports": reports,
        "agent": agent,
        "limit": limit,
    }
    for e in events:
        summary["type_counts"][e.get("type")] = summary["type_counts"].get(e.get("type"), 0) + 1
    return summary


# 文本类资源补 charset；二进制/图片等保持 mimetypes 原始结果。
_TEXT_MIME_CHARSET = {
    "text/html": "text/html; charset=utf-8",
    "text/css": "text/css; charset=utf-8",
    "text/javascript": "text/javascript; charset=utf-8",
    "application/javascript": "application/javascript; charset=utf-8",
    "application/json": "application/json; charset=utf-8",
    "image/svg+xml": "image/svg+xml; charset=utf-8",
}


def _mime_for(path: str) -> str:
    ctype, _encoding = mimetypes.guess_type(path)
    if not ctype:
        ext = os.path.splitext(path)[1].lower()
        ctype = {
            ".js": "application/javascript",
            ".mjs": "application/javascript",
            ".css": "text/css",
            ".html": "text/html",
            ".json": "application/json",
            ".svg": "image/svg+xml",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".gif": "image/gif",
            ".ico": "image/x-icon",
            ".woff": "font/woff",
            ".woff2": "font/woff2",
        }.get(ext, "application/octet-stream")
    return _TEXT_MIME_CHARSET.get(ctype, ctype)


class TownHTTPHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "TownHTTPServer/0.1"

    @property
    def runtime(self) -> Any:
        return self.server.runtime

    @property
    def static_dir(self) -> str | None:
        return getattr(self.server, "static_dir", None)

    def log_message(self, format: str, *args: Any) -> None:
        pass  # 服务场景静默，避免刷屏

    def _send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send_json(self, obj: Any, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _write_sse(self, text: str) -> None:
        self.wfile.write((text + "\n\n").encode("utf-8"))
        self.wfile.flush()

    def _stream_events(self) -> None:
        self.send_response(200)
        self._send_cors_headers()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        # 有 SSE 连接即视为有观众：进入即刷新（回放前），唤醒可能已 idle 的世界。
        self.runtime.note_viewer()

        # 先回放缓冲中的全部事件
        last_seq = -1
        for ev in self.runtime.recent_events():
            last_seq = ev.get("seq", last_seq)
            self._write_sse("data: " + json.dumps(ev, ensure_ascii=False, default=str))
        # 再持续输出新事件（心跳注释用于探测客户端断连）
        while True:
            # 连接存在即有观众：每次迭代都刷新心跳，与新事件是否流动无关。
            # 否则世界运行时每秒都有 WORLD_TICK 事件，安静分支长期不执行，
            # 活跃观众的 last_viewed 永不刷新而被误判 idle 停服。
            self.runtime.note_viewer()
            new = self.runtime.wait_for_events(last_seq, timeout=1.0)
            for ev in new:
                last_seq = ev.get("seq", last_seq)
                self._write_sse("data: " + json.dumps(ev, ensure_ascii=False, default=str))
            if not new:
                self._write_sse(": ping")

    def _serve_static(self, path: str) -> bool:
        """从 static_dir 读静态文件并写出响应；命中返回 True，否则 False。

        - static_dir 未配置或不存在 → False（纯 API 模式）
        - GET / 与 /index.html → index.html
        - 其余路径按 static_dir 相对路径解析，并防目录穿越
        - 文件不存在 / 非文件 → False
        """
        static_dir = self.static_dir
        if not static_dir or not os.path.isdir(static_dir):
            return False

        root = os.path.abspath(static_dir)
        rel = path.lstrip("/")
        if rel in ("", "index.html"):
            rel = "index.html"

        candidate = os.path.abspath(os.path.join(root, rel))
        if candidate != root and not candidate.startswith(root + os.sep):
            return False  # 目录穿越
        if not os.path.isfile(candidate):
            return False

        try:
            with open(candidate, "rb") as f:
                body = f.read()
        except OSError:
            return False

        self.send_response(200)
        self._send_cors_headers()
        self.send_header("Content-Type", _mime_for(candidate))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        return True

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        try:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            if path == "/state":
                self._send_json(self.runtime.state())
            elif path == "/map":
                self._send_json(self.runtime.map_payload())
            elif path == "/summary":
                agent = (qs.get("agent") or [None])[0]
                limit_raw = (qs.get("limit") or [None])[0]
                limit = int(limit_raw) if limit_raw and limit_raw.isdigit() and int(limit_raw) > 0 else None
                self._send_json(_build_summary(self.runtime, agent=agent, limit=limit))
            elif path == "/metrics":
                self._send_json(self.runtime.metrics_payload())
            elif path == "/events":
                self._stream_events()
            elif path.startswith("/agent/"):
                agent_id = unquote(path[len("/agent/"):]).strip()
                if not agent_id:
                    self._send_json({"error": "missing agent id"}, status=400)
                    return
                try:
                    self._send_json(self.runtime.agent_detail(agent_id))
                except KeyError:
                    self._send_json({"error": f"agent not found: {agent_id}"}, status=404)
            else:
                if not self._serve_static(path):
                    self._send_json({"error": f"not found: {path}"}, status=404)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:
            try:
                self._send_json({"error": str(e)}, status=500)
            except Exception:
                pass

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        # 非法/非对象 JSON 一律按坏请求处理（解析失败归 400）
        try:
            body = self._read_json_body()
            if not isinstance(body, dict):
                raise ValueError("JSON body must be an object")
        except ValueError as e:
            try:
                self._send_json({"ok": False, "error": f"invalid JSON body: {e}"}, status=400)
            except Exception:
                pass
            return

        try:
            if path == "/command":
                self.runtime.submit_command(
                    body.get("name"), body.get("args") or {}, body.get("idempotency_key")
                )
                self._send_json({"ok": True})
            elif path == "/input":
                self.runtime.submit_input(
                    kind=body.get("kind"),
                    source_id=body.get("source_id"),
                    action=body.get("action"),
                    text=body.get("text"),
                    x=body.get("x"),
                    y=body.get("y"),
                    target_id=body.get("target_id"),
                )
                self._send_json({"ok": True})
            else:
                self._send_json({"error": f"not found: {path}"}, status=404)
        except ValueError as e:
            try:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            except Exception:
                pass
        except Exception as e:
            try:
                self._send_json({"error": str(e)}, status=500)
            except Exception:
                pass

    def do_PUT(self) -> None:
        """PUT /agent/<id>：body 为 {"fields": {name/identity/language}, "reset": bool}。

        修改 agent 属性并清空记忆、原子写回 town.json（见 TownRuntime.update_agent）。
        """
        path = self.path.split("?", 1)[0]
        agent_id = ""
        try:
            body = self._read_json_body()
            if not isinstance(body, dict):
                raise ValueError("JSON body must be an object")
            if not path.startswith("/agent/"):
                self._send_json({"error": f"not found: {path}"}, status=404)
                return
            agent_id = unquote(path[len("/agent/"):]).strip()
            if not agent_id:
                self._send_json({"error": "missing agent id"}, status=400)
                return
            detail = self.runtime.update_agent(
                agent_id, fields=body.get("fields"), reset=bool(body.get("reset")),
                clear_memory=bool(body.get("clear_memory", True)))
            self._send_json({"ok": True, "agent": detail})
        except KeyError:
            try:
                self._send_json({"error": f"agent not found: {agent_id}"}, status=404)
            except Exception:
                pass
        except ValueError as e:
            try:
                self._send_json({"ok": False, "error": str(e)}, status=400)
            except Exception:
                pass
        except Exception as e:
            try:
                self._send_json({"error": str(e)}, status=500)
            except Exception:
                pass


class TownHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, server_address: Any, runtime: Any, static_dir: str | None = None) -> None:
        self.runtime = runtime
        self.static_dir = static_dir
        super().__init__(server_address, TownHTTPHandler)

    def handle_error(self, request: Any, client_address: Any) -> None:
        """静默连接中断类错误，避免集成测试收尾时刷屏。

        ThreadingMixIn 在 finish_request 抛异常后调用本方法（BaseServer.handle_error 默认
        打印 traceback）；客户端在请求处理中途断开（SSE 测试收尾 / 浏览器刷新）会在
        handle_one_request 的 rfile.readline 阶段（早于 do_GET）或响应写入阶段抛
        ConnectionAbortedError / ConnectionResetError / BrokenPipeError，这些都是正常收尾
        噪音；其余异常照常打印 traceback 以便排障。
        """
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


def serve(
    runtime: Any,
    host: str = "0.0.0.0",
    port: int = 8080,
    static_dir: str | None = None,
) -> TownHTTPServer:
    """创建（不阻塞）线程化 HTTP 服务；调用方负责 serve_forever()。"""
    return TownHTTPServer((host, port), runtime, static_dir=static_dir)
