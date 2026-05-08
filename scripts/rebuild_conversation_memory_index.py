"""Rebuild Milvus indexes for archived conversation memory.

Usage:
  python -m scripts.rebuild_conversation_memory_index --user-id 1001
  python -m scripts.rebuild_conversation_memory_index --user-id 1001 --batch-size 50 --max-batches 10

The script only processes rows whose ``conversation_turns.vector_indexed = 0``.
It requires ``user_id`` to preserve strict multi-user isolation.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from agent.memory.archive_store import ConversationArchiveStore
from agent.memory.vector_index import ConversationVectorIndex
from utils.config_handler import get_agent_setting


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Rebuild conversation memory vector index")
    parser.add_argument("--user-id", type=int, required=True, help="User id to rebuild; required")
    parser.add_argument("--batch-size", type=int, default=50, help="Turns per batch")
    parser.add_argument("--max-batches", type=int, default=0, help="0 means no explicit limit")
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    if args.user_id <= 0:
        raise ValueError("--user-id must be a positive integer")

    if not bool(get_agent_setting("agent.memory.long_term.vector_index_enabled", True)):
        print("conversation memory vector indexing is disabled by config; nothing to rebuild")
        return

    from rag.core_infra import RAGInfraManager

    infra = RAGInfraManager()
    await infra.init_async_pools()
    infra.conversation_memory_collection.load()

    archive_store = ConversationArchiveStore(infra.mysql_pool)
    vector_index = ConversationVectorIndex(infra.conversation_memory_collection, archive_store)

    total_turns = 0
    total_chunks = 0
    batch_no = 0
    try:
        while True:
            if args.max_batches and batch_no >= args.max_batches:
                break
            turns = await archive_store.get_recent_unindexed_turns(
                user_id=args.user_id,
                limit=args.batch_size,
            )
            if not turns:
                break

            batch_no += 1
            indexed_chunks = await vector_index.index_turns(user_id=args.user_id, turns=turns)
            total_turns += len(turns)
            total_chunks += indexed_chunks
            print(
                f"batch={batch_no} user_id={args.user_id} "
                f"turns={len(turns)} chunks={indexed_chunks}"
            )
    finally:
        await infra.close_pools()

    print(
        f"rebuild completed user_id={args.user_id} "
        f"turns={total_turns} chunks={total_chunks}"
    )


if __name__ == "__main__":
    asyncio.run(main())
