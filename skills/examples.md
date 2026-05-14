# Examples

按"用户输入 → planner 工具序列 → 期望输出"格式给出 8 个端到端示例。covering 高置信度 / 低置信度 / 模糊意图 / dual-option / 澄清 / UI 编辑 / build similar / test-control。

---

## 示例 1 —— 高置信度直通

**用户首条**：

```
找出在 2026 年 Q1 在 California 通过 dataset_txn_2025 买过 sneakers 的客户
```

**planner**：

```
1. (跳过 rewrite —— 用户已给具体表名 + 具体季度)

2. segment_search_metadata(query="customers in California who purchased sneakers via dataset_txn_2025 in 2026 Q1")
   → top_score 0.84, _source_type='dataset' (no source_warning)

3. segment_generate_rules_constrained(
     user_summary="customers in California who purchased sneakers via dataset_txn_2025 in 2026 Q1",
     search_results_resource_ref="segment_search_metadata"
   )
   → best_sql:
       (SELECT RAMP_ID FROM `D1.TABLE.TXN_2025` WHERE PROD_CAT LIKE '%sneaker%' AND PURCHASE_DATE BETWEEN '2026-01-01' AND '2026-03-31')
       INTERSECT
       (SELECT RAMP_ID FROM `D2.TABLE.USER_DEMO` WHERE STATE='CA')
   → overall_score 4.6 (≥ 4.8 阈值附近; not bypass) → pass

4. segment_compile_rules(sql=<best>)
   → segment_definition (INTERSECT 二叉树)

5. (用户没问 count, 跳过)

6. <Governance Checkpoint>:
   "即将创建 'CA_Sneaker_2026Q1':
      - PROD_CAT 含 'sneaker' AND 日期 2026-01-01 ~ 2026-03-31
      - AND STATE='CA'
    确认?"

7. user: 确认

8. segment_persist(name="CA_Sneaker_2026Q1", description="...", segment_definition_resource_ref="segment_compile_rules")
   → success: true, segment.id="01J...A"
```

**输出**：

```
已创建 segment "CA_Sneaker_2026Q1" (id=01J...A), 当前状态 Calculating Size.
你可以问 count / preview / 后续修改.
```

---

## 示例 2 —— 低置信度 retry

**用户首条**：

```
买点东西的人
```

**planner**：

```
1. segment_rewrite_input(user_input="买点东西的人")
   → "近期(无具体时间约束)发生过任何商品购买行为的客户"

2. segment_search_metadata(query="<上行>")
   → top_score 0.42 (≥ 0.3 但低), 命中 5 个 TXN 类表(全 dataset)

3. segment_generate_rules_constrained(
     user_summary="近期发生过任何商品购买行为的客户",
     search_results_resource_ref="segment_search_metadata"
   )
   → cand_scores 全部 < 3.5:
     - cand1: 选错表 (semantic_coverage=2.5)
     - cand2: SELECT * 违反 engine_compliance (=1.0)
     - cand3: 加了用户没说的限制 (faithfulness=2.0)
   → passes_threshold=false, overall=2.5
   → evaluation_notes: "candidate 1 选了 RETURNS 表(退货, 与购买相反); cand2 final SELECT 非 RAMP_ID; cand3 加了 amount>100"

4. planner 改写 user_summary:
   "客户曾在任意 transactions 表(非退货表) PURCHASE 列存在记录 -- 注: 不要加金额限制, 不要选 RETURNS 表"
   重跑 generate (retry 2/3):

5. segment_generate_rules_constrained(
     user_summary="<新版>",
     search_results_resource_ref="segment_search_metadata"
   )
   → cand1: SELECT RAMP_ID FROM `T1.TABLE.TXN_2025` WHERE PURCHASE_DATE IS NOT NULL  overall 4.0 ✓

6. compile / count / governance / persist 同标准流程
```

**关键点**：

- retry 不是简单 re-run；planner **必须**根据 `evaluation_notes` 调整 user_summary
- 仍未过 → retry 3/3；再失败进 max_retries_exceeded fallback(用 best 或澄清)

---

## 示例 3 —— 模糊意图(澄清)

**用户首条**：

```
我要一个 segment
```

**planner**：

```
没有任何人群描述, 也没有数据源.
直接澄清, 不调任何工具:

回话:
  "好, 我可以帮你建 segment. 为了开始, 需要两类信息:
   1. 目标人群: 你想触达谁? 比如按行为 ('买过 X 类商品的客户'),
      按属性 ('California 25-40 岁'), 或两者结合.
   2. 数据来源: 用你 org 的 dataset (1P data), 还是某个 cleanroom?

   你能先用一两句话描述一下吗?"
```

**不要**调 `segment_rewrite_input` —— rewrite 不会从"我要一个 segment"凭空生成条件。

---

## 示例 4 —— UI 编辑回写后增量 refine

**用户消息**：

```
[EDITED_DEFINITION_BEGIN]
{"include":{"type":"SegmentLogic","logic":"and","isGroup":false,
  "left":{"type":"Segmentation","audienceId":"D1","audienceType":"TABLE","audienceName":"TXN","filters":{"field":"PROD_CAT","operator":"in","value":["health"],"type":"string"}},
  "right":{"type":"Segmentation","audienceId":"D2","audienceType":"TABLE","audienceName":"USER_DEMO","filters":{"field":"STATE","operator":"equals","value":"CA","type":"string"}}
},"exclude":null}
[EDITED_DEFINITION_END]

再加上 gender='female' AND age between 25 and 40
```

**planner**：

```
1. 解析 JSON definition

2. segment_load_edited_definition(definition=<parsed>)
   → tables_fetched=2 (TXN, USER_DEMO), status=ok
   → resources["segment_compile_rules"] 与 ["segment_load_edited_definition"] 双写

3. segment_generate_rules_constrained(
     user_summary="add gender='female' and age between 25 and 40 to the existing segment (AND merge)",
     search_results_resource_ref="segment_load_edited_definition",
     base_sql_resource_ref="segment_load_edited_definition"
   )
   → best_sql 在 base 上 INTERSECT 上 USER_DEMO 表的两条新条件
   → overall_score 4.4 pass

4. segment_compile_rules(sql=<best>)

5. <Governance>:
   "在已有 2 条规则基础上将新增:
      - gender='female'
      - age BETWEEN 25 AND 40
    当前总规则 4 条. 沿用原 name 继续保存? "

6. user: 是

7. segment_persist(name="<原 name>", ...)
```

---

## 示例 5 —— Build similar to last segment

**前置**：thread 中已经成功 persist segment "CA_Sneaker_2026Q1" (id=01J...A)。

**用户**：

```
类似上次的, 但 PROD_CAT 换成 jeans
```

**planner**：

```
1. (检测到 "类似上次" + 修改指令 → build-similar workflow)
   thread 历史 last persist id = 01J...A

2. GET /v4/segments/01J...A → segment_definition (上一段的 tree)

3. segment_load_edited_definition(definition=<拉到的 tree>)
   → 等价于"UI 编辑过", 把历史段灌入 state

4. segment_generate_rules_constrained(
     user_summary="create a NEW segment similar to CA_Sneaker_2026Q1 but replace PROD_CAT='sneaker' with PROD_CAT='jeans'",
     search_results_resource_ref="segment_load_edited_definition",
     base_sql_resource_ref="segment_load_edited_definition"
   )
   → best_sql 替换 PROD_CAT 值, 其余不变

5-7. compile / count / governance / persist (新 name='CA_Jeans_Buyers_2026Q1')
     governance summary 明确告知 "基于 CA_Sneaker_2026Q1 新建, 原 segment 不变"
```

---

## 示例 6 —— Dual options

**用户**：

```
最近一季度购买过 electronics 的客户
```

**planner**：

```
1. rewrite → "在 2026-01-01 至 2026-03-31 期间, PROD_CAT 为 electronics(及相关近义类目)的购买客户"

2. search_metadata → 命中 TXN_2025

3. generate → cand_scores:
   [
     {idx:1, sql:"...PROD_CAT='electronics'...", overall:4.3, notes:"严格匹配"},
     {idx:2, sql:"...PROD_CAT IN ('electronics','consumer_electronics','tech_gadgets')...", overall:4.1, notes:"宽口径"},
     {idx:3, sql:"...PROD_CAT LIKE '%tech%'...", overall:3.6}
   ]

4. dual 触发: best=4.3 < 4.8, second=4.1 ≥ 4.0, A/B 语义差异显著

5. (延迟编译策略 — 不立即 compile)
   回话:
     "Segment A: 严格 PROD_CAT='electronics'
        SQL: SELECT RAMP_ID FROM `T1.TABLE.TXN_2025` WHERE PROD_CAT='electronics' AND PURCHASE_DATE BETWEEN '2026-01-01' AND '2026-03-31'
      Segment B: 宽口径 PROD_CAT IN ('electronics','consumer_electronics','tech_gadgets')
        SQL: SELECT RAMP_ID FROM `T1.TABLE.TXN_2025` WHERE PROD_CAT IN ('electronics','consumer_electronics','tech_gadgets') AND PURCHASE_DATE BETWEEN '2026-01-01' AND '2026-03-31'
      你选哪个? (回 'A' / 'B' / '都不对')"

user: B

6. segment_compile_rules(sql=<B 的 sql>)

7. governance + persist (name="Electronics_Q1_2026_Broad")
```

---

## 示例 7 —— Test/Control 拆分

**用户**：

```
建一个 California sneaker 买家的 segment, 做 80/20 实验
```

**planner**：

```
1-5. rewrite → search → generate → compile (同示例 1)

6. parse_tc:
     enabled=true, test=80, control=20
   normalize: 不变
   validate: pass

7. <Governance>:
   "即将创建 'CA_Sneaker_2026Q1' 拆分:
      Test 组: CA_Sneaker_2026Q1_Test (80%)
      Control 组: CA_Sneaker_2026Q1_Control (20%)
      估总人数 ~5,200
    确认?"

8. user: yes

9. segment_persist_test_control(
     name="CA_Sneaker_2026Q1", description="...",
     test_percentage=80, control_percentage=20,
     segment_definition_resource_ref="segment_compile_rules"
   )
   → success=true, tc.input=[
       {name:"CA_Sneaker_2026Q1_Test", ratio:0.8},
       {name:"CA_Sneaker_2026Q1_Control", ratio:0.2}
     ]
```

---

## 示例 8 —— 混源警告 + 用户选源

**用户**：

```
找最近一季度的 sneaker 买家
```

**planner**：

```
1. rewrite → user_summary

2. segment_search_metadata(query=user_summary)
   → results 含 dataset(TXN_2025) + cleanroom(RETAIL_CR)
   → source_warning: "WARNING: Results contain BOTH dataset and cleanroom tables..."

3. (检查点 A 触发)
   回话:
     "在 catalog 找到 dataset 表 (TXN_2025) 和 cleanroom 表 (RETAIL_CR).
      两种源不能在同一 segment 内合并. 你想:
        (a) 用 dataset (本仓自有数据)
        (b) 用 cleanroom (协作数据)
        (c) 拆两条 segment 分别建
      选哪个?"

user: a

4. user_summary 加注 "limited to first-party datasets"
   segment_search_metadata(query=<新 query>)
   → 这次只 dataset, 没 source_warning

5. generate → compile → count → governance → persist
```

---

## 反例(planner 不应该做的)

### 反例 1 —— 跳过 confirmation 直 persist

```
user: 帮我建 California sneaker 买家
planner:
  rewrite → search → generate → compile → segment_persist(name="...", ...)  ← 错!
```

正确：必须在 persist 前 governance checkpoint。

### 反例 2 —— 把 search 结果塞回 user_summary

```
user: 健身爱好者
planner:
  rewrite → user_summary
  search → 命中 FITNESS_USERS 表
  generate(user_summary="在 FITNESS_USERS 表的 INTEREST 字段为 fitness 的用户", ...) ← 错!
```

正确：`user_summary` 保持原意，**不**加 catalog 字段名。

### 反例 3 —— `max_retries_exceeded` 后继续 retry

```
generate (retry 3/3) → max_retries_exceeded
planner: generate(...) ← 错! 工具会立即拒绝, 浪费一轮
```

正确：取上次 best_sql 调 compile_rules，或升级澄清。

### 反例 4 —— 用 list 直传 search_results

```
generate(user_summary="...", search_results=[<list>]) ← 错!
```

正确：`search_results_resource_ref="segment_search_metadata"`。

### 反例 5 —— UI 编辑后用 search_metadata 的 cache

```
user: [EDITED_DEFINITION_BEGIN]{...涉及表 T_NEW...}[EDITED_DEFINITION_END] 加 income>100k
planner:
  load_edited(...)
  generate(user_summary="add income > 100k ...", search_results_resource_ref="segment_search_metadata") ← 错!
```

错的原因：上一次 search_metadata 不一定包含 `T_NEW` 的 schema —— 必须用 `segment_load_edited_definition` 内 bulkget 拉的版本。正确：`search_results_resource_ref="segment_load_edited_definition"`。
