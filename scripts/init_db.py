"""
scripts/init_db.py —— 一次性基础设施初始化脚本。

执行时机：首次部署或重置环境时手动执行一次。
应用正常启动不调用本脚本任何函数。

执行顺序：
  [1] MySQL  : users / sessions / documents / user_documents / chat_history
  [2] Milvus : rag_documents（主知识库，dense + sparse 双路）
  [3] Milvus : semantic_cache（语义缓存）
  [4] Milvus : conversation_memory_chunks（长期对话记忆）

用法：
  cd project/
  python -m scripts.init_db
"""
import asyncio
import sys
import os

# 保证从项目根目录执行时 import 正常
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import aiomysql
from pymilvus import (
    connections, CollectionSchema, FieldSchema, DataType, Collection, utility
)
from rag.config import settings


# ══════════════════════════════════════════════════════
# Step 1：MySQL 表结构
# ══════════════════════════════════════════════════════
async def init_mysql() -> None:
    print("\n⏳ [1/4] 初始化 MySQL 表结构...")
    pool = await aiomysql.create_pool(
        host=settings.mysql_host,
        port=settings.mysql_port,
        user=settings.mysql_user,
        password=settings.mysql_password,
        db=settings.mysql_db,
        autocommit=True,
    )
    async with pool.acquire() as conn:
        async with conn.cursor() as cur:

            await cur.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id            BIGINT AUTO_INCREMENT PRIMARY KEY,
                    username      VARCHAR(64)  NOT NULL UNIQUE,
                    email         VARCHAR(128) NOT NULL UNIQUE,
                    password_hash VARCHAR(255) NOT NULL,
                    is_active     TINYINT(1)   DEFAULT 1,
                    created_at    TIMESTAMP    DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_email (email)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户主表';
            """)
            print("  ✅ users")

            await cur.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id     VARCHAR(64)  NOT NULL PRIMARY KEY,
                    user_id        BIGINT       NOT NULL,
                    thread_id      VARCHAR(64)  NOT NULL COMMENT 'LangGraph thread_id',
                    title          VARCHAR(255) DEFAULT '新对话',
                    created_at     TIMESTAMP    DEFAULT CURRENT_TIMESTAMP,
                    last_active_at TIMESTAMP    DEFAULT CURRENT_TIMESTAMP
                                   ON UPDATE CURRENT_TIMESTAMP,
                    INDEX idx_user_active (user_id, last_active_at),
                    FOREIGN KEY (user_id) REFERENCES users(id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='会话元数据表';
            """)
            print("  ✅ sessions")

            await cur.execute("""
                CREATE TABLE IF NOT EXISTS documents (
                    doc_id      VARCHAR(64)  NOT NULL PRIMARY KEY COMMENT '文件MD5',
                    filename    VARCHAR(255) NOT NULL,
                    file_path   VARCHAR(512),
                    file_size   BIGINT       DEFAULT 0,
                    status      VARCHAR(16)  DEFAULT 'pending'
                                COMMENT 'pending/processing/ready/failed',
                    uploaded_at TIMESTAMP    DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_status (status)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='文档元数据表';
            """)
            print("  ✅ documents")

            await cur.execute("""
                CREATE TABLE IF NOT EXISTS user_documents (
                    id         BIGINT AUTO_INCREMENT PRIMARY KEY,
                    user_id    BIGINT      NOT NULL,
                    doc_id     VARCHAR(64) NOT NULL,
                    is_deleted TINYINT(1)  DEFAULT 0,
                    granted_at TIMESTAMP   DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE KEY uk_user_doc (user_id, doc_id),
                    INDEX idx_user_valid (user_id, is_deleted),
                    FOREIGN KEY (user_id) REFERENCES users(id),
                    FOREIGN KEY (doc_id)  REFERENCES documents(doc_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户文档权限关联表';
            """)
            print("  ✅ user_documents")

            await cur.execute("""
                CREATE TABLE IF NOT EXISTS chat_history (
                    id               BIGINT AUTO_INCREMENT PRIMARY KEY,
                    user_id          BIGINT       NOT NULL,
                    session_id       VARCHAR(64)  NOT NULL,
                    query            TEXT         NOT NULL,
                    answer           TEXT         NOT NULL,
                    intent           VARCHAR(16)  COMMENT 'chat/rag/task',
                    response_time_ms FLOAT,
                    created_at       TIMESTAMP    DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_user_session (user_id, session_id),
                    INDEX idx_created (created_at),
                    FOREIGN KEY (user_id)    REFERENCES users(id),
                    FOREIGN KEY (session_id) REFERENCES sessions(session_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='对话历史审计表';
            """)
            print("  ✅ chat_history")

            await cur.execute("""
                CREATE TABLE IF NOT EXISTS conversation_turns (
                    turn_id        VARCHAR(64) PRIMARY KEY,
                    user_id        BIGINT      NOT NULL,
                    session_id     VARCHAR(64) NOT NULL,
                    thread_id      VARCHAR(64) NOT NULL,
                    intent         VARCHAR(32),
                    query          TEXT,
                    answer         TEXT,
                    created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    archived_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    vector_indexed TINYINT(1) DEFAULT 0,
                    meta           JSON NULL,
                    INDEX idx_user_time (user_id, created_at),
                    INDEX idx_user_session_time (user_id, session_id, created_at),
                    INDEX idx_user_vector_indexed (user_id, vector_indexed, created_at),
                    FOREIGN KEY (user_id)    REFERENCES users(id),
                    FOREIGN KEY (session_id) REFERENCES sessions(session_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='对话 turn 归档表';
            """)
            print("  ✅ conversation_turns")

            await cur.execute("""
                CREATE TABLE IF NOT EXISTS conversation_messages (
                    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
                    turn_id     VARCHAR(64) NOT NULL,
                    user_id     BIGINT      NOT NULL,
                    session_id  VARCHAR(64) NOT NULL,
                    role        VARCHAR(32) NOT NULL,
                    content     MEDIUMTEXT  NOT NULL,
                    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    meta        JSON NULL,
                    INDEX idx_turn (turn_id),
                    INDEX idx_user_session (user_id, session_id),
                    FOREIGN KEY (turn_id)    REFERENCES conversation_turns(turn_id),
                    FOREIGN KEY (user_id)    REFERENCES users(id),
                    FOREIGN KEY (session_id) REFERENCES sessions(session_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='对话 message 原文表';
            """)
            print("  ✅ conversation_messages")

            await cur.execute("""
                CREATE TABLE IF NOT EXISTS memory_snapshots (
                    snapshot_id      VARCHAR(64) PRIMARY KEY,
                    user_id          BIGINT      NOT NULL,
                    session_id       VARCHAR(64) NULL COMMENT 'NULL 表示用户级跨 session 快照',
                    scope            VARCHAR(32) NOT NULL COMMENT 'session/user',
                    version          INT         NOT NULL,
                    summary_json     JSON        NOT NULL,
                    summary_text     MEDIUMTEXT  NOT NULL,
                    source_turn_ids  JSON        NULL,
                    start_time       TIMESTAMP   NULL,
                    end_time         TIMESTAMP   NULL,
                    trigger_type     VARCHAR(32) COMMENT 'turn_count/token_count/session_end/manual',
                    created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_snapshot_user_scope (user_id, scope, created_at),
                    INDEX idx_snapshot_session (user_id, session_id, created_at),
                    FOREIGN KEY (user_id) REFERENCES users(id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='长期记忆结构化快照';
            """)
            print("  ✅ memory_snapshots")

    pool.close()
    await pool.wait_closed()
    print("  MySQL 初始化完成 ✅")


# ══════════════════════════════════════════════════════
# Step 2：Milvus 主知识库集合
# ══════════════════════════════════════════════════════
def init_milvus_rag() -> None:
    print("\n⏳ [2/4] 初始化 Milvus 主知识库集合...")
    connections.connect(
        alias="default",
        host=settings.milvus_host,
        port=settings.milvus_port,
    )

    if utility.has_collection(settings.collection_name):
        print(f"  ✅ 集合 `{settings.collection_name}` 已存在，跳过。")
        return

    fields = [
        FieldSchema(name="id",           dtype=DataType.INT64,               is_primary=True, auto_id=True),
        FieldSchema(name="doc_id",        dtype=DataType.VARCHAR,             max_length=64),
        FieldSchema(name="content",       dtype=DataType.VARCHAR,             max_length=65535),
        FieldSchema(name="dense_vector",  dtype=DataType.FLOAT_VECTOR,        dim=1024),   # BGE-M3 固定 1024 维
        FieldSchema(name="sparse_vector", dtype=DataType.SPARSE_FLOAT_VECTOR),
    ]
    collection = Collection(
        name=settings.collection_name,
        schema=CollectionSchema(fields=fields, description="RAG 双路召回知识库"),
    )

    collection.create_index(
        "dense_vector",
        {"index_type": "HNSW", "metric_type": "COSINE", "params": {"M": 16, "efConstruction": 200}},
    )
    collection.create_index(
        "sparse_vector",
        {"index_type": "SPARSE_INVERTED_INDEX", "metric_type": "IP"},
    )
    print(f"  ✅ 集合 `{settings.collection_name}` 及索引创建成功")


# ══════════════════════════════════════════════════════
# Step 3：Milvus 语义缓存集合
# ══════════════════════════════════════════════════════
def init_milvus_cache() -> None:
    print("\n⏳ [3/4] 初始化 Milvus 语义缓存集合...")
    name = settings.semantic_cache_collection_name

    if utility.has_collection(name):
        print(f"  ✅ 集合 `{name}` 已存在，跳过。")
        Collection(name).load()
        return

    fields = [
        FieldSchema(name="id",           dtype=DataType.INT64,         is_primary=True, auto_id=True),
        FieldSchema(name="query_vector", dtype=DataType.FLOAT_VECTOR,  dim=1024),
        FieldSchema(name="answer",       dtype=DataType.VARCHAR,        max_length=65535),
    ]
    collection = Collection(
        name=name,
        schema=CollectionSchema(fields=fields, description="RAG 语义缓存池"),
    )
    collection.create_index(
        "query_vector",
        {"metric_type": "COSINE", "index_type": "IVF_FLAT", "params": {"nlist": 128}},
    )
    collection.load()
    print(f"  ✅ 集合 `{name}` 创建并加载到内存")


def init_milvus_conversation_memory() -> None:
    print("\n⏳ [4/4] 初始化 Milvus 长期对话记忆集合...")
    name = settings.conversation_memory_collection_name

    if utility.has_collection(name):
        print(f"  ✅ 集合 `{name}` 已存在，跳过。")
        Collection(name).load()
        return

    fields = [
        FieldSchema(name="id", dtype=DataType.INT64, is_primary=True, auto_id=True),
        FieldSchema(name="chunk_id", dtype=DataType.VARCHAR, max_length=64),
        FieldSchema(name="user_id", dtype=DataType.INT64),
        FieldSchema(name="session_id", dtype=DataType.VARCHAR, max_length=64),
        FieldSchema(name="turn_id", dtype=DataType.VARCHAR, max_length=64),
        FieldSchema(name="role_scope", dtype=DataType.VARCHAR, max_length=32),
        FieldSchema(name="content", dtype=DataType.VARCHAR, max_length=65535),
        FieldSchema(name="intent", dtype=DataType.VARCHAR, max_length=32),
        FieldSchema(name="created_at_ts", dtype=DataType.INT64),
        FieldSchema(name="dense_vector", dtype=DataType.FLOAT_VECTOR, dim=1024),
        FieldSchema(name="sparse_vector", dtype=DataType.SPARSE_FLOAT_VECTOR),
    ]
    collection = Collection(
        name=name,
        schema=CollectionSchema(fields=fields, description="长期对话记忆向量索引"),
    )
    collection.create_index(
        "dense_vector",
        {"index_type": "HNSW", "metric_type": "COSINE", "params": {"M": 16, "efConstruction": 200}},
    )
    collection.create_index(
        "sparse_vector",
        {"index_type": "SPARSE_INVERTED_INDEX", "metric_type": "IP"},
    )
    collection.load()
    print(f"  ✅ 集合 `{name}` 创建并加载到内存")


# ══════════════════════════════════════════════════════
# 主入口
# ══════════════════════════════════════════════════════
async def main() -> None:
    print("=" * 55)
    print("🚀  RAG 基础设施一次性初始化")
    print("⚠️   仅首次部署或重置时运行！")
    print("=" * 55)

    try:
        await init_mysql()
        init_milvus_rag()
        init_milvus_cache()
        init_milvus_conversation_memory()
    except Exception as e:
        print(f"\n❌ 初始化失败: {e}")
        raise

    print("\n" + "=" * 55)
    print("🎉  全部初始化完成！可以启动应用了。")
    print("=" * 55)


if __name__ == "__main__":
    asyncio.run(main())
