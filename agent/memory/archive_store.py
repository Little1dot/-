"""Long-term conversation archive storage.

This module implements Phase 1 of the memory architecture:
persisting complete conversation turns before short-term state trimming.
All read queries require ``user_id`` to prevent cross-user leakage.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from utils.logger_handle import logger


class ConversationArchiveStore:
    """MySQL-backed archive for original conversation turns and messages."""

    def __init__(self, mysql_pool) -> None:
        self.pool = mysql_pool

    @staticmethod
    def _require_user_id(user_id: int) -> int:
        if user_id is None:
            raise ValueError("user_id is required for conversation archive access")
        user_id_int = int(user_id)
        if user_id_int <= 0:
            raise ValueError("user_id must be a positive integer")
        return user_id_int

    @staticmethod
    def _new_turn_id() -> str:
        return f"turn_{uuid.uuid4().hex}"

    async def save_turn(
        self,
        user_id: int,
        session_id: str,
        thread_id: str,
        query: str,
        answer: str,
        intent: str = "",
        meta: dict[str, Any] | None = None,
    ) -> str:
        """Persist one complete user/assistant turn and return its turn_id."""

        user_id = self._require_user_id(user_id)
        if not session_id:
            raise ValueError("session_id is required for conversation archive access")
        if not thread_id:
            raise ValueError("thread_id is required for conversation archive access")

        turn_id = self._new_turn_id()
        meta_json = json.dumps(meta or {}, ensure_ascii=False)

        async with self.pool.acquire() as conn:
            async with conn.cursor() as cur:
                try:
                    await cur.execute(
                        """
                        INSERT INTO conversation_turns
                            (turn_id, user_id, session_id, thread_id, intent, query, answer, meta)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            turn_id,
                            user_id,
                            session_id,
                            thread_id,
                            intent or "",
                            query or "",
                            answer or "",
                            meta_json,
                        ),
                    )
                    await cur.executemany(
                        """
                        INSERT INTO conversation_messages
                            (turn_id, user_id, session_id, role, content, meta)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        [
                            (turn_id, user_id, session_id, "user", query or "", meta_json),
                            (turn_id, user_id, session_id, "assistant", answer or "", meta_json),
                        ],
                    )
                    await conn.commit()
                    logger.info(f"[ConversationArchiveStore] archived turn={turn_id}")
                    return turn_id
                except Exception:
                    await conn.rollback()
                    logger.exception("[ConversationArchiveStore] save_turn failed")
                    raise

    async def get_turns(
        self,
        user_id: int,
        session_id: str | None = None,
        turn_ids: list[str] | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Read archived turns with mandatory user isolation."""

        user_id = self._require_user_id(user_id)
        limit = max(1, min(int(limit or 20), 100))

        where = ["user_id = %s"]
        params: list[Any] = [user_id]
        if session_id:
            where.append("session_id = %s")
            params.append(session_id)
        if turn_ids:
            placeholders = ", ".join(["%s"] * len(turn_ids))
            where.append(f"turn_id IN ({placeholders})")
            params.extend(turn_ids)

        sql = f"""
            SELECT turn_id, user_id, session_id, thread_id, intent, query, answer,
                   vector_indexed, created_at, archived_at, meta
            FROM conversation_turns
            WHERE {" AND ".join(where)}
            ORDER BY created_at DESC
            LIMIT %s
        """
        params.append(limit)

        async with self.pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute(sql, tuple(params))
                rows = await cur.fetchall()

        return [
            {
                "turn_id": row[0],
                "user_id": row[1],
                "session_id": row[2],
                "thread_id": row[3],
                "intent": row[4] or "",
                "query": row[5] or "",
                "answer": row[6] or "",
                "vector_indexed": bool(row[7]),
                "created_at": str(row[8]),
                "archived_at": str(row[9]),
                "meta": row[10],
            }
            for row in rows
        ]

    async def get_recent_unindexed_turns(self, user_id: int, limit: int = 100) -> list[dict[str, Any]]:
        """Read unindexed turns for one user. Phase 2 rebuild jobs can call this per user."""

        user_id = self._require_user_id(user_id)
        limit = max(1, min(int(limit or 100), 500))
        async with self.pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT turn_id, user_id, session_id, thread_id, intent, query, answer, created_at
                    FROM conversation_turns
                    WHERE user_id = %s AND vector_indexed = 0
                    ORDER BY created_at ASC
                    LIMIT %s
                    """,
                    (user_id, limit),
                )
                rows = await cur.fetchall()

        return [
            {
                "turn_id": row[0],
                "user_id": row[1],
                "session_id": row[2],
                "thread_id": row[3],
                "intent": row[4] or "",
                "query": row[5] or "",
                "answer": row[6] or "",
                "created_at": str(row[7]),
            }
            for row in rows
        ]

    async def mark_vector_indexed(self, user_id: int, turn_ids: list[str]) -> None:
        """Mark archived turns as indexed. Requires user_id for isolation."""

        user_id = self._require_user_id(user_id)
        if not turn_ids:
            return
        placeholders = ", ".join(["%s"] * len(turn_ids))
        params: list[Any] = [user_id, *turn_ids]

        async with self.pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    f"""
                    UPDATE conversation_turns
                    SET vector_indexed = 1
                    WHERE user_id = %s AND turn_id IN ({placeholders})
                    """,
                    tuple(params),
                )
                await conn.commit()
