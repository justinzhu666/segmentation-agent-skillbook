---
name: feature-enrichment-segment-recommendation
description: "用户已有 segment 后, 推荐增强字段 / 增强数据源 / 增强条件以提升 segment 价值. Triggers: '已有 persist 成功的 segment 后, 用户问 怎么扩展 / enrich / 加字段 / 我还能加什么 / 提升 reach', '用户问 add data / enrich / 增强'."
user-invocable: true
disable-model-invocation: false
---

# Feature: Enrichment Segment Recommendation(已有段增强推荐)

## 目标

当用户**已经 persist 过一条 segment**(或已编译完成等待 persist)时，agent 主动推荐：

- **增强字段**：当前 tree 中已用表的其它高价值列
- **增强数据源**：跨 dataset / 跨 cleanroom 的相关资产
- **增强条件**：根据 catalog examples / 历史模板可加的过滤
- **覆盖优化**：拓宽口径(从严格匹配 → IN 多值) / 收紧口径(加排除规则)

用户挑一条 → 走 [feature-multi-round-edit](../feature-multi-round-edit/SKILL.md) 增量 refine。

## 触发条件

planner 进入本 feature 的全部信号：

1. **已有段后用户问扩展**：thread 中已有 `segment_compile_rules` 缓存 / `segment_load_edited_definition` 缓存，用户问
   - `加什么 / 还能加什么 / enrich / enhance / 扩展 / 增强 / 提升 reach / improve`
   - `怎么 refine / 优化 / 改进`
   - `加点字段 / add fields / add criteria`
2. **count 过小** → 用户问"怎么扩 reach"
3. **count 过大** → 用户问"怎么收紧"

**不要触发**：

- 用户没问 enrichment —— 不要主动塞建议
- 用户在做 build-similar(基于历史段新建) → 走 [feature-multi-round-edit](../feature-multi-round-edit/SKILL.md)

## 推荐方向(4 类)

### 方向 A: 增强字段(同表更多列)

当前 tree 中每个 leaf 都引用了某张表，但通常只用了一两列。本方向：

1. 从 `state["resources"]["segment_search_metadata"]` 或 `["segment_load_edited_definition"].search_results` 拿当前 leaf 引用的表
2. 列出**未在当前 filters 中出现** 的列(top 3-5，按 catalog `score` 排)
3. 对每列：给出适合该列类型的常用过滤(STRING → top examples in IN；DATE → 时间窗；NUMERIC → 阈值)

### 方向 B: 增强数据源(跨表 INTERSECT / UNION)

1. 重新 `segment_search_metadata(query="<原 user_summary> + <enrichment query>")` 拓宽
2. 列其它高分表(当前 tree 未引用的)
3. 对每张：建议 INTERSECT(精细化 — 缩小) 或 UNION(扩量 — 拓宽)

### 方向 C: 增强条件(基于 examples)

读 catalog 列的 `examples` 字段，针对当前已选列推荐"相关但更具体"的值或"反向"排除：

- 已选 `PROD_CAT='health'` → 推荐"细分: 'wellness', 'nutrition'" or "增加排除: NOT IN ('returns')"
- 已选时间窗 30 天 → 推荐"对比 90 天 / 365 天"

### 方向 D: 覆盖优化(基于 count)

如果 `segment_count` 已经跑过：

- `count < 1000` → 建议**拓宽**(去掉某个限制 / 用 IN 替代 =)
- `count > 1,000,000` → 建议**收紧**(加新条件 / 用 = 替代 IN / 加时间窗)
- privacy minimum 触发(`below_privacy_minimum: true`)→ 建议拓宽是**强制**(不是推荐)

## 工作流

```
[Phase 1: 识别 enrichment 意图]
  thread 内有 segment_compile_rules ?
  user 问 "怎么加 / enrich / 扩展" ?
  ↓
  是 → 进本 feature

[Phase 2: 解析当前 segment]
  从 resources["segment_compile_rules"].segment_definition 抽:
    - 已引用的表(audienceId/Name 集合)
    - 已用的字段(filters 中所有 field)
    - 已用的值(filters 中所有 value)

[Phase 3: 生成推荐候选]
  按 4 个方向并行生成 ≤ 3 条:
    A) 同表新列: 查 search_results.schema 取未出现的 top columns
    B) 新数据源: 调 search_metadata 拿其它表
    C) 新值/反向: 看 examples 推荐变体
    D) reach 调整: 看 segment_count 决定方向

[Phase 4: 用户呈现 + 选择]
  分组列出 (按方向 4 类), 每条:
    - 描述(如 "加 LOYALTY_SCORE >= 80")
    - 预期影响(可选 — 若做了 dry-run count)
    - 实现路径(AND/OR/EXCEPT)
  问: "你想加哪条? 也可以说 '都不要' 或 '其它建议'"

[Phase 5: 用户选择 → feature-multi-round-edit]
  把选择转成 user_summary 增量描述
  → segment_load_edited_definition(definition=<当前 tree>) (建立 base_sql 锚点)
  → segment_generate_rules_constrained(user_summary="<增量>", search_results_resource_ref="segment_load_edited_definition", base_sql_resource_ref="segment_load_edited_definition")
  → compile / count / governance / persist
```

## 决策树

```
new user message
├── thread 内有 segment_compile_rules ?
│   ├── 否 → 走 feature-new-segment-recommendation 或 feature-create-segment
│   └── 是 ↓
├── 用户问 enrichment / 加字段 / 扩展 / 优化 ?
│   ├── 是 → 进本 feature
│   └── 否 ↓
├── 用户给了具体增量 ("加 X")?
│   ├── 是 → 直接走 feature-multi-round-edit
│   └── 否 ↓
├── count 过小且用户已问 reach ?
│   ├── 是 → 触发本 feature D 类
│   └── 否 → 走其它路径
```

## 示例

### 示例 1 —— 已有段, 问 "怎么扩"

```
[round N] 已 persist segment "CA_Sneaker_2026Q1" (count=5,200), tree 引用 TXN + USER_DEMO
[round N+1] user: 这个 segment 太小了, 能怎么扩?

planner:
  Phase 2: 已用 PROD_CAT, PURCHASE_DATE, STATE
           已用值 sneaker, [2026-01-01,2026-03-31], CA
  Phase 3:
    D 方向(count 小, 推荐拓宽):
      1. 把 PROD_CAT='sneaker' → IN ('sneaker','athletic_shoe','running_shoe')
      2. 把 STATE='CA' → IN ('CA','NV','AZ','OR') (西海岸)
      3. 把日期窗从 Q1 扩到 H1(6 个月)
    A 方向(同表新字段):
      4. USER_DEMO.AGE_GROUP IN ('25-34','35-44') (假设高频)

回话:
  "当前 5,200 RampIDs 偏小. 4 个拓宽方向:

   方向 D — 拓宽现有条件:
     1. 商品: sneaker → IN ('sneaker','athletic_shoe','running_shoe') (预计 +30%)
     2. 地域: CA → 西海岸 4 州 (预计 +60%)
     3. 时间: Q1 → 上半年 (预计 +80%)

   方向 A — 加 demographic 维度(可选 — 但通常用来收紧, 不拓宽):
     4. 在结果中先过 AGE_GROUP IN ('25-34','35-44')

   你想加哪个? 可以多选, 我会合并."

user: 1 和 2

planner:
  user_summary = "在现有 segment 基础上 把 PROD_CAT 改为 IN ('sneaker','athletic_shoe','running_shoe') AND STATE 改为 IN ('CA','NV','AZ','OR') (replace merge)"
  → feature-multi-round-edit
  → 重新 generate → compile → count → governance → persist (新名或同名更新)
```

### 示例 2 —— 已有段, 问 "怎么精细化"

```
[round N] count=2,500,000 (太大)
user: 太广了, 怎么精细化?

planner:
  Phase 3 D 方向(收紧):
    1. 加 LOYALTY_SCORE >= 80
    2. 加 PURCHASE_FREQUENCY >= 3 (在最近 90 天)
    3. 用 = 替代 IN(如果之前是 IN 多值)
    4. 加 EXCLUDE: 排除 RETURN_RATE > 30% 的客户

回话: "...4 个精细化方向..."
```

### 示例 3 —— privacy minimum 触发

```
[round N] segment_count 返回 {"below_privacy_minimum": true}
planner: (这是**强制**触发本 feature, 不是可选推荐)
回话:
  "当前 segment 触发隐私下限, 无法激活. **必须**拓宽以下任一:
    1. 拓宽 PROD_CAT(从 = 改为 IN 多值)
    2. 拓宽时间窗
    3. 去除一个限制条件
  哪个方向?"
```

## 约束

- **不要**主动 enrich —— 等用户问 / 触发 privacy minimum
- **不要**一次列 >5 条 —— 用户认知负担大
- 每条推荐**必须**说明实现路径(AND / OR / EXCEPT)和预期影响方向(扩大 / 收窄)
- 推荐字段 / 值**必须**来自真实 catalog(从 `search_results` 或重新 search 拿)
- 不要建议会让 segment 跨 dataset/cleanroom 混源(走 [feature-dataset-combination](../feature-dataset-combination/SKILL.md) 规则)
- 选定后**必须**走 multi-round-edit 流程 —— 不要绕过 governance

## 与 feature-multi-round-edit 的关系

| 维度 | feature-enrichment-segment-recommendation | feature-multi-round-edit |
|------|--------------------------------------------|--------------------------|
| 起点 | 用户**没**说具体加什么 —— 要 agent 推荐 | 用户**说了**具体加 X / 改 Y |
| Phase 5 之后 | 转交 multi-round-edit 执行 | 直接执行 |

可以理解为：**enrichment-recommendation = 智能候选生成 → multi-round-edit 执行**。

## 失败模式

- 当前 segment_definition 解析失败 → 让用户先 preview 确认当前状态
- count 不可用 → D 方向降级为"按经验推荐, 不带预估"
- 用户拒绝所有推荐 → 让用户自己描述要加什么

## References

- [references/enrichment-patterns.md](references/enrichment-patterns.md) — 4 类方向的详细模式 + 何时用哪类

## 相关代码

- 当前 fallback 全靠 planner 推理 + `segment_search_metadata` 重查
- 未来可能引入专用 `recommend_enrichment` endpoint 以替代纯 planner 推理
