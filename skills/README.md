# Segmentation Agent 技能手册

面向 `core/agents/segmentation_agent` 的内部训练与运维参考。详细工具契约以仓库代码为准；本目录只补充**代码里不显眼**的编排约定、禁止项与历史原因说明。

## 入口

- **Agent 单页总览（英文）**：[SKILL.md](SKILL.md) —— 主要职责、端到端 workflow **不变量**、禁止项、延伸阅读索引。
- **工具编排与 resource_ref**：[tool-invocation-rules.md](tool-invocation-rules.md)
- **安全与硬约束**：[constraints-and-safety.md](constraints-and-safety.md)
- **示例与反例**：[examples.md](examples.md)

## 横切引用（`shared/`）

| 文档 | 用途 |
|------|------|
| [shared/SKILL.md](shared/SKILL.md) | 索引；不可作为可调用 skill |
| [shared/tool-behavior-guide.md](shared/tool-behavior-guide.md) | `ResourceMiddleware`、`*_resource_ref`、`InjectedState` |
| [shared/prompts-reference.md](shared/prompts-reference.md) | `prompts.yaml` 中与 segmentation 相关的 prompt 摘要 |
| [shared/ddl-and-tree-conventions.md](shared/ddl-and-tree-conventions.md) | qualified id、DDL、`SegmentDefinition` / `isGroup` |
| [shared/failure-modes.md](shared/failure-modes.md) | 已知失败形态与 fallback 话术 |

## 运行依赖（运维向）

Agent 需能访问配置中的 Catalog 搜索、bulkget、Segment Builder facade、Vertex/Gemini，以及组织鉴权所用的 token / org 标识；具体环境变量与默认值以 `segmentation_agent` 包内配置与部署说明为准。

## 技能与场景索引

- **核心技能**：`core-skills/*/SKILL.md`（rewrite、search、generate、compile、count、visualization、persist）
- **场景化 feature**：`feature-skills/*/SKILL.md` 与 [feature-skills/feature-capabilities.md](feature-skills/feature-capabilities.md)（业务场景 → 文档，不含外部工单映射）
- **Eval schema**：[eval-schema.yaml](eval-schema.yaml)；**校验脚本**：[lint-skills.sh](lint-skills.sh)

## Frontmatter 约定

各子目录 `SKILL.md` 使用 YAML frontmatter：`name`、`description`、`user-invocable`、`disable-model-invocation`。`shared/SKILL.md` 与本仓库根 `SKILL.md` 为索引页，`user-invocable: false`。
