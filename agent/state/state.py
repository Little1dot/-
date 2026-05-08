"""Shared LangGraph state schema."""

from __future__ import annotations

from typing import Annotated, Any, TypedDict


def messages_reducer(existing: list, update: list) -> list:
    if update and isinstance(update[0], dict) and update[0].get("__op__") == "replace":
        return list(update[1:])
    return existing + update


class _AgentStateRequired(TypedDict):
    query: str
    user_id: int
    session_id: str
    thread_id: str


class AgentState(_AgentStateRequired, total=False):
    messages: Annotated[list, messages_reducer]
    rewritten_query: str
    intent: str
    final_response: str
    is_report: bool
    structured_memory: dict[str, Any]
    latest_turn_id: str
    archive_persisted: bool
