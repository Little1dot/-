"""Backward-compatible imports for long-term memory tools.

The concrete implementation now lives in ``agent.skills.memory_skill`` so
memory retrieval can be managed consistently as a runtime-bound Skill.
"""

from __future__ import annotations

from agent.skills.memory_skill import (
    MEMORY_TOOL_USAGE_INSTRUCTION,
    LongMemoryToolFactory,
    MemorySkill,
)

__all__ = [
    "MEMORY_TOOL_USAGE_INSTRUCTION",
    "LongMemoryToolFactory",
    "MemorySkill",
]
