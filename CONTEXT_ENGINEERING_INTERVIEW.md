# 智能客服项目上下文工程说明与面试话术

> 项目：智能客服-v2  
> 主题：上下文工程 / 记忆管理 / 长短期记忆架构  
> 适用场景：项目复盘、面试讲解、简历展开说明

---

## 1. 项目中的上下文工程是什么？

本项目的上下文工程不是简单地把历史消息拼接到 prompt 中，而是围绕智能客服多轮对话设计了一套 **短期上下文 + 结构化记忆 + 长期可检索记忆** 的多层体系。

核心目标是：

> 在多轮客服对话中，让模型既能理解最近上下文，又不会因为历史过长导致 token 爆炸，同时还能在需要时检索用户过去的会话、设备信息、故障记录和长期记忆。

整体上下文结构如下：

```text
1. 当前输入：state.query
2. 短期上下文：LangGraph state.messages / Redis checkpoint
3. 工作记忆窗口：按 token 预算截取最近多轮对话
4. 结构化记忆：structured_memory
5. 长期原文归档：MySQL conversation_turns / conversation_messages
6. 长期语义检索：Milvus conversation_memory_chunks
7. 长期记忆快照：MySQL memory_snapshots
8. 企业知识库上下文：RAG 检索结果
```

---

## 2. 整体执行链路

项目主链路位于：

```text
agent/react_agent.py
```

LangGraph 执行流程：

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

对应业务含义：

```text
用户问题
  ↓
结合短期上下文做 query rewrite
  ↓
结合上下文做意图路由
  ↓
根据意图进入闲聊 / RAG / 工具任务
  ↓
生成回答
  ↓
归档本轮原始对话
  ↓
写入长期向量索引
  ↓
必要时生成长期快照
  ↓
更新结构化记忆并裁剪短期窗口
```

---

## 3. 短期上下文：基于 token 的工作记忆窗口

核心文件：

```text
agent/memory/memory_manager.py
utils/token_counter.py
config.yaml
```

项目没有把所有历史消息都传给模型，而是通过 `AdvancedMemoryManager` 管理工作记忆窗口。

配置示例：

```yaml
agent:
  memory:
    max_window_tokens: 1200
    overflow_tokens: 2400
    target_tokens_after_compress: 1200
    min_recent_turns: 2
```

含义：

| 配置 | 作用 |
|---|---|
| `max_window_tokens` | 每次真正传给模型的最近上下文 token 预算 |
| `overflow_tokens` | `state.messages` 超过该值后触发裁剪 |
| `target_tokens_after_compress` | 裁剪后保留到目标 token 数 |
| `min_recent_turns` | 至少保留最近几轮问答 |

关键方法：

```python
get_working_memory(...)
should_compress(...)
get_latest_turn(...)
```

设计重点：

- 基于 token 预算，而不是简单按字符数截断。
- 从最近一轮对话开始往前选取上下文。
- 按完整 turn 裁剪，即 `user + assistant` 作为一轮。
- 避免只保留用户问题或只保留助手回答导致语义断裂。

---

## 4. 结构化记忆：把自由对话沉淀成字段

核心文件：

```text
agent/memory/schema.py
agent/memory/summarizer.py
agent/memory/prompt/summarizer_prompt.py
```

结构化记忆 schema：

```python
DEFAULT_STRUCTURED_MEMORY = {
    "user_profile": "",
    "device_info": {
        "model": "",
        "serial_number": "",
        "location": "",
        "other": "",
    },
    "current_issue": "",
    "attempted_steps": [],
    "confirmed_facts": [],
    "pending_questions": [],
    "resolution_status": "ongoing",
    "last_intent": "",
}
```

字段含义：

| 字段 | 含义 |
|---|---|
| `user_profile` | 用户画像 |
| `device_info` | 设备型号、序列号、位置等 |
| `current_issue` | 当前问题 |
| `attempted_steps` | 已经尝试过的排障步骤 |
| `confirmed_facts` | 已确认事实 |
| `pending_questions` | 还需要追问的问题 |
| `resolution_status` | 解决状态 |
| `last_intent` | 最近意图 |

每轮对话结束后，`summarize_node` 会取最新一轮对话：

```python
latest_turn = memory_mgr.get_latest_turn(messages)
```

然后调用：

```python
memory_mgr.async_compress(...)
```

最终由 `MemorySummarizer` 把最新一轮问答增量合并进结构化记忆。

优势：

- 模型输出固定 JSON，而不是自由文本摘要。
- 通过 normalize 做空值清理、列表去重和字段归一化。
- 方便后续程序读取和用于个性化服务。

---

## 5. 长期上下文：先归档，再裁剪

核心文件：

```text
agent/memory/archive_store.py
agent/react_agent.py
scripts/init_db.py
```

MySQL 中新增长期对话归档表：

```sql
conversation_turns
conversation_messages
```

其中：

- `conversation_turns` 保存一轮完整 user / assistant 问答。
- `conversation_messages` 保存更细粒度的原始消息。
- 每条记录都带有 `user_id`、`session_id`、`thread_id`。
- `conversation_turns` 通过 `vector_indexed` 标记是否已经写入向量库。

最重要的原则：

```text
先归档，再裁剪。
```

LangGraph 顺序：

```text
chat/rag/task
  ↓
persist
  ↓
index_memory
  ↓
maybe_snapshot
  ↓
summarize
```

裁剪保护逻辑：

```python
if need_compress:
    if state.get("archive_persisted"):
        payload["messages"] = [{"__op__": "replace"}, *remaining]
    else:
        skip trimming
```

这样可以避免：

> Redis / LangGraph state 中的短期上下文被裁掉后，历史原文彻底丢失。

---

## 6. 长期语义记忆：Milvus 检索历史对话

核心文件：

```text
agent/memory/vector_index.py
agent/memory/retrieval_service.py
agent/skills/memory_skill.py
scripts/rebuild_conversation_memory_index.py
```

Milvus 长期记忆集合：

```text
conversation_memory_chunks
```

主要字段：

```text
chunk_id
user_id
session_id
turn_id
role_scope
content
intent
created_at_ts
dense_vector
sparse_vector
```

每轮对话归档后，进入：

```python
index_memory_node
```

然后调用：

```python
ConversationVectorIndex.index_turn(...)
```

将一轮问答转为：

```text
用户：xxx
客服：xxx
```

再写入 Milvus。

如果写入成功：

```text
conversation_turns.vector_indexed = 1
```

如果写入失败：

```text
conversation_turns.vector_indexed = 0
```

后续可通过脚本恢复：

```bash
python -m scripts.rebuild_conversation_memory_index --user-id 1001
```

这个设计使长期记忆索引具备可恢复能力。

---

## 7. 长期记忆工具：按需检索，而不是全量塞 prompt

核心文件：

```text
agent/skills/memory_skill.py
agent/memory/retrieval_service.py
```

项目暴露了 runtime-bound 的长期记忆工具：

```text
search_conversation_memory
get_conversation_turns
get_memory_snapshot
list_user_sessions
```

工具说明：

| 工具 | 作用 |
|---|---|
| `search_conversation_memory` | 按语义检索历史对话片段 |
| `get_conversation_turns` | 根据 turn_id 回溯原始对话 |
| `get_memory_snapshot` | 读取长期结构化快照 |
| `list_user_sessions` | 查询用户历史 session |

工具使用规则：

```text
仅当用户的问题依赖历史、跨会话信息、曾经提到的设备/故障/偏好时才调用记忆工具。
不要臆造历史；如果检索不到，请明确说明未找到相关历史。
```

设计思想：

> 默认只给模型短期窗口；只有当问题真的需要历史时，才通过工具检索长期记忆。

好处：

- 控制 token 成本。
- 减少无关历史干扰。
- 支持跨 session 的个性化服务。
- 避免长期记忆全部注入 prompt 造成上下文污染。

---

## 8. Query Rewrite：处理指代和追问

核心文件：

```text
agent/rewrite/rewriter.py
agent/rewrite/prompt/rewrite_prompt.py
```

触发词包括：

```python
"它", "这个", "那个", "这台", "那台", "还是", "继续", "再",
"上面", "上述", "之前", "刚才", "刚刚", "同样", "也不行"
```

例如用户问：

```text
那这个还需要换滤芯吗？
```

系统会结合最近历史，将其改写成更完整的问题。

作用：

- 提升 RAG 检索准确率。
- 提升路由准确率。
- 降低模型理解指代的难度。

---

## 9. Router：上下文感知的意图路由

核心文件：

```text
agent/router/router.py
agent/router/prompt/router_prompt.py
```

路由方式：

```text
语义快速路由 + LLM fallback
```

意图类型：

```text
chat / rag / task
```

工作方式：

1. 先用 embedding 做快速语义路由。
2. 如果置信度高，且不是上下文依赖问题，则直接路由。
3. 如果问题包含“这个、那个、继续、之前、刚才”等指代词，或者问题过短，则 fallback 到 LLM 路由。
4. LLM 路由时会带最近对话窗口。

优势：

| 目标 | 实现 |
|---|---|
| 低延迟 | 简单问题走 embedding fast route |
| 高准确率 | 上下文依赖问题走 LLM route |
| 成本可控 | 不对所有请求都调用 LLM 路由 |

---

## 10. RAG 上下文和用户记忆分离

项目中有三类容易混淆的上下文：

| 类型 | 存储 | 用途 |
|---|---|---|
| 企业知识库 | `rag_documents` | 说明书、维修知识、故障代码等通用知识 |
| 用户历史记忆 | `conversation_memory_chunks` | 用户过去说过什么、报修过什么设备 |
| 语义缓存 | `semantic_cache` | 缓存 RAG 问答结果 |

区别：

```text
知识库回答的是“通用知识”
长期记忆回答的是“这个用户之前说过什么”
短期上下文回答的是“当前会话刚刚发生了什么”
```

这是比较成熟的 Agent / RAG 项目设计。

---

## 11. Session / Thread 统一

核心文件：

```text
utils/id_generate.py
agent/react_agent.py
api.py
```

项目统一 thread_id 规则：

```text
u{user_id}:s{session_id}
```

好处：

1. 不同用户隔离。
2. 不同 session 隔离。
3. Redis checkpoint 可以恢复 LangGraph 状态。
4. MySQL 可以查询对应历史。
5. 前端切换 session 时可以回放真实历史。

---

## 12. 上下文工程亮点总结

### 12.1 多层上下文，而不是简单拼 prompt

项目同时具备：

```text
短期窗口
结构化记忆
原文归档
向量检索
快照记忆
RAG 知识上下文
```

### 12.2 基于 token 的窗口管理

通过：

```text
max_window_tokens
overflow_tokens
target_tokens_after_compress
```

控制上下文长度，更贴近大模型真实限制。

### 12.3 按 turn 裁剪，避免问答断裂

按：

```text
user + assistant
```

作为完整对话轮次裁剪，而不是单条 message 裁剪。

### 12.4 先归档再裁剪

流程上保证：

```text
persist 成功后才允许 summarize 裁剪
```

避免历史原文丢失。

### 12.5 长期记忆按需工具检索

通过：

```text
search_conversation_memory
get_conversation_turns
get_memory_snapshot
list_user_sessions
```

让模型在需要历史时才检索长期记忆。

### 12.6 多用户隔离

所有长期记忆访问都强制绑定：

```text
user_id
```

包括 MySQL 查询、Milvus filter、session 查询和 snapshot 查询。

### 12.7 可恢复的向量索引机制

通过：

```text
vector_indexed = 0 / 1
```

标记 Milvus 索引状态，失败后可用 rebuild 脚本恢复。

### 12.8 Query Rewrite + Router 都使用上下文

针对：

```text
这个怎么修？
还是不行怎么办？
继续刚才那个问题
```

这类依赖上下文的问题，项目做了 rewrite 和上下文感知路由。

---

## 13. 当前实现边界

当前代码中，`chat_node`、`task_node`、`rewrite_node`、`route_node` 主要调用：

```python
memory_mgr.get_working_memory(state.get("messages", []), None)
```

因此直接参与 prompt 的主要是：

```text
最近 token 窗口内的 messages
```

`structured_memory` 会在 `summarize_node` 中持续更新，但当前没有在每轮 chat / route / rewrite 中全量注入 prompt。

可以在面试中这样说明：

> 当前版本为了控制 token 和避免长期记忆污染 prompt，没有把完整 structured_memory 每轮都注入模型，而是采用“短期窗口默认注入，长期记忆工具按需检索”的方式。结构化记忆仍在 LangGraph state 中持续维护，后续可以按场景把 compact memory snapshot 注入 router 或 chat prompt，进一步提升上下文连续性。

---

## 14. 面试 1 分钟介绍版

> 我在这个智能客服项目里重点做了一套上下文工程，不是简单把历史消息拼到 prompt 里，而是设计了短期窗口、结构化记忆和长期可检索记忆三层体系。  
>
> 短期层面，我用 LangGraph state 和 Redis checkpoint 保存当前 session 的消息，并通过 `AdvancedMemoryManager` 按 token 预算截取最近多轮对话，而且是按完整 user-assistant turn 裁剪，避免问答被截断。  
>
> 长期层面，每轮回答生成后，我会先把原始问答归档到 MySQL 的 `conversation_turns` 和 `conversation_messages`，然后再允许裁剪短期窗口，保证历史原文不会丢。归档后的对话还会写入 Milvus 的 `conversation_memory_chunks`，支持后续按语义检索用户历史问题。  
>
> 另外我还做了结构化记忆，把对话中的用户画像、设备信息、当前故障、已尝试步骤、待确认问题和解决状态沉淀成 JSON schema。模型不是每轮都吃全量历史，而是默认只看短期窗口；当问题涉及“上次、之前、这个设备”等历史依赖时，再通过长期记忆工具检索历史对话或快照。  
>
> 这样设计的好处是既能控制 token 成本，又能保留跨 session 的长期记忆，同时通过 user_id 过滤保证多用户隔离。

---

## 15. 面试 3 分钟详细版

> 这个项目的上下文工程我主要分成三层：短期上下文、结构化记忆和长期可检索记忆。  
>
> 第一层是短期上下文。项目基于 LangGraph 实现 agent 流程，当前 session 的消息存放在 `state.messages`，并通过 Redis checkpoint 持久化。为了避免历史无限增长，我实现了 `AdvancedMemoryManager`，它会基于 token 预算选择最近几轮对话作为 working memory。这里不是按单条 message 裁剪，而是按完整 turn 裁剪，也就是 user 和 assistant 作为一个整体，避免上下文语义断裂。  
>
> 第二层是结构化记忆。每轮对话结束后，系统会把最新一轮问答交给 `MemorySummarizer`，让模型按照固定 JSON schema 抽取用户画像、设备型号、序列号、当前问题、已尝试步骤、已确认事实、待确认问题和解决状态。输出后还会经过 normalize，做空值清理和列表去重。相比自由文本摘要，这种结构化记忆更稳定，也方便后续程序读取。  
>
> 第三层是长期记忆。为了防止短期窗口裁剪导致历史丢失，我设计了“先归档，再裁剪”的流程。每轮对话生成回答后，会先进入 `persist_node`，把完整 user query 和 assistant answer 写入 MySQL 的 `conversation_turns` 和 `conversation_messages`。只有当 `archive_persisted=True` 时，`summarize_node` 才允许裁剪 LangGraph state 中的旧消息。  
>
> 在长期检索方面，我把归档后的 turn 转成 chunk，写入 Milvus 的 `conversation_memory_chunks` 集合，字段里带有 user_id、session_id、turn_id、intent 和 dense/sparse vector。检索时强制用 user_id 过滤，避免不同用户之间的记忆泄漏。如果向量写入失败，MySQL 里的 `vector_indexed` 会保持为 0，可以通过 rebuild 脚本重新补建索引。  
>
> 在模型使用上下文时，我没有把所有长期记忆都塞进 prompt，而是暴露成工具，包括 `search_conversation_memory`、`get_conversation_turns`、`get_memory_snapshot` 和 `list_user_sessions`。模型只有在用户问题依赖历史信息，比如“上次那个故障”“之前那台设备”“继续刚才的问题”时，才调用长期记忆工具。这样既降低 token 成本，也减少无关历史对当前回答的干扰。  
>
> 同时，入口处还有 query rewrite 和 hybrid router。rewrite 会处理“这个、那个、继续、还是不行”等指代问题，把它改写成完整问题；router 则采用 embedding 快速路由加 LLM fallback 的方式，把请求分到 chat、RAG 或 task。RAG 上下文和用户历史记忆也是分开的：企业知识库用于回答通用维修知识，conversation memory 用于回答这个用户过去说过什么。  
>
> 总体来说，这套上下文工程解决的是智能客服里的三个问题：多轮对话不断片、长期历史可追溯、上下文成本可控。

---

## 16. 常见追问回答

### 16.1 你这个上下文工程解决了什么问题？

> 主要解决四个问题。  
>
> 第一是上下文长度问题。历史消息不能无限塞给模型，所以我用 token budget 管理短期窗口。  
>
> 第二是历史丢失问题。短期窗口会裁剪，但裁剪前会先把完整对话归档到 MySQL。  
>
> 第三是跨 session 记忆问题。用户之前说过的设备、故障、偏好会进入长期记忆，可以通过 Milvus 和记忆工具检索。  
>
> 第四是多用户安全问题。所有长期记忆读写都强制绑定 user_id，Milvus 检索也带 user_id filter，避免串用户数据。

### 16.2 为什么不直接把全部历史放进 prompt？

> 因为全部历史放进 prompt 会有三个问题。  
>
> 第一，token 成本高，长对话很快超上下文窗口。  
>
> 第二，历史里有很多无关内容，会干扰当前问题。  
>
> 第三，跨 session 历史更长，直接注入不可控。  
>
> 所以我采用的是默认短期窗口，加长期记忆工具按需检索的方式。模型平时只看最近几轮；只有当用户问题明显依赖历史时，比如“上次那个问题”“之前那台设备”，才去 Milvus 或 MySQL 查长期记忆。

### 16.3 你的记忆和 RAG 有什么区别？

> 我这里把 RAG 知识库和用户记忆分开了。  
>
> RAG 知识库解决的是通用知识问题，比如设备说明书、维修流程、故障代码解释。  
>
> 用户记忆解决的是个性化历史问题，比如这个用户之前报修过哪台设备、尝试过哪些步骤、之前客服怎么回复的。  
>
> 技术上它们都可以用 Milvus 检索，但集合和数据语义是分开的：知识库是 `rag_documents`，长期对话记忆是 `conversation_memory_chunks`。

### 16.4 这套上下文工程有什么不足或后续优化？

> 目前直接注入 prompt 的主要是短期 token 窗口，长期记忆主要通过工具按需检索。这个设计比较节省 token，但对于某些强依赖用户画像的场景，可以进一步优化，比如把压缩后的 memory snapshot 以很短的形式注入 router 或 chat prompt。  
>
> 另外，目前 token 统计是轻量估算版，后面可以接入具体模型 tokenizer，提高窗口控制精度。  
>
> 再进一步，可以给长期记忆增加重要性评分、过期时间和冲突消解机制，避免旧信息影响新问题。

---

## 17. 简历项目描述版本

> 设计并实现智能客服 Agent 的上下文工程体系，基于 LangGraph + Redis 管理短期会话状态，使用 token budget 构建 working memory 窗口，并按完整对话 turn 进行裁剪，避免上下文断裂。  
>
> 实现长期记忆架构，将每轮原始问答归档至 MySQL，并写入 Milvus 向量索引，支持跨 session 历史对话语义检索；通过 `vector_indexed` 状态和 rebuild 脚本保证索引可恢复。  
>
> 构建结构化记忆 schema，增量沉淀用户画像、设备信息、故障状态、已尝试步骤和待确认问题；通过长期记忆工具实现按需检索，避免全量历史注入 prompt，降低 token 成本并提升多轮客服连续性。

