# 上下文管理系统改造实施报告

> 项目：`智能客服-v2`  
> 改造主题：短期滑动窗口 + 长期可检索记忆双层架构  
> 方案来源：`MEMORY_CONTEXT_OPTIMIZATION_PLAN.md`

---

## 1. 整体修改概述

本次改造围绕“短期记忆 + 长期记忆”双层上下文管理体系展开。

改造前，系统主要依赖：

- LangGraph state / Redis checkpoint 中的 `messages`
- `structured_memory`
- 每轮对话后的 summarizer 压缩

存在的问题是：

- 历史对话被裁剪后，运行态中无法回溯原文；
- 跨 session 没有统一长期记忆；
- `structured_memory` 会被全量注入 prompt，造成 token 浪费；
- 结构化记忆缺少来源、版本和可追溯信息。

改造后，系统形成了：

```text
短期记忆：
  LangGraph state.messages 最近 N 轮原始对话

长期记忆：
  MySQL conversation_turns / conversation_messages 原文归档
  Milvus conversation_memory_chunks 向量索引
  MySQL memory_snapshots 结构化快照

LLM 使用方式：
  默认只接收短期窗口
  需要历史时通过长期记忆工具按需检索
```

核心原则：

1. **先归档，再裁剪**：短期窗口裁剪不影响 MySQL 长期归档。
2. **多用户隔离**：所有长期记忆 DAO、检索、工具调用均强制 `user_id`。
3. **按需检索**：从 Phase 5 起，不再把完整 `structured_memory` 注入 prompt。
4. **可恢复**：向量索引失败后通过 `vector_indexed = 0` 和 rebuild 脚本恢复。
5. **可追溯**：snapshot 中关键事实保留 `source_turn_ids`。

---

## 2. Phase 0：编码与基线检查

### 2.1 修改内容

修改文件：

- `rag/prompt/rag_prompt.py`

删除文件：

- `temp_write_check.txt`

具体修改：

- 修复 `rag/prompt/rag_prompt.py` 中未转义中文双引号导致的 Python 语法错误；
- 删除带 UTF-8 BOM 的临时文件 `temp_write_check.txt`；
- 执行全仓 UTF-8、BOM、AST、乱码标记扫描。

### 2.2 修改目标

- 确保项目源码可以正常通过 Python AST 解析；
- 确保新增/修改文件均为 UTF-8 无 BOM；
- 为后续上下文管理改造建立可运行基线。

### 2.3 测试方式

执行：

```powershell
python -m scripts.smoke_test_history_context
```

并通过脚本扫描：

- UTF-8 解码；
- UTF-8 BOM；
- Python AST parse；
- 常见中文乱码标记。

测试结果：

```text
Smoke test result: PASS
UTF-8 扫描通过
BOM 扫描通过
AST parse 通过
```

---

## 3. Phase 1：长期归档

### 3.1 修改内容

新增文件：

- `agent/memory/archive_store.py`

修改文件：

- `scripts/init_db.py`
- `agent/react_agent.py`
- `agent/state/state.py`
- `config.yaml`

新增核心类：

```python
ConversationArchiveStore
```

新增 MySQL 表：

```sql
conversation_turns
conversation_messages
```

新增配置：

```yaml
agent:
  memory:
    long_term:
      enabled: true
      archive_enabled: true
      vector_index_enabled: true
      snapshot_enabled: true
      retrieval_top_k: 5
      retrieval_scope_default: "current_session"
      snapshot_turn_interval: 8
      snapshot_token_interval: 4000
      max_tool_return_tokens: 1200
```

Graph 顺序调整为：

```text
chat/rag/task -> persist -> summarize -> END
```

并在 `summarize_node` 中增加保护：

```text
只有 archive_persisted=True 时才允许裁剪短期窗口
```

### 3.2 修改目标

- 将每轮原始 user / assistant 对话归档到 MySQL；
- 保证短期窗口裁剪不会造成原文丢失；
- 为 Phase 2 的向量索引提供 `vector_indexed` 恢复标记；
- 为后续 snapshot 提供可追溯的 `turn_id`。

### 3.3 测试方式

执行：

```powershell
python -m scripts.smoke_test_history_context
```

执行本地单元检查：

- `ConversationArchiveStore._require_user_id`
- `turn_id` 生成格式
- Graph 顺序静态检查

部署环境需要执行：

```powershell
python -m scripts.init_db
```

验证表：

```sql
SHOW TABLES LIKE 'conversation_turns';
SHOW TABLES LIKE 'conversation_messages';
```

---

## 4. Phase 2：向量索引

### 4.1 修改内容

新增文件：

- `agent/memory/vector_index.py`
- `scripts/rebuild_conversation_memory_index.py`

修改文件：

- `rag/config.py`
- `rag/core_infra.py`
- `scripts/init_db.py`
- `api.py`
- `agent/react_agent.py`

新增 Milvus 集合：

```text
conversation_memory_chunks
```

新增配置项：

```python
conversation_memory_collection_name = "conversation_memory_chunks"
```

新增 Graph 节点：

```text
index_memory
```

Graph 顺序调整为：

```text
chat/rag/task -> persist -> index_memory -> summarize -> END
```

新增 rebuild 脚本：

```powershell
python -m scripts.rebuild_conversation_memory_index --user-id 1001
```

### 4.2 修改目标

- 将长期归档的对话 turn 写入 Milvus 向量索引；
- 支持后续语义检索历史对话；
- 索引成功后才将 `conversation_turns.vector_indexed` 标记为 `1`；
- 索引失败时保留 `vector_indexed = 0`，由 rebuild 脚本恢复。

### 4.3 测试方式

执行：

```powershell
python -m scripts.smoke_test_history_context
python -m scripts.rebuild_conversation_memory_index --help
```

执行本地测试：

- `ConversationVectorIndex._require_user_id`
- chunk 生成逻辑；
- fake Milvus collection 插入测试；
- rebuild 脚本 `--user-id` 必填检查。

部署环境验证：

```powershell
python -m scripts.init_db
python -m scripts.rebuild_conversation_memory_index --user-id 1001
```

---

## 5. Phase 3：长期记忆工具

### 5.1 修改内容

新增文件：

- `agent/memory/retrieval_service.py`
- `agent/memory/tools.py`

修改文件：

- `agent/memory/vector_index.py`
- `agent/react_agent.py`
- `agent/task/task.py`

新增服务：

```python
LongMemoryRetrievalService
```

新增工具工厂：

```python
LongMemoryToolFactory
```

新增长期记忆工具：

```text
search_conversation_memory
get_conversation_turns
get_memory_snapshot
list_user_sessions
```

新增 prompt 说明：

```text
你可以使用长期记忆工具检索用户历史对话和结构化快照。
仅当用户的问题依赖历史、跨会话信息、曾经提到的设备/故障/偏好时才调用记忆工具。
不要臆造历史；如果检索不到，请明确说明未找到相关历史。
```

### 5.2 修改目标

- 让 LLM 按需检索长期记忆，而不是被动接收全部历史；
- 支持当前 session 和跨 session 的历史检索；
- 支持通过 `turn_id` 回查原始对话；
- 为后续 snapshot 工具读取预留入口；
- 所有工具绑定当前 `user_id` 和 `session_id`，防止跨用户数据泄露。

### 5.3 测试方式

执行：

```powershell
python -m scripts.smoke_test_history_context
```

执行本地测试：

- `LongMemoryRetrievalService` fake service 测试；
- `LongMemoryToolFactory` 工具名称检查；
- tool `ainvoke` 检查；
- Milvus 检索 expr 检查：

```text
user_id == 1001
user_id == 1001 and session_id == "s1"
```

---

## 6. Phase 4：Snapshot

### 6.1 修改内容

新增文件：

- `agent/memory/snapshot_store.py`
- `agent/memory/snapshot_summarizer.py`

修改文件：

- `scripts/init_db.py`
- `agent/react_agent.py`
- `agent/memory/retrieval_service.py`

新增 MySQL 表：

```sql
memory_snapshots
```

新增 Graph 节点：

```text
maybe_snapshot
```

Graph 顺序调整为：

```text
chat/rag/task -> persist -> index_memory -> maybe_snapshot -> summarize -> END
```

新增核心类：

```python
SnapshotStore
SnapshotSummarizer
```

### 6.2 修改目标

- 周期性从长期归档对话中生成结构化快照；
- snapshot 持久化到 MySQL，而不是写入 LangGraph state；
- 每条关键事实尽量保留 `source_turn_ids`；
- `get_memory_snapshot` 工具改为读取真实 snapshot；
- 支持按 turn 数、token 数和解决状态触发 snapshot。

### 6.3 测试方式

执行：

```powershell
python -m scripts.smoke_test_history_context
```

执行本地测试：

- `SnapshotStore._require_user_id`
- `SnapshotSummarizer._fallback_snapshot`
- `source_turn_ids` 收集检查；
- `memory_snapshots` 表结构静态检查；
- Graph 节点顺序静态检查。

部署环境验证：

```powershell
python -m scripts.init_db
```

验证表：

```sql
SHOW TABLES LIKE 'memory_snapshots';
```

---

## 7. Phase 5：取消全量 `structured_memory` 注入

### 7.1 修改内容

修改文件：

- `agent/react_agent.py`
- `agent/task/task.py`

具体修改：

- `rewrite_node` 不再传入结构化记忆渲染文本；
- `route_node` 不再传入结构化记忆渲染文本；
- `chat_node` 不再拼接完整 `structured_memory`；
- `task_node` 不再拼接完整 `structured_memory`；
- 保留短期窗口；
- 保留长期记忆工具使用说明；
- 保留 `summarize_node` 中对 `structured_memory` 的兼容性更新，但它不再进入 prompt。

### 7.2 修改目标

- 避免每轮被动注入完整结构化记忆；
- 降低 prompt token 消耗；
- 减少旧记忆对当前问题的干扰；
- 让长期记忆只通过工具按需检索。

### 7.3 测试方式

执行：

```powershell
python -m scripts.smoke_test_history_context
```

执行静态检查：

- `chat_node` prompt 中不包含 `【结构化记忆】`；
- `task_node` prompt 中不包含 `【结构化记忆】`；
- `rewrite_node` 传入空 memory summary；
- `route_node` 传入空 memory summary；
- `MEMORY_TOOL_USAGE_INSTRUCTION` 仍存在。

---

## 8. 当前最终链路

改造后的主流程：

```text
rewrite
  ↓
route
  ↓
chat_node / rag_node / task_node
  ↓
persist
  ↓
index_memory
  ↓
maybe_snapshot
  ↓
summarize
  ↓
END
```

其中：

- `persist`：保存 `chat_history`、`conversation_turns`、`conversation_messages`；
- `index_memory`：写入 `conversation_memory_chunks`；
- `maybe_snapshot`：生成 `memory_snapshots`；
- `summarize`：保留兼容性 structured memory 更新和短期窗口裁剪；
- `chat_node/task_node`：可通过工具检索长期记忆。

---

## 9. 部署与验证建议

### 9.1 启动依赖

需要确保以下服务可用：

```text
MySQL
Redis
Milvus
Embedding 模型
Chat 模型
```

当前你运行：

```powershell
python -m scripts.init_db
```

失败原因是 MySQL 未连接成功：

```text
Can't connect to MySQL server on 'localhost'
```

这属于环境依赖问题，不是表结构 SQL 问题。

### 9.2 初始化数据库

确认 MySQL 启动并配置 `.env` 后执行：

```powershell
python -m scripts.init_db
```

### 9.3 重建长期记忆索引

如已有历史归档数据，可执行：

```powershell
python -m scripts.rebuild_conversation_memory_index --user-id 1001
```

### 9.4 本地 smoke test

```powershell
python -m scripts.smoke_test_history_context
```

### 9.5 API 级验证建议

1. 新建 session；
2. 连续多轮对话；
3. 确认 MySQL 中有：

```sql
SELECT * FROM conversation_turns WHERE user_id = 1001;
SELECT * FROM conversation_messages WHERE user_id = 1001;
```

4. 确认 Milvus 中有 `conversation_memory_chunks`；
5. 触发足够轮次后检查：

```sql
SELECT * FROM memory_snapshots WHERE user_id = 1001;
```

6. 在新 session 中询问“我上次说的设备/问题是什么”，观察模型是否调用长期记忆工具。

---

## 10. 风险与后续 TODO

1. `scripts.init_db` 依赖 MySQL、Milvus 均已启动；
2. 当前真实环境尚未完成 MySQL 初始化，因为本地 MySQL 连接失败；
3. snapshot 生成依赖 LLM 输出 JSON，部署环境需要观察稳定性；
4. 如果 Milvus insert 成功但 MySQL `vector_indexed` 标记失败，rebuild 可能重复插入 chunk，后续可增加去重策略；
5. `structured_memory` 仍在 `summarize_node` 中兼容性更新，后续可进一步完全迁移到 `memory_snapshots`；
6. 建议补充真实 MySQL + Milvus 的集成测试。

---

## 11. 修改文件汇总

新增文件：

- `agent/memory/archive_store.py`
- `agent/memory/vector_index.py`
- `agent/memory/retrieval_service.py`
- `agent/memory/tools.py`
- `agent/memory/snapshot_store.py`
- `agent/memory/snapshot_summarizer.py`
- `scripts/rebuild_conversation_memory_index.py`
- `MEMORY_CONTEXT_IMPLEMENTATION_REPORT.md`

修改文件：

- `agent/react_agent.py`
- `agent/task/task.py`
- `agent/state/state.py`
- `agent/memory/retrieval_service.py`
- `agent/memory/vector_index.py`
- `scripts/init_db.py`
- `api.py`
- `config.yaml`
- `rag/config.py`
- `rag/core_infra.py`
- `rag/prompt/rag_prompt.py`

删除文件：

- `temp_write_check.txt`

---

## 12. 总结

本次改造已经完成方案中的 Phase 0 到 Phase 5：

```text
Phase 0 编码与基线检查：完成
Phase 1 长期归档：完成
Phase 2 向量索引：完成
Phase 3 长期记忆工具：完成
Phase 4 Snapshot：完成
Phase 5 取消 structured_memory 全量注入：完成
```

系统现在具备：

- 短期滑动窗口；
- 原始对话长期归档；
- 长期记忆向量索引；
- 可恢复索引 rebuild；
- 结构化 snapshot；
- LLM 按需调用长期记忆工具；
- 多用户隔离；
- 不再全量注入 `structured_memory`。

