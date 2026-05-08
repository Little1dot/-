# MemorySkill

## 作用

封装长期记忆检索工具，并在每次请求时绑定当前 `user_id`、`session_id` 和 `retrieval_service`。

## 包含工具

- `search_conversation_memory(query: str, scope: str = "current_session", top_k: int = 5) -> str`
- `get_conversation_turns(turn_ids: list[str] | None = None, session_id: str | None = None, limit: int = 10) -> str`
- `get_memory_snapshot(scope: str = "session", session_id: str | None = None) -> str`
- `list_user_sessions(limit: int = 10) -> str`

## 适用场景

仅当用户问题依赖历史信息、跨会话上下文、过去提到的设备/故障/偏好时使用。

## 不适用场景

如果问题可以仅凭当前轮输入回答，不要调用长期记忆工具。

## 注意事项

- 该 Skill 是运行时 Skill，不应放入静态 `registry.py`。
- 不要臆造历史；检索不到时应明确说明未找到相关历史。
- 返回值为 JSON 字符串。
