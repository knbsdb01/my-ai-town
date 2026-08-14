"""Agent 人格前缀（persona prompt）构建：名字 + 背景 + 语言指令 + 称呼约束。"""
from __future__ import annotations

_LANG_INSTRUCTION = {
    "zh": (
        "你的母语是中文。与玩家对话时，必须使用玩家正在使用的语言回复："
        "若玩家说英语，你必须用英语回复；若玩家说中文，你必须用中文回复。"
        "行动 JSON 的 text 字段用与玩家一致的语言书写。"
        "称呼其他居民时用他们的中文名字（如拉奇、鲍勃、斯特拉、爱丽丝、皮特），禁止使用英文代号。"
    ),
    "en": (
        "Your native language is English. When talking with the player, you MUST reply in the language "
        "the player is currently using: if the player speaks Chinese, you must reply in Chinese; "
        "if the player speaks English, reply in English. "
        "Write the text field of action JSON in the same language as the player. "
        "Address other residents by their names; never use raw agent IDs."
    ),
}


def language_instruction(language: str) -> str:
    """返回语言指令文本；未知语言回退英文指令。"""
    return _LANG_INSTRUCTION.get(language, _LANG_INSTRUCTION["en"])


def build_persona_prompt(agent) -> str:
    """拼 persona 前缀：名字 + 身份 + 语言指令。zh 用中文模板，其余用英文模板。"""
    if getattr(agent, "language", "zh") == "zh":
        return f"你是{agent.name}。{agent.identity}。{language_instruction('zh')}"
    return f"You are {agent.name}. {agent.identity}. {language_instruction(agent.language)}"
