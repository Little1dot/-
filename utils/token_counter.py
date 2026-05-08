"""Utility helpers for lightweight token estimation."""

from __future__ import annotations

import math
import re
from typing import Any

_TOKEN_PIECE_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]|[^\s]")


def _message_content_to_text(content: Any) -> str:
    if content is None:
        return ""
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
    return str(content)


def estimate_text_tokens(text: str) -> int:
    """Estimate token count without depending on provider-specific tokenizers."""
    if not text:
        return 0

    total = 0
    for piece in _TOKEN_PIECE_RE.findall(text):
        if len(piece) == 1 and "\u4e00" <= piece <= "\u9fff":
            total += 1
        elif piece.isascii() and (piece.replace("_", "").isalnum()):
            total += max(1, math.ceil(len(piece) / 4))
        else:
            total += 1
    return total


def estimate_message_tokens(message: dict[str, Any]) -> int:
    role = str(message.get("role", ""))
    content = _message_content_to_text(message.get("content", ""))
    return 4 + estimate_text_tokens(role) + estimate_text_tokens(content)


def estimate_messages_tokens(messages: list[dict[str, Any]]) -> int:
    return sum(estimate_message_tokens(message) for message in messages)
