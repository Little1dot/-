"""
rag/config.py —— 全局配置，基于 pydantic-settings 从环境变量 / .env 文件读取。

优先级：环境变量 > .env 文件 > 字段默认值
"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── 聊天模型 ──────────────────────────────────────
    chat_model_name: str = "qwen-max"
    ollama_model_name: str = "qwen2.5:7b"

    # ── Embedding / Reranker 本地路径 ─────────────────
    bge_m3_model_path: str = "./models/bge-m3"
    reranker_model_path: str = "./models/bge-reranker-v2-m3"
    use_fp16: bool = True

    # ── Milvus ───────────────────────────────────────
    milvus_host: str = "localhost"
    milvus_port: int = 19530
    collection_name: str = "rag_documents"
    semantic_cache_collection_name: str = "semantic_cache"
    conversation_memory_collection_name: str = "conversation_memory_chunks"

    # ── MySQL ─────────────────────────────────────────
    mysql_host: str = "localhost"
    mysql_port: int = 3306
    mysql_user: str = "root"
    mysql_password: str = "password"
    mysql_db: str = "agent_db"

    # ── Redis ─────────────────────────────────────────
    redis_url: str = "redis://localhost:6379/0"

    # ── RAG 参数 ──────────────────────────────────────
    retrieval_top_k: int = 10
    rerank_top_n: int = 3
    rerank_threshold: float = 0.3


settings = Settings()
