"""Persistence services used by the agent and the API."""

from __future__ import annotations

import asyncio
import logging
from typing import List, Optional

from model.factory import get_embed_model
from pymilvus import Collection
from utils.config_handler import get_agent_setting

logger = logging.getLogger(__name__)


class SemanticCacheService:
    """Semantic answer cache backed by Milvus."""

    def __init__(self, infra_manager) -> None:
        self.collection: Collection = infra_manager.semantic_cache_collection
        self.threshold: float = float(get_agent_setting("agent.semantic_cache.threshold", 0.95))

    async def get_cached_answer(self, query: str) -> Optional[str]:
        try:
            vectors = await self._embed(query)
            query_dense = vectors["dense"]

            def _search():
                return self.collection.search(
                    data=[query_dense],
                    anns_field="query_vector",
                    param={"metric_type": "COSINE", "params": {"nprobe": 10}},
                    limit=1,
                    output_fields=["answer"],
                )

            results = await asyncio.to_thread(_search)
            if results and len(results[0]) > 0:
                hit = results[0][0]
                if hit.distance >= self.threshold:
                    logger.info(f"[SemanticCache] hit with score={hit.distance:.4f}")
                    return hit.entity.get("answer")
            return None
        except Exception as exc:
            logger.warning(f"[SemanticCache] read failed, continue main flow: {exc}")
            return None

    async def set_cached_answer(self, query: str, answer: str) -> None:
        try:
            vectors = await self._embed(query)

            def _insert():
                self.collection.insert([{"query_vector": vectors["dense"], "answer": answer}])

            await asyncio.to_thread(_insert)
            logger.info("[SemanticCache] write completed")
        except Exception as exc:
            logger.error(f"[SemanticCache] write failed: {exc}")

    async def _embed(self, text: str) -> dict:
        model = get_embed_model()

        def _encode():
            result = model.encode(
                [text],
                return_dense=True,
                return_sparse=False,
            )
            return {"dense": result["dense_vecs"][0].tolist()}

        return await asyncio.to_thread(_encode)


class RelationalService:
    """MySQL access layer."""

    def __init__(self, mysql_pool) -> None:
        self.pool = mysql_pool

    async def get_user_allowed_docs(self, user_id: int) -> List[str]:
        try:
            async with self.pool.acquire() as conn:
                async with conn.cursor() as cur:
                    sql = """
                        SELECT ud.doc_id
                        FROM user_documents ud
                        JOIN documents d ON ud.doc_id = d.doc_id
                        WHERE ud.user_id = %s
                          AND ud.is_deleted = 0
                          AND d.status = 'ready'
                    """
                    await cur.execute(sql, (user_id,))
                    rows = await cur.fetchall()
                    return [row[0] for row in rows] if rows else []
        except Exception as exc:
            logger.error(f"[MySQL] failed to fetch allowed docs: {exc}")
            return []

    async def get_user_sessions(self, user_id: int, limit: int = 20) -> List[dict]:
        try:
            async with self.pool.acquire() as conn:
                async with conn.cursor() as cur:
                    sql = """
                        SELECT session_id, title, last_active_at
                        FROM sessions
                        WHERE user_id = %s
                        ORDER BY last_active_at DESC
                        LIMIT %s
                    """
                    await cur.execute(sql, (user_id, limit))
                    rows = await cur.fetchall()
                    return [
                        {"session_id": row[0], "title": row[1], "last_active_at": str(row[2])}
                        for row in rows
                    ] if rows else []
        except Exception as exc:
            logger.error(f"[MySQL] failed to fetch sessions: {exc}")
            return []

    async def get_session_messages(
        self,
        user_id: int,
        session_id: str,
        limit: int = 100,
    ) -> List[dict]:
        try:
            async with self.pool.acquire() as conn:
                async with conn.cursor() as cur:
                    sql = """
                        SELECT query, answer, intent, created_at
                        FROM chat_history
                        WHERE user_id = %s AND session_id = %s
                        ORDER BY id ASC
                        LIMIT %s
                    """
                    await cur.execute(sql, (user_id, session_id, limit))
                    rows = await cur.fetchall()
                    messages: List[dict] = []
                    for query, answer, intent, created_at in rows:
                        messages.append(
                            {
                                "role": "user",
                                "content": query,
                                "intent": intent or "",
                                "created_at": str(created_at),
                            }
                        )
                        messages.append(
                            {
                                "role": "assistant",
                                "content": answer,
                                "intent": intent or "",
                                "created_at": str(created_at),
                            }
                        )
                    return messages
        except Exception as exc:
            logger.error(f"[MySQL] failed to fetch session messages: {exc}")
            return []

    async def upsert_session(
        self,
        session_id: str,
        user_id: int,
        thread_id: str,
        title: str | None = None,
    ) -> None:
        try:
            async with self.pool.acquire() as conn:
                async with conn.cursor() as cur:
                    sql = """
                        INSERT INTO sessions (session_id, user_id, thread_id, title)
                        VALUES (%s, %s, %s, COALESCE(%s, '新对话'))
                        ON DUPLICATE KEY UPDATE
                            thread_id = VALUES(thread_id),
                            title = COALESCE(%s, title),
                            last_active_at = NOW()
                    """
                    await cur.execute(sql, (session_id, user_id, thread_id, title, title))
                    await conn.commit()
        except Exception as exc:
            logger.error(f"[MySQL] upsert_session failed: {exc}")

    async def save_chat_history(
        self,
        user_id: int,
        session_id: str,
        query: str,
        answer: str,
        intent: str = "",
        response_time_ms: float = 0.0,
    ) -> bool:
        try:
            async with self.pool.acquire() as conn:
                async with conn.cursor() as cur:
                    sql = """
                        INSERT INTO chat_history
                            (user_id, session_id, query, answer, intent, response_time_ms)
                        VALUES (%s, %s, %s, %s, %s, %s)
                    """
                    await cur.execute(
                        sql, (user_id, session_id, query, answer, intent, response_time_ms)
                    )
                    await conn.commit()
                    return True
        except Exception as exc:
            logger.error(
                f"[MySQL] save_chat_history failed for user={user_id}: {exc}",
                exc_info=True,
            )
            return False

    async def get_user_by_id(self, user_id: int) -> Optional[dict]:
        try:
            async with self.pool.acquire() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "SELECT id, username, email, is_active FROM users WHERE id = %s",
                        (user_id,),
                    )
                    row = await cur.fetchone()
                    if row:
                        return {
                            "id": row[0],
                            "username": row[1],
                            "email": row[2],
                            "is_active": row[3],
                        }
                    return None
        except Exception as exc:
            logger.error(f"[MySQL] failed to fetch user: {exc}")
            return None
