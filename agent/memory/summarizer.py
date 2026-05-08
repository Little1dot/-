"""Incrementally merge dialogue turns into structured memory."""

from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.prompts import PromptTemplate

from agent.memory.prompt.summarizer_prompt import get_summary_prompt
from agent.memory.schema import normalize_structured_memory
from model.factory import get_chat_model
from utils.logger_handle import logger


class MemorySummarizer:
    def __init__(self) -> None:
        self.summary_prompt = PromptTemplate.from_template(get_summary_prompt())

    async def async_compress(
        self,
        old_memory: dict[str, Any] | None,
        popped_messages: list[dict[str, Any]],
        intent: str = "",
    ) -> dict[str, Any]:
        if not popped_messages:
            memory = normalize_structured_memory(old_memory)
            if intent:
                memory["last_intent"] = intent
            return memory

        old_memory = normalize_structured_memory(old_memory)
        messages_text = "\n".join(
            f"{message.get('role', 'unknown')}: {message.get('content', '')}"
            for message in popped_messages
        )

        try:
            logger.info("[MemorySummarizer] Updating structured memory from latest turn...")
            result = await get_chat_model().ainvoke(
                self.summary_prompt.format(
                    old_memory=json.dumps(old_memory, ensure_ascii=False, indent=2),
                    intent=intent or "unknown",
                    popped_messages=messages_text,
                )
            )
            new_memory = self._extract_json(result.content)
            if intent:
                new_memory["last_intent"] = intent
            normalized = normalize_structured_memory(new_memory)
            logger.info("[MemorySummarizer] Structured memory updated")
            return normalized
        except Exception as exc:
            logger.error(f"[MemorySummarizer] Failed to update structured memory: {exc}")
            fallback = normalize_structured_memory(old_memory)
            if intent:
                fallback["last_intent"] = intent
            return fallback

    @staticmethod
    def _extract_json(content: Any) -> dict[str, Any]:
        text = content if isinstance(content, str) else str(content)
        text = text.strip()

        fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
        if fenced:
            text = fenced.group(1)

        try:
            data = json.loads(text)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass

        match = re.search(r"\{.*\}", text, re.S)
        if match:
            data = json.loads(match.group(0))
            if isinstance(data, dict):
                return data

        raise ValueError("model output does not contain valid JSON")
