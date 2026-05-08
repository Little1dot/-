# 智扫通智能客服agent框架整理

## 整体结构：


## memory模块：

### 文件架构：

memory_manager.py:

- 维护一个token预算窗口
- 把最近对话保存在“短期记忆”
- 旧的对话推到“待压缩”队列
  
schema.py: 

- 定义结构化记忆的标准格式
- 规范化字段（兜底缺失、去重列表）
- 渲染成可读文本注入下次prompt
  
summarizer.py: 

- 调LLM把旧对话压缩成结构化要点
- 增量更新现有的结构化记忆  

## 问题整理：

### 上下文工程介绍
    我这个项目里的上下文工程主要分成三层：短期上下文、结构化记忆和长期可检索记忆。
    第一层是短期上下文。项目基于 LangGraph 实现 Agent 流程，当前 session 的消息存放在 state.messages 中，并通过 Redis checkpoint 持久化。为了避免历史消息无限增长，我实现了一个 AdvancedMemoryManager，它会基于 token 预算选择最近多轮对话作为 working memory。
    这里我没有简单按消息条数裁剪，也不是按字符串长度裁剪，而是基于 token 预算。配置里有 max_window_tokens、overflow_tokens、target_tokens_after_compress 和 min_recent_turns。系统每次给模型的上下文只保留最近 token 窗口内的对话，同时至少保留最近几轮。
    另外裁剪的时候我不是按单条 message 裁剪，而是按完整 turn 裁剪，也就是 user 和 assistant 作为一个整体。这样可以避免只保留用户问题、丢掉助手回答，或者只保留回答、丢掉问题，导致上下文语义断裂。
    第二层是结构化记忆。每轮对话结束后，系统会取最新一轮问答，通过 MemorySummarizer 把对话中的关键信息抽取成固定 JSON schema。这个 schema 里包括用户画像、设备型号、序列号、设备位置、当前问题、已尝试步骤、已确认事实、待确认问题、解决状态和最近意图。
    这样做的好处是，比自由文本摘要更稳定。模型不是随意写一段总结，而是按照固定结构输出，然后我再做 normalize，比如空值清理、列表去重和字段归一化。这样后续如果要做个性化客服，程序可以直接读取这些字段。
    第三层是长期可检索记忆。因为短期窗口迟早会被裁剪，所以我设计了“先归档，再裁剪”的机制。每轮回答生成后，会先进入 persist_node，把完整 user query 和 assistant answer 写入 MySQL 的 conversation_turns 和 conversation_messages。只有当 archive_persisted=True 时，后面的 summarize_node 才允许裁剪 LangGraph state 里的旧消息。
    长期记忆不仅保存在 MySQL 里，还会写入 Milvus。系统会把一轮问答转成 memory chunk，写入 conversation_memory_chunks 集合，字段里包含 user_id、session_id、turn_id、intent、content 和向量。这样后续用户问“我上次那个故障”“之前那台设备”时，模型可以通过 search_conversation_memory 语义检索历史对话，再通过 get_conversation_turns 回溯原文。
    我这里没有把完整长期历史每轮都塞进 prompt，而是默认只给模型短期上下文。当问题明显依赖历史时，再通过长期记忆工具按需检索。这样既能控制 token 成本，又能减少无关历史对当前回答的干扰。
    另外，长期记忆访问时所有查询都强制绑定 user_id，包括 MySQL 查询和 Milvus filter，避免不同用户之间发生记忆泄露。
    总结来说，这套上下文工程解决了三个问题：第一，多轮对话不断片；第二，短期窗口裁剪后历史不丢；第三，跨 session 的用户历史可以按需检索，同时 token 成本可控。

### rag链路介绍
    我这个项目里的 RAG 主要用于扫地机器人售后知识问答，比如说明书查询、故障代码解释、保养建议、联网教程、维修流程等。
    整体链路是：用户问题进入系统后，先经过 Query Rewrite 和意图路由。如果路由结果是 rag，就进入 RAG pipeline。RAG pipeline 不是简单的向量检索，而是包含权限校验、语义缓存、dense / sparse 混合召回、rerank 和答案生成几个步骤。
    首先是权限校验。因为系统支持不同用户上传不同文档，所以在检索前会先根据 user_id 校验用户有权限访问哪些文档。这个步骤要放在语义缓存之前，避免用户命中其他人文档产生的缓存答案，导致未授权知识泄露。
    然后是语义缓存。对于一些高频问题，比如“扫地机器人连不上 WiFi 怎么办”“E12 故障码是什么意思”，如果之前已经问过相似问题，系统可以通过 query embedding 在 semantic cache 里查相似问题。如果相似度超过阈值，就直接返回缓存答案，减少后续检索和 LLM 调用成本。
    如果缓存没有命中，就进入正式检索。这里我用的是 BGE-M3，它的好处是同时支持 dense 和 sparse 表示。dense 向量适合语义相似的问题，比如用户表达和知识库措辞不完全一致；sparse 向量更适合关键词、型号、故障码这类精确匹配，比如“X3”“E12”“滤芯”等。
    在 Milvus 里，知识库集合保存了文档 chunk 的内容、doc_id、dense_vector 和 sparse_vector。检索时会对用户问题同时做 dense / sparse 编码，然后执行混合召回，拿到一批候选知识片段。
    召回之后，我会再用 Reranker 做交叉排序。向量召回主要负责从大量文档中快速找候选，但相似度不一定完全等于最终相关性；Reranker 会把用户问题和候选 chunk 成对输入，重新计算更精细的相关性分数，然后选出 top-k 片段。
    最后，系统会把 top-k 高相关知识片段放进 RAG prompt，让 LLM 基于资料生成回答。prompt 中会约束模型尽量基于检索到的资料回答，如果资料不足，要明确说明没有找到相关依据，而不是编造。
    举个例子，用户问“X3 扫地机器人报 E12 怎么处理”，系统会先判断这是知识库问答，进入 RAG。检索时 dense 召回可以找到“故障处理”相关内容，sparse 召回可以精准命中“X3”“E12”这类关键词，reranker 再把真正相关的故障码说明排到前面，最后模型基于这些片段生成排查步骤。
    这个 RAG 链路相比普通 demo 的区别在于，我不只是做了向量检索，还考虑了权限控制、语义缓存、混合召回、重排序和低相关兜底。它更接近一个工程化的企业知识库问答系统。

### 一、agent架构部分

#### 1.Agentstate定义和作用：
    在 LangGraph 中,AgentState 是图(Graph)运行时在所有节点之间共享和传递的"状态对象"。它本质上是一个结构化的数据容器,定义了整个 Agent 工作流中需要被读取、修改、累积的所有字段。节点只返回需要更新的字段,LangGraph 会自动合并。_AgentStateRequired是必填项，AgentState是完整定义。

#### 2.BaseCallbackHandler是什么？有哪些用法？
  1. 流式输出的核心:on_llm_new_token，这个方法是流式 UI 的灵魂。当 LLM 启用流式(streaming=True)时,每生成一个 token 就触发一次。你可以在这里把 token 推到 WebSocket、SSE、stdout,实现"打字机效果"。
  2. 用于检测模型消耗或者限制模型输出：on_llm_end
      ``` python
      def on_llm_end(self, response, **kwargs):
          usage = response.llm_output.get("token_usage", {})
          self.total_tokens += usage.get("total_tokens", 0)
      ```

#### 3.node和edge设置特殊点：
  1. node：普通node，异步（async）node，Toolnode，Runnable node(用于构建chain)，Subgraph node（用编译好的图作为另一个图的子node，用于构建复杂agent）
  2. edge：普通edge，条件edge，入口条件edge，多节点并行和汇聚edge，自循环edge， 用 Command 替代显式 edge
  ``` python
      graph.add_edge("planner", "search_a")
      graph.add_edge("planner", "search_b")
      graph.add_edge("planner", "search_c")
      # search_a/b/c 会并行运行
      graph.add_edge("search_a", "aggregator")
      graph.add_edge("search_b", "aggregator")
      graph.add_edge("search_c", "aggregator")
      # aggregator 会在 a/b/c 都完成后运行一次
    ```
#### 4.如何实现流式输出：

    ┌──────────────────────────────────────────────────────────────────┐
    │  LLM 提供商 (OpenAI/Anthropic/...)                               │
    │  ↓ 流式 API (HTTP chunked 或 SSE)                                │
    ├──────────────────────────────────────────────────────────────────┤
    │  后端: LangGraph 节点内调用 LLM                                   │
    │  ↓ astream_events / astream(stream_mode="messages")              │
    ├──────────────────────────────────────────────────────────────────┤
    │  后端: FastAPI 异步生成器,逐 token yield                          │
    │  ↓ StreamingResponse (SSE / NDJSON / Chunked)                    │
    ├──────────────────────────────────────────────────────────────────┤
    │  网络传输: HTTP/1.1 chunked transfer-encoding                     │
    │  ↓                                                                │
    ├──────────────────────────────────────────────────────────────────┤
    │  前端: fetch + ReadableStream (或 EventSource)                    │
    │  ↓ 解析协议、累积 token                                           │
    ├──────────────────────────────────────────────────────────────────┤
    │  前端: React/Vue 状态更新,Markdown 渲染                           │
    │  ↓                                                               │
    │  用户看到打字机效果                                               │
    └──────────────────────────────────────────────────────────────────┘

    1. 后端token流实现
    ``` python 
    # token级流式输出：astream_events（捕捉节点输出）
    async for event in graph.astream_events(input, version="v2"):
        if event["event"] == "on_chat_model_stream":
            token = event["data"]["chunk"].content
            yield token  # ← 真正的逐 token 流式输出 ✅

    # 这样 yield 的是完整节点输出，不是 token（node使用）
    async for chunk in get_chat_model().astream(input_messages):
        if chunk.content:
        full_response += chunk.content ← 整块输出，有明显延迟感
    ```
    二者是相辅相成的，因为对于event来说，只有通过chunk和astream才能被捕捉，因此，对于节点内部，当我们需要输出结果的时候，就通过stream方式组装ans，这时候封装好的agent类会捕捉这个stream，并且通过event的方式逐token生成。（invoke是否能捕捉存疑）

    2. 传输协议：
    协议 1:SSE(Server-Sent Events)—— 推荐
    基于 HTTP 的单向流式协议,专为服务端推送设计,浏览器有原生 EventSource 支持(虽然 POST 场景通常不用它,改用 fetch+手动解析)。

    ```
    格式:每条消息以 data:  开头,以 \n\n 结尾。
    data: {"type": "token", "data": "今"}\n\n
    data: {"type": "token", "data": "天"}\n\n
    data: {"type": "tool_start", "name": "search"}\n\n
    data: {"type": "done"}\n\n
    ```
    优点:协议简单、自带事件分隔、HTTP/1.1 chunked 天然兼容、自动重连(EventSource)、Nginx 等中间件容易配置。
    缺点:单向(服务端→客户端),要双向得用 WebSocket。

    其它协议：
    - NDJSON / JSON Lines
    - WebSocket

    1. fastapi实现SSE：
``` python 
    from fastapi import FastAPI
    from fastapi.responses import StreamingResponse
    import json

    app = FastAPI()

    @app.post("/chat/stream")
    async def chat_stream(req: ChatRequest):
        async def event_generator():
            try:
                async for event in chat_service.stream_chat(req.query, req.thread_id):
                    # SSE 格式:data: <json>\n\n
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            except Exception as e:
                error_event = {"type": "error", "message": str(e)}
                yield f"data: {json.dumps(error_event)}\n\n"
        
        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",   # 关键!告诉 Nginx 不要缓冲
                "Connection": "keep-alive",
            },
        )
```

#### 5.LangGraph 的 state 里你维护了哪些字段？
    初始必填字段：
    query: str
    user_id: int
    session_id: str
    thread_id: str
    ---
    非必填字段：
    messages: Annotated[list, messages_reducer]
    rewritten_query: str
    intent: str
    final_response: str
    is_report: bool
    structured_memory: dict[str, Any]
    latest_turn_id: str
    archive_persisted: bool

#### 6.为什么要用 Redis checkpoint？如果不用 checkpoint 会有什么问题？
    Redis checkpoint 用来保存 LangGraph 的会话状态，核心是保存：thread_id 对应的 state
    使用它的原因：

    多轮对话需要状态延续
    不然每次请求都是无状态的，模型不知道上一轮聊了什么。

    服务重启后状态可恢复
    如果只存在内存里，应用重启后当前会话上下文就丢了。

    支持按 thread_id 隔离会话
    项目里 thread_id 是 u{user_id}:s{session_id}

    可以保证不同用户、不同 session 的状态隔离。

    如果不用 checkpoint，就需要每轮从 MySQL 重新加载历史，再组装 state。
    这也能做，但延迟更高，状态恢复逻辑更复杂，而且 LangGraph 自带的多轮状态能力就用不上了。

#### 7.你的 LangGraph 中为什么把 persist 放在 summarize 前面？
    先归档，再裁剪。
    summarize 里会做两件事：
    更新结构化记忆；
    当 messages 超过 token 预算时，裁剪短期上下文。
    如果先 summarize，再 persist，就可能出现：短期 messages 被裁剪了，但原始对话还没写入 MySQL
    一旦中间失败，历史原文就丢了。
    只有 archive_persisted=True
    才允许裁剪 messages

#### 8.snapshot 节点是同步阻塞主流程，还是作为流程中的容错步骤？失败了怎么办？
    目前是同步阻塞主流程，如果要进一步优化，可以把 snapshot 异步化，放到后台队列里做，避免它增加主链路延迟。
    触发条件：
    每新增若干轮对话
    或新增内容达到一定 token
    或问题解决
  

### 二、Query Rewrite

#### 如何评估 Query Rewrite 是否真的提升了效果？
    我会分两层评估：改写质量 和 下游效果。

    第一，看改写本身是否正确：

    原始 query 是否被补全了指代信息；
    有没有引入不存在的信息；
    有没有改变用户原意；
    对不需要改写的问题，是否保持原样。

    第二，看下游指标是否提升：

    路由准确率是否提升；
    RAG 召回 top-k 命中率是否提升；
    最终回答准确率是否提升；
    无效改写率是否下降；
    额外 LLM 调用带来的延迟是否可接受。
    所以我不会只看 rewrite 文本好不好，而是看它有没有让后面的 route、retrieval、generation 变好。 

#### 你有没有保留原始 query？为什么？
    有，必须保留。

    原始 query 和 rewritten query 作用不同：原始 query 代表用户真实输入，用于历史归档、前端展示、审计和问题追踪
    rewritten query	用于路由、RAG 检索、工具调用等下游理解任务

    保留原始 query 的原因：
    可追溯：出了问题可以对比原始 query 和 rewritten query。
    防止改写污染历史：长期记忆里应该保存用户真实说过的话。
    前端展示需要真实输入：不能把改写后的句子展示成用户输入。
    便于调试：如果回答错了，可以判断是不是 rewrite 改错导致的。
    在我的项目里，回答生成后保存消息时，用的是用户原始 query；而路由和 RAG 使用的是 rewritten_query or query。

#### Query Rewrite 使用哪些上下文？最近历史？结构化记忆？长期记忆？
    最近短期对话历史 recent_history，也就是通过 AdvancedMemoryManager.get_working_memory() 从 state.messages 中按 token 预算取出的最近多轮对话。

    这样设计的原因是：
    rewrite 主要解决当前会话里的指代消解；
    最近几轮上下文通常已经足够；
    不把长期记忆默认注入，可以控制 token 和延迟；
    避免用过期历史错误影响当前改写。

    如果后续优化，我会考虑在两种情况下引入长期记忆：
    用户明确说“上次、之前、上回那台设备”；
    当前 session 最近历史不足以消解指代。
    这时可以先检索长期记忆，再辅助 rewrite。

#### 如果 rewrite 改写错了，会对后续 RAG 或 task 有什么影响？
    比如用户原本是在问故障处理，rewrite 错成闲聊问题，可能导致：比如用户原本是在问故障处理，rewrite 错成闲聊问题：如果 rewrite 改错任务目标或参数，可能导致工具选错、参数错。
    所以我会保留原始 query，并且对 rewrite 做轻量触发：只有短句、指代词、上下文依赖问题才改写；完整问题直接放行，降低误改风险。

### 三、Router
#### 你为什么要设计 SemanticRouter + HybridIntentRouter 两层路由？
    只用 LLM 路由：
    准确率更高，但成本高，延迟高；
    每次都调用模型，不适合高频客服请求。

    只用 SemanticRouter：
    速度快、成本低；但复杂情况准确率低，而且难以完全覆盖。

    二者结合：简单问题低延迟，复杂问题高准确率，整体成本可控

#### 你的意图类别为什么只分为 chat / rag / task？有没有考虑更细粒度分类？
    路由简单稳定：类别少，误分类风险更低。
    和系统架构匹配：每类意图对应一个明确节点。
    便于扩展：后续可以在 task 内部再细分工具类型。
    降低 LLM 分类成本：不需要让路由器一次判断太多细粒度业务意图
    如果业务复杂，可以对rag和task做进一步细分：
    一级：chat / rag / task
    二级：rag → 故障码 / 说明书 / 保养 / 联网教程
        task → 天气 / 定位 / 报告 / 外部数据查询 / 工单

#### fast route 的阈值是多少？为什么设这个值？
    阈值高：误路由少，但 LLM fallback 多
    阈值低：速度快，但误路由风险高
    当前项目更看重准确率，所以设得偏保守。

#### 你如何判断一个问题是“上下文依赖”的？
    比如问题中含有指代词，以及追问词

#### 如果用户问“还是不行”，你的路由器怎么知道应该走 RAG 还是 chat？
    “还是不行”本身信息不足，所以不能只看当前 query。

    当前逻辑会把它识别为上下文依赖问题，因为它包含：
    所以不会直接走 fast route，而是进入 LLM fallback，并带上最近对话历史。

#### 如果 embedding 路由和 LLM 路由结果冲突，你信哪个？为什么？
    高置信 embedding + 非上下文依赖 → 信 embedding
    低置信 / 上下文依赖 / 触发 LLM → 信 LLM

#### 你有没有做过路由准确率评估？怎么构造测试集？
    我会用离线标注集评估路由准确率，把每条 query 标注成 chat / rag / task，然后跑当前路由器，看预测和标注是否一致。
    三种query：普通单轮问题 + 边界模糊问题 + 多轮上下文问题

#### 如果新增一个“售后工单创建”意图，你会怎么改路由体系？
    售后工单创建本质上就是工具调用，因此有两个方式。
    两种方式：1. 在task内部写一个工具 2. 在task创建二级路由，task -> ticket_create

### 四、Rag链路问题
#### 详细讲一下你这个 RAG 从用户问题到最终回答的完整链路。
    我的 RAG 链路是：用户问题先经过 Query Rewrite 和意图路由，intent走rag后，先做用户文档权限校验，再查语义缓存；缓存未命中时，用 BGE-M3 做 dense/sparse 混合召回，在 Milvus 中检索候选 chunk，再用 Reranker 做交叉排序，重新计算相关性，选出最终 top-k 片段。最后把 top-k 片段放入 prompt，让 LLM 基于资料生成答案，并通过 SSE 流式返回。
    
    回答结束后，再进入 MySQL 持久化和长期记忆更新链路。

#### 什么是 dense / sparse 混合召回？为什么不用单纯 dense retrieval？dense 向量和 sparse 向量分别适合什么场景？多路召回结果如何合并、去重和排序？
    dense retrieval：语义向量检索
    sparse retrieval：关键词/稀疏向量检索

    dense / sparse 混合召回就是同时使用语义向量检索和关键词稀疏检索。dense 更适合自然语言语义匹配，比如“无法回充”和“回不了充电座”；sparse 更适合型号、故障码、参数这类精确匹配，比如“X3”“E12”“2.4G WiFi”。

    只用dense的问题是：因为扫地机器人售后场景里有大量型号和故障码，单纯 dense 可能召回语义相近但型号不对的内容。

    多路召回结果如何合并、去重和排序：多路召回时，一般先分别取 dense top-k 和 sparse top-k，然后合并候选，用 chunk_id 或 doc_id 去重，再用加权分数或 RRF 做初排，最后交给 reranker 重排序，取最终 top-k 给 LLM

#### Milvus 中你的知识库 collection schema 是怎么设计的？如果 Milvus 检索超时，你的系统怎么降级?
    我的知识库 collection 存的是文档 chunk 和向量，核心字段包括 doc_id、content、dense_vector 和 sparse_vector。doc_id 用于权限过滤和溯源，content 用于最终 prompt，dense 向量做语义召回，sparse 向量做关键词、型号、故障码召回。dense 维度是 1024，对应 BGE-M3。索引上 dense 用 HNSW + COSINE，sparse 用稀疏倒排索引。

    如果 Milvus 检索超时，我不会让模型基于空资料硬答。RAG 场景下会返回“知识库检索暂时不可用”或只给明确标注的通用建议；如果语义缓存已命中且权限校验通过，可以走缓存；如果只是长期记忆检索超时，则降级为短期上下文或 MySQL 历史。工程上会设置 timeout、异常捕获和日志监控，避免检索超时拖垮整个请求。

#### 你的文档是如何切分 chunk 的？chunk 大小怎么定？chunk 太大或太小分别有什么问题？
    我的 chunk 切分原则是语义完整性优先。说明书、维修文档会优先按标题、段落、FAQ、故障码条目和操作步骤切分；如果段落太长，再按 token 长度继续切，并保留 overlap。

    chunk 大小一般控制在几百 token，比如 300 到 500 tokens。太大会导致主题混杂、向量表示被稀释、prompt 成本高；太小会导致语义不完整、召回碎片化，尤其是维修步骤容易被切断。

    所以我会根据文档类型调整：故障码和 FAQ 可以短一些，维修流程类 chunk 要保证步骤完整。

#### 你提到用了 Reranker，它在什么时候使用？解决什么问题？Reranker 和向量检索的区别是什么？
    向量检索本质上是粗召回。它把 query 和 chunk 分别压缩成向量，再用相似度判断相关性，速度很快，但会损失细节。
    向量检索的问题：两个向量在语义空间里近不近。优点是快，可以在大量文档中快速找候选。但问题是，它不是逐字逐句理解 query 和 chunk 的关系。此外，一个 chunk 可能有几百 token，但最后会被压缩成一个固定维度向量，比如 BGE-M3 dense 是 1024 维，压缩后会丢掉一些细节。
    
    在售后场景里，型号、故障码、步骤、适用条件都很关键。比如 X3 和 X5、E12 和 E21 在语义空间里可能很接近，但业务上完全不同。向量检索可能召回语义相似但不能准确回答问题的片段。
    rerank可以直接建模两者之间的细粒度关系，比如：query 问的是“原因”还是“处理步骤”；chunk 是否包含对应故障码；chunk 是否适用于对应型号；chunk 是否真的回答了问题；chunk 里有没有否定或限制条件。所以它比向量检索更慢，但排序更准。

    Reranker 会把 query 和候选 chunk 成对输入模型，重新判断这个 chunk 是否真的能回答当前问题。它能更细粒度地看型号是否匹配、故障码是否匹配、问的是原因还是处理步骤。

    所以我的链路是先用向量检索快速从全库召回候选，再用 reranker 精排。简单说，向量检索负责“找得全、找得快”，reranker 负责“排得准”。

#### 最终送给 LLM 的 top-k 是多少？如何选择？
    一般分成两部分，先走混合检索返回top-k为20，然后通过rerank再次筛选，最终送给 LLM 的 top-k 通常控制在 3 到 5 个 chunk。

    选择 top-k 时主要看：chunk 长度；prompt token 预算；
    如果 chunk 比较短，可以取 5 个；如果 chunk 比较长，可能只取 3 个。核心原则是保证资料足够支撑回答，同时不要把无关内容塞进 prompt。

    不要说死固定值，建议说：默认 3~5，根据 token budget 和 reranker score 动态控制

#### 如果检索结果相关性很低，你怎么避免模型胡编？你的 RAG prompt 是怎么约束模型基于资料回答的？如果知识库里没有答案，你希望模型怎么回答？
    我会从检索和生成两侧控制。检索侧会看 reranker score，如果低于阈值，低于threshold的 context 不交给模型。

    Prompt 侧会要求模型只能基于给定资料回答，资料不足时明确说明“知识库中没有找到相关依据”，不能编造故障原因、型号参数或维修步骤。

    如果知识库没有答案，我希望模型直接说明没有找到可靠资料，并引导用户补充型号、故障码、具体现象，必要时建议转人工或创建售后工单。
    
#### 如何评估 RAG 效果？你会看哪些指标？
    我会从检索和生成两层评估 RAG。检索侧看 Recall@K、Hit@K、MRR、NDCG，判断正确 chunk 有没有被召回、排序是否靠前。生成侧看答案准确性、忠实性、完整性和拒答正确率，判断模型有没有基于资料回答，资料不足时有没有避免胡编。

    工程上还会看响应时间、P95 延迟、缓存命中率、检索超时率和用户反馈。评估集会覆盖故障码、联网、保养、操作说明、无答案问题和多轮追问，并标注标准答案和相关 chunk。

### 五、上下文工程
#### 你项目里的短期记忆和长期记忆分别是什么？为什么要从“单一摘要压缩”升级为“双层记忆系统”？
    项目里的短期记忆是当前 session 最近几轮原始对话，存在 LangGraph state.messages，并通过 Redis checkpoint 保持状态，再由 AdvancedMemoryManager 按 token 预算截取工作窗口。它主要解决当前多轮对话连续性。
    长期记忆是持久化、可检索的历史信息，包括 MySQL 中的 conversation_turns、conversation_messages，Milvus 中的 conversation_memory_chunks，以及 MySQL 里的 memory_snapshots。它主要解决历史回溯和跨 session 个性化问题。

    之所以从单一摘要压缩升级为双层记忆，是因为单一摘要容易丢细节、不可追溯，而且多轮摘要会产生信息漂移。双层记忆可以让短期窗口负责当前上下文，长期记忆负责完整归档和按需检索，既控制 token 成本，又保证历史不丢。

#### 短期滑动窗口是怎么实现的？为什么用 token 预算，而不是按轮数或字符串长度？你的 token 计算是精确 tokenizer 还是估算？会有什么误差？
    我的短期滑动窗口是基于 token 预算实现的：先按 user/assistant 切成 turn，然后从最新 turn 往前回填，在 max_window_tokens 范围内尽量保留上下文，并保证最近 min_recent_turns 轮不被裁掉。之所以用 token 而不是轮数或字符串长度，是因为大模型真正受限的是 token，而且每轮对话长度差异很大。当前 token 统计是轻量估算，不是精确 tokenizer，因此在中英文混合、代码日志、URL 和不同模型 tokenizer 下会有误差，但通过安全预算、压缩阈值和长期记忆索引来降低误差影响。

#### min_recent_turns 的作用是什么？什么时候触发短期窗口裁剪？裁剪掉的历史如何保证不丢？
    min_recent_turns 的作用是保证即使 token 超限，也至少保留最近几轮完整对话，避免最近上下文被裁得太干净。比如配置为 2，就至少保留最近 2 轮 user-assistant 对话，这样 rewrite、route 和回答生成仍然有基本上下文。

    短期窗口裁剪不是每轮都做，而是当 state.messages 的 token 数超过 overflow_tokens 时触发。触发后会从最旧的 turn 开始移除，直到剩余内容接近 target_tokens_after_compress，同时保证不少于 min_recent_turns。

    被裁剪掉的历史不会丢，因为我的流程是“先归档，再裁剪”。每轮回答生成后，系统会先把完整问答写入 MySQL 的 conversation_turns 和 conversation_messages，只有 archive_persisted=True 时才允许裁剪短期 state。后续如果需要历史，可以从 MySQL 回溯原文，或者通过 Milvus 长期记忆索引检索回来。

#### 为什么裁剪时按 turn 裁剪，而不是按单条 message？conversation_turns 和 conversation_messages 有什么区别？conversation_memory_chunks 里面存的是什么？
    conversation_turns 是一轮问答级别，保存用户问题和助手回答，是长期记忆的主归档表。

    conversation_messages 是单条消息级别，保存每条 user / assistant 消息，更接近原始对话明细，方便回放和审计。

    conversation_memory_chunks 是 Milvus 里的向量检索层，把历史问答转成 chunk 和 embedding，用于语义检索。检索时先在 Milvus 找相关 chunk，再通过 turn_id 回 MySQL 查完整 turn。

    简单说：turns 负责归档一轮问答，messages 负责保存原始消息明细，memory_chunks 负责让历史对话可被语义检索。

#### 为什么要同时存 turn 和 message 两张表？
    conversation_turns适合：快速回溯一轮完整问答；做长期记忆索引；生成 snapshot；记录 vector_indexed 状态。
    conversation_messages：保留更原始的对话明细；前端历史回放；审计和问题排查；未来支持一轮中多条 tool message / system message。

#### 长期记忆为什么既要存 MySQL，又要存 Milvus？
    因为两者职责不同。

    MySQL 负责可靠存储和精确查询：
    保存完整原文；
    支持按 user_id、session_id、turn_id 精确查询；
    支持事务、审计和恢复；
    作为长期记忆的 source of truth。

    Milvus 负责语义检索：
    根据用户问题找相似历史；
    支持“上次那个问题”“之前那台设备”这种模糊查询；
    适合向量相似度搜索，但不适合作为唯一事实存储。

#### 你如何从一轮对话生成 memory chunk？
    Agent 完成回答
        ↓
    persist_node 保存完整 turn 到 MySQL
        ↓
    index_memory_node 根据 turn_id 触发索引
        ↓
    ConversationVectorIndex 拼接 用户问题 + 客服回答
        ↓
    按 token 阈值切分成 chunk
        ↓
    生成 dense/sparse 向量
        ↓
    写入 Milvus
        ↓
    MySQL 标记 vector_indexed = 1

#### 长期记忆检索时 scope 有哪些？current_session 和 all_sessions 有什么区别？
    长期记忆检索主要有两个 scope：current_session 和 all_sessions。

    current_session 只检索当前会话里的历史，适合用户说“刚才那个问题”“继续上面的排查”。

    all_sessions 会检索该用户所有历史会话，适合用户说“上次那台机器”“之前报过的问题”。

    不管是哪种 scope，都会强制带 user_id 过滤，保证不会检索到其他用户的历史

#### search_conversation_memory 和 get_conversation_turns 有什么区别？为什么先 search，再 get turns？
    search_conversation_memory 是语义检索工具，用来根据当前 query 在 Milvus 的长期记忆向量索引里找相关历史片段。它解决的是“我不知道具体是哪一轮历史，只能按语义找”的问题。

    get_conversation_turns 是原文回溯工具，用来根据 turn_id 或 session_id 从 MySQL 里读取完整原始问答。它解决的是“已经知道是哪几轮历史，需要看完整原文”的问题。

    因为长期历史可能很多，不能直接把所有历史都查出来给模型。
    所以先用 search_conversation_memory 在 Milvus 里做语义召回，找到可能相关的 turn_id。

    然后再用 get_conversation_turns 根据这些 turn_id 回 MySQL 查完整问答原文。
    这样既能利用向量检索解决模糊历史查找，又能保证最终使用的是 MySQL 里的可靠原文，而不是只依赖向量库里的片段。


#### get_memory_snapshot 适合什么场景？memory_snapshots 是怎么生成的？触发条件是什么？snapshot 里为什么要保留 source_turn_ids？
    get_memory_snapshot 适合需要快速了解用户长期状态的场景。
    比如用户问“我之前的问题处理到哪了”“我那台设备之前都修过什么”，这类问题不一定需要逐条翻历史，而是需要一个结构化概览。
    snapshot 里会保留用户画像、设备信息、未解决问题、已解决问题、偏好和最近意图等信息，适合快速恢复长期上下文。

    snapshot 不是每轮都生成，而是按阈值触发。
    当前项目里主要有三个触发条件：
    第一，对话轮数达到一定间隔，比如 snapshot_turn_interval=8；
    第二，新增对话 token 达到一定阈值，比如 snapshot_token_interval=4000；
    第三，问题状态变成 resolved，说明一次客服问题基本结束，可以沉淀总结。
    触发后，系统会读取上一次 snapshot 之后的新 turn，把这些原始对话交给 SnapshotSummarizer，生成新的结构化长期快照，并按 version 保存。

    source_turn_ids 是为了可追溯。
    snapshot 是模型总结出来的结构化记忆，存在总结错误或信息过期的可能。
    保留 source_turn_ids 后，如果后续发现某条长期记忆有问题，可以回到原始 turn 查看依据。
    这也方便审计和调试，能判断这条记忆是从哪几轮对话沉淀出来的，而不是模型凭空生成的。

#### 如果历史记忆和当前用户说法冲突，你怎么处理？
    我会优先相信当前用户最新输入。
    长期记忆只能作为历史参考，不应该覆盖用户当前明确表达。
    如果发生冲突，比如历史记忆里设备型号是 X3，但用户当前说是 X5，我会以当前说法为准，同时可以提示用户确认：“我之前记录的是 X3，现在你提到的是 X5，请确认当前处理的是哪台设备。”
    在记忆更新时，也应该把新信息作为更新版本写入，而不是简单和旧信息混在一起。

#### 如果用户要求“忘记我之前的信息”，你会怎么设计删除机制？
    我会做成按用户维度的记忆删除能力，至少包括三部分。
    第一，删除或匿名化 MySQL 中的长期记忆原文，比如 conversation_turns、conversation_messages、memory_snapshots。
    第二，删除 Milvus 中该用户的 conversation_memory_chunks，通过 user_id filter 删除对应向量索引。
    第三，清理 Redis checkpoint 中该用户当前 session 的状态，避免短期上下文继续保留。
    工程上我会保留删除审计记录，但不保留用户隐私内容。删除后，后续回答不能再依赖这些历史记忆。

#### 长期记忆会不会越会，所以长期记忆不能无限增长，需要生命周期管理。
    会，所以长期记忆不能无限增长，需要生命周期管理。
    我会分三层处理：
    第一，原始对话归档可以做冷热分层，比如近期数据在线保存，较老数据归档到低成本存储。
    第二，向量索引可以只保留高价值记忆，比如包含设备、故障、维修步骤、用户偏好、未解决问题的 turn；寒暄类、低价值对话不写入长期索引。
    第三，周期性生成 snapshot，用结构化摘要压缩长期状态。旧的低价值明细可以降低检索优先级，或者按保留策略清理。
    后续也可以引入 importance score、last_accessed、过期时间和 resolution_status 来决定保留或淘汰。来越大？如何做过期、压缩或重要性筛选？

#### 为什么不把完整历史每轮都注入 prompt？
    因为完整历史每轮注入会有三个问题。
    第一，token 成本很高，长会话很快超过上下文窗口。
    第二，历史里有大量无关内容，会干扰模型判断。
    第三，跨 session 历史可能很多，全部注入不可控，也容易引入过期信息。
    所以我的策略是默认只注入短期 working memory，长期记忆通过工具按需检索。
    这样能控制成本，也能让模型只在需要历史时读取相关片段。

#### 你的长期记忆工具什么时候会被模型调用？
    长期记忆工具不是每轮都调用，只在问题明显依赖历史时调用。

### 六、测试与评估问题
#### 你怎么验证路由准确率？
    离线标注集评估路由准确率，把每条 query 标注成 chat / rag / task，然后跑当前路由器，看预测和标注是否一致。
    三种query：普通单轮问题 + 边界模糊问题 + 多轮上下文问题
    重点看多轮对话的router准确率

#### 你怎么验证 Query Rewrite 效果？
    第一层是看改写query。指代是否消解；是否保留设备型号；是否保留故障码；
    第二层是看 rewrite 和原query分别跑一遍，看对下游有没有提升？路由准确率是否提升；RAG Hit@K 是否提升；最终回答准确率是否提升；是否引入误改写

#### 你怎么验证 RAG 回答准确性？


#### 你怎么验证长期记忆能正确回溯？

#### 你怎么验证不会发生跨用户数据泄露？

#### 你怎么验证短期窗口裁剪后上下文仍然可用？
    短期窗口主要由 AdvancedMemoryManager 控制。
    我会构造长对话，让 state.messages 超过：overflow_tokens: 2400、触发裁剪，然后验证：
            最近 min_recent_turns 是否还在；
            是否按完整 turn 裁剪，而不是只裁掉 user 或 assistant；
            裁剪前是否已经完成长期归档；
            rewrite / route / chat 是否还能使用最近上下文；
            被裁剪的历史是否能从长期记忆查回。
            项目里已有一个冒烟测试脚本：
#### 你有没有构造多轮对话测试集？

#### smoke test 具体测了什么？
    什么是冒烟测试：Smoke test 是系统上线或改动后的基础健康检查。在项目里用它快速验证上下文管理、token 估算、session API、短期窗口裁剪和 SSE 流式接口是否能跑通。它不是完整单元测试或准确率评估，而是先保证核心链路没有明显断裂。

#### 如果让你上线前做压测，你会关注哪些指标？

#### 如何定位一次回答错误是 rewrite、route、retrieve、rerank 还是 generate 的问题？


### 七、真实性问题
#### 你最开始的上下文管理方案是什么？为什么后来改了？
    我最开始的方案比较简单：
    主要依赖 LangGraph state.messages 保存当前 session 的历史消息，然后当历史过长时，用 LLM 做摘要压缩，把旧对话压成 summary，再继续放进 prompt 里。
    这个方案在 demo 阶段能跑通，但后来发现几个问题：
    第一，摘要不可追溯。
    一旦原始对话被压缩掉，如果 summary 漏掉了设备型号、故障码、用户已尝试步骤，后面就很难恢复。
    第二，摘要会漂移。
    多轮反复压缩后，模型可能把一些不确定信息写成确定事实，或者遗漏关键限制条件。
    第三，跨 session 记忆不够好。
    如果用户换了一个会话再问“我上次那台设备怎么样了”，单纯依赖当前 state 处理不了。

    然后我加入了snapshot，也就是生成结构化的存储，来优化长期记忆和压低摘要漂移，但单靠snapshot的问题是，snapshot的内容含量太少，而且跨session对话记忆的问题依旧存在。

    所以后来我把上下文管理升级成了短期窗口 + 长期可检索记忆：
    短期层面：AdvancedMemoryManager 按 token 预算保留最近多轮原始对话；
    长期层面：每轮完整问答先写入 MySQL 的 conversation_turns / conversation_messages；
    再把对话 turn 转成 chunk，写入 Milvus 的 conversation_memory_chunks；
    同时通过 memory_snapshots 沉淀结构化快照；
    模型需要历史时，通过 search_conversation_memory、get_conversation_turns 等工具按需回溯。
    所以现在不是简单“压缩历史”，而是：短期负责当前上下文，长期负责原文可追溯和按需检索。

#### 你说“企业级 RAG”，企业级体现在哪里？ & 你这个项目和普通 RAG demo 最大区别是什么？
    我说企业级不是指规模很大，而是指它考虑了真实业务系统里必须面对的问题。
    第一，权限控制。
    RAG 检索前会先查用户有权限访问的文档，只有 allowed_docs 里的文档才能进入检索范围，避免不同用户之间知识库泄露。
    第二，混合召回。
    不是只做向量检索，而是用 BGE-M3 同时生成 dense 和 sparse 表示。
    dense 负责语义相似，sparse 负责型号、故障码、关键词精确匹配。
    第三，Rerank 精排。
    召回后再用 reranker 重排，避免仅靠向量相似度把“语义像但业务不对”的文档排到前面。
    第四，语义缓存。
    高频问题可以通过 semantic cache 直接命中，减少重复检索和 LLM 调用成本。
    第五，工程化链路完整。
    包括 FastAPI SSE 流式输出、MySQL 会话持久化、Redis checkpoint、Milvus 向量库、模型 fallback、异常兜底和 smoke test。

    所以它和普通 RAG demo 的区别是：普通 demo 更关注“能不能搜到文档并回答”，而我这个系统更关注权限、安全、延迟、可恢复、可追溯和多轮对话连续性。

#### 如果只保留一个亮点，你认为这个项目最值得讲哪个？
    如果只能保留一个亮点，我会讲：
    短期滑动窗口 + 长期可检索记忆的上下文工程。
    原因是它最能体现 Agent 项目和普通 RAG demo 的差异。
    具体来说，我不是把所有历史都塞进 prompt，也不是只做一个 summary，而是做了分层
    核心点：
    多轮对话不能断；
    历史太长不能全塞；
    历史裁剪后不能丢；
    长期记忆不能跨用户泄露；
    模型需要历史时应该按需检索。

#### 这个项目目前还有哪些不足？如果给你两周继续优化，你会优先做什么？
    评估体系：
    Rewrite部分：
    memory部分：
    rag部分：

### 八、数据库问题

你 MySQL 里有哪些核心表？

sessions 表和 chat_history 表分别有什么用？

chat_history 和 conversation_turns 是否重复？为什么都需要？

conversation_turns.vector_indexed 字段有什么作用？

为什么 conversation_turns 需要 thread_id？

memory_snapshots.version 如何递增？

哪些字段建了索引？为什么？

如果对话量很大，MySQL 表如何分库分表或归档？

Milvus collection 的索引类型是什么？为什么选择 HNSW？

dense vector 维度是多少？为什么是这个维度？

### 九、fastapi / sse 问题
FastAPI 提供了哪些核心接口？

/v1/chat/completions 是如何实现流式响应的？

SSE 和 WebSocket 为什么选 SSE？

流式输出时，LangGraph 事件是怎么转成前端 token 的？

如果中间工具调用耗时较长，前端会不会卡住？

Streamlit 前端如何管理 session 切换？

前端切换历史 session 时，消息是从哪里加载的？

为什么不能只依赖前端本地保存消息？

如果用户刷新页面，会话状态如何恢复？

### 十、模型工厂 / 容灾降级问题

你说用了懒加载单例模型工厂，为什么要这样做？

chat model、embedding model、reranker model 分别如何初始化？

如果主模型不可用，如何 fallback 到 Ollama？

fallback 的触发条件是什么？超时、异常还是状态码？

本地 Ollama 模型和主模型能力差异较大，会不会影响输出质量？

fallback 后是否会影响工具调用能力？

embedding 模型如果不可用，RAG 和语义路由还能工作吗？

你如何监控当前使用的是主模型还是 fallback 模型？

### 十一、ReAct 工具调用问题

#### 你项目中有哪些工具？分别解决什么问题？

#### ReAct Agent 在你的 task 场景里怎么工作？

#### 工具调用循环最大次数是多少？为什么要限制？

#### 如果工具调用失败，模型如何恢复？

#### 工具返回内容太长怎么办？

#### 报告模式切换是怎么实现的？
    通过is_report标识来实现。

#### 天气查询、定位、外部数据查询这些工具怎么注册到 Agent？

memory tools 和普通 task tools 是怎么组合的？

#### 如何避免模型滥用长期记忆工具？

#### 如果模型连续调用同一个工具死循环，你怎么防护？

#### 十二、权限校验：
你说“检索前接入用户文档权限校验”，具体怎么做的？

为什么权限校验要放在 semantic cache 之前？

如果缓存命中了一个用户无权限的答案，会发生什么？你怎么避免？

用户 A 和用户 B 上传了不同文档，如何保证不会互相检索到？

Milvus 检索时有没有带 user_id 或 doc_id filter？

MySQL 里如何维护用户和文档的权限关系？

如果用户权限变更，语义缓存里的旧答案如何处理？

长期记忆检索时如何避免跨用户泄露？

### 十三、语义缓存
#### 你的语义缓存缓存的是什么？query、answer，还是检索结果？
    query embedding + answer
    也就是说，系统会把用户问题编码成 dense vector，然后把最终生成的答案存进去。后续相似问题进来时，如果 query 向量相似度足够高，就直接返回缓存答案。
    我没有缓存检索结果，主要是因为：
        检索结果依赖知识库状态和权限；
        chunk 可能更新、删除、重新切分；
        缓存最终 answer 命中后延迟最低。
        不过这也带来一个问题：如果知识库更新了，answer 缓存可能过期，所以后面需要做缓存失效机制。
#### 语义缓存命中的判断标准是什么？相似度阈值是多少？为什么这么设？
    把当前 query 做 embedding，然后去 Milvus 的 semantic cache collection 里查最相似的历史 query，只取top1如果相似度大于阈值则认为命中，直接输出结果。
    相似度阈值是 0.95


#### 语义缓存会不会导致答案过期？如果知识库更新了，语义缓存怎么失效？
    会，这是语义缓存必须考虑的问题。
    因为当前缓存的是最终 answer，如果知识库内容更新了，比如：
        故障处理流程变了；
        产品说明书更新了；
        某个文档被删除；
        用户权限变化了；
        chunk 重新切分或重建索引了；
        那旧答案可能已经不准确。

    当前代码里还没有完整的自动失效机制，这是一个可以优化的点。
    如果做生产级优化，我会加几种机制：
    第一，增加 TTL
        缓存记录增加过期时间，比如 1 天或 7 天，到期自动失效。
    第二，增加知识库版本号
        缓存 answer 时，不只存：query_vector + answer
        还要存：doc_version / kb_version / related_doc_ids
        当知识库更新后，版本号变化，旧缓存就不再命中。
    第三，按文档失效
        如果某个 doc_id 更新，就删除和这个 doc_id 相关的缓存。
    第四，权限维度隔离
        如果答案依赖用户权限，就要把缓存 key 或过滤条件扩展成：
        user_id / tenant_id / allowed_doc_ids_hash / kb_version
        否则全局 answer cache 可能存在权限风险。

#### 语义缓存和 RAG 检索的执行顺序是什么？
     1. 查询用户可访问文档 allowed_docs
     2. 如果没有权限，直接返回无权限提示
     3. 查询 semantic cache
     4. cache 命中则直接返回 answer
     5. cache 未命中，再做 embedding
     6. Milvus 混合召回
     7. rerank
     8. LLM 生成
     9. 异步写入 semantic cache

#### 语义缓存适合哪些问题？不适合哪些问题？
    语义缓存适合：高频重复问题，权限无差异或公共知识问题，对实时性要求不高的问题，
    不适合：强个性化问题，强权限问题，强时效问题，细节差异很敏感的问题


#### 十四、补充问题
如果用户上传了说明书，系统如何让它进入知识库？

如果售后知识库里有两份互相冲突的说明，系统怎么回答？