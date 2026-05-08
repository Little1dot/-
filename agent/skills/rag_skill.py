from __future__ import annotations

from typing import Any

from rag.pipeline import EnterpriseRAGPipeline


class RAGSkill:
    """Lightweight adapter around the enterprise RAG pipeline."""

    def __init__(self, pipeline: EnterpriseRAGPipeline):
        self.pipeline = pipeline

    async def invoke(self, user_id: int, query: str, session_id: str | None = None) -> dict[str, Any]:
        answer = await self.pipeline.execute(user_id=user_id, query=query)
        return {
            "answer": answer,
            "session_id": session_id,
        }
