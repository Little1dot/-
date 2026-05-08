# 上下文管理系统优化方案：短期记忆 + 长期记忆双层架构

> 适用项目：`智能客服-v2`  
> 生成日期：2026-04-26  
> 目标：保留现有短期滑动窗口，新增可回溯、可检索、可跨 session 复用的长期记忆；长期记忆通过工具按需检索，而不是每轮全量注入 prompt。

---

## 1. 代码审阅结论

### 1.1 当前上下文链路

当前 agent 的记忆系统主要分布在：

| 文件 | 当前职责 | 审阅结论 |
| --- | --- | --- |
| `agent/memory/memory_manager.py` | 选择短期窗口、判断是否裁剪、调用 summarizer | 已有 token 预算与按 turn 裁剪能力，可保留为短期记忆基础 |
| `agent/memory/schema.py` | `structured_memory` 默认结构、归一化、渲染 | 只保存总结结论，缺少来源、时间、版本、session 归属 |
| `agent/memory/summarizer.py` | 调用 LLM 把对话合并进结构化记忆 | 当前是“每轮同步更新结构化字典”，不适合作为长期事实源 |
| `agent/react_agent.py` | LangGraph 主流程 | `chat_node`、`task_node` 会把结构化记忆拼进 system prompt；`summarize_node` 会裁剪旧消息 |
| `agent/task/task.py` | 工具调用循环 | 工具执行链同样被动注入 `memory_snapshot` |
| `rag/db_services.py` | MySQL 持久化 | 已有 `chat_history`，但没有长期记忆向量索引和 snapshot 管理 |
| `rag/core_infra.py` / `scripts/init_db.py` | MySQL、Redis、Milvus 初始化 | Milvus 目前只有 RAG 文档集合和语义缓存集合，没有对话记忆集合 |

当前流程：

```mermaid
flowchart TD
    A[用户 query] --> B[rewrite: 结构化记忆 + 最近窗口]
    B --> C[route: 结构化记忆 + 最近窗口]
    C --> D{intent}
    D -->|chat| E[chat_node: 注入结构化记忆]
    D -->|rag| F[rag_node]
    D -->|task| G[task_node: 注入结构化记忆 + 工具]
    E --> H[summarize_node]
    F --> H
    G --> H
    H --> I[更新 structured_memory]
    H --> J[裁剪 state.messages]
    J --> K[persist: 保存 chat_history]
```

### 1.2 当前核心问题

1. **压缩后运行态原文丢失**  
   `summarize_node` 触发 `should_compress()` 后，会用 `{"__op__": "replace"}` 替换 `messages`。旧 turn 从 Redis checkpoint 的工作态消失。虽然 MySQL `chat_history` 已保存问答，但 agent 当前没有把它作为可检索长期记忆接回推理链路。

2. **跨 session 没有真正长期记忆**  
   当前 `structured_memory` 跟 `thread_id = u{user_id}:s{session_id}` 绑定，本质是 session 内状态；不能支持用户级跨 session 回忆。

3. **结构化记忆被全量注入 prompt**  
   `chat_node` 和 `TaskExecutor._build_system_prompt()` 会拼接完整 `memory_snapshot`。当记忆增长时，即使用户问题不依赖历史，也会浪费 token，并可能造成历史干扰。

4. **结构化总结缺少可追溯性**  
   当前字段只保存结论，例如 `current_issue`、`attempted_steps`、`confirmed_facts`，没有 `turn_id`、时间、置信度、版本，无法定位事实来源。

5. **附带风险：中文字符串疑似存在编码污染**  
   审阅时多个源码文件中的中文 prompt / 工具描述显示为乱码。建议在记忆改造前统一检查仓库编码，确保 `.py/.yaml/.txt/.md` 以 UTF-8 保存。

---

## 2. 目标架构

目标改为双层记忆：

### 2.1 短期记忆

- 保留现有滑动窗口机制；
- 只保存最近 N 轮原始对话；
- 存放在 LangGraph state / Redis checkpoint；
- 用于当前 session 内连续追问、指代消解、工具调用上下文；
- 裁剪只影响运行态，不影响长期归档。

### 2.2 长期记忆

新增两层：

1. **历史对话存档 Conversation Archive**
   - 原始 user / assistant 对话全量存储；
   - 每轮对话生成 `turn_id`；
   - 建立向量索引，支持语义检索；
   - 支持按 `user_id`、`session_id`、`turn_id`、时间范围回溯。

2. **快照 Snapshot**
   - 周期性生成结构化总结；
   - 分为 session 级 snapshot 和 user 级 snapshot；
   - snapshot 只做“长期状态索引”，不替代原文；
   - 每条关键事实保存来源 `turn_id`。

```mermaid
flowchart LR
    subgraph ST[短期记忆]
        A[Redis checkpoint]
        B[state.messages 最近 N 轮]
    end

    subgraph LT[长期记忆]
        C[(MySQL 原始对话归档)]
        D[(Milvus 对话向量索引)]
        E[(MySQL memory_snapshots)]
    end

    subgraph Tools[LLM 记忆工具]
        T1[search_conversation_memory]
        T2[get_conversation_turns]
        T3[get_memory_snapshot]
    end

    B -->|每轮归档| C
    C -->|embedding| D
    C -->|周期总结| E
    D --> T1
    C --> T2
    E --> T3
    T1 --> LLM
    T2 --> LLM
    T3 --> LLM
```

---

## 3. 设计原则

1. **原文永不丢失**：短期裁剪不能删除长期归档。
2. **长期记忆按需检索**：不再把完整 `structured_memory` 每轮注入 prompt。
3. **snapshot 是索引，不是真相源**：事实依据仍来自原始对话。
4. **多用户严格隔离**：长期记忆查询和向量检索必须带 `user_id` 过滤。
5. **可追溯、可删除、可重建**：长期记忆需要来源、版本、时间和重建索引能力。

---

## 4. 数据模型建议

### 4.1 MySQL：原始对话归档

当前已有 `chat_history`。短期 MVP 可扩展它；中期建议新增更通用的 turn/message 双表。

#### MVP：扩展 `chat_history`

```sql
ALTER TABLE chat_history
  ADD COLUMN turn_id VARCHAR(64) NULL COMMENT '业务层 turn id',
  ADD COLUMN thread_id VARCHAR(64) NULL COMMENT 'LangGraph thread id',
  ADD COLUMN archived_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  ADD COLUMN vector_indexed TINYINT(1) DEFAULT 0,
  ADD COLUMN meta JSON NULL;

CREATE INDEX idx_chat_user_time ON chat_history(user_id, created_at);
CREATE INDEX idx_chat_user_session_time ON chat_history(user_id, session_id, created_at);
CREATE UNIQUE INDEX uk_chat_turn ON chat_history(turn_id);
```

#### 推荐：新增归档表

```sql
CREATE TABLE IF NOT EXISTS conversation_turns (
    turn_id        VARCHAR(64) PRIMARY KEY,
    user_id        BIGINT      NOT NULL,
    session_id     VARCHAR(64) NOT NULL,
    thread_id      VARCHAR(64) NOT NULL,
    intent         VARCHAR(32),
    query          TEXT,
    answer         TEXT,
    created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    archived_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    vector_indexed TINYINT(1) DEFAULT 0,
    meta           JSON NULL,
    INDEX idx_user_time (user_id, created_at),
    INDEX idx_user_session_time (user_id, session_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='对话 turn 归档表';
```

如后续需要保存 tool message、system message，可再加：

```sql
CREATE TABLE IF NOT EXISTS conversation_messages (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    turn_id     VARCHAR(64) NOT NULL,
    user_id     BIGINT      NOT NULL,
    session_id  VARCHAR(64) NOT NULL,
    role        VARCHAR(32) NOT NULL,
    content     MEDIUMTEXT  NOT NULL,
    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    meta        JSON NULL,
    INDEX idx_turn (turn_id),
    INDEX idx_user_session (user_id, session_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='对话 message 原文表';
```

### 4.2 Milvus：对话记忆向量集合

新增集合：`conversation_memory_chunks`。

建议字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | INT64 auto_id primary | Milvus 主键 |
| `chunk_id` | VARCHAR(64) | 业务 chunk id |
| `user_id` | INT64 | 必须用于过滤 |
| `session_id` | VARCHAR(64) | 支持 session 范围检索 |
| `turn_id` | VARCHAR(64) | 回查 MySQL 原文 |
| `role_scope` | VARCHAR(32) | `user_only` / `assistant_only` / `turn_pair` |
| `content` | VARCHAR(65535) | 检索片段 |
| `intent` | VARCHAR(32) | 辅助过滤 |
| `created_at_ts` | INT64 | 时间过滤 |
| `dense_vector` | FLOAT_VECTOR(1024) | 复用 BGE-M3 dense |
| `sparse_vector` | SPARSE_FLOAT_VECTOR，可选 | 与现有 RAG 混合检索一致 |

检索表达式必须包含：

```text
user_id == 当前用户ID
```

如果只检索当前 session，则再加：

```text
session_id == 当前session_id
```

### 4.3 MySQL：快照表

```sql
CREATE TABLE IF NOT EXISTS memory_snapshots (
    snapshot_id      VARCHAR(64) PRIMARY KEY,
    user_id          BIGINT      NOT NULL,
    session_id       VARCHAR(64) NULL COMMENT 'NULL 表示用户级跨 session 快照',
    scope            VARCHAR(32) NOT NULL COMMENT 'session/user',
    version          INT         NOT NULL,
    summary_json     JSON        NOT NULL,
    summary_text     MEDIUMTEXT  NOT NULL,
    source_turn_ids  JSON        NULL,
    start_time       TIMESTAMP   NULL,
    end_time         TIMESTAMP   NULL,
    trigger_type     VARCHAR(32) COMMENT 'turn_count/token_count/session_end/manual',
    created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_snapshot_user_scope (user_id, scope, created_at),
    INDEX idx_snapshot_session (user_id, session_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='长期记忆结构化快照';
```

### 4.4 Snapshot JSON 建议结构

```json
{
  "user_profile": {
    "facts": [
      {
        "text": "用户家中使用某型号扫地机",
        "source_turn_ids": ["turn_xxx"],
        "confidence": 0.86,
        "updated_at": "2026-04-26T10:00:00+08:00"
      }
    ]
  },
  "devices": [
    {
      "model": "",
      "serial_number": "",
      "location": "",
      "status": "active",
      "source_turn_ids": []
    }
  ],
  "open_issues": [
    {
      "issue": "",
      "attempted_steps": [],
      "confirmed_facts": [],
      "pending_questions": [],
      "resolution_status": "ongoing",
      "source_turn_ids": []
    }
  ],
  "resolved_issues": [],
  "preferences": [],
  "last_intent": "",
  "updated_at": ""
}
```

---

## 5. 模块拆分建议

建议把 `agent/memory` 拆成短期和长期两条线：

```text
agent/memory/
  memory_manager.py          # 兼容入口，逐步收敛
  short_term.py              # 新增：短期窗口、turn 切分、裁剪
  archive_store.py           # 新增：原始对话归档读写
  vector_index.py            # 新增：对话 chunk embedding + Milvus 检索
  snapshot_store.py          # 新增：snapshot 读写
  snapshot_summarizer.py     # 由 summarizer.py 演进
  retrieval_service.py       # 新增：长期记忆检索编排
  tools.py                   # 新增：暴露给 LLM 的记忆工具
  schema.py                  # 演进：snapshot schema + 渲染
```

### 5.1 `ShortTermMemoryManager`

从当前 `AdvancedMemoryManager` 保留：

- `_split_turns()`
- `_flatten_turns()`
- `get_latest_turn()`
- token 窗口选择逻辑
- 裁剪逻辑

建议接口：

```python
class ShortTermMemoryManager:
    def get_recent_history(self, messages, max_tokens=None, min_recent_turns=None) -> list[dict]:
        ...

    def trim_if_needed(self, messages) -> tuple[bool, list[dict]]:
        ...
```

不再负责 structured memory 渲染和 LLM 压缩。

### 5.2 `ConversationArchiveStore`

职责：

- 保存每轮原始问答；
- 按 `turn_id` / `session_id` / 时间范围读取原文；
- 标记某 turn 是否已建立向量索引；
- 所有查询统一带 `user_id`。

核心方法：

```python
class ConversationArchiveStore:
    async def save_turn(self, user_id, session_id, thread_id, query, answer, intent, meta=None) -> str: ...
    async def get_turns(self, user_id, session_id=None, turn_ids=None, limit=20) -> list[dict]: ...
    async def get_recent_unindexed_turns(self, limit=100) -> list[dict]: ...
    async def mark_vector_indexed(self, turn_ids: list[str]) -> None: ...
```

### 5.3 `ConversationVectorIndex`

职责：

- 将 turn 切成可检索 chunk；
- 调用 `get_embed_model()` 生成向量；
- 写入 `conversation_memory_chunks`；
- 按 `user_id/session_id/query/top_k` 检索。

chunk 策略：

- 默认一轮问答生成一个 `turn_pair` chunk；
- 若 answer 过长，再按 300~500 token 分块；
- 工具消息默认不入长期记忆，除非需要审计。

### 5.4 `SnapshotService`

职责：

- 判断是否需要生成 session snapshot；
- 用“上一个 snapshot + 新增 turns”增量总结；
- 可选生成 user-level 跨 session snapshot；
- 保存 snapshot 版本。

触发策略：

| 触发条件 | 建议值 |
| --- | --- |
| turn 数 | 每 5~10 轮 |
| token 数 | 新增归档超过 3000~5000 token |
| session 不活跃 | 30~60 分钟 |
| 问题解决 | `resolution_status=resolved` |
| 手动触发 | 管理接口或脚本 |

---

## 6. 长期记忆工具设计

新增 `agent/memory/tools.py`。

### 6.1 `search_conversation_memory`

用途：按语义检索历史对话。

参数：

```json
{
  "query": "要检索的历史信息",
  "scope": "current_session | all_sessions",
  "top_k": 5
}
```

返回：

```json
{
  "results": [
    {
      "session_id": "...",
      "turn_id": "...",
      "created_at": "...",
      "score": 0.82,
      "snippet": "用户：...\\n客服：..."
    }
  ]
}
```

### 6.2 `get_conversation_turns`

用途：根据 `turn_id` 或 session 范围读取原始对话。

```json
{
  "turn_ids": ["turn_xxx"],
  "session_id": "optional",
  "limit": 10
}
```

### 6.3 `get_memory_snapshot`

用途：读取最新 session/user 快照。

```json
{
  "scope": "session | user",
  "session_id": "optional"
}
```

### 6.4 工具绑定方式

当前 `AGENT_TOOLS` 是静态全局列表，但长期记忆工具需要当前 `user_id/session_id`。建议每轮基于 state 构造 runtime tools：

```python
def build_runtime_tools(state: AgentState, infra: RAGInfraManager) -> list:
    memory_tools = LongMemoryToolFactory(
        user_id=state["user_id"],
        session_id=state["session_id"],
        infra=infra,
    ).build()
    return [*AGENT_TOOLS, *memory_tools]
```

改造落点：

- `TaskExecutor`：从构造时固定 tools，改为执行时根据 state 绑定 tools；
- `chat_node`：如果希望普通聊天也能回忆历史，应改造成支持 tool-calling 的 chat executor；
- `rag_node`：通常不需要长期记忆工具，保持知识库检索职责即可。

### 6.5 Prompt 策略

不再注入完整结构化记忆，只注入简短规则：

```text
你可以使用长期记忆工具检索用户历史对话和结构化快照。
仅当用户问题依赖历史、跨会话信息、曾经提到的设备/故障/偏好时才调用记忆工具。
不要臆造历史；如果检索不到，请明确说明未找到相关历史。
```

适合触发工具的表达：

- “上次 / 之前 / 刚才 / 那个问题”
- “我的设备 / 我之前说的型号”
- “还是同样故障”
- “帮我总结最近几次报修”
- “继续上次的处理”

---

## 7. LangGraph 流程调整

推荐新流程：

```mermaid
flowchart TD
    A[用户 query] --> B[rewrite: 只使用短期窗口]
    B --> C[route: 只使用短期窗口]
    C --> D{intent}
    D -->|chat| E[chat executor + memory tools]
    D -->|rag| F[rag_node]
    D -->|task| G[task executor + business tools + memory tools]
    E --> H[persist_archive]
    F --> H
    G --> H
    H --> I[index_memory_async]
    H --> J[maybe_update_snapshot_async]
    H --> K[trim_short_term_messages]
    K --> END
```

关键变化：

1. **先归档，再裁剪**  
   当前是 `summarize → persist`。建议改为：

   ```text
   chat/rag/task → persist_archive → index/snapshot → trim_short_term
   ```

2. **拆分 `summarize_node`**  
   当前节点同时更新结构化记忆和裁剪消息。建议拆为：
   - `snapshot_update_node`：长期快照更新，可异步；
   - `trim_short_term_node`：只裁剪短期窗口。

3. **state 不再保存完整长期记忆**  
   `AgentState` 可保留：

   ```python
   class AgentState(..., total=False):
       messages: Annotated[list, messages_reducer]
       rewritten_query: str
       intent: str
       final_response: str
       is_report: bool
       latest_turn_id: str
       memory_tool_used: bool
   ```

   过渡期可以保留 `structured_memory`，但不再默认注入 prompt。

---

## 8. 现有文件改造清单

| 文件 | 建议改造 |
| --- | --- |
| `agent/memory/memory_manager.py` | 收敛为短期窗口管理；移除 structured memory 渲染和压缩职责 |
| `agent/memory/schema.py` | 从简单字典演进为 snapshot schema，增加来源、时间、置信度 |
| `agent/memory/summarizer.py` | 演进为 `snapshot_summarizer.py`，输入改为 previous snapshot + 新增归档 turns |
| `agent/react_agent.py` | 调整节点顺序；引入 `persist_archive`、`trim_short_term`；chat/task 支持长期记忆工具 |
| `agent/task/task.py` | 不再拼接完整 `memory_snapshot`；执行时绑定 runtime tools |
| `agent/tools/agent_tools.py` | 继续只放业务工具，记忆工具放到 `agent/memory/tools.py` |
| `rag/db_services.py` | 新增归档 DAO、snapshot DAO，所有查询强制 user_id |
| `rag/core_infra.py` | 新增 `conversation_memory_collection` |
| `rag/config.py` | 新增 `conversation_memory_collection_name` |
| `config.yaml` | 新增长期记忆开关、top_k、snapshot 触发参数 |
| `scripts/init_db.py` | 新增 MySQL 表和 Milvus 对话记忆集合 |
| `api.py` / `app.py` | 可选增加 memory 调试、snapshot 查看、重建索引接口 |

配置建议：

```yaml
agent:
  memory:
    max_window_tokens: 1200
    overflow_tokens: 2400
    target_tokens_after_compress: 1200
    min_recent_turns: 2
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

---

## 9. 检索策略

### 9.1 默认检索流程

1. 根据 scope 生成过滤条件：
   - `current_session`：`user_id + session_id`
   - `all_sessions`：`user_id`
2. 对 query 做 embedding；
3. Milvus 向量召回 top_k；
4. 可选 reranker；
5. 通过 `turn_id` 回查 MySQL 原文；
6. 返回带来源的短片段。

### 9.2 Snapshot 与 Archive 配合

建议工具内部采用两阶段：

1. 先查 snapshot：判断是否有相关设备、问题、偏好；
2. 再查 archive：找具体原文证据。

工具返回给 LLM 时区分：

```text
[快照摘要]
- 用户曾提到设备型号 X（来源 turn_1, turn_5）

[原文片段]
- 2026-04-20 session_abc turn_5: 用户：... 客服：...
```

### 9.3 防止检索污染

- 必须过滤 `user_id`；
- 默认优先当前 session；
- 跨 session 只有在用户表达“以前/上次/历史”时使用；
- 限制工具返回 token，例如 1200 token；
- score 低于阈值时返回“未找到可靠历史”。

---

## 10. Snapshot 生成要求

`SnapshotSummarizer` prompt 应强调：

1. 每条事实必须带 `source_turn_ids`；
2. 不确定不要写入；
3. 区分当前问题和已解决问题；
4. 区分长期偏好和一次性上下文；
5. 设备、地点、当前问题可能过期，要保留更新时间；
6. 输出严格 JSON。

示例：

```text
你是长期记忆整理器。请基于【上一版快照】和【新增原始对话】更新快照。
只记录对未来服务有帮助、相对稳定或明确未解决的信息。
每条事实必须包含 source_turn_ids；不要编造；不要把一次性寒暄写入长期记忆。
输出严格 JSON，不要输出额外解释。
```

---

## 11. 实施路线

### Phase 0：编码和基线检查

- 检查并修复中文 prompt / 工具描述乱码；
- 确认所有文件 UTF-8；
- 增加 AST parse 或 compile 检查脚本；
- 检查 `scripts/init_db.py` SQL 字符串和引号。

### Phase 1：长期归档

- 新增/扩展 MySQL 表；
- 新增 `ConversationArchiveStore`；
- 修改 `persist_node`：每轮生成 `turn_id` 并保存原文；
- 保持现有前端 session 回放能力。

验收：短期裁剪后，数据库仍能完整读取历史。

### Phase 2：向量索引

- 新增 Milvus `conversation_memory_chunks`；
- 每轮归档后异步写入向量索引；
- 增加重建索引脚本。

验收：输入“上次说的设备型号”能检索到历史 turn。

### Phase 3：长期记忆工具

- 新增 `agent/memory/tools.py`；
- 实现 `search_conversation_memory`、`get_conversation_turns`、`get_memory_snapshot`；
- 改造 task/chat 节点支持 runtime tools。

验收：历史相关问题会调用工具；普通问题不调用。

### Phase 4：Snapshot

- 新增 `memory_snapshots` 表；
- 将 `summarizer.py` 演进为 `SnapshotSummarizer`；
- 按 turn 数/token 数/解决状态触发；
- snapshot 写入 MySQL，不再写入 LangGraph state。

验收：snapshot 中事实能追溯到 turn_id。

### Phase 5：取消全量注入

- `chat_node` / `task_node` 不再拼接完整 `structured_memory`；
- system prompt 只保留工具使用说明；
- rewrite/route 默认只使用短期窗口；
- 过渡期可保留极短 `memory_hint`，但不要注入完整 JSON。

验收：prompt token 不随历史无限增长。

---

## 12. 测试建议

### 单元测试

- 短期窗口：turn 切分、token 预算、裁剪边界；
- 归档服务：保存、按 turn_id 查询、按 session 查询；
- 向量索引：插入、按 user_id/session_id 检索；
- snapshot：JSON 提取、异常回退、source_turn_ids 校验；
- memory tools：参数校验、权限隔离、空结果。

### 集成测试

1. 同一 session 连续 20 轮，触发短期裁剪，确认长期归档完整；
2. 新 session 问“我上次那个设备是什么型号？”，确认跨 session 检索；
3. 用户 A 和用户 B 都有历史，确认 A 检索不到 B；
4. 删除短期 state 后，仍可通过长期记忆工具回答历史问题；
5. 普通问题“你好”不触发长期记忆工具。

### 观测指标

- 归档成功率；
- 向量索引耗时和失败率；
- snapshot 触发原因、耗时、版本号；
- memory tool 调用次数、命中率、top score；
- 每轮 prompt token 估算。

---

## 13. 风险与规避

| 风险 | 表现 | 规避 |
| --- | --- | --- |
| 工具调用过多 | 延迟增加 | prompt 约束、默认 current_session、限制 top_k |
| 长期记忆污染 | 错误事实进入 snapshot | 带来源、低置信度不入库、支持版本回滚 |
| 跨用户泄露 | 检索到别人的历史 | DAO 层和 Milvus expr 强制 `user_id` |
| 工具返回过长 | prompt 膨胀 | chunk、摘要化返回、限制 token |
| 异步索引失败 | 归档有但检索不到 | `vector_indexed` 标记、重试、rebuild 脚本 |
| 编码污染 | prompt/工具描述乱码 | 全仓 UTF-8 检查 |


---

## 14. 最终验收标准

- 历史对话即使被短期窗口裁剪，也能从 MySQL 原文回溯；
- LLM 能通过工具按语义检索历史对话；
- 支持当前 session 和跨 session 两种检索范围；
- snapshot 周期性生成，关键事实可追溯来源 turn；
- `structured_memory` 不再每轮全量注入 prompt；
- 非历史相关问题不会额外消耗长期记忆检索成本；
- 多用户数据严格隔离；
- 有 smoke test 覆盖长对话裁剪、归档、检索、snapshot、跨 session 回忆。
