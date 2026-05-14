---
name: segmentation-shared
description: "Segmentation Agent 公共引用文档。包含工具行为、prompt 摘要、DDL/binary tree 约定、失败模式。这不是一个可调用的技能 —— 它是其他技能共同引用的参考库。"
user-invocable: false
disable-model-invocation: true
---

# Segmentation Agent Shared References

此目录是横切参考，被 `core-skills/` 和 `feature-skills/` 下所有技能引用。**不要尝试直接执行本目录下的任何文件**。

## 内容

| 文档 | 用途 | 何时读取 |
|------|------|---------|
| [tool-behavior-guide.md](tool-behavior-guide.md) | `ResourceMiddleware` 缓存行为、`*_resource_ref` 注入、`InjectedState`、size 阈值、与 `compact_resource_tool_message` 交互 | 工具返回 `hint` 字段、需要在工具间传递大对象、或意外报错时 |
| [prompts-reference.md](prompts-reference.md) | `prompts.yaml` 5 个 prompt 的角色 / 触发条件 / 关键约束 | 修改 prompt、调试 LLM 输出、增加新技能 |
| [ddl-and-tree-conventions.md](ddl-and-tree-conventions.md) | qualified table id、DDL 渲染(BQ vs DuckDB)、`SegmentDefinition` / `SegmentLogic` / `Segmentation` 节点形状、`isGroup` 语义 | 写或读 binary tree、SQL → tree 转换、catalog 字段解析 |
| [failure-modes.md](failure-modes.md) | 12 类已知失败的检测信号、fallback 路径、用户提示话术 | 任意 tool 返回 `success: false` / `passes_threshold: false` / `status: error` / `status: max_retries_exceeded` |

## 使用规则

- 所有 core-skills/feature-skills 下的技能都通过相对路径引用本目录，如 `../../shared/tool-behavior-guide.md`。
- 不要把这些文档的内容复制到 SKILL.md 内部；保持单一事实源。
- 当本目录条目与单个 SKILL 描述冲突时，**以本目录为准**(SKILL 描述应只覆盖该技能特定语义)。
