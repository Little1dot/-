"""Session and thread identifier helpers."""

from __future__ import annotations

import uuid


def generate_session_id() -> str:
    """Generate a short session id."""
    return str(uuid.uuid4())[:8]


def build_thread_id(user_id: int, session_id: str) -> str:
    """Create a stable LangGraph thread id for one user-session pair."""
    return f"u{user_id}:s{session_id}"
