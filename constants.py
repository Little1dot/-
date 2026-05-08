"""
constants.py —— 全局常量定义。

集中管理字符串常量、枚举值，避免硬编码散布各处。
"""

# SSE 事件类型
class SSEEventType:
    MESSAGE = "message"
    SESSION = "session"
    DONE = "done"
    ERROR = "error"
    DONE_MARKER = "[DONE]"


# 路由意图类型
class IntentType:
    CHAT = "chat"           # 闲聊
    RAG = "rag"             # 知识库查询
    TASK = "task"           # 工具调用/任务执行
    REPORT = "report"       # 报告生成


# 数据库状态
class DocumentStatus:
    READY = "ready"         # 就绪可用
    PROCESSING = "processing"
    FAILED = "failed"


# 用户权限
class UserPermission:
    DELETED = 0             # 未删除（逻辑删除标记）
    ACTIVE = 1              # 活跃


# Agent 配置
class AgentConfig:
    MAX_RETRIES = 6         # task_node 最大重试次数
    SEMANTIC_CACHE_THRESHOLD = 0.95
    MEMORY_COMPRESS_THRESHOLD = 20  # 消息数超过此值触发压缩


# API 响应状态码
class ResponseCode:
    SUCCESS = 200
    BAD_REQUEST = 400
    UNAUTHORIZED = 401
    NOT_FOUND = 404
    SERVER_ERROR = 500
