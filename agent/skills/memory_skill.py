"""Runtime-bound long-term memory tools exposed as a Skill."""

from __future__ import annotations

import json
from typing import Any, List, Optional

from langchain_core.tools import tool


MEMORY_TOOL_USAGE_INSTRUCTION = (
    "你可以使用长期记忆工具检索用户历史对话和结构化快照。\n"
    "仅当用户的问题依赖历史、跨会话信息、曾经提到的设备/故障/偏好时才调用记忆工具。\n"
    "不要臆造历史；如果检索不到，请明确说明未找到相关历史。"
)


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


class MemorySkill:
    """Build LangChain long-term memory tools bound to one user/session context."""

    name = "memory_skill"

    def __init__(self, user_id: int, session_id: str, retrieval_service) -> None:
        if user_id is None or int(user_id) <= 0:
            raise ValueError("user_id is required for long-term memory tools")
        if not session_id:
            raise ValueError("session_id is required for long-term memory tools")
        self.user_id = int(user_id)
        self.session_id = session_id
        self.retrieval_service = retrieval_service

    def build_tools(self) -> list:
        """Return runtime-bound LangChain tools provided by this skill."""
        user_id = self.user_id
        session_id = self.session_id
        retrieval_service = self.retrieval_service

        @tool(
            description=(
                "按语义检索当前用户的历史对话片段。"
                "scope 只能是 current_session 或 all_sessions，默认 current_session。"
                "仅在问题依赖历史、上次、之前、某个设备或跨会话信息时调用。"
            )
        )
        async def search_conversation_memory(
            query: str,
            scope: str = "current_session",
            top_k: int = 5,
        ) -> str:
            result = await retrieval_service.search_conversation_memory(
                user_id=user_id,
                session_id=session_id,
                query=query,
                scope=scope,
                top_k=top_k,
            )
            return _json(result)

        @tool(
            description=(
                "根据 turn_ids 或 session_id 读取当前用户的原始历史对话。"
                "如果已通过 search_conversation_memory 找到 turn_id，可调用本工具回溯原文。"
            )
        )
        async def get_conversation_turns(
            turn_ids: Optional[List[str]] = None,
            session_id: Optional[str] = None,
            limit: int = 10,
        ) -> str:
            result = await retrieval_service.get_conversation_turns(
                user_id=user_id,
                session_id=session_id or None,
                turn_ids=turn_ids or None,
                limit=limit,
            )
            return _json(result)

        @tool(
            description=(
                "读取当前用户最新的结构化长期记忆快照。"
                "scope 可为 session 或 user；快照功能未生成数据时可能返回空快照。"
            )
        )
        async def get_memory_snapshot(
            scope: str = "session",
            session_id: Optional[str] = None,
        ) -> str:
            result = await retrieval_service.get_memory_snapshot(
                user_id=user_id,
                scope=scope,
                session_id=session_id or self.session_id,
            )
            return _json(result)

        @tool(
            description=(
                "列出当前用户最近的历史 session。"
                "当用户询问上次、之前、历史会话但没有明确 session_id 时可先调用。"
            )
        )
        async def list_user_sessions(limit: int = 10) -> str:
            result = await retrieval_service.list_user_sessions(user_id=user_id, limit=limit)
            return _json(result)

        return [
            search_conversation_memory,
            get_conversation_turns,
            get_memory_snapshot,
            list_user_sessions,
        ]


class LongMemoryToolFactory(MemorySkill):
    """Backward-compatible alias for the previous memory tool factory name."""

    def build(self) -> list:
        """Compatibility wrapper for legacy callers."""
        return self.build_tools()
