---
name: feature-dataset-combination
description: "数据集组合违反规则时主动预警: 不允许 2P+3P 混, 不允许 dataset+cleanroom 混. Trigger: '检测到 search_results 含混源资产', '生成器写出跨源 SQL', 'compile_rules tree 中跨源'。"
user-invocable: true
disable-model-invocation: false
---

# Feature: Dataset Combination Rules

## 目标

在三个关键位置(搜索结果、SQL 生成、tree 编译)检测**违反数据混合规则**的情形，主动给用户预警并提供修复路径，避免静默失败或被 facade 拒。

对应 **dataset combination** 产品规则（混源检测与预警）：

> "If draft segment violates the rule prompt warning of dataset."

## 三条硬规则(`constraints.get_data_constraints_prompt()`)

1. **2P 与 3P 不能混**：第二方与第三方数据不能在同一 SQL 内组合
2. **dataset 与 cleanroom 不能混**：dataset 类表与 cleanroom 类表不能在同一 segment 内
3. **两者都要时 → 建两条 segment**

## 检查点

### 检查点 A：`segment_search_metadata` 之后

`segment_search_metadata` 返回的 payload 可能含：

```jsonc
{
  "source_warning": "WARNING: Results contain BOTH dataset and cleanroom tables. ..."
}
```

planner 看到 `source_warning` 字段就**必须**主动给用户预警：

```
"我在 catalog 内同时找到 dataset 表和 cleanroom 表, 这两种源在同一 segment 内不能混. 你想用:
  - dataset 路线(本仓自有数据), 还是
  - cleanroom 路线(协作数据)?
我会按你的选择重新搜索."
```

### 检查点 B：`segment_generate_rules_constrained` 之后

虽然 `engine_compliance` 维度会否决跨源 SQL，但保险起见 planner 还可在 `compile_rules` 之前检查 `evaluation.best_sql`：

- 抽出所有 FROM 表，对每个表查 `search_results` 中的 `_source_type`
- 若 `set(_source_type)` 包含多于一种 → 警告

(实践中这种情况罕见 —— evaluator 已经把它降分到 ~0；除非 search_results 本身就混源)

### 检查点 C：`segment_compile_rules` 之后

`segment_definition` 树中所有 leaf 的 `audienceId` 都可查回 `_source_type`：

```
extract_all_audience_ids(tree) → ids
sources = set(catalog_lookup(id)._source_type for id in ids)
if len(sources) > 1 → 警告
```

(同 B —— 通常已被生成器规避)

## 工作流

```
[Phase 1-2: rewrite + search 同 feature-create-segment]

[Phase 3: 检查点 A]
  if payload.source_warning 存在 → 触发预警
    问用户选 dataset 路线 / cleanroom 路线 / 拆两条 segment
    重新 search 或继续

[Phase 4: generate]

[Phase 5: 检查点 B(可选, 防御性)]

[Phase 6: compile]

[Phase 7: 检查点 C(可选, 防御性)]

[Phase 8-: 同 feature-create-segment]
```

## 决策树

```
segment_search_metadata 返回
├── source_warning 存在 ?
│   ├── 是 → 进 Phase 3 预警 + 让用户选
│   └── 否 ↓
├── _source_type 列表(去重后)
│   ├── 只 dataset → dataset 路线
│   ├── 只 cleanroom → cleanroom 路线
│   ├── 含 dataset + cleanroom → 与 source_warning 等价处理
│   └── 含 unknown → 走 dataset 路线(默认; 警告 unknown 资产可能影响结果)
```

## 拆两条 segment 路径

如果用户**两者都要**(2P 数据补 3P 数据的覆盖 / dataset + cleanroom 同时建段)，agent 必须明确告诉用户：

> "这两种数据源在同一 segment 内不能合并. 我可以分两步:
> 1. 用 dataset (1P) 建一条 segment_A
> 2. 用 cleanroom (3P 或 2P) 建一条 segment_B
> 之后在 DSP 端或激活层做并集. 你想我先做哪条?"

不要在同一 thread 内一次创建两条 —— 用户每条 segment 都要走自己的 confirmation。

## 示例

### 示例 1 —— search 混源预警

```
user: 找 last quarter 买过 sneakers 的客户

planner:
  ... search 返回 ↓
  output_data.search_results 含 TXN_2025 (dataset) + RETAIL_CR (cleanroom)
  source_warning: "WARNING: Results contain BOTH dataset and cleanroom tables..."
  → 进检查点 A

回话:
  "我同时找到 dataset 表(TXN_2025, USER_DEMO)和 cleanroom 表(RETAIL_CR). 两种源不能混在同一 segment.
   你想:
     (a) 只用 dataset(基于自有数据);
     (b) 只用 cleanroom(基于协作数据);
     (c) 拆成两条 segment 分别建.
   选哪个?"

user: a

planner:
  user_summary 加 "limited to first-party datasets"
  segment_search_metadata(query=<新的>)  # 这次会偏向 dataset
  → 继续 feature-create-segment
```

### 示例 2 —— 拆两条

```
user: 我想 dataset 和 cleanroom 都用

planner:
  确认: "好, 我会先建 dataset 那条 (segment_A), 然后建 cleanroom 那条 (segment_B). 现在开始 segment_A."
  → 走两轮独立的 feature-create-segment
```

## 约束

- **必须**在 search 之后**立刻**检查 `source_warning` —— 不要等到 compile_rules 才发现
- **不要**自动选源 —— 永远问用户
- **不要**把 unknown 当 dataset 默认用 —— 提示用户该资产源不明
- 即便用户两者都要 → 必须拆两条 segment，分两次过 governance / persist

## 失败模式

- 用户拒绝选 → 反复询问；不要默默用某一种
- 同时也是 2P/3P 混 → 把两条规则一并告知

## 相关代码 / 文档

- `tools/segment_search_metadata.py` 中 `source_warning` 生成逻辑
- `constraints.get_data_constraints_prompt()` 在生成 prompt 末尾追加规则
- prompts.yaml `segmentation-agent/sql-evaluation` 的 `engine_compliance` 维度会否决跨源 SQL
