"""Conversation memory manager with token-budget windows and structured memory."""

from __future__ import annotations

from typing import Any

from agent.memory.schema import normalize_structured_memory, render_structured_memory
from utils.config_handler import get_agent_setting
from utils.token_counter import estimate_messages_tokens


class AdvancedMemoryManager:
    def __init__(self) -> None:
        self.summarizer = None
        self.max_window_tokens = int(get_agent_setting("agent.memory.max_window_tokens", 1200))
        self.overflow_tokens = int(get_agent_setting("agent.memory.overflow_tokens", 2400))
        self.target_tokens_after_compress = int(
            get_agent_setting("agent.memory.target_tokens_after_compress", 1200)
        )
        self.min_recent_turns = int(get_agent_setting("agent.memory.min_recent_turns", 2))

    def get_working_memory(
        self,
        messages: list[dict[str, Any]],
        structured_memory: dict[str, Any] | None,
        max_tokens: int | None = None,
        min_recent_turns: int | None = None,
    ) -> tuple[str, list[dict[str, Any]]]:
        max_tokens = max_tokens or self.max_window_tokens
        min_recent_turns = min_recent_turns or self.min_recent_turns
        memory_snapshot = render_structured_memory(structured_memory)
        if not messages:
            return memory_snapshot, []

        turns = self._split_turns(messages)
        selected_turns: list[list[dict[str, Any]]] = []
        current_tokens = 0

        for turn_index, turn in enumerate(reversed(turns), start=1):
            turn_tokens = estimate_messages_tokens(turn)
            if turn_index > min_recent_turns and current_tokens + turn_tokens > max_tokens:
                break
            selected_turns.insert(0, turn)
            current_tokens += turn_tokens

        if not selected_turns and turns:
            selected_turns = [turns[-1]]

        recent_history = self._flatten_turns(selected_turns)
        return memory_snapshot, recent_history

    def should_compress(
        self,
        messages: list[dict[str, Any]],
        overflow_tokens: int | None = None,
        target_tokens: int | None = None,
        min_recent_turns: int | None = None,
    ) -> tuple[bool, list[dict[str, Any]], list[dict[str, Any]]]:
        overflow_tokens = overflow_tokens or self.overflow_tokens
        target_tokens = target_tokens or self.target_tokens_after_compress
        min_recent_turns = min_recent_turns or self.min_recent_turns
        total_tokens = estimate_messages_tokens(messages)
        if total_tokens <= overflow_tokens:
            return False, [], messages

        turns = self._split_turns(messages)
        if len(turns) <= min_recent_turns:
            return False, [], messages

        remaining_turns = list(turns)
        popped_turns: list[list[dict[str, Any]]] = []

        while len(remaining_turns) > min_recent_turns:
            remaining_messages = self._flatten_turns(remaining_turns)
            if estimate_messages_tokens(remaining_messages) <= target_tokens:
                break
            popped_turns.append(remaining_turns.pop(0))

        if not popped_turns:
            return False, [], messages

        return True, self._flatten_turns(popped_turns), self._flatten_turns(remaining_turns)

    def get_latest_turn(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        turns = self._split_turns(messages)
        return turns[-1] if turns else []

    async def async_compress(
        self,
        old_memory: dict[str, Any] | None,
        popped_messages: list[dict[str, Any]],
        intent: str = "",
    ) -> dict[str, Any]:
        if self.summarizer is None:
            from agent.memory.summarizer import MemorySummarizer

            self.summarizer = MemorySummarizer()
        return await self.summarizer.async_compress(old_memory, popped_messages, intent)

    @staticmethod
    def normalize_structured_memory(memory: dict[str, Any] | None) -> dict[str, Any]:
        return normalize_structured_memory(memory)

    @staticmethod
    def _split_turns(messages: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
        turns: list[list[dict[str, Any]]] = []
        current_turn: list[dict[str, Any]] = []

        for message in messages:
            role = message.get("role")
            if role == "user" and current_turn:
                turns.append(current_turn)
                current_turn = [message]
            else:
                current_turn.append(message)

        if current_turn:
            turns.append(current_turn)
        return turns

    @staticmethod
    def _flatten_turns(turns: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
        return [message for turn in turns for message in turn]
