"""MySQL store for long-term memory snapshots."""

from __future__ import annotations

import json
import uuid
from typing import Any


class SnapshotStore:
    """Persist and read versioned memory snapshots with mandatory user isolation."""

    def __init__(self, mysql_pool) -> None:
        self.pool = mysql_pool

    @staticmethod
    def _require_user_id(user_id: int) -> int:
        if user_id is None:
            raise ValueError("user_id is required for memory snapshot access")
        user_id_int = int(user_id)
        if user_id_int <= 0:
            raise ValueError("user_id must be a positive integer")
        return user_id_int

    @staticmethod
    def _new_snapshot_id() -> str:
        return f"snapshot_{uuid.uuid4().hex}"

    async def get_latest_snapshot(
        self,
        user_id: int,
        scope: str = "session",
        session_id: str | None = None,
    ) -> dict[str, Any] | None:
        user_id = self._require_user_id(user_id)
        where = ["user_id = %s", "scope = %s"]
        params: list[Any] = [user_id, scope]
        if scope == "session":
            if not session_id:
                raise ValueError("session_id is required for session memory snapshot access")
            where.append("session_id = %s")
            params.append(session_id)

        sql = f"""
            SELECT snapshot_id, user_id, session_id, scope, version, summary_json,
                   summary_text, source_turn_ids, start_time, end_time, trigger_type, created_at
            FROM memory_snapshots
            WHERE {" AND ".join(where)}
            ORDER BY version DESC, created_at DESC
            LIMIT 1
        """

        async with self.pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute(sql, tuple(params))
                row = await cur.fetchone()

        if not row:
            return None
        return self._row_to_snapshot(row)

    async def get_turns_since_latest_snapshot(
        self,
        user_id: int,
        session_id: str,
        scope: str = "session",
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        user_id = self._require_user_id(user_id)
        if not session_id:
            raise ValueError("session_id is required for snapshot turn lookup")

        latest = await self.get_latest_snapshot(user_id=user_id, scope=scope, session_id=session_id)
        params: list[Any] = [user_id, session_id]
        time_filter = ""
        if latest and latest.get("end_time"):
            time_filter = "AND created_at > %s"
            params.append(latest["end_time"])
        params.append(max(1, min(int(limit or 100), 500)))

        async with self.pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    f"""
                    SELECT turn_id, user_id, session_id, thread_id, intent, query, answer, created_at
                    FROM conversation_turns
                    WHERE user_id = %s AND session_id = %s {time_filter}
                    ORDER BY created_at ASC
                    LIMIT %s
                    """,
                    tuple(params),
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

    async def save_snapshot(
        self,
        user_id: int,
        session_id: str | None,
        scope: str,
        version: int,
        summary_json: dict[str, Any],
        summary_text: str,
        source_turn_ids: list[str],
        start_time: Any = None,
        end_time: Any = None,
        trigger_type: str = "turn_count",
    ) -> str:
        user_id = self._require_user_id(user_id)
        snapshot_id = self._new_snapshot_id()
        async with self.pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    INSERT INTO memory_snapshots
                        (snapshot_id, user_id, session_id, scope, version, summary_json,
                         summary_text, source_turn_ids, start_time, end_time, trigger_type)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        snapshot_id,
                        user_id,
                        session_id,
                        scope,
                        int(version),
                        json.dumps(summary_json, ensure_ascii=False),
                        summary_text,
                        json.dumps(source_turn_ids, ensure_ascii=False),
                        start_time,
                        end_time,
                        trigger_type,
                    ),
                )
                await conn.commit()
        return snapshot_id

    @staticmethod
    def _loads_json(value: Any, default: Any) -> Any:
        if value is None:
            return default
        if isinstance(value, (dict, list)):
            return value
        try:
            return json.loads(value)
        except Exception:
            return default

    @classmethod
    def _row_to_snapshot(cls, row) -> dict[str, Any]:
        return {
            "snapshot_id": row[0],
            "user_id": row[1],
            "session_id": row[2],
            "scope": row[3],
            "version": row[4],
            "summary_json": cls._loads_json(row[5], {}),
            "summary_text": row[6] or "",
            "source_turn_ids": cls._loads_json(row[7], []),
            "start_time": str(row[8]) if row[8] is not None else None,
            "end_time": str(row[9]) if row[9] is not None else None,
            "trigger_type": row[10] or "",
            "created_at": str(row[11]) if row[11] is not None else None,
        }
