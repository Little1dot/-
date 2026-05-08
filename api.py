"""FastAPI service entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager

import uvicorn
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from agent.react_agent import SmartRoutingAgent
from constants import ResponseCode, SSEEventType
from rag.core_infra import RAGInfraManager
from rag.db_services import RelationalService
from utils.id_generate import build_thread_id, generate_session_id
from utils.logger_handle import logger


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("[Startup] initializing infrastructure...")
    infra = RAGInfraManager()
    await infra.init_async_pools()
    infra.milvus_collection.load()
    infra.conversation_memory_collection.load()

    logger.info("[Startup] building agent...")
    app.state.agent = SmartRoutingAgent(infra)
    app.state.infra = infra
    logger.info("[Startup] service ready")

    yield

    logger.info("[Shutdown] closing pools...")
    await infra.close_pools()
    logger.info("[Shutdown] resources released")


app = FastAPI(
    title="智能客服 Agent API",
    description="企业级流式智能客服接口",
    version="1.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    query: str
    session_id: str = ""
    user_id: int = 1001


class SessionCreateRequest(BaseModel):
    user_id: int
    title: str = "新对话"


def get_db_svc() -> RelationalService:
    infra: RAGInfraManager = app.state.infra
    return RelationalService(infra.mysql_pool)


@app.post("/v1/chat/completions")
async def chat_stream(request: ChatRequest):
    agent: SmartRoutingAgent = app.state.agent
    session_id = request.session_id or generate_session_id()

    async def event_generator():
        try:
            async for chunk in agent.execute_stream(
                query=request.query,
                user_id=request.user_id,
                session_id=session_id,
            ):
                yield {"event": SSEEventType.MESSAGE, "data": chunk}

            yield {"event": SSEEventType.SESSION, "data": session_id}
            yield {"event": SSEEventType.DONE, "data": SSEEventType.DONE_MARKER}
        except Exception as exc:
            logger.error(f"[API] stream generation failed: {exc}", exc_info=True)
            yield {"event": SSEEventType.ERROR, "data": str(exc)}

    return EventSourceResponse(event_generator())


@app.get("/v1/sessions")
async def get_sessions(
    user_id: int = 1001,
    db_svc: RelationalService = Depends(get_db_svc),
):
    sessions = await db_svc.get_user_sessions(user_id)
    return {"code": ResponseCode.SUCCESS, "data": sessions}


@app.get("/v1/sessions/{session_id}/messages")
async def get_session_messages(
    session_id: str,
    user_id: int = 1001,
    db_svc: RelationalService = Depends(get_db_svc),
):
    messages = await db_svc.get_session_messages(user_id=user_id, session_id=session_id)
    return {"code": ResponseCode.SUCCESS, "data": messages}


@app.post("/v1/sessions")
async def create_session(
    request: SessionCreateRequest,
    db_svc: RelationalService = Depends(get_db_svc),
):
    session_id = generate_session_id()
    await db_svc.upsert_session(
        session_id=session_id,
        user_id=request.user_id,
        thread_id=build_thread_id(request.user_id, session_id),
        title=request.title,
    )
    return {"code": ResponseCode.SUCCESS, "data": {"session_id": session_id}}


@app.get("/v1/health")
async def health_check():
    return {"status": "ok"}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="info")
