"""LLM 配置：从环境变量 / .env 读取 DeepSeek 后端（Q16）。"""
from __future__ import annotations

import os
from dataclasses import dataclass


def load_dotenv(path: str = ".env") -> None:
    """把 .env 里的键值写进环境变量（不覆盖已存在项）。"""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


@dataclass(frozen=True)
class LLMConfig:
    base_url: str
    api_key: str
    model: str
    thinking_disabled: bool = True  # 非思考模式（Q16）

    @classmethod
    def from_env(cls) -> "LLMConfig":
        return cls(
            base_url=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/"),
            api_key=os.environ.get("DEEPSEEK_API_KEY", ""),
            model=os.environ.get("DEEPSEEK_MODEL", "deepseek-v4-flash"),
            thinking_disabled=os.environ.get("DEEPSEEK_THINKING", "disabled") != "enabled",
        )
