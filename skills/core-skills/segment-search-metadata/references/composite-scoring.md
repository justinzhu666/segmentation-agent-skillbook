# Reference: composite scoring 内部

`segment_search_metadata` 在 catalog vector-search-v2 之上做的二次评分与裁剪逻辑详解。供排查"为何某张表排第几"或"为何 score 这么低"时查阅。完整代码：`tools/segment_search_metadata.py`。

## 评分管线

```
vector-search-v2 返回 rankings: List[{vectorID, score, matchedType}]
       │
       ▼
_compute_composite_scores(rankings)  per-asset 合成分
       │
       ▼
_filter_rankings_by_score(rankings, SCORE_THRESHOLD=0.3)  剔除低分行
       │
       ▼
_asset_order_from_rankings(...)  按合成分降序 + 首次出现优先
       │
       ▼
_asset_allowed_for_segment_building(asset, org_id)  权限过滤
       │
       ▼
top MAX_RESULTS_FOR_LLM=10
       │
       ▼
processSchemaFields: 用列得分(COLUMN/COLUMN_VALUE)做 schema 裁剪
       │
       ▼
_cap_examples_in_schema: examples 数限制
       │
       ▼
返回 slim search_results
```

## 合成分公式(`_compute_composite_scores`)

```
composite[asset_id] =
    W_TABLE       * max(TABLE 类 score)        # W_TABLE = 1.0
  + W_COLUMN      * topKAvg(COLUMN 类, k=3)    # W_COLUMN = 0.3
  + W_COLUMN_VALUE* topKAvg(COLUMN_VALUE, k=3) # W_COLUMN_VALUE = 0.2
  + 1.0 * max(SEGMENT 类 score)
  + 1.0 * max(VIEW 类 score)
```

`topKAvg(scores, k)` = 取前 k 个降序得分的平均(`_top_k_average`)。

含义：

- 一张表如果**整表语义**匹配 → TABLE 分占大头
- 表内有多个**列名**匹配 → 通过 COLUMN top-3 平均加分
- 列内有多个**列值**匹配(如 `electronics` 在 PROD_CAT 中出现) → 通过 COLUMN_VALUE top-3 平均加分
- SEGMENT 类型(presegmented)或 VIEW 类型 → 直接以 max 计 1.0 倍

## 排序细则(`_asset_order_from_rankings`)

按 `(- composite_score, first_seen_index)` 升序排：

- 合成分高的优先
- 同分时按**vector-search 返回的原始顺序**(first-seen index)优先

## 权限过滤(`_asset_allowed_for_segment_building`)

资产被保留必须满足：

- **TABLE / VIEW**：`permissions` 中存在 `operation=BUILD_SEGMENTS, status=ACTIVE, granteeOrgID=org_id`
- **SEGMENT**：必须 `isPresegmented == true`(否则 segment 不能再被建段引用)

不符合 → 丢弃。

## Schema 裁剪(`processSchemaFields`)

如果某张表的 rankings 含**列级匹配**(COLUMN 或 COLUMN_VALUE)：

- 只保留命中过的列 + RAMP_ID + 关键列(hidden/sensitive 仍然剔除)
- 没命中过任何列 → 保留全部 schema(用户可能就是要全表)

## examples 裁剪(`_cap_examples_in_schema`)

每列的 `examples` 数控制：

| 场景 | 保留 examples 数 |
|------|----------------|
| 列有 COLUMN_VALUE 命中(`column_score >= 0.5`) | `SCORED_COL_EXAMPLES = 3` |
| 列无命中 | `MAX_EXAMPLES_PER_COLUMN = 10`(legacy fallback) |
| 同表总 examples 上限 | `TABLE_EXAMPLES_BUDGET = 20` |

目的：控制 payload 大小，避免一张表带 200 个示例值塞爆 LLM context。

## 隐藏 / 敏感列剔除

调用前删除 catalog 标记 `hidden=true` 或 `sensitive=true` 的列。这是 Java 端 `processAssetsWithRankings` 的对齐行为。

## 输出 envelope

```jsonc
{
  "output_data": {
    "search_results": [<slim asset>, ...],
    "ddl_schemas": [],          // 预留, 当前未填
    "total_results": <int>
  }
}
```

加 `source_warning` 时：

```jsonc
{
  "output_data": {...},
  "source_warning": "WARNING: Results contain BOTH dataset and cleanroom tables..."
}
```

## 调试技巧

| 问题 | 排查 |
|------|------|
| 某张明显相关的表排第 5+ | 看 `composite_scores`，找 TABLE/COLUMN/COLUMN_VALUE 分别贡献多少 |
| 列 examples 缺 | 看 `_cap_examples_in_schema` 是否把 `MAX_EXAMPLES_PER_COLUMN` 触发 |
| 一张表 schema 字段奇少 | 看 `processSchemaFields` —— 可能因为 column_score 命中导致只保留命中列 |
| `source_warning` 没出 | 检查 catalog 元数据里 `properties.datasetMetadata` / `cleanRoomMetadata` 是否真填了 |
| score 全部 = 0 | vector-search-v2 没返回得分 —— 走 fallback 取 top 5 |

## 调参 env(运行时可改)

| env | 默认 | 作用 |
|-----|-----|------|
| `SEMANTIC_SEARCH_API_URL` | `https://catalog-api-internal-dmz.dev.liveramp.net/v3/assets/actions/vector-search-v2` | API endpoint |
| `SEMANTIC_SEARCH_NEIGHBOR_COUNT` | 50 | vector top-k |
| `SEMANTIC_SEARCH_SCORE_THRESHOLD` | 0.3 | 低分剔除阈值 |
| `SEMANTIC_SEARCH_MAX_RESULTS` | 10 | 给 LLM 的最大资产数 |

生产部署务必 review 这些常量(特别是 SEMANTIC_SEARCH_API_URL 默认是 dev)。

## 相关代码

- `tools/segment_search_metadata.py`(全部逻辑在此)
- Java 对齐：`CatalogServiceImpl.intelligentSearchAndProcess` / `computeCompositeScores` / `processAssetsWithRankings`
