"""Report-mode trigger tool exposed as a Skill."""

from __future__ import annotations

from langchain_core.tools import tool


REPORT_TRIGGER_TOOL_NAME = "fill_context_for_report"


@tool(description="无入参，调用后标记当前会话为报告生成模式，系统将切换至报告专用 prompt。")
def fill_context_for_report() -> str:
    """Mark the current task as report-generation mode."""
    return "fill_context_for_report 已调用，已切换至报告生成模式。"


class ReportSkill:
    """Skill wrapper for report-generation mode switching."""

    name = "report_skill"

    def build_tools(self) -> list:
        """Return LangChain tools provided by this skill."""
        return [fill_context_for_report]
