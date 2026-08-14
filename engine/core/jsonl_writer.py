"""append-only JSONL 写入器：每行一条，原子追加。"""
from __future__ import annotations

import json
import os
import threading
from typing import Any


class JsonlWriter:
    """append-only JSONL 写入。

    - 每行一个 JSON 对象，utf-8，ensure_ascii=False。
    - 追加模式打开，不覆盖已有内容。
    - write() 序列化后整行写入并 flush（默认保证落盘，符合 Q24 写入端 100% 落盘）。
    """

    def __init__(self, path: str):
        self.path = path
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._file = open(path, "a", encoding="utf-8")
        # 并发写（phase3 决策并发化后多线程 emit）：锁住「整行写入 + flush」，
        # 保证 JSONL 每行原子（不交错半行）、行间不重叠。
        self._lock = threading.Lock()

    def write(self, obj: dict[str, Any]) -> None:
        line = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            self._file.write(line + "\n")
            self._file.flush()

    def flush(self) -> None:
        with self._lock:
            self._file.flush()

    def close(self) -> None:
        with self._lock:
            self._file.close()

    def __enter__(self) -> "JsonlWriter":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
