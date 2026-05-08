"""
rag/vector_store.py —— Milvus 向量检索服务。
encode_query / encode_documents / hybrid_search / rerank
"""
import asyncio
import logging
from typing import List, Dict

from pymilvus import WeightedRanker, AnnSearchRequest
from rag.config import settings
from model.factory import get_embed_model

logger = logging.getLogger(__name__)


class VectorStoreService:
    """向量库与模型计算服务（Embedding / 混合召回 / 重排）。"""

    def __init__(self, infra_manager):
        self.reranker = infra_manager.reranker
        self.collection = infra_manager.milvus_collection

    async def encode_query(self, query: str) -> Dict:
        """生成查询的 dense + sparse 混合向量。"""
        model = get_embed_model()

        def _encode():
            result = model.encode(
                [query],
                return_dense=True,
                return_sparse=True,
                return_colbert_vecs=False,
            )
            return {
                "dense": result["dense_vecs"][0].tolist(),
                "sparse": result["lexical_weights"][0],
            }

        return await asyncio.to_thread(_encode)

    async def encode_documents(self, texts: List[str]) -> List[Dict]:
        """批量编码文档（入库时使用）。"""
        model = get_embed_model()

        def _encode():
            result = model.encode(texts, return_dense=True, return_sparse=True)
            return [
                {
                    "dense": result["dense_vecs"][i].tolist(),
                    "sparse": result["lexical_weights"][i],
                }
                for i in range(len(texts))
            ]

        return await asyncio.to_thread(_encode)

    async def hybrid_search(self, query_vectors: Dict, allowed_docs: List[str]) -> List[Dict]:
        """Milvus 双路混合召回（dense + sparse）。"""
        if not allowed_docs:
            logger.warning("[VectorStore] allowed_docs 为空，拒绝检索")
            return []

        ids_str = ", ".join(f'"{d}"' for d in allowed_docs)
        expr = f"doc_id in [{ids_str}]"
        has_sparse = bool(query_vectors.get("sparse"))

        dense_req = AnnSearchRequest(
            data=[query_vectors["dense"]],
            anns_field="dense_vector",
            param={"metric_type": "COSINE", "params": {"ef": 64}},
            limit=settings.retrieval_top_k,
            expr=expr,
        )

        if has_sparse:
            sparse_req = AnnSearchRequest(
                data=[query_vectors["sparse"]],
                anns_field="sparse_vector",
                param={"metric_type": "IP", "params": {"drop_ratio_search": 0.2}},
                limit=settings.retrieval_top_k,
                expr=expr,
            )
            reqs = [dense_req, sparse_req]
            ranker = WeightedRanker(0.5, 0.5)
        else:
            logger.warning("[VectorStore] sparse 向量为空，降级为纯 dense 检索")
            reqs = [dense_req]
            ranker = WeightedRanker(1.0)

        def _search():
            return self.collection.hybrid_search(
                reqs=reqs,
                rerank=ranker,
                limit=settings.retrieval_top_k,
                output_fields=["content", "doc_id"],
            )

        results = await asyncio.to_thread(_search)

        candidates = []
        if results and len(results) > 0:
            for hit in results[0]:
                candidates.append({
                    "content": hit.fields.get("content", ""),
                    "doc_id": hit.fields.get("doc_id", ""),
                })
        return candidates

    async def rerank(self, query: str, candidates: List[Dict]) -> List[Dict]:
        """BGE-Reranker 交叉精排。"""
        if not candidates:
            return []

        sentence_pairs = [[query, item["content"]] for item in candidates]

        def _compute():
            scores = self.reranker.compute_score(sentence_pairs)
            if not isinstance(scores, list):
                scores = [scores]
            return scores

        scores = await asyncio.to_thread(_compute)

        for idx, item in enumerate(candidates):
            item["score"] = float(scores[idx])

        sorted_candidates = sorted(candidates, key=lambda x: x["score"], reverse=True)
        return [
            item for item in sorted_candidates[: settings.rerank_top_n]
            if item["score"] > settings.rerank_threshold
        ]
