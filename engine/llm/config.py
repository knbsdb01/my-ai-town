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
    protocol: str = "openai"  # "openai" 或 "anthropic"
    rpm_limit: int = 20  # 每分钟最大请求数（0 或负数 = 不限流，使用网关总配额）

    @classmethod
    def from_env(cls) -> "LLMConfig":
        protocol = os.environ.get("LLM_PROTOCOL", "openai")
        if protocol not in ("openai", "anthropic"):
            raise ValueError(f"LLM_PROTOCOL 必须为 openai 或 anthropic，当前值: {protocol!r}")
        raw_rpm = os.environ.get("LLM_RPM_LIMIT", "20")
        try:
            rpm_limit = int(raw_rpm)
        except ValueError as e:
            raise ValueError(
                f"LLM_RPM_LIMIT 必须为正整数（0 或负数表示不限流），当前值: {raw_rpm!r}"
            ) from e
        if protocol == "anthropic":
            return cls(
                base_url=os.environ.get("ANTHROPIC_BASE_URL", "http://127.0.0.1:8899").rstrip("/"),
                api_key=os.environ.get("ANTHROPIC_API_KEY", "anything"),
                model=os.environ.get("ANTHROPIC_MODEL", "antchat/DeepSeek-V4-Flash-0731"),
                thinking_disabled=True,
                protocol="anthropic",
                rpm_limit=rpm_limit,
            )
        return cls(
            base_url=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/"),
            api_key=os.environ.get("DEEPSEEK_API_KEY", ""),
            model=os.environ.get("DEEPSEEK_MODEL", "deepseek-v4-flash"),
            thinking_disabled=os.environ.get("DEEPSEEK_THINKING", "disabled") != "enabled",
            protocol="openai",
            rpm_limit=rpm_limit,
        )
