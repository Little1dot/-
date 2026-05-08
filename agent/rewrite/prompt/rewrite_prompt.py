"""Prompt for context-aware query rewriting."""


def get_rewrite_prompt() -> str:
    return (
        "你是一个问题改写助手，负责消解代词、省略和上下文缺失。\n\n"
        "【结构化记忆】\n{memory_snapshot}\n\n"
        "【近期对话】\n{recent_history}\n\n"
        "【当前用户问题】\n{query}\n\n"
        "请根据上下文，把当前问题改写为一句完整、独立、无歧义的问题。\n"
        "要求：\n"
        "1. 只补全明确能从上下文确认的信息。\n"
        "2. 不要编造新事实，不要改变用户原意。\n"
        "3. 如果原问题已经完整清晰，就直接原样输出。\n"
        "4. 直接输出改写后的问题，不要加前缀或解释。"
    )
