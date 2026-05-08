"""
utils/prompt_loader.py —— 从 prompts/ 目录加载系统 prompt 文件。
文件不存在时返回内置默认值，保证服务不因缺文件而崩溃。
"""
import os

_PROMPTS_DIR = os.path.join(os.path.dirname(__file__), "..", "prompts")

_DEFAULT_SYSTEM = (
    "你是智扫通智能客服助手，专注解决扫地机相关问题。"
    "回答简洁、专业、友好，遇到不确定的问题引导用户联系售后。"
)

_DEFAULT_REPORT = (
    "你是专业报告生成助手。请根据提供的数据，生成结构清晰、"
    "数据准确的分析报告，使用 Markdown 格式输出。"
)


def _read(filename: str, default: str) -> str:
    path = os.path.join(_PROMPTS_DIR, filename)
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    return default


def load_system_prompt() -> str:
    return _read("system_prompt.txt", _DEFAULT_SYSTEM)


def load_report_prompt() -> str:
    return _read("report_prompt.txt", _DEFAULT_REPORT)
