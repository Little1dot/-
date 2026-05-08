"""
model/factory.py —— 模型懒加载单例工厂。

所有模型实例全局唯一，首次调用时加载，后续复用。
使用双重检查锁保证多线程安全。
"""
from abc import ABC, abstractmethod
from typing import Optional, TypeVar, Generic
import threading
from langchain_core.language_models import BaseChatModel
from langchain_community.chat_models.tongyi import ChatTongyi
from langchain_ollama import ChatOllama
from langchain_core.runnables import Runnable
from FlagEmbedding import BGEM3FlagModel, FlagReranker

from rag.config import settings
from utils.logger_handle import logger

T = TypeVar("T")


class BaseModelFactory(ABC, Generic[T]):
    @abstractmethod
    def build(self) -> T:
        pass


class ChatModelFactory(BaseModelFactory[Runnable]):
    def build(self) -> Runnable:
        primary = ChatTongyi(
            model=settings.chat_model_name,
            streaming=True,
            max_retries=1,
        )  # type: ignore
        fallback = ChatOllama(
            model=settings.ollama_model_name,
            temperature=0.7,
            streaming=True,
        )
        chain = primary.with_fallbacks([fallback])
        logger.info("[ChatModelFactory] 聊天模型就绪: Tongyi → Ollama fallback")
        return chain


class EmbeddingModelFactory(BaseModelFactory[BGEM3FlagModel]):
    def build(self) -> BGEM3FlagModel:
        model_path = settings.bge_m3_model_path
        logger.info(f"[EmbeddingModelFactory] 加载 BGE-M3: {model_path}")
        try:
            model = BGEM3FlagModel(model_path, use_fp16=settings.use_fp16)
            logger.info("[EmbeddingModelFactory] BGE-M3 加载完成")
            return model
        except Exception as e:
            logger.critical(f"[EmbeddingModelFactory] BGE-M3 加载失败: {e}")
            raise RuntimeError(
                f"BGE-M3 模型加载失败，请检查路径: {model_path}"
            ) from e


class RerankerFactory(BaseModelFactory[FlagReranker]):
    def build(self) -> FlagReranker:
        model_path = settings.reranker_model_path
        logger.info(f"[RerankerFactory] 加载 Reranker: {model_path}")
        try:
            model = FlagReranker(model_path, use_fp16=settings.use_fp16)
            logger.info("[RerankerFactory] Reranker 加载完成")
            return model
        except Exception as e:
            logger.critical(f"[RerankerFactory] Reranker 加载失败: {e}")
            raise RuntimeError(
                f"Reranker 加载失败，请检查路径: {model_path}"
            ) from e


# ── 全局懒加载单例（双重检查锁）──────────────────────────────
_lock = threading.Lock()
_chat_model: Optional[Runnable] = None
_embed_model: Optional[BGEM3FlagModel] = None
_reranker_model: Optional[FlagReranker] = None


def get_chat_model() -> BaseChatModel:
    global _chat_model
    if _chat_model is None:
        with _lock:
            if _chat_model is None:
                _chat_model = ChatModelFactory().build()
    return _chat_model


def get_embed_model() -> BGEM3FlagModel:
    global _embed_model
    if _embed_model is None:
        with _lock:
            if _embed_model is None:
                _embed_model = EmbeddingModelFactory().build()
    return _embed_model


def get_reranker_model() -> FlagReranker:
    global _reranker_model
    if _reranker_model is None:
        with _lock:
            if _reranker_model is None:
                _reranker_model = RerankerFactory().build()
    return _reranker_model
