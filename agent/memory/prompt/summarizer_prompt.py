"""Prompt for incremental structured-memory updates."""


def get_summary_prompt() -> str:
    return (
        "你是一个对话记忆整理助手。请把【已有结构化记忆】和【新增对话】合并，"
        "输出一个 JSON 对象，不要输出任何额外解释。\n\n"
        "JSON 必须严格包含这些字段：\n"
        "{\n"
        '  "user_profile": "字符串",\n'
        '  "device_info": {\n'
        '    "model": "字符串",\n'
        '    "serial_number": "字符串",\n'
        '    "location": "字符串",\n'
        '    "other": "字符串"\n'
        "  },\n"
        '  "current_issue": "字符串",\n'
        '  "attempted_steps": ["字符串"],\n'
        '  "confirmed_facts": ["字符串"],\n'
        '  "pending_questions": ["字符串"],\n'
        '  "resolution_status": "ongoing | resolved | blocked",\n'
        '  "last_intent": "字符串"\n'
        "}\n\n"
        "要求：\n"
        "1. 只保留高价值、稳定、可复用的信息。\n"
        "2. 列表字段去重，单项尽量简短。\n"
        "3. 没有新信息时保留旧值；不确定就不要编造。\n"
        "4. 如果新增对话里明确体现了最近意图，可更新 last_intent。\n\n"
        "【已有结构化记忆】\n{old_memory}\n\n"
        "【最近识别意图】\n{intent}\n\n"
        "【新增对话】\n{popped_messages}\n"
    )
