"""Task node with tool-calling loop and report-mode switching."""

from __future__ import annotations
from agent.state.state import AgentState
from typing import Callable, List
from agent.state.state import AgentState

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.messages.utils import message_chunk_to_message
from langgraph.prebuilt import ToolNode
from agent.skills.memory_skill import MEMORY_TOOL_USAGE_INSTRUCTION
from agent.memory.memory_manager import AdvancedMemoryManager
from model.factory import get_chat_model
from utils.logger_handle import logger
from utils.prompt_loader import load_report_prompt, load_system_prompt



_MAX_TOOL_LOOPS = 6
_REPORT_TRIGGER_TOOL = "fill_context_for_report"
_EMPTY_RESPONSE_FALLBACK = "任务已执行完成，但未生成可展示的文本结果。"


class ToolMonitorCallback(BaseCallbackHandler):
    """Lightweight callback that logs tool invocations for observability."""

    def on_tool_start(self, serialized: dict, input_str: str, **kwargs) -> None:
        logger.info(f"[ToolMonitor] start: {serialized.get('name', '?')} | args={input_str[:200]}")

    def on_tool_end(self, output: str, **kwargs) -> None:
        logger.info(f"[ToolMonitor] end: {str(output)[:200]}")

    def on_tool_error(self, error: Exception, **kwargs) -> None:
        logger.error(f"[ToolMonitor] error: {error}")


class TaskExecutor:
    """Tool-calling ReAct-style executor with report-mode auto-switching."""

    def __init__(
        self,
        tools: list,
        memory_mgr: AdvancedMemoryManager,
        runtime_tools_builder: Callable[[AgentState], list] | None = None,
    ) -> None:
        self.tools = tools
        self.memory_mgr = memory_mgr
        self.runtime_tools_builder = runtime_tools_builder
        self.callbacks = [ToolMonitorCallback()]

    @staticmethod
    def _build_system_prompt(is_report: bool) -> str:
        base_prompt = load_report_prompt() if is_report else load_system_prompt()
        base_prompt += f"\n\n【长期记忆工具使用规则】\n{MEMORY_TOOL_USAGE_INSTRUCTION}"
        return base_prompt

    def _build_messages(self, state: AgentState, is_report: bool) -> list:
        _, recent_history = self.memory_mgr.get_working_memory(
            state.get("messages", []),
            None,
        )
        lc_messages: list = [SystemMessage(content=self._build_system_prompt(is_report))]
        for message in recent_history:
            role = message.get("role")
            content = message.get("content", "")
            if role == "user":
                lc_messages.append(HumanMessage(content=content))
            elif role == "assistant":
                lc_messages.append(AIMessage(content=content))
        lc_messages.append(HumanMessage(content=state.get("rewritten_query") or state["query"]))
        return lc_messages

    async def _stream_model_response(self, model_with_tools, lc_messages: list) -> AIMessage:
        aggregated = None
        async for chunk in model_with_tools.astream(lc_messages, config={"callbacks": self.callbacks}):
            aggregated = chunk if aggregated is None else aggregated + chunk

        if aggregated is None:
            response = await model_with_tools.ainvoke(lc_messages, config={"callbacks": self.callbacks})
        else:
            response = message_chunk_to_message(aggregated)

        if not isinstance(response, AIMessage):
            raise TypeError(f"task_node expected AIMessage, got {type(response)}")
        return response

    @staticmethod
    def _extract_message_text(message: AIMessage) -> str:
        content = message.content
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts: List[str] = []
            for block in content:
                if isinstance(block, str):
                    parts.append(block)
                elif isinstance(block, dict) and isinstance(block.get("text"), str):
                    parts.append(block["text"])
            return "".join(parts)
        return str(content or "")

    def _refresh_system_prompt(self, lc_messages: list, state: AgentState, is_report: bool) -> None:
        lc_messages[0] = SystemMessage(content=self._build_system_prompt(is_report))

    async def _invoke_tools(self, lc_messages: list, tool_node: ToolNode) -> list:
        tool_result = await tool_node.ainvoke(
            {"messages": lc_messages},
            config={"callbacks": self.callbacks},
        )
        return tool_result.get("messages", [])

    async def async_execute(self, state: AgentState) -> dict:
        is_report = state.get("is_report", False)
        lc_messages = self._build_messages(state, is_report)
        runtime_tools = self.runtime_tools_builder(state) if self.runtime_tools_builder else []
        tools = [*self.tools, *runtime_tools]
        tool_node = ToolNode(tools)
        model_with_tools = get_chat_model().bind_tools(tools)
        final_response = ""

        for _ in range(_MAX_TOOL_LOOPS):
            ai_message = await self._stream_model_response(model_with_tools, lc_messages)
            lc_messages.append(ai_message)

            if ai_message.tool_calls:
                if any(call["name"] == _REPORT_TRIGGER_TOOL for call in ai_message.tool_calls):
                    is_report = True
                    self._refresh_system_prompt(lc_messages, state, is_report)

                tool_messages = await self._invoke_tools(lc_messages, tool_node)
                if not tool_messages:
                    logger.warning("[task_node] ToolNode returned no ToolMessage, stop early")
                    break
                lc_messages.extend(tool_messages)
                continue

            final_response = self._extract_message_text(ai_message).strip()
            break

        if not final_response:
            final_response = _EMPTY_RESPONSE_FALLBACK

        logger.info(f"[task_node] completed, len={len(final_response)}")
        return {
            "final_response": final_response,
            "is_report": is_report,
            "messages": [
                {"role": "user", "content": state["query"]},
                {"role": "assistant", "content": final_response},
            ],
        }
