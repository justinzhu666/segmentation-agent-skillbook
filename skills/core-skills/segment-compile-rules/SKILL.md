---
name: segment-compile-rules
description: "把通过 evaluation.best_sql 编译成 USB 可识别的 binary tree (SegmentDefinition.include / exclude)。从 cached segment_search_metadata 自动构造 table_uuid_map + column_type_map。Prerequisite: 已有 best_sql。Triggers: 'generate 返回 passes_threshold=true 后', '用户直接给定 SQL'。"
user-invocable: false
disable-model-invocation: false
---

# segment-compile-rules

## 目标

把一段**遗留引擎合法**的 SQL 字符串转换为 USB 前端可渲染、facade 可消费的 binary tree(`SegmentDefinition = { include, exclude }`)。

> "It is necessary to convert the sql to a binary tree format recognizable by UI/usb"

## 触发条件

- `segment_generate_rules_constrained` 返回 `passes_threshold=true` 后，用其 `evaluation.best_sql`
- 用户直接粘贴一段已经验证过的 SQL
- 编辑回写后 `segment_load_edited_definition` 已经把 `segment_compile_rules` 缓存的 payload 覆盖过 —— 此时**不要再调** compile_rules；直接进 count/persist

## 输入

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `sql` | str | 是 | best_sql 字符串(支持 UNION / INTERSECT / 顶层 EXCEPT，符合遗留引擎约束) |
| `resources` | `InjectedState("resources")` | 自动 | 由 middleware 注入，用来构造 maps |
| `column_type_map` | Optional[Dict[str,str]] | 否 | 通常不传 —— 自动从 cached schema 构造 |
| `table_uuid_map` | Optional[Dict[str,str]] | 否 | 同上 |

`column_type_map` 内部还会覆盖到 `cname / cname.upper / cname.lower / table:cname / uuid.TABLE.TABLE:COL` 多种 key 形态(`_build_column_type_map`)。

## 输出

```jsonc
{
  "success": true,
  "segment_definition": {
    "include": <Node>,
    "exclude": <Node | null>
  },
  "not_supported_reasons": []
}
```

Payload 通常较大(整棵树) → 被 `ResourceMiddleware` 缓存到 `state["resources"]["segment_compile_rules"]`。

下游(`segment_count`, `segment_preview`, `segment_persist`, `segment_persist_test_control`)用 `segment_definition_resource_ref="segment_compile_rules"` 取它。

## 工具调用规范

```
segment_compile_rules(sql="<best_sql>")
```

- **不要**显式传 `resources` —— middleware 注入
- 几乎**不要**显式传 `column_type_map` / `table_uuid_map` —— 让工具自构造
- 仅当用户用了 cached schema **之外**的表(罕见)，才传 maps 兜底

## 内部行为

(参见 `tools/sql_to_tree.py` 与 `tools/segment_compile_rules.py`)

1. 从 `state["resources"]["segment_search_metadata"]` 抽 schema → 构造 `{tableName: assetUUID}` 和 `{lookupKey: TYPE}` maps
2. `sql_to_binary_tree(sql, ...)`：
   - `_normalize_sql`(归一空格、去反引号、去末尾分号)
   - `_parse_sql_to_tree`：顶层 EXCEPT 切左右，递归 `_parse_left_to_right`(UNION/INTERSECT)
   - leaf(`(SELECT ... FROM ... WHERE ...)`)交给 `_convert_sql_to_segmentation`，从 FROM 中拆 `{uuid}.{TABLE}.{name}`，从 WHERE / HAVING 拆条件 → operator + value + type
   - 递归回组成 `SegmentLogic`(`UNION→or`, `INTERSECT→and`)
3. `_update_is_group(root, parent_logic=None)`：当前 logic ≠ 父 logic 时打 `isGroup=true`
4. 如检测到 EXCEPT 嵌在括号内 → 写 `not_supported_reasons.append("EXCEPT_NOT_AT_TOP_LEVEL")` 但仍尽力转换

## 决策树

```
拿到 sql
├── sql == empty → return success=false
├── sql 通过 sql_to_binary_tree
│   ├── not_supported_reasons 非空 ?
│   │   ├── 是 → return success=true 但带 reasons —— planner 必须告诉用户
│   │   └── 否 → 正常 path
│   └── 解析出错(异常) → return success=false, error=<str>
└── 下游照常用 segment_definition_resource_ref="segment_compile_rules"
```

## 示例

### 示例 1 —— 单表两条件

输入 SQL:

```sql
SELECT RAMP_ID FROM `01J...UUID.TABLE.MY_TBL`
WHERE PROD_CAT='health' AND PURCHASE_DATE BETWEEN '2026-02-13' AND '2026-05-13'
```

输出 segment_definition:

```jsonc
{
  "include": {
    "type": "Segmentation",
    "audienceId": "01J...UUID",
    "audienceType": "TABLE",
    "audienceName": "MY_TBL",
    "filters": [
      {"field": "PROD_CAT", "operator": "equals", "value": "health", "type": "string", "logic": "and"},
      {"field": "PURCHASE_DATE", "operator": "between", "value": {"start": "2026-02-13", "end": "2026-05-13"}, "type": "date", "logic": "and"}
    ]
  },
  "exclude": null
}
```

### 示例 2 —— UNION + EXCEPT(顶层)

输入：

```sql
(SELECT RAMP_ID FROM `A.TABLE.T1` WHERE X='a' UNION SELECT RAMP_ID FROM `A.TABLE.T1` WHERE X='b')
EXCEPT
SELECT RAMP_ID FROM `A.TABLE.T1` WHERE Y='z'
```

输出：

```jsonc
{
  "include": {
    "type": "SegmentLogic", "logic": "or", "isGroup": false,
    "left":  {"type":"Segmentation", "audienceName":"T1", "filters":{"field":"X","operator":"equals","value":"a","type":"string","logic":"and"}},
    "right": {"type":"Segmentation", "audienceName":"T1", "filters":{"field":"X","operator":"equals","value":"b","type":"string","logic":"and"}}
  },
  "exclude": {
    "type":"Segmentation", "audienceName":"T1",
    "filters":{"field":"Y","operator":"equals","value":"z","type":"string","logic":"and"}
  }
}
```

### 示例 3 —— 嵌套 EXCEPT(不支持)

输入：

```sql
(SELECT RAMP_ID FROM `A.TABLE.T1` EXCEPT SELECT RAMP_ID FROM `A.TABLE.T1` WHERE Y='z')
INTERSECT
SELECT RAMP_ID FROM `A.TABLE.T1` WHERE X='a'
```

输出：

```jsonc
{
  "success": true,
  "segment_definition": { ... 解析后形状 ... },
  "not_supported_reasons": ["EXCEPT_NOT_AT_TOP_LEVEL"]
}
```

planner 必须告诉用户："SQL 中含嵌套 EXCEPT，遗留引擎不支持。重新生成不嵌套 EXCEPT 的版本？"

## Operator 速查

参考 [../../shared/ddl-and-tree-conventions.md](../../shared/ddl-and-tree-conventions.md) §3.

## 约束

- **必须**先有 best_sql；不能拿 `passes_threshold=false` 的 SQL 直接 compile
- **必须**使用限定表 id `{uuid}.TABLE.{NAME}`(在反引号内)；裸表名会让 leaf 无法解析出 `audienceId`
- `not_supported_reasons` 非空时**不**走 persist 直接发；先与用户沟通
- 类型推断兜底：当 `column_type_map` 找不到时用 `_infer_type_from_value` 推 —— 但**强烈推荐**让 search_metadata 拿全 schema 走自动构造

## 失败模式

参考 [../../shared/failure-modes.md](../../shared/failure-modes.md) #10。

## 相关代码

- 实现：`tools/segment_compile_rules.py`
- 解析器：`tools/sql_to_tree.py`(SQLNode, `_parse_sql_to_tree`, `_convert_sql_to_segmentation`, `_update_is_group`, `binary_tree_to_sql` 反向转换)
- Schema 提取：`tool_resource_payload.catalog_search_results_from_resources`
