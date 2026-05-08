
"""Enterprise RAG execution pipeline."""

from __future__ import annotations

import asyncio
import logging
import time

from langchain_core.messages import HumanMessage, SystemMessage

from model.factory import get_chat_model
from rag.db_services import RelationalService, SemanticCacheService
from rag.prompt.rag_prompt import get_rag_prompt
from rag.vector_store import VectorStoreService

logger = logging.getLogger(__name__)


class EnterpriseRAGPipeline:
    """RAG retrieval pipeline."""

    def __init__(self, infra_manager) -> None:
        self.cache_svc = SemanticCacheService(infra_manager)
        self.db_svc = RelationalService(infra_manager.mysql_pool)
        self.vector_svc = VectorStoreService(infra_manager)

    async def execute(self, user_id: int, query: str) -> str:
        start = time.monotonic()

        allowed_docs = await self.db_svc.get_user_allowed_docs(user_id)
        if not allowed_docs:
            return "抱歉，您当前没有权限访问相关知识库文档，请联系管理员授权。"

        cached = await self.cache_svc.get_cached_answer(query)
        if cached:
            logger.info(f"[RAG] semantic cache hit, elapsed={(time.monotonic() - start) * 1000:.0f}ms")
            return cached

        query_vectors = await self.vector_svc.encode_query(query)
        candidates = await self.vector_svc.hybrid_search(query_vectors, allowed_docs)
        refined = await self.vector_svc.rerank(query, candidates)
        if not refined:
            return "在知识库中未找到相关解决方案，建议检查设备或联系售后。"

        context_str = "\n---\n".join(item["content"] for item in refined)
        messages = [
            SystemMessage(content=get_rag_prompt()),
            HumanMessage(content=f"参考资料：\n{context_str}\n\n问题：{query}"),
        ]

        try:
            response = await get_chat_model().ainvoke(messages)
            answer = response.content
            asyncio.create_task(self.cache_svc.set_cached_answer(query, answer))
            elapsed = (time.monotonic() - start) * 1000
            logger.info(f"[RAG] generation completed, total elapsed={elapsed:.0f}ms")
            return answer
        except Exception as exc:
            logger.error(f"[RAG] generation failed: {exc}")
            return "知识库回答生成失败，请稍后再试。"
