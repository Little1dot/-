"""Hybrid router with semantic pre-routing plus context-aware LLM fallback."""

from __future__ import annotations

import asyncio
from typing import Dict, List, Optional, Tuple

import numpy as np
from langchain_core.messages import HumanMessage, SystemMessage
from numpy.linalg import norm
from langchain_core.prompts import PromptTemplate
from agent.router.prompt.router_prompt import get_router_prompt
from model.factory import get_chat_model, get_embed_model
from utils.config_handler import get_agent_setting
from utils.logger_handle import logger

_FOLLOW_UP_MARKERS = ("它", "这个", "那个", "继续", "还是", "再", "上面", "上述", "之前", "刚才")


class SemanticRouter:
    """Low-latency semantic intent pre-router."""

    def __init__(self) -> None:
        self.fast_route_threshold = float(get_agent_setting("agent.router.fast_route_threshold", 0.86))
        self.routes: Dict[str, List[str]] = {
            "chat": ["你好", "你是谁", "谢谢", "再见", "讲个笑话", "陪我聊聊"],
            "rag": ["怎么维修", "故障代码", "说明书", "保养知识", "联网教程", "报错了怎么办"],
            "task": ["生成报告", "查天气", "查我的数据", "今天杭州天气", "帮我查一下"],
        }
        self.route_vectors: Dict[str, List[List[float]]] = {key: [] for key in self.routes}

    async def prewarm(self) -> None:
        try:
            logger.info("[SemanticRouter] Prewarming route embeddings...")
            model = get_embed_model()
            for intent, texts in self.routes.items():
                def _encode(targets=texts):
                    result = model.encode(
                        targets,
                        return_dense=True,
                        return_sparse=False,
                        return_colbert_vecs=False,
                    )
                    return [vector.tolist() for vector in result["dense_vecs"]]

                self.route_vectors[intent] = await asyncio.to_thread(_encode)
            logger.info("[SemanticRouter] Route embeddings ready")
        except Exception as exc:
            logger.error(f"[SemanticRouter] Prewarm failed: {exc}")

    @staticmethod
    def _cosine(v1: list[float], v2: list[float]) -> float:
        a, b = np.array(v1), np.array(v2)
        denom = norm(a) * norm(b)
        return float(np.dot(a, b) / denom) if denom != 0 else 0.0

    async def async_fast_route(self, query: str, threshold: float | None = None) -> Optional[str]:
        threshold = threshold or self.fast_route_threshold
        model = get_embed_model()

        def _encode() -> list[float]:
            result = model.encode(
                [query],
                return_dense=True,
                return_sparse=False,
                return_colbert_vecs=False,
            )
            return result["dense_vecs"][0].tolist()

        query_dense = await asyncio.to_thread(_encode)
        if not any(self.route_vectors.values()):
            return None

        best_intent, max_score = None, -1.0
        for intent, vectors in self.route_vectors.items():
            for vector in vectors:
                score = self._cosine(query_dense, vector)
                if score > max_score:
                    max_score, best_intent = score, intent
        return best_intent if max_score >= threshold else None


class HybridIntentRouter:
    """Semantic pre-routing + context-aware LLM fallback."""

    def __init__(self) -> None:
        self.semantic_router = SemanticRouter()
        self._prewarmed = False
        self.router_prompt = PromptTemplate.from_template(get_router_prompt())

    async def async_predict_intent(
        self,
        query: str,
        history: List[dict] | None = None,
        summary: str = "",
    ) -> Tuple[str, str]:
        if not self._prewarmed:
            await self.semantic_router.prewarm()
            self._prewarmed = True

        history = history or []
        fast_intent = await self.semantic_router.async_fast_route(query)
        if fast_intent and not self._needs_context(query):
            logger.info(f"[Router] Fast route hit: {fast_intent}")
            return fast_intent, query

        logger.info("[Router] Falling back to LLM routing with context...")
        prompt = self.router_prompt
        recent_history = (
            "\n".join(f"{msg.get('role', 'unknown')}: {msg.get('content', '')}" for msg in history[-6:])
            if history
            else "无"
        )
        messages = [
            SystemMessage(content="你是一个严谨的路由分类器。"),
            HumanMessage(
                content=prompt.format(
                    query=query,
                    memory_snapshot=summary or "无",
                    recent_history=recent_history,
                    fast_intent=fast_intent or "无",
                )
            ),
        ]

        try:
            response = await get_chat_model().ainvoke(messages)
            intent = response.content.lower().strip().strip("'\"")
            valid = ["chat", "rag", "task"]
            if intent not in valid:
                logger.warning(f"[Router] Non-standard intent from model: {intent}, attempting recovery")
                intent = next((item for item in valid if item in intent), fast_intent or "chat")
            logger.info(f"[Router] Final intent: {intent}")
            return intent, query
        except Exception as exc:
            logger.error(f"[Router] LLM routing failed, fallback to chat: {exc}")
            return fast_intent or "chat", query

    @staticmethod
    def _needs_context(query: str) -> bool:
        stripped = (query or "").strip()
        return any(marker in stripped for marker in _FOLLOW_UP_MARKERS) or len(stripped) <= 10
