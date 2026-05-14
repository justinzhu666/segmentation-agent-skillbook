---
name: segment-search-metadata
description: "对 LiveRamp catalog 做向量搜索(vector-search-v2)，合成评分后返回 top-N 资产(含 schema、字段语义、example 值)，按 Java 端 CatalogServiceImpl.intelligentSearchAndProcess 对齐。Prerequisite: rewrite-input 已跑过(或用户已给精确 query)。Triggers: '把意图转成具体表/列', '需要拿到 schema 才能生成 SQL', '编辑回写后需要补 schema'。"
user-invocable: false
disable-model-invocation: false
---

# segment-search-metadata

## 目标

把自然语言 `user_summary` 翻译成 `search_results: List[Dict]` —— 一个含 `id` / `name` / `description` / `assetType` / `schema` / `_source_type` 的 catalog 资产数组。所有下游(`segment_generate_rules_constrained`, `segment_compile_rules`, `segment_validate_rule_syntax`)都依赖这份 payload。

## 触发条件

- planner 拿到 `user_summary`(来自 `segment_rewrite_input` 或用户原文)后**第一时间**调一次
- 用户中途**切换数据源**(从 dataset 切到 cleanroom 或具名切换)→ 重新调一次
- `segment_load_edited_definition` 已经写过 `search_results` 时**不要**再调 —— 直接复用 `segment_load_edited_definition` 的 cache

## 输入

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `query` | str | 是 | 通常是 `user_summary`。短而具体的自然语言 |
| `lr_token` | str | 否 | 不传时按 `_lr_auth.resolve_lr_token` 顺序查找 |

## 输出

完整 payload 结构(被 `ResourceMiddleware` 缓存到 `state["resources"]["segment_search_metadata"]`)：

```jsonc
{
  "output_data": {
    "search_results": [
      {
        "id": "<asset_uuid>",
        "qualifiedName": "...",
        "name": "TABLE_NAME",
        "description": "...",
        "assetType": "TABLE | VIEW | SEGMENT",
        "score": 0.78,
        "_source_type": "dataset | cleanroom | unknown",
        "_source_name": "<dataset 名 或 cleanroom 名 或 null>",
        "schema": [
          {
            "name": "COL_NAME",
            "dataType": "STRING|INTEGER|DATE|NUMERIC|BOOLEAN",
            "description": "...",
            "examples": ["..."]
          }
        ],
        "version": "..."           // 可选
      }
    ]
  },
  "source_warning": "..."          // 可选，dataset+cleanroom 混合时出现
}
```

Planner 看到的**只是 compact 消息 + hint**(payload > 2000 字符基本必触发缓存)。后续工具用 `_resource_ref` 引用。

## 工具调用规范

```
segment_search_metadata(query="<user_summary>")
```

- `query` 一次只放**一个核心概念**；不要把多个 facet 拼一起
- 一次 search 不够时**并行**多次：planner 把意图拆成 2-4 个 query，依次调

## 内部行为(给排查问题的工程师看)

1. **vector-search-v2** 调用 catalog，传入 `query`, `lrOrgId=01G533NFREWBBBVZ5H56GCWK23`(`SEMANTIC_SEARCH_LR_ORG_ID`), `orgID=01JXHQHD1K4WRHAR1ZBZ5D1Q6Z`(`SEMANTIC_SEARCH_ORG_ID`)，`neighborCount=50`(默认)
2. 按 `vectorID` 拆出 `assetID`/`COLUMN`/`COLUMN_VALUE` 标签
3. 计算**合成分** `composite = 1.0*table + 0.3*column + 0.2*column_value + 1.0*segment + 1.0*view`(`_compute_composite_scores`)
4. 过 BUILD_SEGMENTS 权限(`_asset_allowed_for_segment_building`) + asset-type 过滤(只留 TABLE/VIEW/presegmented SEGMENT)
5. 删隐藏列 / 敏感列
6. 排序并取 top `MAX_RESULTS_FOR_LLM=10`
7. 列内 examples 按"得分高列保留 3 个，单表总预算 20 个"裁剪(`_cap_examples_in_schema`)
8. 自动加 `_source_type` / `_source_name`(从 `properties.datasetMetadata` / `cleanRoomMetadata` 推)
9. 检测 dataset / cleanroom 混合 → 写 `source_warning`

## 决策树

```
拿到 user_summary
├── 用户明确说 "use cleanroom X" / "from dataset Y" ?
│   ├── 是 → query 里包含该数据源类型词
│   └── 否 ↓
├── 第一次 search → 用 user_summary 直接调
├── 结果 empty 或 top_score < 0.3 ?
│   ├── empty → 进 failure-modes #3
│   ├── 低分但非空 → 列 top 3 给用户确认 (failure-modes #4)
│   └── 否 ↓
├── source_warning 存在 (dataset+cleanroom 混合) ?
│   ├── 是 → 走 dual-options 或让用户选一个源
│   └── 否 → 继续到 segment_generate_rules_constrained
```

## 示例

### 示例 1 —— 典型搜索

```
segment_search_metadata(query="在 2026-02-13 至 2026-05-13 之间购买过 health/wellness/nutrition 类目商品的客户")
```

返回(节选)：

```jsonc
{
  "output_data": {
    "search_results": [
      {
        "id": "01J5RMXBT8GZYPCFK4AVRPDB29",
        "name": "MSB_DEV_CONNECT_TEST_02",
        "score": 0.78,
        "_source_type": "dataset",
        "schema": [
          {"name": "RAMP_ID", "dataType": "STRING"},
          {"name": "PROD_CAT", "dataType": "STRING", "examples": ["health", "wellness", "snack"]},
          {"name": "PURCHASE_DATE", "dataType": "DATE"}
        ]
      }
    ]
  }
}
```

下游：`segment_generate_rules_constrained(user_summary="...", search_results_resource_ref="segment_search_metadata")`。

### 示例 2 —— 混合源警告

返回带 `source_warning`：

```jsonc
{
  "output_data": { "search_results": [...] },
  "source_warning": "WARNING: Results contain BOTH dataset and cleanroom tables. These CANNOT be mixed in the same segment. Select tables from only ONE source type."
}
```

planner 行为：

1. 在响应里数：`dataset_tables = [r for r in sr if r._source_type=='dataset']`(给用户报数量与名字)
2. 问用户："找到 dataset 表(A, B)和 cleanroom 表(C)。同一 segment 不能混源。你想用 dataset 还是 cleanroom?"
3. 用户选 dataset → 调 `segment_search_metadata(query="<原 query>，限定 dataset")` 或在 user_summary 里加 "(只用 dataset 表)"

### 示例 3 —— 编辑回写后**不要**重新 search

```
user: [EDITED_DEFINITION_BEGIN]{"include":...}[EDITED_DEFINITION_END] 再加上 gender=female
planner:
  segment_load_edited_definition(definition=<解析后>)
  segment_generate_rules_constrained(
    user_summary="add gender=female to the edited definition",
    search_results_resource_ref="segment_load_edited_definition",   # ← 关键: 不是 segment_search_metadata
    base_sql_resource_ref="segment_load_edited_definition"
  )
```

## 约束

- **不许**自己组装 mock `search_results` —— 必须走真实 catalog
- **不许**把 `search_results` 直接以 list 形式塞进下游工具的 args(payload 大且违反 middleware 约定)；用 `*_resource_ref`
- 一次 query 不要**拼接**多个面（多 facet 拼接是反模式）；多面 → 多次 search
- 关键 env：
  - `SEMANTIC_SEARCH_API_URL`(默认 dev URL —— 生产部署需改)
  - `SEMANTIC_SEARCH_NEIGHBOR_COUNT=50`
  - `SEMANTIC_SEARCH_SCORE_THRESHOLD=0.3`
  - `SEMANTIC_SEARCH_MAX_RESULTS=10`

## 失败模式

参考 [../../shared/failure-modes.md](../../shared/failure-modes.md) 的 #1, #3, #4, #5。

## 相关代码

- 实现：`tools/segment_search_metadata.py`
- 行为对齐 Catalog 端 `CatalogServiceImpl.intelligentSearchAndProcess`（Java）
- 鉴权：`tools/_lr_auth.py`
- 写出 resource key：`segment_search_metadata`
