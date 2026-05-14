# Reference: 5 个硬编码 Popular Templates

`feature-new-segment-recommendation` 当前用的 5 个零售 / 通用 segment 模板。未来引入专用 popular template endpoint 后替换为 catalog 真实统计。

每个模板含:

- 名字(自动加 `_Suggested_` 后缀)
- 一句话描述
- SQL 骨架(待 catalog 实际表名注入)
- 适用判断: 何时给用户推这个
- 通常的 enrichment 方向

---

## Template 1: Recent Purchasers

**名字**: `<Domain>_Recent_Purchasers_Suggested`

**描述**: "最近 N 天有交易记录的客户(默认 N=30)"

**SQL 骨架**:

```sql
SELECT RAMP_ID
FROM `<TXN_table_uuid.TABLE.TXN_table_name>`
WHERE PURCHASE_DATE >= '<today - 30d>'
```

**适用**:

- 用户没说时间窗 + 领域是零售 / 电商
- 用户说"活跃客户 / 近期客户 / current customers"

**Enrichment 方向**:

- 加商品过滤(PROD_CAT)
- 加金额阈值(AMOUNT >= X)
- 加地域

---

## Template 2: Lapsed Buyers

**名字**: `<Domain>_Lapsed_Buyers_180d_Suggested`

**描述**: "M 天前买过, 最近 N 天未买的客户(默认 M=180, N=30)"

**SQL 骨架**:

```sql
SELECT RAMP_ID
FROM `<TXN_table>`
WHERE PURCHASE_DATE BETWEEN '<today - 180d>' AND '<today - 31d>'
EXCEPT
SELECT RAMP_ID
FROM `<TXN_table>`
WHERE PURCHASE_DATE >= '<today - 30d>'
```

**适用**:

- 用户说"流失客户 / lapsed / churned / 召回 / win-back / re-engagement"

**Enrichment 方向**:

- 调 M / N(`lapsed window`)
- 限 PROD_CAT(只看某类目的 lapsed)
- 加 loyalty score 起步阈值(只召回高价值 lapsed)

---

## Template 3: High-Value Customers

**名字**: `<Domain>_HighValue_Loyalty_Suggested`

**描述**: "loyalty_score / lifetime_value / spend percentile 高的客户"

**SQL 骨架**(loyalty 路径):

```sql
SELECT RAMP_ID
FROM `<LOYALTY_table>`
WHERE LOYALTY_SCORE >= 80
```

**SQL 骨架**(spend 路径):

```sql
SELECT RAMP_ID
FROM `<TXN_table>`
WHERE TOTAL_SPEND >= 10000
```

**适用**:

- 用户说"高价值 / VIP / top tier / 大客户 / high-value"
- 给用户 3 种 high-value 定义让其选(loyalty score / lifetime value / frequency)

**Enrichment 方向**:

- 多维度组合(loyalty AND recent AND geography)
- 加 churn risk(预测要流失的 VIP)

---

## Template 4: Category Loyalists

**名字**: `<Domain>_<Category>_Loyalists_Suggested`

**描述**: "购买 ≥ K% 集中在某一类目的客户"

**SQL 骨架**(简化, 因为引擎禁聚合 — 实际只能近似):

```sql
SELECT RAMP_ID
FROM `<TXN_table>`
WHERE PROD_CAT = '<category>'
INTERSECT
SELECT RAMP_ID
FROM `<LOYALTY_table>`
WHERE FAVORITE_CATEGORY = '<category>'
```

(若 catalog 有 favorite_category 字段)

**适用**:

- 用户说"忠诚于某类目 / loyal to category X / 集中购买"
- 用户给了一个 category 但没说时间 / 阈值

**Enrichment 方向**:

- 加 PROD_CAT 的兄弟类目(IN 多值)
- 限地域 / 时间

---

## Template 5: New Audience

**名字**: `<Domain>_New_Audience_Suggested`

**描述**: "最近 N 天首次与品牌交互的客户(默认 N=30)"

**SQL 骨架**(简化):

```sql
SELECT RAMP_ID
FROM `<USER_DEMO_table>`
WHERE SIGNUP_DATE >= '<today - 30d>'
```

或:

```sql
SELECT RAMP_ID
FROM `<TXN_table>`
WHERE PURCHASE_DATE >= '<today - 30d>'
EXCEPT
SELECT RAMP_ID
FROM `<TXN_table>`
WHERE PURCHASE_DATE < '<today - 30d>'
```

**适用**:

- 用户说"新客 / new audience / first-time / onboarding / 新注册"

**Enrichment 方向**:

- 转化漏斗(注册 → 首购 → 复购)
- 拓宽到"接触但未交易"(用 EVENT 表)

---

## 推荐组合逻辑

planner 选 3-5 条时:

| 用户领域 | 优先推 |
|---------|------|
| 零售 / 电商 | Templates 1, 2, 3, 5 |
| 金融 / 保险 | Templates 3, 4(产品忠诚度) |
| 媒体 / 内容 | Templates 1(活跃用户), 5(新注册) |
| 不明 | Templates 1, 2, 3(最通用) |

如果用户已给了部分 criteria:

- 用户已给"high value" → 必含 Template 3
- 用户已给某 PROD_CAT → 必含 Template 4
- 用户已给"最近 ..." → 必含 Template 1
- 用户已给"流失 / 召回" → 必含 Template 2

## 名字与 catalog 对齐

`<Domain>` 来自用户描述的领域词(retail / finance / media / ...). `<Category>` 来自具体类目名(sneaker / health / ...). 这些都是 placeholder, 落地时:

1. planner 用 `segment_search_metadata(query=<domain>)` 查 catalog 拿真实表名
2. 把模板的 SQL 骨架中 `<TXN_table>` 替换为真实 `{uuid}.TABLE.{name}`
3. 把日期 placeholder `<today - 30d>` 用 `time.strftime` 算出绝对日期
4. 拼接成最终 `user_summary` 给 generate_rules_constrained, 而**不是**直接调 compile_rules 跳过校验

这一步确保所有 popular template 走过完整 generate → validate → score 流程, 不绕过 evaluator.

## 替换计划

未来引入 `list_popular_templates(org_id)` endpoint 时，用其返回值替换本文件硬编码列表。本文件可保留作为**冷启 fallback**（API 失败时用）。

## 测试

每个 template 在 evals 中应有对应 scenario:

```yaml
- id: cold-start-recent-purchasers
  setup:
    messages: [{role: user, content: "给我推荐几个零售 segment"}]
  expected:
    tool_call_sequence: [segment_search_metadata]
    final_response:
      contains: ["Recent Purchasers", "Lapsed Buyers", "High-Value"]
```

5 个 template 各 1 个 scenario; 加 1 个 "用户已给部分 criteria" 的混合 scenario.
