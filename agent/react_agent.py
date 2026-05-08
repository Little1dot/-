"""Main LangGraph-based customer-service agent."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Callable
from agent.task.task import TaskExecutor
from agent.state.state import AgentState
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.messages.utils import message_chunk_to_message
from langgraph.checkpoint.redis import RedisSaver
from langgraph.graph import END, StateGraph
from langgraph.prebuilt import ToolNode
from agent.memory.archive_store import ConversationArchiveStore
from agent.memory.memory_manager import AdvancedMemoryManager
from agent.memory.retrieval_service import LongMemoryRetrievalService
from agent.memory.snapshot_store import SnapshotStore
from agent.memory.snapshot_summarizer import SnapshotSummarizer
from agent.skills.memory_skill import MemorySkill, MEMORY_TOOL_USAGE_INSTRUCTION
from agent.memory.vector_index import ConversationVectorIndex
from agent.prompt.chat_prompt import get_chat_prompt
from agent.rewrite.rewriter import QueryRewriter
from agent.router.router import HybridIntentRouter
from agent.skills.rag_skill import RAGSkill
from agent.skills.registry import build_static_task_tools
from constants import IntentType
from model.factory import get_chat_model
from rag.core_infra import RAGInfraManager
from rag.db_services import RelationalService
from rag.pipeline import EnterpriseRAGPipeline
from utils.id_generate import build_thread_id
from utils.config_handler import get_agent_setting
from utils.logger_handle import logger
from utils.token_counter import estimate_text_tokens


_CHAT_TOOL_LOOPS = 4


def make_rewrite_node(rewriter: QueryRewriter, memory_mgr: AdvancedMemoryManager):
    async def rewrite_node(state: AgentState) -> dict:
        _, recent_history = memory_mgr.get_working_memory(
            state.get("messages", []),
            None,
        )
        rewritten = await rewriter.async_rewrite(
            state["query"],
            recent_history,
            "",
        )
        return {"rewritten_query": rewritten}

    return rewrite_node


def make_route_node(router: HybridIntentRouter, memory_mgr: AdvancedMemoryManager):
    async def route_node(state: AgentState) -> dict:
        _, recent_history = memory_mgr.get_working_memory(
            state.get("messages", []),
            None,
        )
        intent, _ = await router.async_predict_intent(
            state.get("rewritten_query") or state["query"],
            recent_history,
            "",
        )
        logger.info(f"[route_node] intent={intent}")
        return {"intent": intent}

    return route_node


def route_condition(state: AgentState) -> str:
    return state.get("intent", IntentType.CHAT)


def _build_memory_tools(
    state: AgentState,
    retrieval_service: LongMemoryRetrievalService,
) -> list:
    if not bool(get_agent_setting("agent.memory.long_term.enabled", True)):
        return []
    return MemorySkill(
        user_id=state["user_id"],
        session_id=state["session_id"],
        retrieval_service=retrieval_service,
    ).build_tools()


async def _stream_ai_message(model_with_tools, lc_messages: list) -> AIMessage:
    aggregated = None
    async for chunk in model_with_tools.astream(lc_messages):
        aggregated = chunk if aggregated is None else aggregated + chunk

    if aggregated is None:
        response = await model_with_tools.ainvoke(lc_messages)
    else:
        response = message_chunk_to_message(aggregated)
    if not isinstance(response, AIMessage):
        raise TypeError(f"chat_node expected AIMessage, got {type(response)}")
    return response


def _extract_ai_text(message: AIMessage) -> str:
    content = message.content
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and isinstance(block.get("text"), str):
                parts.append(block["text"])
        return "".join(parts)
    return str(content or "")


def make_chat_node(
    memory_mgr: AdvancedMemoryManager,
    runtime_tools_builder: Callable[[AgentState], list] | None = None,
):
    async def chat_node(state: AgentState) -> dict:
        _, recent_history = memory_mgr.get_working_memory(
            state.get("messages", []),
            None,
        )

        system_content = get_chat_prompt()
        system_content += f"\n\n【长期记忆工具使用规则】\n{MEMORY_TOOL_USAGE_INSTRUCTION}"

        lc_messages: list = [SystemMessage(content=system_content)]
        for message in recent_history:
            role = message.get("role")
            content = message.get("content", "")
            if role == "user":
                lc_messages.append(HumanMessage(content=content))
            elif role == "assistant":
                lc_messages.append(AIMessage(content=content))
        lc_messages.append(HumanMessage(content=state.get("rewritten_query") or state["query"]))

        runtime_tools = runtime_tools_builder(state) if runtime_tools_builder else []
        full_response = ""
        if runtime_tools:
            model_with_tools = get_chat_model().bind_tools(runtime_tools)
            tool_node = ToolNode(runtime_tools)
            for _ in range(_CHAT_TOOL_LOOPS):
                ai_message = await _stream_ai_message(model_with_tools, lc_messages)
                lc_messages.append(ai_message)
                if ai_message.tool_calls:
                    tool_result = await tool_node.ainvoke({"messages": lc_messages})
                    tool_messages = tool_result.get("messages", [])
                    if not tool_messages:
                        logger.warning("[chat_node] ToolNode returned no ToolMessage, stop early")
                        break
                    lc_messages.extend(tool_messages)
                    continue
                full_response = _extract_ai_text(ai_message).strip()
                break
        else:
            input_messages = [{"role": "system", "content": system_content}]
            input_messages.extend(recent_history)
            input_messages.append({"role": "user", "content": state.get("rewritten_query") or state["query"]})
            async for chunk in get_chat_model().astream(input_messages):
                if chunk.content:
                    full_response += chunk.content

        logger.info(f"[chat_node] completed, len={len(full_response)}")
        return {
            "final_response": full_response,
            "messages": [
                {"role": "user", "content": state["query"]},
                {"role": "assistant", "content": full_response},
            ],
        }

    return chat_node


def make_rag_node(rag_skill: RAGSkill):
    async def rag_node(state: AgentState) -> dict:
        result = await rag_skill.invoke(
            user_id=state["user_id"],
            query=state.get("rewritten_query") or state["query"],
            session_id=state["session_id"],
        )
        answer = result["answer"]
        logger.info(f"[rag_node] completed, len={len(answer)}")
        return {
            "final_response": answer,
            "messages": [
                {"role": "user", "content": state["query"]},
                {"role": "assistant", "content": answer},
            ],
        }

    return rag_node


def make_task_node(
    tools: list,
    memory_mgr: AdvancedMemoryManager,
    runtime_tools_builder: Callable[[AgentState], list] | None = None,
):
    executor = TaskExecutor(tools, memory_mgr, runtime_tools_builder=runtime_tools_builder)

    async def task_node(state: AgentState) -> dict:
        return await executor.async_execute(state)

    return task_node


def make_summarize_node(memory_mgr: AdvancedMemoryManager):
    async def summarize_node(state: AgentState) -> dict:
        payload: dict[str, Any] = {}
        messages = state.get("messages", [])
        latest_turn = memory_mgr.get_latest_turn(messages)
        current_memory = state.get("structured_memory")

        if latest_turn:
            payload["structured_memory"] = await memory_mgr.async_compress(
                current_memory,
                latest_turn,
                intent=state.get("intent", ""),
            )

        need_compress, _, remaining = memory_mgr.should_compress(messages)
        if need_compress:
            if state.get("archive_persisted"):
                logger.info("[summarize_node] message history exceeded token budget, trimming old turns")
                payload["messages"] = [{"__op__": "replace"}, *remaining]
            else:
                logger.warning(
                    "[summarize_node] skip trimming because latest turn was not archived"
                )

        return payload

    return summarize_node


def make_persist_node(db_svc: RelationalService, archive_store: ConversationArchiveStore):
    async def persist_node(state: AgentState) -> dict:
        archive_enabled = bool(get_agent_setting("agent.memory.long_term.archive_enabled", True))
        thread_id = state.get("thread_id") or build_thread_id(state["user_id"], state["session_id"])
        answer = state.get("final_response", "")
        payload: dict[str, Any] = {"archive_persisted": False}
        try:
            await db_svc.upsert_session(
                session_id=state["session_id"],
                user_id=state["user_id"],
                thread_id=thread_id,
                title=None,
            )

            history_task = db_svc.save_chat_history(
                user_id=state["user_id"],
                session_id=state["session_id"],
                query=state["query"],
                answer=answer,
                intent=state.get("intent", ""),
            )

            if archive_enabled:
                history_ok, turn_id = await asyncio.gather(
                    history_task,
                    archive_store.save_turn(
                        user_id=state["user_id"],
                        session_id=state["session_id"],
                        thread_id=thread_id,
                        query=state["query"],
                        answer=answer,
                        intent=state.get("intent", ""),
                        meta={"rewritten_query": state.get("rewritten_query") or ""},
                    ),
                )
                payload["latest_turn_id"] = turn_id
                payload["archive_persisted"] = True
                if not history_ok:
                    logger.warning("[persist_node] chat_history write failed but archive succeeded")
            else:
                history_ok = await history_task
                logger.warning("[persist_node] long-term archive is disabled; trimming will be skipped")
                if not history_ok:
                    logger.warning("[persist_node] chat_history write failed")
        except Exception as exc:
            logger.error(f"[persist_node] persistence failed: {exc}", exc_info=True)
        return payload

    return persist_node


def make_index_memory_node(vector_index: ConversationVectorIndex):
    async def index_memory_node(state: AgentState) -> dict:
        if not bool(get_agent_setting("agent.memory.long_term.vector_index_enabled", True)):
            logger.info("[index_memory_node] vector indexing disabled")
            return {}

        if not state.get("archive_persisted") or not state.get("latest_turn_id"):
            logger.info("[index_memory_node] no archived turn to index")
            return {}

        try:
            indexed = await vector_index.index_turn(
                user_id=state["user_id"],
                turn_id=state["latest_turn_id"],
            )
            logger.info(f"[index_memory_node] indexed chunks={indexed}")
        except Exception as exc:
            logger.error(
                f"[index_memory_node] indexing failed; vector_indexed remains 0 for rebuild: {exc}",
                exc_info=True,
            )
        return {}

    return index_memory_node


def make_snapshot_node(snapshot_store: SnapshotStore, snapshot_summarizer: SnapshotSummarizer):
    async def snapshot_node(state: AgentState) -> dict:
        if not bool(get_agent_setting("agent.memory.long_term.snapshot_enabled", True)):
            logger.info("[snapshot_node] snapshot disabled")
            return {}
        if not state.get("archive_persisted"):
            logger.info("[snapshot_node] no archived turn for snapshot")
            return {}

        try:
            turn_interval = int(get_agent_setting("agent.memory.long_term.snapshot_turn_interval", 8))
            token_interval = int(get_agent_setting("agent.memory.long_term.snapshot_token_interval", 4000))
            turns = await snapshot_store.get_turns_since_latest_snapshot(
                user_id=state["user_id"],
                session_id=state["session_id"],
                scope="session",
                limit=max(turn_interval, 1) + 50,
            )
            if not turns:
                return {}

            token_count = sum(
                estimate_text_tokens(f"{turn.get('query', '')}\n{turn.get('answer', '')}")
                for turn in turns
            )
            resolution_status = ""
            if isinstance(state.get("structured_memory"), dict):
                resolution_status = str(state["structured_memory"].get("resolution_status") or "")

            trigger_type = ""
            if len(turns) >= turn_interval:
                trigger_type = "turn_count"
            elif token_count >= token_interval:
                trigger_type = "token_count"
            elif resolution_status == "resolved":
                trigger_type = "session_end"

            if not trigger_type:
                logger.info(
                    f"[snapshot_node] skip snapshot turns={len(turns)} tokens={token_count}"
                )
                return {}

            latest = await snapshot_store.get_latest_snapshot(
                user_id=state["user_id"],
                scope="session",
                session_id=state["session_id"],
            )
            previous_summary = latest.get("summary_json") if latest else None
            snapshot_json = await snapshot_summarizer.async_update(
                previous_summary,
                turns,
                trigger_type=trigger_type,
            )
            fallback_sources = [str(turn["turn_id"]) for turn in turns if turn.get("turn_id")]
            source_turn_ids = snapshot_summarizer.collect_source_turn_ids(
                snapshot_json,
                fallback_sources,
            )
            summary_text = snapshot_summarizer.render_summary_text(snapshot_json)
            version = int(latest.get("version", 0)) + 1 if latest else 1
            snapshot_id = await snapshot_store.save_snapshot(
                user_id=state["user_id"],
                session_id=state["session_id"],
                scope="session",
                version=version,
                summary_json=snapshot_json,
                summary_text=summary_text,
                source_turn_ids=source_turn_ids,
                start_time=turns[0].get("created_at"),
                end_time=turns[-1].get("created_at"),
                trigger_type=trigger_type,
            )
            logger.info(
                f"[snapshot_node] saved snapshot={snapshot_id} version={version} trigger={trigger_type}"
            )
        except Exception as exc:
            logger.error(f"[snapshot_node] snapshot update failed: {exc}", exc_info=True)
        return {}

    return snapshot_node


def build_graph(infra: RAGInfraManager) -> StateGraph:
    rewriter = QueryRewriter()
    router = HybridIntentRouter()
    rag_pipeline = EnterpriseRAGPipeline(infra)
    rag_skill = RAGSkill(rag_pipeline)
    memory_mgr = AdvancedMemoryManager()
    db_svc = RelationalService(infra.mysql_pool)
    archive_store = ConversationArchiveStore(infra.mysql_pool)
    vector_index = ConversationVectorIndex(infra.conversation_memory_collection, archive_store)
    snapshot_store = SnapshotStore(infra.mysql_pool)
    snapshot_summarizer = SnapshotSummarizer()
    retrieval_service = LongMemoryRetrievalService(archive_store, vector_index, db_svc, snapshot_store)
    runtime_tools_builder = lambda state: _build_memory_tools(state, retrieval_service)

    builder = StateGraph(AgentState)
    builder.add_node("rewrite", make_rewrite_node(rewriter, memory_mgr))
    builder.add_node("route", make_route_node(router, memory_mgr))
    builder.add_node("chat_node", make_chat_node(memory_mgr, runtime_tools_builder))
    builder.add_node("rag_node", make_rag_node(rag_skill))
    builder.add_node("task_node", make_task_node(build_static_task_tools(), memory_mgr, runtime_tools_builder))
    builder.add_node("persist", make_persist_node(db_svc, archive_store))
    builder.add_node("index_memory", make_index_memory_node(vector_index))
    builder.add_node("maybe_snapshot", make_snapshot_node(snapshot_store, snapshot_summarizer))
    builder.add_node("summarize", make_summarize_node(memory_mgr))

    builder.set_entry_point("rewrite")
    builder.add_edge("rewrite", "route")
    builder.add_conditional_edges(
        "route",
        route_condition,
        {
            IntentType.CHAT: "chat_node",
            IntentType.RAG: "rag_node",
            IntentType.TASK: "task_node",
        },
    )

    for node in ["chat_node", "rag_node", "task_node"]:
        builder.add_edge(node, "persist")

    builder.add_edge("persist", "index_memory")
    builder.add_edge("index_memory", "maybe_snapshot")
    builder.add_edge("maybe_snapshot", "summarize")
    builder.add_edge("summarize", END)
    return builder


class SmartRoutingAgent:
    def __init__(self, infra: RAGInfraManager):
        start = time.perf_counter()
        logger.info("[Agent] assembling SmartRoutingAgent...")
        try:
            checkpointer = RedisSaver(redis_client=infra.redis_client)
            builder = build_graph(infra)
            self.graph = builder.compile(checkpointer=checkpointer)
        except Exception:
            logger.exception("[Agent] assemble failed")
            raise
        logger.info(f"[Agent] SmartRoutingAgent ready in {time.perf_counter() - start:.2f}s")

    async def execute_stream(self, query: str, user_id: int, session_id: str):
        if not session_id or session_id == "default":
            raise ValueError("session_id must be provided explicitly and cannot be 'default'")

        thread_id = build_thread_id(user_id, session_id)
        config = {"configurable": {"thread_id": thread_id}}
        initial_state: AgentState = {
            "messages": [],
            "query": query,
            "user_id": user_id,
            "session_id": session_id,
            "thread_id": thread_id,
        }

        async for event in self.graph.astream_events(initial_state, config=config, version="v2"):
            if event.get("event") == "on_chat_model_stream":
                chunk = event["data"].get("chunk")
                if chunk and hasattr(chunk, "content") and chunk.content:
                    yield chunk.content
