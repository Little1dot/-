"""Context-aware query rewriting."""

from __future__ import annotations

from langchain_core.prompts import PromptTemplate

from agent.rewrite.prompt.rewrite_prompt import get_rewrite_prompt
from model.factory import get_chat_model
from utils.logger_handle import logger

_FOLLOW_UP_MARKERS = (
    "它",
    "这个",
    "那个",
    "这台",
    "那台",
    "还是",
    "继续",
    "再",
    "上面",
    "上述",
    "之前",
    "刚才",
    "刚刚",
    "同样",
    "也不行",
)


class QueryRewriter:
    def __init__(self) -> None:
        self.rewrite_prompt = PromptTemplate.from_template(get_rewrite_prompt())

    async def async_rewrite(
        self,
        query: str,
        recent_history: list[dict],
        memory_snapshot: str = "",
    ) -> str:
        if not recent_history and not memory_snapshot:
            return query
        if not self._needs_rewrite(query):
            return query

        history_text = (
            "\n".join(f"{msg.get('role', 'unknown')}: {msg.get('content', '')}" for msg in recent_history)
            if recent_history
            else "无"
        )

        try:
            result = await get_chat_model().ainvoke(
                self.rewrite_prompt.format(
                    memory_snapshot=memory_snapshot or "无",
                    recent_history=history_text,
                    query=query,
                )
            )
            rewritten = result.content.strip()
            logger.info(f"[QueryRewriter] {query!r} -> {rewritten!r}")
            return rewritten or query
        except Exception as exc:
            logger.error(f"[QueryRewriter] rewrite failed, fallback to original query: {exc}")
            return query

    @staticmethod
    def _needs_rewrite(query: str) -> bool:
        stripped = (query or "").strip()
        if not stripped:
            return False
        if any(marker in stripped for marker in _FOLLOW_UP_MARKERS):
            return True
        return len(stripped) <= 12
