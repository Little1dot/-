"""Skill registry for assembling LangChain tools."""

from __future__ import annotations

from agent.skills.basic_tool_skill import BasicToolSkill
from agent.skills.external_data_skill import ExternalDataSkill
from agent.skills.report_skill import ReportSkill


STATIC_TASK_SKILLS = [
    BasicToolSkill,
    ExternalDataSkill,
    ReportSkill,
]


def build_static_task_tools() -> list:
    """Build tools from skills that do not require per-request runtime binding."""
    tools: list = []
    for skill_cls in STATIC_TASK_SKILLS:
        tools.extend(skill_cls().build_tools())
    return tools
