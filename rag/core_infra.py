"""
rag/core_infra.py —— 基础设施单例管理器。

职责：持有所有运行时依赖（模型、连接池、Milvus 集合）。
模型统一由 model/factory.py 懒加载单例提供，此处只做引用。

生命周期：
  同步部分（__init__）：进程启动时在 lifespan 中调用
  异步部分（init_async_pools）：在事件循环就绪后由 lifespan 调用
  关闭（close_pools）：进程关闭时由 lifespan 调用
"""
import logging
import threading

import aiomysql
import redis.asyncio as aioredis
from pymilvus import connections, Collection

from rag.config import settings
from model.factory import get_embed_model, get_reranker_model, get_chat_model

logger = logging.getLogger(__name__)
_singleton_lock = threading.Lock()


class RAGInfraManager:
    """单例基础设施管理器。"""

    _instance: "RAGInfraManager | None" = None

    def __new__(cls) -> "RAGInfraManager":
        if cls._instance is None:
            with _singleton_lock:
                if cls._instance is None:
                    inst = super().__new__(cls)
                    inst._initialized = False
                    cls._instance = inst
        return cls._instance

    def __init__(self) -> None:
        if self._initialized:
            return

        # 1. 复用 factory 单例（模型只加载一次）
        logger.info("[Infra] 获取模型实例（复用 factory 单例）...")
        self.embed_model = get_embed_model()
        self.reranker = get_reranker_model()
        self.llm_client = get_chat_model()

        # 2. Milvus 连接
        logger.info(f"[Infra] 连接 Milvus {settings.milvus_host}:{settings.milvus_port}")
        connections.connect(
            alias="default",
            host=settings.milvus_host,
            port=settings.milvus_port,
        )
        self.milvus_collection = Collection(settings.collection_name)
        self.semantic_cache_collection = Collection(settings.semantic_cache_collection_name)
        self.conversation_memory_collection = Collection(settings.conversation_memory_collection_name)
        logger.info("[Infra] Milvus 集合句柄获取完成")

        # 3. 异步资源占位符（在 init_async_pools 中初始化）
        self.mysql_pool: aiomysql.Pool | None = None
        self.redis_client: aioredis.Redis | None = None

        self._initialized = True
        logger.info("[Infra] 同步初始化完成")

    async def init_async_pools(self) -> None:
        """
        初始化异步连接池。
        必须在 FastAPI lifespan（事件循环启动后）中调用。
        """
        if self.mysql_pool is None:
            self.mysql_pool = await aiomysql.create_pool(
                host=settings.mysql_host,
                port=settings.mysql_port,
                user=settings.mysql_user,
                password=settings.mysql_password,
                db=settings.mysql_db,
                autocommit=False,
                minsize=5,
                maxsize=20,
            )
            logger.info("[Infra] MySQL 连接池就绪")

        if self.redis_client is None:
            self.redis_client = aioredis.from_url(
                settings.redis_url,
                decode_responses=True,
                max_connections=20,
            )
            logger.info("[Infra] Redis 连接就绪")

    async def close_pools(self) -> None:
        """优雅关闭所有异步连接池，在应用关闭时调用。"""
        if self.mysql_pool is not None:
            self.mysql_pool.close()
            await self.mysql_pool.wait_closed()
            self.mysql_pool = None
            logger.info("[Infra] MySQL 连接池已关闭")
        if self.redis_client is not None:
            await self.redis_client.aclose()
            self.redis_client = None
            logger.info("[Infra] Redis 连接已关闭")
