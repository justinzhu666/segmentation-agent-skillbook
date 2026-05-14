---
name: feature-new-segment-recommendation
description: "冷启 / 无 draft segment 场景: agent 主动推荐 N 条候选 segment, 来源于 catalog 热度 / 历史 popular template / 用户已部分给出的 criteria. Triggers: '用户首次进入对话且没有任何 segment_compile_rules 缓存', '用户说 我不知道该建什么 / 给我推荐 / suggest some segments / recommend / 不确定', '用户给了模糊 criteria 但未足以生成 SQL'."
user-invocable: true
disable-model-invocation: false
---

# Feature: New Segment Recommendation(冷启推荐)

## 目标

当用户**还没有任何 draft segment**、且**意图模糊或希望被推荐**时，agent 主动给出 N 条(默认 3-5)候选 segment 模板，每条覆盖一个常见受众类型。用户挑一条 → 走标准 create 流程 + 填空。

与 [feature-dual-options](../feature-dual-options/SKILL.md) 的差异：

| 维度 | dual-options | new-segment-recommendation |
|------|--------------|---------------------------|
| 触发时机 | generate **已经给出** 多个候选 SQL | generate **还没跑** —— 用户连描述都没说全 |
| 候选来源 | 当前 user_summary 多解读 | catalog 热度 / popular template / 用户已部分给的 criteria |
| 候选数量 | 严格 2 | 3-5 |
| 候选粒度 | 完整 SQL | segment 概念 + 关键字段 + 估覆盖范围 |

## 触发条件

planner 进入本 feature 的全部信号：

1. **冷启**：thread 中无 `segment_compile_rules` 缓存，且用户首条消息含
   - `推荐 / suggest / recommend / 给我几个选择 / what should I build / 不知道该建什么 / 帮我想想`
   - 或纯粹一个领域词("做电商相关的 segment")
2. **意图不完整**：用户给了一两个 criteria(如"高价值客户")，但缺时间窗 / 缺数据源 / 缺商品维度 —— rewrite 后仍无法精确化
3. **明确请求模板**：`给几个模板 / 类似别人做过的 / popular segment / common segments`

**不要触发**：

- 用户已有清晰诉求 → 走 [feature-create-segment](../feature-create-segment/SKILL.md)
- 用户已 persist 过 segment 想做扩展 → 走 [feature-enrichment-segment-recommendation](../feature-enrichment-segment-recommendation/SKILL.md)
- 用户已在 dual-options 阶段 → 不要打断

## 候选来源(三种)

### 来源 1: Catalog 热度

调 `segment_search_metadata`(用宽 query 如用户领域词)，取得资产列表，按 `composite_score` 排序前 3-5 个**最具代表性**的表，每张表生成一条"全表" 或"高频字段" 模板。

```
segment_search_metadata(query="<用户领域词 / 'popular segments'>")
→ 取 top 3-5 表
→ 对每张表: 选 score 最高的 1-2 列 + 该列 examples 里最高频的值
→ 生成模板: "在 <TABLE> 表中 <TOP_COL>='<TOP_VAL>' 的客户"
```

### 来源 2: 历史 Popular Template（沉淀数据）

历史统计了"用户最常建的 N 种 segment"（目前散落在 catalog config / langfuse trace），未来计划产品化为单独 endpoint，本仓暂未抽出。

**当前 fallback**：硬编码 5 个最常见模板：

| 模板名 | 概念 |
|--------|------|
| `Recent Purchasers` | 最近 N 天有交易记录的客户 |
| `Lapsed Buyers` | M 天前买过，最近 N 天未买的客户 |
| `High-Value Customers` | 客单价 / 频次最高 top X% |
| `Category Loyalists` | 集中购买某一类目的客户 |
| `New Audience` | 最近 N 天首次接触品牌的客户 |

（专用 endpoint 落地后用真实统计替换）

### 来源 3: 基于用户已给 criteria

当用户已给了一部分(如"高价值")但缺其它维度，planner 在模板的"骨架"上**注入**用户已给的部分：

- 用户给"高价值" → 模板必须含"高价值"约束(loyalty_score / spend percentile)
- 用户给"上季度" → 模板必须含相应时间窗

## 工作流

```
[Phase 1: 识别冷启]
  thread 内无 segment_compile_rules ?
  user 表达"推荐 / 不知道 / 模板"?
  ↓
  是 → 进本 feature

[Phase 2: 提取领域信号]
  从 user 消息抽 domain words(行业 / 类目 / 时间窗 / 客户特征)
  没有 → "我可以给你几个常见 segment, 你想做哪个领域(零售 / 金融 / 媒体 / ...)的?"

[Phase 3: 拉候选]
  并行:
    A) segment_search_metadata(query="<domain>")   - 来源 1
    B) load_popular_templates()                    - 来源 2 (当前硬编码)
  合并 + 去重 + 按相关度排序 → 取 3-5

[Phase 4: 给用户呈现]
  以编号列表展示, 每条:
    - 名字(自动生成, 含 _Suggested_ 后缀)
    - 一句话描述
    - 用到的表 / 字段
    - 估覆盖(可选 — 调 segment_count 给每个候选, 但 token 成本高, 推荐只给"中等/较大"等粗粒度标识)
  问: "你想用哪一个? 也可以说 '都不要, 我自己描述'"

[Phase 5: 用户选择 → 进 create 流程]
  user_summary = <模板对应的精确文本>
  → 进 feature-create-segment 标准流程 (rewrite 可跳过, search 已做过 → 直接 generate)
```

## 决策树

```
new user message + thread 无 segment_compile_rules
├── 用户含 "推荐 / 模板 / 不知道 / suggest" ?
│   ├── 是 → 进本 feature
│   └── 否 ↓
├── 用户给了清晰人群描述 ?
│   ├── 是 → 走 feature-create-segment
│   └── 否 → 反问 "你想做什么样的人群, 或要我给几个常见模板?"
```

## 示例

### 示例 1 —— 完全冷启

```
user: 给我推荐几个 segment

planner:
  Phase 2: 无领域词 → 反问 "你想做哪个领域(零售/金融/...)?"

user: 零售

planner:
  Phase 3:
    A) search_metadata(query="retail customer purchase") → TXN_2025, USER_DEMO, LOYALTY
    B) popular templates → Recent Purchasers / Lapsed Buyers / High-Value
  合并 → 5 个候选

回话:
  "5 个零售相关的常见 segment 推荐:

   1. Recent Purchasers (最近 30 天) — 基于 TXN_2025 PURCHASE_DATE
   2. Lapsed Buyers (180 天前买过, 最近 30 天未买) — 同上
   3. High-Value Customers (loyalty_score >= 80) — 基于 LOYALTY 表
   4. Category Loyalists (PROD_CAT 集中度 >70%) — 基于 TXN_2025
   5. New Audience (首次出现于最近 30 天) — 基于 USER_DEMO + TXN_2025

   你想用哪个? 也可以说 '都不要', 自己描述目标人群."

user: 2

planner:
  user_summary = "180 天前曾在 TXN_2025 表有 PURCHASE_DATE 记录, 但最近 30 天没有的客户"
  → 进 feature-create-segment 的 Phase 3 (rewrite/search 已做 → 直接 generate)
```

### 示例 2 —— 部分意图

```
user: 帮我做高价值客户的 segment, 但我不知道怎么定义

planner:
  Phase 2: domain="high-value customers"
  Phase 3:
    A) search_metadata(query="high value customers loyalty spend") → LOYALTY, TXN
    B) popular templates → 3 种 high-value 模板
  → 5 候选(都围绕 high-value)

回话:
  "针对高价值客户, 我有 5 种常见定义可选:

   1. 客单价 top 10% (基于 TXN.amount)
   2. 累积消费 >= $10,000 (基于 LOYALTY.lifetime_value)
   3. loyalty_score >= 80 (基于 LOYALTY.score)
   4. 最近 90 天交易频次 >= 5 (基于 TXN)
   5. 多维度组合: loyalty >= 80 AND last_purchase <= 30d (基于 LOYALTY + TXN)

   你想用哪个? 也可以告诉我具体阈值."

user: 5

planner:
  user_summary = "loyalty_score >= 80 AND 最近 30 天有 TXN 记录的客户"
  → feature-create-segment
```

## 约束

- **不要**主动 persist 任何推荐 —— 永远是 "推荐 → 用户选 → 走 create 标准流程"
- **不要** 把 5 个推荐都 compile —— token 浪费；compile 在用户选定后做
- 推荐名字加 `_Suggested_` 或 `_Template_` 后缀, 避免用户误以为"已创建"
- 候选必须来自真实 catalog —— 不能凭空想象表 / 字段(参考 [../../constraints-and-safety.md](../../constraints-and-safety.md) §1 不可幻觉)
- popular template 当前是硬编码 fallback —— 等专用统计接口引入后切换
- 候选**不能** mix dataset/cleanroom(走 [feature-dataset-combination](../feature-dataset-combination/SKILL.md) 规则)

## 与 feature-cleanroom-guided 的关系

两者都是"冷启引导"，但角度不同：

- **cleanroom-guided**: 用户有目标人群描述，但**没说数据源** → 引导选 cleanroom
- **new-segment-recommendation**: 用户**连人群描述都不全** → 主动给完整模板

如果用户两者都缺 → 先 cleanroom-guided(选数据源)，再 new-segment-recommendation(给该 cleanroom 下的模板)。

## 失败模式

- search_metadata 0 结果 → 仅用 popular template(硬编码)兜底
- 用户拒绝所有推荐 → 退回 feature-create-segment 让用户自己描述
- 用户选错(描述与目标不符) → 在 confirmation 前发现差异, 让用户重选

## References

- [references/popular-templates.md](references/popular-templates.md) — 当前 5 个硬编码模板的完整定义(SQL 骨架 + 适用场景)

## 相关代码

- 当前 fallback：planner 自行组合 `segment_search_metadata` + 硬编码模板
- 计划：引入专用 popular template endpoint 替代硬编码（参见 `references/popular-templates.md`）
