# RAGSkill

## 作用

封装企业知识库 RAG pipeline，用于知识库检索问答。

## 调用方式

`RAGSkill` 当前作为 LangGraph 节点能力使用，不作为 LangChain tool 直接暴露给模型。

```python
await rag_skill.invoke(user_id=user_id, query=query, session_id=session_id)
```

## 返回格式

返回字典：

- `answer`：RAG 生成的答案。
- `session_id`：当前会话 ID。
