"""Milvus vector index for archived conversation memory chunks."""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime
from typing import Any

from utils.logger_handle import logger
from utils.token_counter import estimate_text_tokens


class ConversationVectorIndex:
    """Build and persist vector chunks for long-term conversation memory."""

    def __init__(self, collection, archive_store) -> None:
        self.collection = collection
        self.archive_store = archive_store

    @staticmethod
    def _require_user_id(user_id: int) -> int:
        if user_id is None:
            raise ValueError("user_id is required for conversation memory indexing")
        user_id_int = int(user_id)
        if user_id_int <= 0:
            raise ValueError("user_id must be a positive integer")
        return user_id_int

    @staticmethod
    def _created_at_to_ts(value: Any) -> int:
        if isinstance(value, datetime):
            return int(value.timestamp())
        if value:
            text = str(value).replace("Z", "+00:00")
            try:
                return int(datetime.fromisoformat(text).timestamp())
            except ValueError:
                pass
        return int(time.time())

    @staticmethod
    def _split_content(content: str, max_tokens: int = 500) -> list[str]:
        """Split long turn text into bounded chunks without provider tokenizers."""

        if estimate_text_tokens(content) <= max_tokens:
            return [content]

        chunks: list[str] = []
        current: list[str] = []
        current_tokens = 0
        for line in content.splitlines():
            line_tokens = estimate_text_tokens(line)
            if current and current_tokens + line_tokens > max_tokens:
                chunks.append("\n".join(current).strip())
                current = [line]
                current_tokens = line_tokens
            else:
                current.append(line)
                current_tokens += line_tokens

        if current:
            chunks.append("\n".join(current).strip())

        return [chunk for chunk in chunks if chunk]

    @staticmethod
    def _turn_to_chunks(turn: dict[str, Any]) -> list[dict[str, Any]]:
        content = f"用户：{turn.get('query', '')}\n客服：{turn.get('answer', '')}".strip()
        parts = ConversationVectorIndex._split_content(content)
        created_at_ts = ConversationVectorIndex._created_at_to_ts(turn.get("created_at"))

        return [
            {
                "chunk_id": f"chunk_{uuid.uuid4().hex}",
                "user_id": int(turn["user_id"]),
                "session_id": str(turn["session_id"]),
                "turn_id": str(turn["turn_id"]),
                "role_scope": "turn_pair",
                "content": part[:65535],
                "intent": str(turn.get("intent") or ""),
                "created_at_ts": created_at_ts,
            }
            for part in parts
        ]

    async def _encode_texts(self, texts: list[str]) -> list[dict[str, Any]]:
        from model.factory import get_embed_model

        model = get_embed_model()

        def _encode() -> list[dict[str, Any]]:
            result = model.encode(
                texts,
                return_dense=True,
                return_sparse=True,
                return_colbert_vecs=False,
            )
            sparse_vectors = result.get("lexical_weights") or [{} for _ in texts]
            return [
                {
                    "dense": result["dense_vecs"][idx].tolist(),
                    "sparse": sparse_vectors[idx] if idx < len(sparse_vectors) else {},
                }
                for idx in range(len(texts))
            ]

        return await asyncio.to_thread(_encode)

    async def _encode_query(self, query: str) -> list[float]:
        from model.factory import get_embed_model

        model = get_embed_model()

        def _encode() -> list[float]:
            result = model.encode(
                [query],
                return_dense=True,
                return_sparse=False,
                return_colbert_vecs=False,
            )
            return result["dense_vecs"][0].tolist()

        return await asyncio.to_thread(_encode)

    @classmethod
    def build_search_expr(
        cls,
        user_id: int,
        session_id: str | None = None,
        scope: str = "current_session",
    ) -> str:
        """Build a Milvus filter expression with mandatory user isolation."""

        user_id = cls._require_user_id(user_id)
        expr = f"user_id == {user_id}"
        if scope == "current_session" and session_id:
            safe_session_id = str(session_id).replace("\\", "\\\\").replace('"', '\\"')
            expr += f' and session_id == "{safe_session_id}"'
        return expr

    async def search(
        self,
        user_id: int,
        query: str,
        session_id: str | None = None,
        scope: str = "current_session",
        top_k: int = 5,
    ) -> list[dict[str, Any]]:
        """Search long-term conversation memory with mandatory user_id filtering."""

        user_id = self._require_user_id(user_id)
        if not query or not query.strip():
            return []
        top_k = max(1, min(int(top_k or 5), 20))
        expr = self.build_search_expr(user_id=user_id, session_id=session_id, scope=scope)
        query_dense = await self._encode_query(query)

        def _search():
            return self.collection.search(
                data=[query_dense],
                anns_field="dense_vector",
                param={"metric_type": "COSINE", "params": {"ef": 64}},
                limit=top_k,
                expr=expr,
                output_fields=[
                    "chunk_id",
                    "user_id",
                    "session_id",
                    "turn_id",
                    "role_scope",
                    "content",
                    "intent",
                    "created_at_ts",
                ],
            )

        results = await asyncio.to_thread(_search)
        hits: list[dict[str, Any]] = []
        if not results:
            return hits

        for hit in results[0]:
            entity = getattr(hit, "entity", None)
            getter = entity.get if entity is not None and hasattr(entity, "get") else None
            fields = getattr(hit, "fields", {}) or {}

            def value(name: str, default: Any = "") -> Any:
                if getter is not None:
                    return getter(name) or default
                return fields.get(name, default)

            hits.append(
                {
                    "chunk_id": value("chunk_id"),
                    "user_id": value("user_id"),
                    "session_id": value("session_id"),
                    "turn_id": value("turn_id"),
                    "role_scope": value("role_scope"),
                    "content": value("content"),
                    "intent": value("intent"),
                    "created_at_ts": value("created_at_ts", 0),
                    "score": float(getattr(hit, "distance", 0.0)),
                }
            )
        return hits

    async def index_turn(self, user_id: int, turn_id: str) -> int:
        """Index one archived turn. The archive row is marked only after insert succeeds."""

        user_id = self._require_user_id(user_id)
        turns = await self.archive_store.get_turns(user_id=user_id, turn_ids=[turn_id], limit=1)
        return await self.index_turns(user_id=user_id, turns=turns)

    async def index_turns(self, user_id: int, turns: list[dict[str, Any]]) -> int:
        """Index multiple archived turns for one user."""

        user_id = self._require_user_id(user_id)
        if not turns:
            return 0

        all_chunks: list[dict[str, Any]] = []
        turn_ids: list[str] = []
        for turn in turns:
            if int(turn["user_id"]) != user_id:
                raise ValueError("turn user_id does not match indexing user_id")
            all_chunks.extend(self._turn_to_chunks(turn))
            turn_ids.append(str(turn["turn_id"]))

        vectors = await self._encode_texts([chunk["content"] for chunk in all_chunks])
        rows = []
        for chunk, vector in zip(all_chunks, vectors):
            rows.append(
                {
                    **chunk,
                    "dense_vector": vector["dense"],
                    "sparse_vector": vector["sparse"] or {},
                }
            )

        def _insert() -> None:
            self.collection.insert(rows)
            self.collection.flush()

        await asyncio.to_thread(_insert)
        await self.archive_store.mark_vector_indexed(user_id=user_id, turn_ids=turn_ids)
        logger.info(
            f"[ConversationVectorIndex] indexed turns={len(turn_ids)} chunks={len(rows)} user_id={user_id}"
        )
        return len(rows)
