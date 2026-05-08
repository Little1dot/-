"""Streamlit frontend."""

from __future__ import annotations

import uuid

import requests
import streamlit as st

from constants import SSEEventType

API_BASE = "http://localhost:8000/v1"
DEFAULT_USER_ID = 1001


def fetch_sessions(user_id: int) -> list:
    try:
        response = requests.get(f"{API_BASE}/sessions", params={"user_id": user_id}, timeout=5)
        if response.status_code == 200:
            return response.json().get("data", [])
    except Exception as exc:
        st.sidebar.warning(f"无法获取会话列表: {exc}")
    return []


def fetch_session_messages(session_id: str, user_id: int) -> list:
    if not session_id:
        return []
    try:
        response = requests.get(
            f"{API_BASE}/sessions/{session_id}/messages",
            params={"user_id": user_id},
            timeout=5,
        )
        if response.status_code == 200:
            return response.json().get("data", [])
    except Exception as exc:
        st.sidebar.warning(f"无法获取会话消息: {exc}")
    return []


def create_session_api(user_id: int, title: str = "新对话") -> str:
    try:
        response = requests.post(
            f"{API_BASE}/sessions",
            json={"user_id": user_id, "title": title},
            timeout=5,
        )
        if response.status_code == 200:
            return response.json()["data"]["session_id"]
    except Exception as exc:
        st.sidebar.error(f"创建会话失败: {exc}")
    return str(uuid.uuid4())[:8]


def stream_chat(query: str, session_id: str, user_id: int):
    url = f"{API_BASE}/chat/completions"
    payload = {"query": query, "session_id": session_id, "user_id": user_id}

    try:
        with requests.post(url, json=payload, stream=True, timeout=120) as response:
            response.raise_for_status()
            event_name = SSEEventType.MESSAGE
            data_lines: list[str] = []

            def handle_sse_event(name: str, data: str):
                if name == SSEEventType.SESSION:
                    st.session_state["session_id"] = data
                    return None
                if name == SSEEventType.DONE or data == SSEEventType.DONE_MARKER:
                    return None
                if name == SSEEventType.ERROR:
                    return f"\n[服务异常]: {data}"
                return data

            for raw in response.iter_lines(decode_unicode=True):
                line = (raw or "").rstrip("\r")
                if not line:
                    if data_lines:
                        payload_text = "\n".join(data_lines)
                        chunk = handle_sse_event(event_name, payload_text)
                        if chunk is not None:
                            yield chunk
                    event_name = SSEEventType.MESSAGE
                    data_lines = []
                    continue

                if line.startswith(":"):
                    continue
                if line.startswith("event:"):
                    event_name = line[6:].strip() or SSEEventType.MESSAGE
                elif line.startswith("data:"):
                    data_lines.append(line[5:].lstrip())

            if data_lines:
                payload_text = "\n".join(data_lines)
                chunk = handle_sse_event(event_name, payload_text)
                if chunk is not None:
                    yield chunk
    except Exception as exc:
        yield f"\n[请求异常]: {exc}"


st.set_page_config(page_title="智能客服", page_icon="🤖", layout="wide")
st.title("🤖 智能客服")
st.caption("基于 LangGraph + RAG 的企业级智能客服系统")
st.divider()

if "session_id" not in st.session_state:
    st.session_state["session_id"] = create_session_api(DEFAULT_USER_ID)
if "messages" not in st.session_state:
    st.session_state["messages"] = fetch_session_messages(st.session_state["session_id"], DEFAULT_USER_ID)

with st.sidebar:
    st.subheader("🧵 会话管理")

    if st.button("➕ 新建对话", use_container_width=True):
        new_session_id = create_session_api(DEFAULT_USER_ID)
        st.session_state["session_id"] = new_session_id
        st.session_state["messages"] = []
        st.rerun()

    st.divider()
    sessions = fetch_sessions(DEFAULT_USER_ID)
    session_ids = [session["session_id"] for session in sessions]
    session_titles = {
        session["session_id"]: session["title"] or session["session_id"]
        for session in sessions
    }

    if session_ids:
        current_session = st.session_state.get("session_id")
        default_index = session_ids.index(current_session) if current_session in session_ids else 0
        selected = st.selectbox(
            "历史会话",
            options=session_ids,
            index=default_index,
            format_func=lambda session_id: session_titles.get(session_id, session_id),
        )
        if selected != current_session:
            st.session_state["session_id"] = selected
            st.session_state["messages"] = fetch_session_messages(selected, DEFAULT_USER_ID)
            st.rerun()

st.caption(f"当前会话：`{st.session_state['session_id']}`")

for message in st.session_state["messages"]:
    st.chat_message(message["role"]).write(message["content"])

prompt = st.chat_input("请描述您遇到的扫地机问题，或输入指令...")

if prompt:
    st.chat_message("user").write(prompt)
    st.session_state["messages"].append({"role": "user", "content": prompt})

    chunks_cache: list[str] = []

    def _capture(generator, cache: list[str]):
        for chunk in generator:
            cache.append(chunk)
            yield chunk

    stream = stream_chat(prompt, st.session_state["session_id"], DEFAULT_USER_ID)
    with st.spinner("小智思考中..."):
        st.chat_message("assistant").write_stream(_capture(stream, chunks_cache))

    if chunks_cache:
        full_reply = "".join(chunks_cache)
        st.session_state["messages"].append({"role": "assistant", "content": full_reply})
