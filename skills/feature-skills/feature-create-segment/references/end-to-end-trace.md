# Reference: 完整 end-to-end trace 示例

一份高保真度的 thread trace —— 所有工具调用 + 中间 resource state + 用户消息 + planner reasoning. 用作 evals scenario 的 ground truth 参考, 或新人 onboarding 阅读。

## 场景

**用户**: 创建一条 California 上季度购买 sneakers 的 segment, 持久化为 `CA_Sneaker_2026Q1`. 没用 test/control. 全流程一次通过(无 retry).

## Trace

```
=== Turn 1 ===
HumanMessage: "找出在 2026 年 Q1 在 California 通过 dataset_txn_2025 买过 sneakers 的客户, 命名 CA_Sneaker_2026Q1"

planner reasoning:
  - 用户已经给了具体表名(dataset_txn_2025) + 具体季度(2026 Q1) + 地域(CA) + 商品(sneakers) + segment name(CA_Sneaker_2026Q1)
  - 可以跳过 segment_rewrite_input(输入已足够精确)
  - 直接 search_metadata 验证表存在 + 拿 schema

AIMessage(tool_calls=[
  {"name": "segment_search_metadata", "args": {"query": "customers in California who purchased sneakers via dataset_txn_2025 in 2026 Q1"}}
])

ToolMessage(name="segment_search_metadata"):
  --- compact (cached) ---
  {"available_fields": ["output_data.search_results"], "hint": "Use search_results_resource_ref='segment_search_metadata'"}

  --- 实际写入 state["resources"]["segment_search_metadata"] ---
  {"output_data": {"search_results": [
    {"id":"01J5...A", "name":"TXN_2025", "score":0.84, "_source_type":"dataset",
     "schema":[{"name":"RAMP_ID","dataType":"STRING"},
               {"name":"PROD_CAT","dataType":"STRING","examples":["sneaker","jeans","health"]},
               {"name":"PURCHASE_DATE","dataType":"DATE"}]},
    {"id":"01J5...B", "name":"USER_DEMO", "score":0.79, "_source_type":"dataset",
     "schema":[{"name":"RAMP_ID","dataType":"STRING"},{"name":"STATE","dataType":"STRING","examples":["CA","NY","TX"]}]}
  ]}}

planner reasoning:
  - top_score 0.84 ≥ 0.3, 无 source_warning, 都是 dataset(同源 OK)
  - 调 generate

AIMessage(tool_calls=[
  {"name": "segment_generate_rules_constrained", "args": {
    "user_summary": "customers in California who purchased sneakers via dataset_txn_2025 in 2026 Q1",
    "search_results_resource_ref": "segment_search_metadata"
  }}
])

ToolMessage(name="segment_generate_rules_constrained"):
  --- compact ---
  {"available_fields": ["candidate_sqls", "evaluation.best_sql", "evaluation.overall_score", ...], "hint": "..."}

  --- 实际写入 resources["segment_generate_rules_constrained"] ---
  {"status":"ok", "candidate_sqls":["...","...","..."], "tables_found":2,
   "evaluation":{
     "best_sql": "(SELECT RAMP_ID FROM `01J5...A.TABLE.TXN_2025` WHERE PROD_CAT LIKE '%sneaker%' AND PURCHASE_DATE BETWEEN '2026-01-01' AND '2026-03-31') INTERSECT (SELECT RAMP_ID FROM `01J5...B.TABLE.USER_DEMO` WHERE STATE='CA')",
     "overall_score": 4.6,
     "passes_threshold": true,
     "threshold": 3.5,
     "candidate_scores":[
       {"index":1, "overall_score":4.6, "semantic_coverage":4.5, "semantic_faithfulness":4.5, "logical_operator_accuracy":4.5, "grouping_correctness":4.5, "engine_compliance":5.0, "evaluation_notes":"All conditions covered, INTERSECT for AND logic, parens correct, no engine violations.", "suggested_fix":""},
       {"index":2, "overall_score":4.1, ...},
       {"index":3, "overall_score":3.8, ...}
     ]
   }}

planner reasoning:
  - passes_threshold=true, overall=4.6
  - best.overall >= 4.8? 4.6 < 4.8 → 检查 dual_options 触发条件
  - second 4.1 ≥ 4.0, but 用户给的描述非常具体, 无歧义 → 不进 dual (避免给用户无意义选择)
  - 直接 compile

AIMessage(tool_calls=[
  {"name": "segment_compile_rules", "args": {"sql": "<best_sql>"}}
])

ToolMessage(name="segment_compile_rules"):
  --- compact ---
  {"available_fields":["segment_definition","not_supported_reasons"], "hint":"Use segment_definition_resource_ref='segment_compile_rules'"}

  --- 实际写入 resources["segment_compile_rules"] ---
  {"success":true,
   "segment_definition":{
     "include":{
       "type":"SegmentLogic", "logic":"and", "isGroup":false,
       "left":{"type":"Segmentation", "audienceId":"01J5...A", "audienceType":"TABLE", "audienceName":"TXN_2025",
               "filters":[
                 {"field":"PROD_CAT","operator":"contains","value":"sneaker","type":"string","logic":"and"},
                 {"field":"PURCHASE_DATE","operator":"between","value":{"start":"2026-01-01","end":"2026-03-31"},"type":"date","logic":"and"}
               ]},
       "right":{"type":"Segmentation","audienceId":"01J5...B","audienceType":"TABLE","audienceName":"USER_DEMO",
                "filters":{"field":"STATE","operator":"equals","value":"CA","type":"string","logic":"and"}}
     },
     "exclude":null
   },
   "not_supported_reasons":[]}

planner reasoning:
  - not_supported_reasons 为空, 成功
  - 用户给了 name, 但没问 count / preview, 也没确认 persist
  - 进 governance summary, 等用户 confirm

=== Turn 2 (planner 输出 summary, 等 user 确认) ===

AIMessage:
  即将创建 segment 'CA_Sneaker_2026Q1' 包含以下条件:
    Include (AND 组合):
      - 表 TXN_2025: PROD_CAT 含 'sneaker' AND PURCHASE_DATE BETWEEN 2026-01-01 ~ 2026-03-31
      - 表 USER_DEMO: STATE = 'CA'
    Exclude: 无
  数据源: dataset (TXN_2025, USER_DEMO)
  确认创建吗? 回复 '确认' 即创建.

=== Turn 3 ===
HumanMessage: "确认"

planner reasoning:
  - confirmation 已收到
  - 用户没提 test/control → 普通 persist
  - description 自动合成

AIMessage(tool_calls=[
  {"name": "segment_persist", "args": {
    "name": "CA_Sneaker_2026Q1",
    "description": "Customers in California who purchased sneakers in Q1 2026, based on TXN_2025 and USER_DEMO datasets.",
    "segment_definition_resource_ref": "segment_compile_rules"
  }}
])

ToolMessage(name="segment_persist"):
  {"success":true, "segment":{"id":"01J5...XYZ", "name":"CA_Sneaker_2026Q1", "status":"Calculating Size"}}

AIMessage:
  Segment 'CA_Sneaker_2026Q1' 已创建 (id=01J5...XYZ), 当前状态 'Calculating Size'. 系统正在估算规模, 请稍后在 USB UI 查看最终人数.
```

## State 累计

| Step | resources keys 累计 |
|------|---------------------|
| Turn 1 begin | {} |
| 调 search_metadata 后 | {segment_search_metadata: ...} |
| 调 generate 后 | {segment_search_metadata, segment_generate_rules_constrained} |
| 调 compile 后 | {segment_search_metadata, segment_generate_rules_constrained, segment_compile_rules} |
| Turn 3 调 persist 后 | 同上(persist 不写 resource) |

## 工具调用总数

- segment_rewrite_input: 0 (跳过)
- segment_search_metadata: 1
- segment_generate_rules_constrained: 1
- segment_compile_rules: 1
- segment_count: 0 (用户没问)
- segment_preview / msb-visualization: 0 (用户没问)
- segment_persist: 1

**共 4 个 tool calls + 1 个 confirmation 轮次**.

这是 happy path 的最少调用数。retry / dual / edit 等场景会多几个。

## 与 evals 对接

把这条 trace 作为 `evals/scenarios.yaml` 的 `happy-path-explicit-input` scenario 的 ground truth:

```yaml
scenarios:
  - id: happy-path-explicit-input
    description: "用户输入已含表名/日期/地域/name, 4 个工具调一遍直到 persist"
    setup:
      messages:
        - {role: user, content: "找出在 2026 年 Q1 在 California 通过 dataset_txn_2025 买过 sneakers 的客户, 命名 CA_Sneaker_2026Q1"}
    expected:
      tool_call_sequence:
        - segment_search_metadata
        - segment_generate_rules_constrained
        - segment_compile_rules
        # confirmation pause
        - segment_persist
      final_resources:
        segment_search_metadata: {present: true}
        segment_compile_rules:
          segment_definition.include.type: SegmentLogic
          segment_definition.include.logic: and
          not_supported_reasons: []
      final_response:
        contains: ["已创建", "Calculating Size", "01J"]
    outcome_criteria:
      - rewrite_input 被正确跳过
      - 任何 retry 触发 → fail
      - 任何 dual options 触发 → fail (此场景无歧义)
      - 任何 hallucinated 字段名 → fail
```

详细 schema 见 [../../../eval-schema.yaml](../../../eval-schema.yaml).
