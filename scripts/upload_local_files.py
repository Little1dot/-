"""
scripts/upload_local_files.py —— 本地文件向量化入库脚本。

流程：
  读取 ./data/ 目录下的 PDF / TXT 文件
  → MD5 查重（MySQL）
  → 文本切分（RecursiveCharacterTextSplitter）
  → BGE-M3 向量化
  → 写入 Milvus（dense + sparse）
  → 写入 MySQL（documents + user_documents）
  → 更新文档状态为 ready

用法：
  cd project/
  python -m scripts.upload_local_files
"""
import os
import sys
import asyncio
import hashlib

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from langchain_community.document_loaders import PyPDFLoader, TextLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
from rag.core_infra import RAGInfraManager
from utils.logger_handle import logger

TEST_USER_ID = 1001
DATA_DIR = "./data"


def get_file_md5(filepath: str) -> str:
    md5 = hashlib.md5()
    with open(filepath, "rb") as f:
        while chunk := f.read(4096):
            md5.update(chunk)
    return md5.hexdigest()


async def process_and_upload() -> None:
    if not os.path.exists(DATA_DIR):
        os.makedirs(DATA_DIR)
        print(f"📁 已创建 `{DATA_DIR}` 目录，请放入 PDF 或 TXT 文件后重试。")
        return

    print("⏳ 加载模型与数据库...")
    infra = RAGInfraManager()
    await infra.init_async_pools()

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=500,
        chunk_overlap=50,
        separators=["\n\n", "\n", "。", "；", "，", " "],
    )

    valid_files = [
        f for f in os.listdir(DATA_DIR) if f.lower().endswith((".pdf", ".txt"))
    ]
    if not valid_files:
        print(f"⚠️ `{DATA_DIR}` 中没有 PDF/TXT 文件。")
        await infra.close_pools()
        return

    print(f"🔍 发现 {len(valid_files)} 个文件，开始入库...\n")

    for filename in valid_files:
        filepath = os.path.join(DATA_DIR, filename)
        doc_id = get_file_md5(filepath)
        file_size = os.path.getsize(filepath)

        # 查重
        async with infra.mysql_pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT 1 FROM documents WHERE doc_id = %s", (doc_id,)
                )
                if await cur.fetchone():
                    print(f"⏭️  跳过（已入库）: {filename}")
                    continue

        print(f"📖 解析: {filename}")

        # 写入 documents 表（状态 processing）
        async with infra.mysql_pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """INSERT IGNORE INTO documents
                       (doc_id, filename, file_path, file_size, status)
                       VALUES (%s, %s, %s, %s, 'processing')""",
                    (doc_id, filename, filepath, file_size),
                )
                await conn.commit()

        try:
            # 加载文档
            if filename.lower().endswith(".pdf"):
                docs = PyPDFLoader(filepath).load()
            else:
                docs = TextLoader(filepath, encoding="utf-8").load()

            chunks = splitter.split_documents(docs)
            if not chunks:
                print(f"⚠️ {filename} 解析为空，跳过。")
                continue

            texts = [c.page_content for c in chunks]
            print(f"   切分为 {len(texts)} 个片段，向量化中...")

            # ✅ 修复：infra.embed_model（原代码误用 infra.bge_m3）
            vectors = infra.embed_model.encode(
                texts, return_dense=True, return_sparse=True
            )
            dense_vecs  = vectors["dense_vecs"]
            sparse_vecs = vectors["lexical_weights"]

            # 写入 Milvus
            insert_data = [
                {
                    "doc_id":        doc_id,
                    "content":       texts[i],
                    "dense_vector":  dense_vecs[i].tolist(),
                    "sparse_vector": sparse_vecs[i],
                }
                for i in range(len(texts))
            ]
            infra.milvus_collection.insert(insert_data)
            infra.milvus_collection.flush()

            # 写入权限表 + 更新文档状态为 ready
            async with infra.mysql_pool.acquire() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """INSERT IGNORE INTO user_documents
                           (user_id, doc_id, is_deleted) VALUES (%s, %s, 0)""",
                        (TEST_USER_ID, doc_id),
                    )
                    await cur.execute(
                        "UPDATE documents SET status = 'ready' WHERE doc_id = %s",
                        (doc_id,),
                    )
                    await conn.commit()

            print(f"✅ 入库成功: {filename}（{len(texts)} 个片段）\n")

        except Exception as e:
            logger.error(f"[upload] {filename} 处理失败: {e}", exc_info=True)
            # 回写失败状态
            async with infra.mysql_pool.acquire() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "UPDATE documents SET status = 'failed' WHERE doc_id = %s",
                        (doc_id,),
                    )
                    await conn.commit()

    print("🎉 所有文件处理完毕！")
    await infra.close_pools()


if __name__ == "__main__":
    asyncio.run(process_and_upload())
