# ReportSkill

## 作用

提供报告生成模式切换能力。

## 包含工具

- `fill_context_for_report() -> str`

## 适用场景

当用户明确要求生成报告、分析报告、总结报告或需要结构化报告输出时调用。

## 注意事项

该工具名被 `TaskExecutor` 用作特殊触发器。调用后系统会切换到报告专用 prompt。
