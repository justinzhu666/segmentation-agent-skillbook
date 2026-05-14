---
name: feature-large-tool-response
description: "工程能力 — 工具大返回值通过 ResourceMiddleware 自动缓存, planner 只看 compact 消息, 下游用 *_resource_ref 引用. 这不是用户可见的 feature, 是 segmentation_agent 的底层基础设施."
user-invocable: false
disable-model-invocation: true
---

# Feature: Large Tool Response Handling

## 目标

防止"工具返回过大 → 累积进 messages → context window 爆掉"的雪球效应。设计动机摘要：

> "The results returned by large tools do indeed bring several key issues in the agent loop:
> The context window expansion is the most core issue. Each time the tool is called, the result will be appended to the conversation history. If the result is large (such as several thousand or even tens of thousands of tokens), after several rounds of loops, the context window will be quickly filled up, resulting in the request failing or being truncated.
> Costs and delays will also increase accordingly..."

这不是一个用户可见的 feature，而是 agent 必须**自动**遵循的底层机制 —— 已经在 `shared.middleware.ResourceMiddleware` 中实现。

## 工作原理速览

(完整版见 [../../shared/tool-behavior-guide.md](../../shared/tool-behavior-guide.md))

```
任意 ToolMessage 返回时:
  ├── len(content) > size_threshold(默认 2000) ?
  │   ├── 否 → 直接放进 messages
  │   └── 是 ↓
  ├── 完整 payload 写入 state["resources"][tool_name]
  ├── 给 planner 的 ToolMessage 替换为 compact 版:
  │     {
  │       "available_fields": <自动从 payload 推出>,
  │       "hint": "Use <field>_resource_ref='<tool_name>' for the next tool call"
  │     }
  └── 下次 planner 调下游工具时, 用 *_resource_ref 让 middleware 再注入
```

## 当前哪些工具默认会触发缓存

| 工具 | payload size 典型 | 缓存触发 |
|------|------------------|---------|
| `segment_search_metadata` | 5KB - 50KB(top 10 表的 schema + 示例) | 几乎总是 |
| `segment_generate_rules_constrained` | 2KB - 10KB(候选 + 5 维分 + validation) | 几乎总是 |
| `segment_compile_rules` | 1KB - 8KB(segment_definition 树) | 多数情况 |
| `segment_load_edited_definition` | 5KB - 30KB(definition + sql + search_results) | 总是 |
| `segment_preview` | 50KB+(整页 HTML) | 总是 |
| `segment_count` | <500B(只一个数字) | 否 |
| `segment_persist` | <2KB(facade 返回 segment 对象) | 否 |
| `segment_rewrite_input` | <500B(归一化纯文本) | 否 |
| `segment_validate_rule_syntax` | <1KB(摘要) | 否 |

## 关键规则(planner 必须遵守)

### R1: 只有看到 `hint` 字段才用 `_resource_ref`

```
工具返回:
  case A: { "success": true, "count": 8754 }                 # 无 hint → 直接读
  case B: { "available_fields": [...], "hint": "..." }       # 有 hint → 必须用 _resource_ref
```

### R2: `_resource_ref` 值是**工具名**字符串

```
search_results_resource_ref="segment_search_metadata"        # 正确
search_results_resource_ref={"output_data": {...}}           # 错误 — 不能传 dict
search_results_resource_ref="output_data.search_results"     # 错误 — 不能用路径
```

### R3: 字段名(`_resource_ref` 后缀左侧)必须在被引用 payload 中能被 `_find_field()` **递归**找到

```
payload = {"output_data": {"search_results": [...], "total_results": 10}}
  → "search_results_resource_ref" ✓  ("search_results" 能找到)
  → "results_resource_ref"      ✗  ("results" 在 nested key 中部分匹配但不算严格相等, _find_field 严格匹配)
  → "output_data_resource_ref"  ✓  (顶层 key)
```

### R4: 同一 thread 同名工具二次调 → 覆盖

```
[call 1] segment_search_metadata(query="A") → resources["segment_search_metadata"] = <payload_A>
[call 2] segment_search_metadata(query="B") → resources["segment_search_metadata"] = <payload_B>  # 覆盖!
```

planner 想保留旧 payload 不可能 —— 设计上每个工具只保留**最新一次**。需要多次结果时 → 分别用不同 query 调 1 次 search，由 planner 在 generate 之前总结，**或**让 generate 的 system_prompt 暗示同时考虑两次结果(但 generate 只看一次 resource_ref，所以实际只能合并 query)。

### R5: 写 resource 是工具**返回**触发的，不能"先调用、后写"

```python
# 工具:
return Command(update={"resources": {**existing, "key": payload}})
```

planner 没有"显式写 state" 的能力 —— 只有调用工具能触发。这就是 `segment_load_edited_definition` 用 `Command(update=...)` 而不是 plain return 的原因。

## 决策树(planner 收到 ToolMessage)

```
ToolMessage 进
├── 含 hint 字段 ?
│   ├── 是 → 必须用 _resource_ref 引用下游
│   └── 否 → 直接读 / 引用响应字段
├── 含 success: false 或 status: error ?
│   ├── 是 → 进 failure-modes, 不要传 _resource_ref 给下游
│   └── 否 ↓
└── 正常路径
```

## 失败信号(middleware 本身的失败)

| 信号 | 解释 |
|------|------|
| `_find_field` 找不到字段 | planner 写错了 `_resource_ref` 后缀；middleware 会保留原 `_resource_ref` 字符串作为参数(工具会拿到字符串而非 list)，结果工具会 type-error |
| `state["resources"]` 中缺 key | planner 在前置工具失败后还引用了它；要重新调前置工具 |

## 示例

### 示例 1 —— 标准链路

```
segment_search_metadata(query="...")
  → planner 看到 compact {"available_fields": [...], "hint": "Use search_results_resource_ref='segment_search_metadata'"}

planner 下一步:
  segment_generate_rules_constrained(
    user_summary="...",
    search_results_resource_ref="segment_search_metadata"
  )
  → middleware 在工具运行前: _find_field("search_results", resources["segment_search_metadata"]) → list
  → 工具内部拿到的 search_results 是真正的 list
```

### 示例 2 —— 同时多 ref

```
segment_load_edited_definition(definition={...})
  → 双写 segment_compile_rules + segment_load_edited_definition

planner 下一步:
  segment_generate_rules_constrained(
    user_summary="...",
    search_results_resource_ref="segment_load_edited_definition",   # 拿 search_results 字段
    base_sql_resource_ref="segment_load_edited_definition"          # 拿 sql 字段(在 payload 里叫 "sql"; base_sql 是别名匹配)
  )
```

注 base_sql 字段查找：`_find_field` 实际只严格匹配字段名 —— 当前 payload 中 SQL 字段名是 `"sql"`，但参数名是 `base_sql_resource_ref`。这种情况下 middleware 用 `base_sql` 找不到 → 工具拿不到 base SQL。**修复方法**：要么让工具同时接受 `sql_resource_ref` 与 `base_sql_resource_ref` 二选一；要么 payload 重命名为 `base_sql`。实现多轮编辑路径时需与 `segment_load_edited_definition` / middleware 行为对齐后固化。

## 与外部对象存储

当前 `state["resources"]` 存内存中(随 thread checkpoint 持久化)。如果 payload 过大(超过 LangGraph checkpoint 阈值)，需要：

- 把 payload 写外部 blob 存储，state 里只存 reference URI
- middleware 在 `_find_field` 时按 URI 拉回

当前实现**未做**这一层 —— 单 thread 的累积 payload 通常 <100KB，可控。如果未来出现 segment_preview HTML 累积 > 1MB 等场景，需要引入。

## 监控信号

- LangGraph checkpoint size 警告 → 检查 `state["resources"]` 是否累积过多 key
- planner LLM context window 超限 → 检查是否有大 tool 返回**未**被缓存(应总 < 2000 字符进 messages)
- compact 消息中 `available_fields` 异常 → 检查 `_summarize_fields` 是否对新 payload 形状失效

## 相关代码 / 文档

- `core/shared/middleware.py`(`ResourceMiddleware`, `compact_resource_tool_message`, `expand_tool_call_args_for_executor`)
- `core/shared/middleware.py` `_find_field` / `_summarize_fields`(实际位置以仓内 `from shared.middleware import ...` 导入路径为准)
- `segment_build_graph.SYSTEM_PROMPT` Resource Caching 段
