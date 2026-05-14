# Reference: 4 类 enrichment 方向详解

`feature-enrichment-segment-recommendation` SKILL.md 列了 4 个方向: A 同表新列 / B 新数据源 / C 新值 / D 覆盖优化. 此文档展开每类的产生规则、何时选哪类、推荐文案模板.

## 方向 A: 同表新列

### 何时

- 当前 tree 引用的表中, 还有未使用的高价值列
- 用户问"还能加什么 / 加点维度"

### 产生规则

```
extract_used_tables(segment_definition) → table_ids
for each table_id:
  schema = state["resources"]["segment_search_metadata"].search_results
            .filter(id == table_id)
            .schema
  used_fields = extract_used_fields(segment_definition, table_id)
  unused_high_score = [col for col in schema
                        if col.name not in used_fields
                        and col.score >= 0.5]
  sort_by_score(unused_high_score)
  top_3 = unused_high_score[:3]
```

每条 unused 高分列推一条建议:

- STRING 列 → "加 `{col}` IN (`<top 3 examples>`)" (基于 examples)
- NUMERIC 列 → "加 `{col}` >= `<typical threshold>`"(无法精确算 threshold; 用 example 的中位数附近)
- DATE 列 → "加 `{col}` >= '<today - 90d>'" 或类似时间窗

### 文案模板

```
方向 A — 在 <table> 表加新维度(收紧):
  1. 加 LOYALTY_SCORE >= 80 (基于 LOYALTY 表的 loyalty_score 字段, examples 中位数 ~75)
  2. 加 AGE_GROUP IN ('25-34', '35-44') (USER_DEMO 表)
  3. 加 SIGNUP_DATE >= '2025-01-01' (一年内注册的)
```

通常起到**收紧**作用(用户少 reach). 偶尔可拓宽(如把已有 `=` 改 `IN`).

---

## 方向 B: 新数据源(跨表)

### 何时

- 当前 segment 仅引用 1 张表; catalog 可能有相关补充表
- 用户问"加点信号 / 拉点其它表 / 跨表"

### 产生规则

```
existing_table_ids = extract_used_tables(segment_definition)

# 重新拓宽 search query
extended_query = original_user_summary + " demographic OR behavioral OR loyalty signals"
search_result = segment_search_metadata(query=extended_query)
candidate_tables = [t for t in search_result if t.id not in existing_table_ids]

# 必须同 _source_type (不混 dataset/cleanroom)
candidate_tables = [t for t in candidate_tables if t._source_type == existing_source_type]

top_3 = candidate_tables[:3]
```

每条候选推:

- **INTERSECT(收紧)**: "AND on `<new_table>` 的 `<top column>`" —— 用户只想要同时满足新表的客户
- **UNION(扩量)**: "OR `<new_table>` 的客户" —— 用户想包含新表覆盖的客户

### 文案模板

```
方向 B — 跨表加新信号:
  1. INTERSECT LOYALTY: 限 LOYALTY_SCORE >= 70 (收紧, 估计 -40%)
  2. UNION ATC_EVENTS: 把"加购未购"的客户也算进来 (扩量, 估计 +20%)
  3. INTERSECT USER_DEMO: 限 AGE_GROUP IN ('25-44') (收紧, 估计 -30%)
```

---

## 方向 C: 新值 / 反向

### 何时

- 当前 tree 已用某列, 但只用了少数值; catalog `examples` 显示有更多相关值
- 用户问"展开点 / 拉宽" 或想做反向(exclude)

### 产生规则

```
for each filter in segment_definition.filters:
  col = filter.field
  current_values = filter.value if op in (in, equals) else None
  if current_values:
    col_examples = catalog.schema[col].examples
    related = [v for v in col_examples if v not in current_values]
    top_3 = related[:3]
  # 同时考虑反向: 给一个 NOT IN 候选
  inverse_top = [v for v in col_examples if not_obviously_negative(v)]
```

### 文案模板

```
方向 C — 调当前条件的值:
  1. PROD_CAT='sneaker' → IN ('sneaker','athletic_shoe','running_shoe') (扩量, +30%)
  2. STATE='CA' → IN ('CA','NV','AZ','OR','WA') (扩量到西海岸, +200%)
  3. 加 EXCEPT: 排除 PROD_CAT='return' / RETURN_FLAG=1 (减少噪声, -5%)
```

---

## 方向 D: 覆盖优化(基于 count)

### 何时

- `segment_count` 已经跑过
- `count` 偏离用户期望(用户没给期望时, 用 1k - 1M 作合理区间)
- 触发 `below_privacy_minimum` —— **强制** 走此方向

### 产生规则

```
count = state["resources"]["segment_count"].count
below_pm = state["resources"]["segment_count"].below_privacy_minimum

if below_pm or count < 1000:
  推荐"拓宽"方向(IN 多值 / 去掉某个限制 / 拓宽时间窗 / UNION 新表)
elif count > 1_000_000:
  推荐"收紧"方向(加新条件 / 用 = 替代 IN / 缩短时间窗 / INTERSECT 新表)
else:
  推荐"精细化"(REPLACE 现有 with 更精确值)
```

### 文案模板

#### 拓宽方向(count 过小)

```
当前 N RampIDs 偏小. 4 个拓宽方向:
  1. PROD_CAT='sneaker' → IN ('sneaker','athletic_shoe','running_shoe') (估 +30%)
  2. STATE='CA' → IN ('CA','NV','AZ','OR') (估 +60%)
  3. 时间窗 Q1 → H1 (估 +80%)
  4. 去掉 LOYALTY_SCORE 限制 (估 +120%)
你想加哪个? 可多选, 我会合并.
```

#### 收紧方向(count 过大)

```
当前 N RampIDs 偏大. 4 个精细化方向:
  1. 加 LOYALTY_SCORE >= 80 (估 -60%)
  2. 加 PURCHASE_FREQUENCY >= 3 (估 -50%)
  3. PROD_CAT IN (...) → = 'sneaker' (估 -40%)
  4. 加 EXCEPT: 排除 unsubscribed (估 -10%)
你想加哪个?
```

#### 强制(privacy minimum)

```
当前 segment 触发隐私下限, 不能激活. **必须**拓宽以下任一:
  1. 拓宽 PROD_CAT(从 = 改为 IN 多值)
  2. 拓宽时间窗
  3. 去除一个限制条件
哪个方向?
```

## 方向选择决策树

```
用户问 enrichment
├── count 已经 跑过 ?
│   ├── 是 ↓
│   │   ├── below_privacy_minimum → 方向 D 拓宽(强制)
│   │   ├── count < 1k             → 方向 D 拓宽
│   │   ├── count > 1M             → 方向 D 收紧
│   │   └── 合理区间                → 方向 A / B / C 任选
│   └── 否 → 不调 segment_count(浪费), 直接走 A/B/C
├── tree 引用 1 张表 → 优先方向 B 跨表
├── tree 引用 ≥ 2 张表 → 优先方向 A 同表新列 / 方向 C 调值
└── 用户给了模糊词("加点信号") → 平衡推 A/B/C 各 1-2 条
```

## 不推荐的反模式

- **过度推荐**: 一次列 > 5 条 → 用户决策疲劳
- **没估影响**: 不给估计 ± 多少 reach → 用户难选
- **跨源**: 推 cleanroom 表给已用 dataset 的 segment → 违反 [feature-dataset-combination](../../feature-dataset-combination/SKILL.md)
- **重复**: 推已经在 tree 中的列 → 让 user 觉得 agent 没读懂
- **没列实现路径**: 不说 AND / OR / EXCEPT → 用户不知道效果

## 与 multi-round-edit 的衔接

用户选定后, planner 把选择转成自然语言 user_summary, 走 multi-round-edit:

```
user 选了 "方向 D 第 1 条 + 第 2 条" →
user_summary = "in the existing segment, replace PROD_CAT='sneaker' with PROD_CAT IN ('sneaker','athletic_shoe','running_shoe') AND replace STATE='CA' with STATE IN ('CA','NV','AZ','OR') (replace merge)"
→ feature-multi-round-edit Phase B
```

详见 [../../feature-multi-round-edit/references/merge-semantics.md](../../feature-multi-round-edit/references/merge-semantics.md).
