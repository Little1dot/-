"""Prompt for context-aware intent routing."""

def get_router_prompt() -> str:
    return (
        "请把用户问题分类到以下三类之一：\n\n"
        "chat：闲聊、问候、感谢、情绪陪伴等非业务对话。\n"
        "rag：产品使用、故障排查、说明书、维修保养等需要查询知识库的问题。\n"
        "task：需要调用工具完成的任务，例如查天气、查数据、生成报告。\n\n"
        "如果当前问题依赖上下文，请结合结构化记忆和近期对话一起判断。\n\n"
        "【结构化记忆】\n{memory_snapshot}\n\n"
        "【近期对话】\n{recent_history}\n\n"
        "【当前问题】\n{query}\n\n"
        "【语义路由候选】\n{fast_intent}\n\n"
        "请直接输出 chat / rag / task，不要输出任何解释。"
    )