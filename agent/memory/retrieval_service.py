"""Long-term memory retrieval orchestration."""

from __future__ import annotations

from typing import Any

from utils.config_handler import get_agent_setting
from utils.token_counter import estimate_text_tokens


class LongMemoryRetrievalService:
    """Coordinate vector retrieval and archive lookup for memory tools."""

    def __init__(self, archive_store, vector_index, session_service=None, snapshot_store=None) -> None:
        self.archive_store = archive_store
        self.vector_index = vector_index
        self.session_service = session_service
        self.snapshot_store = snapshot_store

    @staticmethod
    def _require_user_id(user_id: int) -> int:
        if user_id is None:
            raise ValueError("user_id is required for long-term memory retrieval")
        user_id_int = int(user_id)
        if user_id_int <= 0:
            raise ValueError("user_id must be a positive integer")
        return user_id_int

    @staticmethod
    def _clip_results(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
        max_tokens = int(get_agent_setting("agent.memory.long_term.max_tool_return_tokens", 1200))
        clipped: list[dict[str, Any]] = []
        used = 0
        for item in results:
            snippet = str(item.get("snippet") or item.get("content") or "")
            tokens = estimate_text_tokens(snippet)
            if clipped and used + tokens > max_tokens:
                break
            if tokens > max_tokens:
                snippet = snippet[: max(200, max_tokens * 2)]
            item = dict(item)
            item["snippet"] = snippet
            item.pop("content", None)
            clipped.append(item)
            used += min(tokens, max_tokens)
        return clipped

    async def search_conversation_memory(
        self,
        user_id: int,
        session_id: str,
        query: str,
        scope: str = "current_session",
        top_k: int | None = None,
    ) -> dict[str, Any]:
        """Semantic search over archived conversation chunks."""

        user_id = self._require_user_id(user_id)
        scope = scope if scope in {"current_session", "all_sessions"} else "current_session"
        top_k = top_k or int(get_agent_setting("agent.memory.long_term.retrieval_top_k", 5))

        hits = await self.vector_index.search(
            user_id=user_id,
            session_id=session_id,
            query=query,
            scope=scope,
            top_k=top_k,
        )
        results = [
            {
                "session_id": hit.get("session_id", ""),
                "turn_id": hit.get("turn_id", ""),
                "created_at_ts": hit.get("created_at_ts", 0),
                "score": hit.get("score", 0.0),
                "snippet": hit.get("content", ""),
            }
            for hit in hits
        ]
        return {"results": self._clip_results(results)}

    async def get_conversation_turns(
        self,
        user_id: int,
        session_id: str | None = None,
        turn_ids: list[str] | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Fetch archived original turns by turn ids or session scope."""

        user_id = self._require_user_id(user_id)
        turns = await self.archive_store.get_turns(
            user_id=user_id,
            session_id=session_id,
            turn_ids=turn_ids,
            limit=limit,
        )
        return {"turns": turns}

    async def get_memory_snapshot(
        self,
        user_id: int,
        scope: str = "session",
        session_id: str | None = None,
    ) -> dict[str, Any]:
        """Return latest memory snapshot without inventing memory."""

        user_id = self._require_user_id(user_id)
        if self.snapshot_store is None:
            return {
                "user_id": user_id,
                "scope": scope,
                "session_id": session_id,
                "snapshot": None,
                "message": "memory_snapshots store is not configured",
            }
        snapshot = await self.snapshot_store.get_latest_snapshot(
            user_id=user_id,
            scope=scope,
            session_id=session_id,
        )
        return {
            "user_id": user_id,
            "scope": scope,
            "session_id": session_id,
            "snapshot": snapshot,
        }

    async def list_user_sessions(self, user_id: int, limit: int = 10) -> dict[str, Any]:
        """List sessions for one user with mandatory user isolation."""

        user_id = self._require_user_id(user_id)
        limit = max(1, min(int(limit or 10), 50))
        if self.session_service is None:
            return {"sessions": []}
        sessions = await self.session_service.get_user_sessions(user_id=user_id, limit=limit)
        return {"sessions": sessions}
