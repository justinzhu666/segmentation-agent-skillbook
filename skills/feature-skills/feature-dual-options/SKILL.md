---
name: feature-dual-options
description: "高分歧/中等置信度场景: 同时产出两个候选 segment 让用户选. Trigger: 'evaluator 给出多个分数接近的候选', '用户明示 show me options / give me 2 versions', '生成器对意图有合理的两种解读'。"
user-invocable: true
disable-model-invocation: false
---

# Feature: Dual Options

## 目标

当 `segment_generate_rules_constrained` 产出的多个候选 SQL **分数接近**或对用户意图存在**合理的两种解读**时，把两个候选格式化展示给用户，由用户选一个再继续走 compile / persist。

本实现沿用 Segment Builder 产品中的双候选阈值与呈现习惯；阈值来自本仓配置 / 子代理常量：

- `DUAL_OPTION_MIN_SCORE = 4.0`(env override) —— 候选分数低于此值不进 dual option(质量太差直接重做)
- `DUAL_OPTION_HIGH_CONF_BYPASS = 4.8`(env override) —— 最佳候选高于此值时**绕过** dual option(直接用 best)

## 触发条件

planner 在 `segment_generate_rules_constrained` 返回后判断进入：

```
触发 dual options 当且仅当:
  evaluation.passes_threshold == true
  AND
  best.overall_score < DUAL_OPTION_HIGH_CONF_BYPASS    (即没到 4.8 高度自信)
  AND
  存在至少 2 个 candidate_scores 满足 overall_score >= DUAL_OPTION_MIN_SCORE (>= 4.0)
  AND
  这两个候选的语义结构有可分辨差异(不同表 / 不同 operator / 不同 polarity / 显著不同的 filter set)

OR

用户显式要求:
  "show me 2 options" / "给我两种方案" / "对比一下"
```

**绕过**触发：

- `force_single_option == true`（用户或上游在最新消息中明示只要单一方案）
- 用户明确说 "just give me one"
- 最高分 >= 4.8

## 工作流

```
[Phase A: 同 feature-create-segment 至 generate]

[Phase B: 评估是否触发 dual options]
  result = segment_generate_rules_constrained(...)
  cand_scores = result.evaluation.candidate_scores 按 overall_score 降序
  best = cand_scores[0], second = cand_scores[1]
  if best.overall_score >= 4.8 → 直接用 best, 不走 dual
  if second is None or second.overall_score < 4.0 → 不走 dual, 用 best
  if best.sql 语义 ≈ second.sql(归一空格大写后字符串相等) → 不走 dual
  if 用户 force_single_option → 不走 dual
  否则 → 进 Phase C

[Phase C: 用户呈现 两个 segment 候选]
  对 best 与 second 各自独立调:
    segment_compile_rules(sql=<candidate.sql>)
    (可选) segment_count(...)
  给用户呈现:

    Segment A:
      Name: <suggested name A>
      Description: <简要差异描述, 比如 "采用 INTERSECT, 限定 PROD_CAT IN (...)">
      SQL: <SQL>
      DDL: <相关表的 DDL>
      估人数: ~N_A

    Segment B:
      Name: ...
      Description: ...
      SQL: ...
      DDL: ...
      估人数: ~N_B

[Phase D: 用户选择]
  用户回复:
    "I prefer Segment B" / "use A" / "选 A"
    → 与既有 Segment Builder 解析约定一致：把选中候选的 SQL 作为后续步骤的 base SQL
    → planner 通过 messages 找到候选 SQL, 进入 feature-multi-round-edit 后续(任何额外条件 AND merge)
    → 或直接走 compile_rules(已经在 Phase C 调过)+ confirmation → persist
```

## 决策树

```
generate 返回
├── status != ok → 走 failure-modes
├── passes_threshold == false → retry
└── passes_threshold == true ↓
├── force_single_option == true ? → 直接用 best, persist 流
├── best.overall_score >= 4.8 ? → 直接用 best
├── 找 second 满足 overall_score >= 4.0 且与 best 语义可区分 ?
│   ├── 否 → 直接用 best
│   └── 是 ↓
└── 走 dual options Phase C/D
```

## 用户选项格式（稳定解析）

双候选消息建议固定为如下结构，便于 planner 从对话历史中解析选中项的 SQL：

```
Segment A:
  Name: Loyal_PrePandemic_Customers_20251216131238
  Description: ...
  SQL: SELECT RAMP_ID FROM customers WHERE loyalty_score >= 75 AND signup_date <= '2020-03-01'

Segment B:
  Name: Loyal_PrePandemic_Customers_20251216131238
  Description: ...
  SQL: SELECT RAMP_ID FROM customers WHERE loyalty_score >= 80 AND signup_date < '2020-03-01'
```

保持此格式 —— planner 后续解析时可用同样规则。

## 选择信号（planner 解析）

用户回复触发“选定某一候选并继续 refine”的典型说法：

- "I prefer Segment B"
- "Choose A"
- "use segment B"
- 中文：选 A / 用 B / B 那个
- "I prefer Segment A: name: ..., SQL: ..., DDL: ..."(显式带结构)

planner 收到后 **必须** 回头查 messages 里 AI 上一次的 dual options 消息，**提取**用户选中候选的 SQL 当 base SQL，并把后续 user 消息(若有)视为对该 SQL 的 AND 增量。

## 示例

### 示例 1 —— 典型 dual

```
user: 找最近一个季度购买过电子产品的客户

planner: ... → generate → best 4.3, second 4.1, 显著差异 ↓
回话:
  "我对你的意图有两种合理解读:

   Segment A:
     Name: Electronics_Buyers_Q1_2026_A
     Description: 严格只要 PROD_CAT='electronics'
     SQL: SELECT RAMP_ID FROM `T1.TABLE.TXN` WHERE PROD_CAT='electronics' AND PURCHASE_DATE BETWEEN '2026-01-01' AND '2026-03-31'
     估人数: ~3,200

   Segment B:
     Name: Electronics_Buyers_Q1_2026_B
     Description: 宽口径 IN ('electronics', 'consumer_electronics', 'tech_gadgets')
     SQL: SELECT RAMP_ID FROM `T1.TABLE.TXN` WHERE PROD_CAT IN ('electronics','consumer_electronics','tech_gadgets') AND PURCHASE_DATE BETWEEN '2026-01-01' AND '2026-03-31'
     估人数: ~7,800

   你选哪个? (回复 'A' / 'B', 也可以说 '都不对')"

user: B

planner:
  从历史找 Segment B 的 SQL = "..."
  (Phase C 已经做过 compile_rules for B, 可以直接 confirmation → persist)
  segment_persist(name="Electronics_Buyers_Q1_2026_B", description="...", segment_definition_resource_ref="segment_compile_rules")
```

### 示例 2 —— 用户都不要

```
user: 都不对, 我其实想要的是"买过任何 tech 类商品的"

planner:
  把 user_summary 改写: "buyers who purchased anything in 'tech' broad category in last quarter"
  重新 segment_generate_rules_constrained(...)
  → 若分布满足 dual 触发 → 再 dual; 否则单候选直 confirm
```

### 示例 3 —— 用户强制 single option

```
user: 只给我一个最佳方案

planner:
  rephrase.force_single_option = true
  generate 走完后直接选 best, 不进 dual
```

## 约束

- **必须** 候选 SQL 已通过 `evaluator` (`passes_threshold=true`)；不要把 invalid 候选也呈现
- **必须** 两个候选都至少 4.0 分；否则 dual 价值低
- **必须** 候选有可区分差异(避免 "A 和 B 几乎一样" 的用户体验)
- **不要** 给超过 2 个候选 —— 本流程按双候选设计，多选会增加用户认知负担
- **不要** 对已 confirm 过的 segment 再 dual

## 失败模式

- 用户回复歧义 ("第一个" 但只列了 1 个) → 反问澄清
- 用户选项之外的回复 → 当作普通 refine 处理(回到 generate)
- count 失败不阻塞 dual 展示(允许"未估算"标识)

## 相关代码 / 文档

- `subagents/segment_generate_rules_constrained.py`：`candidate_scores` 与阈值；planner 侧实现分支选择与呈现
- [references/comparison-rendering.md](references/comparison-rendering.md)
