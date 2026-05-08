# History / Context 管理改造说明 4.22

## 本次修改概览

这次改造围绕 3 个目标展开：

1. 修复 history message / 上下文管理中的关键问题  
2. 将长期记忆改造成**结构化存储**  
3. 将 memory 策略从**字符数限制**升级为**基于 token 预算的窗口管理**

---

## 1. 已修复的问题

### 1.1 修复长期摘要/长期记忆被每轮请求重置的问题
- 文件：`agent/react_agent.py`
- 改动：
  - 移除了每轮请求都初始化 `global_summary=""` 的旧做法
  - 改为只把本轮输入字段传给 LangGraph（如 `query`、`session_id`、`user_id`、`thread_id`）
  - 让 Redis checkpoint 中的长期状态持续生效

### 1.2 统一 thread_id 规则
- 文件：
  - `utils/id_generate.py`
  - `agent/react_agent.py`
  - `api.py`
- 改动：
  - 新增 `build_thread_id(user_id, session_id)`
  - Graph 和 MySQL 都统一使用 `u{user_id}:s{session_id}`

### 1.3 Router 真正使用上下文
- 文件：
  - `agent/router/router.py`
  - `agent/router/prompt/router_prompt.py`
- 改动：
  - Router 现在会结合：
    - 结构化记忆
    - 最近对话窗口
    - 当前 query
  - 对“这个/那个/继续/还是...”这类依赖上下文的问题，避免只看单句误路由

### 1.4 task_node 不再全量灌入全部历史消息
- 文件：`agent/react_agent.py`
- 改动：
  - task 通道现在和 chat 通道一样，只读取：
    - 结构化记忆
    - 最近 token 窗口内的对话
  - 避免上下文无限膨胀

### 1.5 前端切换 session 时能读取真实历史消息
- 文件：
  - `rag/db_services.py`
  - `api.py`
  - `app.py`
- 改动：
  - 新增后端接口：`GET /v1/sessions/{session_id}/messages`
  - 新增 `RelationalService.get_session_messages`
  - Streamlit 切换会话时，改为从后端拉取会话消息，而不是简单清空本地列表

### 1.6 RAG 权限校验顺序优化
- 文件：`rag/pipeline.py`
- 改动：
  - 先做用户文档权限校验，再查 semantic cache
  - 避免缓存结果在权限校验之前被直接返回

---

## 2. 结构化记忆（Structured Memory）

### 2.1 新增结构化记忆 schema
- 文件：`agent/memory/schema.py`
- 新增字段：
  - `user_profile`
  - `device_info`
    - `model`
    - `serial_number`
    - `location`
    - `other`
  - `current_issue`
  - `attempted_steps`
  - `confirmed_facts`
  - `pending_questions`
  - `resolution_status`
  - `last_intent`

### 2.2 新增结构化记忆格式化/归一化能力
- 文件：`agent/memory/schema.py`
- 改动：
  - 新增 `normalize_structured_memory`
  - 新增 `render_structured_memory`
  - 新增 `has_meaningful_memory`
  - 自动去重列表字段、清理空值

### 2.3 记忆更新改为 JSON 输出
- 文件：
  - `agent/memory/prompt/summarizer_prompt.py`
  - `agent/memory/summarizer.py`
- 改动：
  - LLM 不再输出自由文本摘要
  - 改为输出固定 JSON 结构
  - 做了 JSON 提取与异常兜底，保证运行时稳健

### 2.4 每轮对话都会增量更新结构化记忆
- 文件：`agent/react_agent.py`
- 改动：
  - `summarize_node` 现在每轮都会读取**最新一轮对话**
  - 将这一轮内容增量合并进结构化记忆
  - 历史压缩只负责“裁剪 message 列表”，不再负责生成长期摘要

---

## 3. Memory 从字符数改为 token 预算

### 3.1 新增 token 估算工具
- 文件：`utils/token_counter.py`
- 改动：
  - 新增轻量 token 估算逻辑
  - 支持：
    - 文本 token 估算
    - 单条 message token 估算
    - 多条 message token 汇总

> 注：当前项目没有接入 provider 专属 tokenizer，因此这里使用的是**轻量估算版 token 计数**，足够用于上下文窗口控制。

### 3.2 工作记忆窗口改为 token 控制
- 文件：`agent/memory/memory_manager.py`
- 改动：
  - `get_working_memory(...)` 现在基于 token 预算选取最近上下文
  - 默认保证至少保留最近 `min_recent_turns`
  - 返回：
    - 结构化记忆快照
    - 最近工作记忆窗口

### 3.3 历史压缩改为“按轮次”裁剪
- 文件：`agent/memory/memory_manager.py`
- 改动：
  - 压缩不再按单条 message 裁剪
  - 改为按“对话轮次（turn）”裁剪
  - 防止把一轮问答拆碎

### 3.4 rewrite / route / chat / task 全部统一使用同一套 working memory
- 文件：
  - `agent/react_agent.py`
  - `agent/rewrite/rewriter.py`
  - `agent/router/router.py`
- 改动：
  - 这几条链路统一改成使用：
    - 结构化记忆
    - 最近 token 窗口
  - 让上下文装配策略一致

---

## 4. 额外优化

### 4.1 Query Rewrite 增加轻量触发判断
- 文件：`agent/rewrite/rewriter.py`
- 改动：
  - 不是每次有历史都调用 LLM 重写
  - 对明显完整的问题直接放行
  - 对“它/这个/那个/继续/还是...”等上下文依赖问句才更积极重写

### 4.2 Session 消息读取能力补全
- 文件：
  - `rag/db_services.py`
  - `api.py`
  - `app.py`
- 改动：
  - 数据库 -> API -> 前端 这条链路补齐
  - 前端可回放真实会话历史

### 4.3 关键 memory / router / cache 阈值已抽到配置文件
- 文件：
  - `config.yaml`
  - `utils/config_handler.py`
  - `agent/memory/memory_manager.py`
  - `agent/router/router.py`
  - `rag/db_services.py`
- 改动：
  - 新增并接入以下可配置项：
    - `agent.memory.max_window_tokens`
    - `agent.memory.overflow_tokens`
    - `agent.memory.target_tokens_after_compress`
    - `agent.memory.min_recent_turns`
    - `agent.router.fast_route_threshold`
    - `agent.semantic_cache.threshold`
  - 增加 `get_agent_setting()`，统一读取嵌套配置

### 4.4 新增冒烟测试脚本
- 文件：`scripts/smoke_test_history_context.py`
- 功能：
  - 默认执行本地 smoke test：
    - thread_id
    - token 估算
    - structured memory
    - working memory window
    - token-based compression
    - config 接线检查
  - 可选执行 HTTP smoke test：
    - `/v1/health`
    - `/v1/sessions`
    - `/v1/sessions/{session_id}/messages`
    - 可选流式 `/v1/chat/completions`

运行示例：

```bash
python -m scripts.smoke_test_history_context
python -m scripts.smoke_test_history_context --api-base http://localhost:8000/v1
python -m scripts.smoke_test_history_context --api-base http://localhost:8000/v1 --run-chat
```

---

## 5. 受影响文件列表

- `agent/react_agent.py`
- `agent/memory/memory_manager.py`
- `agent/memory/summarizer.py`
- `agent/memory/schema.py`（新增）
- `agent/memory/prompt/summarizer_prompt.py`
- `agent/rewrite/rewriter.py`
- `agent/rewrite/prompt/rewrite_prompt.py`
- `agent/router/router.py`
- `agent/router/prompt/router_prompt.py`
- `rag/db_services.py`
- `rag/pipeline.py`
- `api.py`
- `app.py`
- `utils/id_generate.py`
- `utils/token_counter.py`（新增）
- `utils/config_handler.py`
- `config.yaml`
- `scripts/smoke_test_history_context.py`（新增）

---

## 6. 验证建议

建议至少做以下验证：

1. 新建 session，连续多轮对话，确认长期记忆不会被重置  
2. 切换历史 session，前端能看到真实消息  
3. 连续多轮后触发 message 裁剪，确认仍能基于结构化记忆回答  
4. “这个/那个/继续”类追问能正确 rewrite 和 route  
5. task 通道在长会话下不会把全部历史塞给模型
