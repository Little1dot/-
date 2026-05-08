# Agent Skills

本目录用于组织 Agent 能力。

## 设计约定

- `tool` 是模型实际可调用的 LangChain 工具函数。
- `skill` 是一组相关工具、使用说明和构建逻辑的封装。
- `registry.py` 负责统一组装无需运行时上下文的静态任务工具。
- 需要 `user_id`、`session_id` 或运行时服务的能力，应实现为运行时 Skill，不放入静态 registry。

## 当前 Skill

- `RAGSkill`：知识库问答图节点能力。
- `BasicToolSkill`：基础上下文模拟工具。
- `ExternalDataSkill`：外部业务数据查询工具。
- `ReportSkill`：报告生成模式切换工具。
- `MemorySkill`：运行时长期记忆检索工具。
