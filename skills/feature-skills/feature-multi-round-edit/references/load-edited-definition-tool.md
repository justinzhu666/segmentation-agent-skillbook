# Reference: load-edited-definition 工具细节

`segment_load_edited_definition` 是 `feature-multi-round-edit` 的核心回灌工具。本文档拆解其工具签名、内部流程、双写副作用、错误模式。Planner 主流程见 [../SKILL.md](../SKILL.md)。

## 工具签名

```
segment_load_edited_definition(
  definition: Dict,                                  # 已解析的 SegmentDefinition
  config: RunnableConfig,                            # 自动
  tool_call_id: InjectedToolCallId,                  # 自动
  state: InjectedState                               # 自动
) -> Command  # 写 resources + messages
```

`definition` 必须：

- 是 dict
- 至少含 `include` 或 `exclude` key
- 每个非 null 子节点含 `type` 字段(`"Segmentation"` 或 `"SegmentLogic"`)
- 否则工具返回 `{"status": "error", "error": "..."}` — **不写资源**

## 内部流程

```
1. _validate_definition(definition)                  形状检查
2. 递归 _extract_asset_ids(include) + (exclude)      收集所有 audienceId
3. catalog bulkget API:
     POST /v3/assets/actions/bulkget
     body: {"orgID": org_id, "includes": ["schema"], "assetIDs": [{"idType":"uuid","id":...}]}
   返回 asset dict 自动加 _source_type / _source_name
4. render_ddl(search_results, dialect="bq")          检查 ddl_available 标志
5. binary_tree_to_sql(definition)                    反向 SQL (作为后续 LLM refine 的 base)
6. render_definition_as_text(definition)             人类可读摘要
7. 双写 resources["segment_compile_rules"] 与 ["segment_load_edited_definition"]
8. 返回 Command(update={resources, messages})
```

## 双写副作用

```jsonc
state["resources"]["segment_compile_rules"] = payload
state["resources"]["segment_load_edited_definition"] = payload
```

`payload`:

```jsonc
{
  "success": true,
  "segment_definition": <用户提供的 definition>,
  "sql": "<binary_tree_to_sql 反向得到的 SQL>",
  "search_results": [<catalog bulkget 拉到的资产 schemas>],
  "edited_definition_summary": "<readable text>",
  "not_supported_reasons": []
}
```

**双写的意义**：

- 下游 `segment_count` / `segment_preview` / `segment_persist` 用 `segment_definition_resource_ref="segment_compile_rules"` 透明拿编辑版 —— **不需要感知**这条 edited 路径
- 上游 `segment_generate_rules_constrained` 用 `search_results_resource_ref="segment_load_edited_definition"` + `base_sql_resource_ref="segment_load_edited_definition"` 拿正确 DDL 与 base SQL 做 AND 增量
- 这是为什么 `segment_compile_rules` 和 `segment_load_edited_definition` 是仅有的两个**会写 `resources`** 的工具

## planner 决策(简化版)

```
user message 含 [EDITED_DEFINITION_BEGIN]...[EDITED_DEFINITION_END] ?
├── 否 → 不调本工具
└── 是 ↓
├── 解析两标记之间的 JSON
│   ├── 解析失败 → 告诉用户 "UI 发回的 definition JSON 无法解析"
│   └── 成功 → segment_load_edited_definition(definition=<parsed>)
├── 工具返回 status=="ok" ?
│   ├── 否 → 告诉用户具体 error (failure-modes #12), 停下来
│   └── 是 ↓
├── 检查标记之后的 **剩余用户文本**
│   ├── 空 / 仅"请保存" / 仅"看一下 count" → 直接走 count/preview/persist 用 segment_definition_resource_ref="segment_compile_rules"
│   └── 有新条件 ↓
└── segment_generate_rules_constrained(
      user_summary="<剩余文本>",
      search_results_resource_ref="segment_load_edited_definition",
      base_sql_resource_ref="segment_load_edited_definition"
    )
```

## 错误码

| 信号 | 含义 | 处理 |
|------|------|------|
| `status: error, error="definition must contain 'include' and/or 'exclude' keys"` | 顶层 key 缺失 | 让用户刷新 UI 再发 |
| `status: error, error="definition.include must contain 'type' field..."` | 子节点不合法 | 同上 |
| `tables_fetched == 0` | bulkget 失败(token/org/资产不存在) | 工具仍会写 resources(`search_results=[]`)；planner 应警告用户 token 可能过期，下游 generate 质量会差 |

## 约束

- **唯一**入口：UI 标记 `[EDITED_DEFINITION_BEGIN] ... [EDITED_DEFINITION_END]`，不要凭其它信号触发
- definition 必须**已经**被 UI 校验过(`include`/`exclude` 至少一个，节点都带 `type`)
- bulkget 鉴权失败时仍写资源 → planner 检查 `tables_fetched == 0` 并提示
- **不要**自己 patch `state["resources"]` —— 必须靠工具的 `Command(update=...)`
- payload 中的 `sql` 字段是**反向反演的** —— 不一定等于用户原 SQL，仅作 generator base

## 多轮 thread 内复用(无 UI 编辑)

同 thread 内追加条件 + 没有 UI 编辑回写时，planner 仍可调本工具做"假装 UI 编辑了上一次 compile 结果"以拿到 `base_sql`：

```
[round N+1] user: 再加 income > 100k
planner:
  # 没有 EDITED_DEFINITION 标记, 但需要 base_sql
  # 把上一次 segment_compile_rules.segment_definition 当 "刚 UI 编辑的" 重新灌入
  segment_load_edited_definition(definition=<resources["segment_compile_rules"].segment_definition>)
  segment_generate_rules_constrained(
    user_summary="add income > 100k (AND merge)",
    search_results_resource_ref="segment_load_edited_definition",
    base_sql_resource_ref="segment_load_edited_definition"
  )
```

这种用法**不是 UI 真发了编辑回写**，但工具语义允许 —— `definition` 入参只要合法就接受。

## 相关代码

- `tools/segment_load_edited_definition.py`
- 反向 SQL：`tools/sql_to_tree.binary_tree_to_sql`
- 人类摘要：`tools/sql_to_tree.render_definition_as_text`
- Catalog bulkget：`https://catalog-api-internal-dmz.../v3/assets/actions/bulkget`
- planner 触发：`prompts.yaml::segmentation-agent/planner` "UI-Edited Definition Round-Trip" 段
