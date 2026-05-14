---
name: msb-visualization
description: "MSB 前端可视化协议: 告诉 FE 在拿到 segment_definition (binary tree)后用什么 component、怎么布局、状态如何映射。这是 FE-facing 文档化 skill。底层工具 segment_preview 仍可生成自包含 HTML 备用. Triggers: '用户/FE 问怎么渲染 binary tree', '需要给前端定义 component 选择规则', '需要预览/可视化/screenshot/show me'."
user-invocable: false
disable-model-invocation: false
---

# msb-visualization

## 目标

定义 **MSB 前端在拿到 `segment_definition` 后如何渲染**的协议 —— 包括 component 选择、嵌套层级展示、操作符的视觉表示、状态映射。

本 skill 是 **FE 工程师 / FE-facing agent** 的参考。它在两条路径上发挥作用：

1. **FE 渲染 binary tree**：拿 `segment_compile_rules` 的 `segment_definition` 自行渲染(无需调任何工具)
2. **Server-side preview HTML 兜底**：拿不到 FE 上下文时(如 BI 报表 / Slack 截图)，调用 `segment_preview` 工具拿一份自包含 HTML

> 原 `segment-preview` 已并入本 skill。`segment_preview` 工具本身仍存在(`tools/segment_preview.py` + `tools/visualizer.py`)，但角色从"主流程组件"降为**兜底路径**。

## 触发条件

planner 选择本 skill 的所有触发：

- 用户问 `preview` / `看一下` / `visualize` / `show me the tree` / `预览` / `可视化`
- FE 拿到 `segment_definition` 后需要明确 component 映射
- 在 governance checkpoint 中需要给用户一份"图形化条件" 而非纯文本

## 两种使用方式

### 方式 A —— FE 直接读 `segment_definition`(推荐)

```
planner -> 把 resources["segment_compile_rules"].segment_definition 返回给 FE
FE -> 按本 skill 的 component 映射规则渲染
```

**不需要**调任何工具。这是 MSB 标准路径。

### 方式 B —— Server-side `segment_preview` 兜底

```
segment_preview(
  segment_definition_resource_ref="segment_compile_rules",
  segment_name="<可选>",
  segment_description="<可选>"
) -> {"success": true, "html": "<!DOCTYPE html>..."}
```

输出整页 HTML(含 JS / CSS 自包含)。`html` 字段通常 > 2000 字符 → 被 `ResourceMiddleware` 缓存到 `state["resources"]["segment_preview"]`。Planner 收到 compact 消息 + hint(本工具的 HTML **没有**需要传给下游的字段，所以 hint 通常被忽略 —— planner 直接告诉前端 "HTML 在 resources 里")。

## FE Component 映射规则

这是 FE 工程师必须遵循的渲染契约。`segment_definition` 的每个节点对应一个 component。

### 顶层结构

```jsonc
{
  "include": <Node | null>,
  "exclude": <Node | null>
}
```

| 字段 | FE Component | 视觉 |
|------|-------------|------|
| `include` | `<IncludeSection>` | 主区域(蓝色 / 默认色调) |
| `exclude` | `<ExcludeSection>` | 副区域 + 视觉减号 / 划线 / 红色细边框 |

如果 `exclude == null`，**不要**渲染 ExcludeSection 占位 —— 直接隐藏。

### 节点类型

| `type` | FE Component | 用途 |
|--------|-------------|------|
| `SegmentLogic` | `<LogicNode>` | 组合节点(AND / OR) |
| `Segmentation` | `<LeafNode>` | 叶节点(单表 + filters) |

### `SegmentLogic` 渲染

```jsonc
{"type":"SegmentLogic", "logic":"and"|"or", "isGroup": <bool>, "left": <Node>, "right": <Node>}
```

| 字段 | 渲染 |
|------|------|
| `logic == "and"` | `<LogicNode kind="AND">` —— 显示文字 "ALL" 或符号 `∩` |
| `logic == "or"` | `<LogicNode kind="OR">` —— 显示文字 "ANY" 或符号 `∪` |
| `isGroup == true` | 加视觉括号 / 缩进一层(嵌套子组) |
| `isGroup == false` | 扁平展开,**不要**额外缩进 |

`isGroup` 已经由 `_update_is_group` 计算好(parent logic != current logic 时为 true)，FE 直接信任此字段，**不要**自己判断。

### `Segmentation`(leaf)渲染

```jsonc
{
  "type":"Segmentation",
  "audienceId":"<uuid>",
  "audienceType":"TABLE",
  "audienceName":"<TABLE_NAME>",
  "filters": <Filter | Filter[] | {"field":"All members in the table", ...}>
}
```

| 字段 | 渲染 |
|------|------|
| `audienceName` | 表名 chip(可点击展开 schema) |
| `audienceId` | 不展示(底层 UUID, hover tooltip 可显) |
| `filters` | `<FilterRow>` 列表 —— 多个 filter 时按 `logic` 字段串联 |
| `filters == {"field":"All members in the table",...}` | "整表" 标签 —— 表示无 WHERE 条件 |

### Filter 渲染

```jsonc
{"field": "...", "operator": "...", "value": ..., "type": "string|integer|numeric|date", "logic": "and|or"}
```

| `operator` | FE 显示 | 输入 component |
|-----------|---------|--------------|
| `equals` | `=` | `<EqualsInput>` 单值 |
| `notEquals` | `≠` | 同上 |
| `in` | `is one of` | `<MultiSelectChip>` |
| `notIn` | `is not one of` | 同上 |
| `contains` | `contains` | text input |
| `notContains` | `does not contain` | text input |
| `greaterThan` / `lessThan` / `greaterThanOrEqual` / `lessThanOrEqual` | `>` / `<` / `≥` / `≤` | `<NumericInput>` 或 `<DatePicker>` 按 type 决定 |
| `between` | `between X and Y` | `<RangeInput>`(value 是 `{start, end}`) |
| `isSet` | `is set` | 无输入 |
| `isNotSet` | `is not set` | 无输入 |

`logic` 字段在多个 filter 间用 `<LogicSeparator>`(显示 "AND" / "OR" 链)。

### 类型映射(`type` 字段)

| `type` | FE 输入控件 |
|--------|----------|
| `string` | text / select |
| `integer` / `numeric` | number input |
| `date` | date picker |
| `entire_table_column` | 仅显示标签"All members" |

## 状态映射

| 来源 | FE 显示 |
|------|--------|
| `segment_compile_rules.success == true` | 渲染 tree |
| `not_supported_reasons` 非空 | tree 上方 warning banner: "EXCEPT_NOT_AT_TOP_LEVEL: 此 segment 含遗留引擎不支持的嵌套 EXCEPT" |
| `segment_count.count` | 顶部规模 chip "~12,345 RampIDs" |
| facade `segment.status == "Calculating Size"` | 规模 chip 替换为 spinner + "计算中..." |
| facade `segment.status == "READY"` | 绿色 chip "Ready" |
| `tc` 块存在 | 标题旁额外显示 "Test 80% / Control 20%" chip |

## 决策树(planner)

```
用户/FE 问 preview / 可视化 ?
├── FE 集成完成(自己读 segment_definition) ?
│   ├── 是 → 不调工具, 直接把 segment_compile_rules 资源返回给 FE
│   └── 否(场景: Slack/BI/邮件等非 USB 上下文) → segment_preview(...)
├── segment_compile_rules 成功 ?
│   ├── 否 → 先 compile
│   └── 是 → 上一步
└── 报错时不要影响下游 count/persist
```

## 约束

- **不要**主动调 segment_preview —— 仅在用户明示或 FE 缺集成时
- **不要**让 LLM 把 HTML 解析后再生成 markdown —— HTML 直传 FE / 用户浏览器
- FE 渲染规则**版本化** —— 改本文件即等于改 contract，必须与 FE 同步发布

## References

- [references/component-spec.md](references/component-spec.md) — 完整 component props / 状态 / 交互细节(给 FE 工程师)
- [references/visualizer-html.md](references/visualizer-html.md) — `segment_preview` 工具生成的 HTML 结构(给排查问题用)

## 相关代码

- `tools/segment_preview.py`(@tool 入口)
- `tools/visualizer.py`(`visualize_binary_tree_impl`, 纯 Python 渲染)
- FE 仓: `msb-fe` 中 `<SegmentDefinitionRenderer />` (FE 主入口)
