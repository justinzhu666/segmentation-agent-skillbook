---
name: feature-create-segment
description: "端到端：从自然语言输入到一条 USB 持久化 segment（rewrite → search → generate → compile → 可选 count → persist）。Trigger: '用户首次描述一个新受众且没有任何已有 segment 上下文'。"
user-invocable: true
disable-model-invocation: false
---

# Feature: 从自然语言创建一条 segment

## 目标

`segmentation_agent` 最常见的用户旅程：用户用自然语言描述一个目标受众，agent 在不超过 ~7-9 个工具调用内产出一条**已持久化、可分发**的 USB segment。

## 默认工具链（顺序）

| 步骤 | 工具 / 子代理 |
|------|----------------|
| 归一化输入 | `segment_rewrite_input` |
| 资产检索 | `segment_search_metadata` |
| SQL 生成与评分 | `segment_generate_rules_constrained` |
| SQL → binary tree | `segment_compile_rules` |
| 可选规模 | `segment_count` |
| 持久化 | `segment_persist`（及 facade 对齐的写路径） |

## 输入

| 项 | 类型 | 说明 |
|---|------|------|
| 用户自然语言 | str | 例："find customers in California who bought sneakers in last quarter" |
| LR 鉴权 | env / file | `/tmp/msb_lr_token.txt` / env，必须提前就位 |
| Org id | env / file | 同上 |

## 输出

成功路径：

```jsonc
{
  "segment": {
    "id": "01J...UUID",
    "name": "California_Sneaker_Buyers_2026Q1",
    "status": "Calculating Size" | "READY"
  }
}
```

外加(可选)：

- `count: ~N`(若 user 问 size 才调)
- `html: "<...>"`(若 user 问 preview 才调)

## 依赖

- 全部 [core-skills/](../../core-skills/) 中的工具
- [shared/tool-behavior-guide.md](../../shared/tool-behavior-guide.md) 中的资源缓存机制
- [shared/failure-modes.md](../../shared/failure-modes.md) 全部 12 类失败处理

## 端到端工作流

```
[Phase 1: 归一化输入]
  segment_rewrite_input(user_input="<原话>")
    → user_summary: "<归一化文本>"

[Phase 2: 资源发现]
  segment_search_metadata(query="<user_summary>")
    → ResourceMiddleware 缓存到 resources["segment_search_metadata"]
    → 检查 source_warning, 检查 top_score >= 0.3, 否则进 failure-modes #3/#4/#5

[Phase 3: SQL 生成 + 评估(合并)]
  segment_generate_rules_constrained(
    user_summary="<原 user_summary>",                              # 严禁加 catalog 字段
    search_results_resource_ref="segment_search_metadata"
  )
    → status=ok, passes_threshold=true → best_sql
    → status=ok, passes_threshold=false → retry(预算 SEGMENT_MAX_SQL_ATTEMPTS=3)
    → status=max_retries_exceeded → fallback(用上次 best_sql 或澄清)

[Phase 4: 编译]
  segment_compile_rules(sql="<best_sql>")
    → resources["segment_compile_rules"] = { "segment_definition": ..., "not_supported_reasons": [] }

[Phase 5(可选): 估算 / 预览]
  segment_count(segment_definition_resource_ref="segment_compile_rules")        # 仅当用户问 size
  segment_preview(segment_definition_resource_ref="segment_compile_rules")      # 仅当用户问 preview

[Phase 6: Governance Checkpoint]
  给用户列 confirmation summary:
    - 即将创建 name=..., description=..., 估计 count=~N
    - 关键条件(自然语言列举 segment_definition 的 filter)
  等用户回 "确认"

[Phase 7: 持久化]
  检查是否 test/control 模式 ↓
    test/control 词存在 → segment_persist_test_control(name, description, test_pct, control_pct, segment_definition_resource_ref="segment_compile_rules")
    否则                → segment_persist(name, description, segment_definition_resource_ref="segment_compile_rules")
  → success: true, segment.id
```

## 决策树(用于 planner)

```
new user message
├── 含 [EDITED_DEFINITION_BEGIN] ?
│   └── 是 → 走 feature-multi-round-edit 而非本 feature
├── 含具体 segment name 引用("update segment X") ?
│   └── 是 → Direct Action Goal, 走 feature-multi-round-edit
├── 用户描述非常含糊("好客户") ?
│   └── 是 → 先澄清, 不要走 Phase 1
├── 用户没指明数据源(dataset/cleanroom) ?
│   └── 是 → 可在 Phase 1 后, Phase 2 之前走 feature-cleanroom-guided
├── 用户暗示需要双方案("show me options") ?
│   └── 是 → 走 feature-dual-options
└── 默认 → 走 Phase 1 → Phase 7
```

## 示例(端到端)

```
[round 1]
user: 想做一个 last quarter 在 California 买过 sneakers 的客户群

planner:
  segment_rewrite_input(user_input="想做一个 last quarter 在 California 买过 sneakers 的客户群")
    → "在 2026-01-01 至 2026-03-31 期间, 居住在 California, 购买过 sneakers/运动鞋/athletic shoes 类目商品的客户"
  segment_search_metadata(query="<上一行>")
    → top 3: TXN_2025(score 0.81), USER_DEMO(score 0.74), CART_EVENTS(score 0.51)
  segment_generate_rules_constrained(user_summary="<上上一行>", search_results_resource_ref="segment_search_metadata")
    → best_sql=
       (SELECT RAMP_ID FROM `T1.TABLE.TXN_2025` WHERE PROD_CAT LIKE '%sneaker%' AND PURCHASE_DATE BETWEEN '2026-01-01' AND '2026-03-31')
       INTERSECT
       (SELECT RAMP_ID FROM `T2.TABLE.USER_DEMO` WHERE STATE='CA')
    → overall_score=4.2 (pass)
  segment_compile_rules(sql="<best_sql>")
    → segment_definition (二叉 INTERSECT)
  (用户没问 count, 跳过)
  → 给 confirmation:
       "即将创建 'CA_Sneaker_Buyers_2026Q1', 估计需 ~5,200 RampIDs(基于 search 数据). 条件：
        - 在 TXN_2025 表 PROD_CAT 含 'sneaker' 且日期 2026-01-01 ~ 03-31
        - AND 在 USER_DEMO 表 STATE='CA'
        确认吗?"

user: 确认

planner:
  segment_persist(
    name="CA_Sneaker_Buyers_2026Q1",
    description="<拼接上面的描述>",
    segment_definition_resource_ref="segment_compile_rules"
  )
  → success: true, segment.id=01J5...
  回话: "已创建 segment id=01J5..., 当前 status 为 Calculating Size. 估算大约 5,200 RampIDs."
```

## 约束

- **必须**先 confirmation 再 persist
- **必须**保证 search_results 不 mix dataset & cleanroom；若有 source_warning → 让用户选源(可走 dual-options)
- **不允许** rewrite 添加新条件 / hallucinate 字段
- **不允许**绕过 retry 预算(`SEGMENT_MAX_SQL_ATTEMPTS=3`)
- **不允许**用 best_sql 在 `passes_threshold=false` 时直接 compile，除非上一次工具明确返回 `max_retries_exceeded`(那是合法 fallback)
- segment name 不含 PII

## 失败聚合

| Phase | 可能失败 | 处理 |
|-------|---------|------|
| 1 | rewrite 抹意图 / 加意图 | 直接用原 input 进 Phase 2 |
| 2 | 0 结果 / 低分 / 混源 | failure-modes #3/#4/#5 |
| 3 | 0 候选 / 全部 invalid / 低分 retry | failure-modes #6/#7/#8 |
| 3 | retry 超限 | failure-modes #9 — 用 best_sql 或澄清 |
| 4 | not_supported_reasons 非空 | failure-modes #10 |
| 5 | facade HTTP 错 | failure-modes #11 |
| 6 | 用户拒绝 confirmation | 不调 persist；回退到 generate 阶段做调整 |
| 7 | name 冲突 / 4xx | failure-modes #11 — 让用户改 name |
