# DDL & Binary Tree Conventions

本文件记录 `segmentation_agent` 内部各阶段共用的**单一事实源**：

- Qualified table id 形状
- DDL 渲染规则(BigQuery vs DuckDB)
- Binary tree(`SegmentDefinition`)节点结构
- `isGroup` 语义

所有生成 / 校验 / 转换的代码都引用 `core/agents/segmentation_agent/schema_rendering.py` 与 `tools/sql_to_tree.py`。**禁止**在工具内部重新实现等价逻辑 —— 任何 drift 都会导致生成的 SQL 与校验 mock 表对不上。

## 1. Qualified Table ID

```
{asset_uuid}.TABLE.{ASSET_NAME_WITH_UNDERSCORES}
```

- `asset_uuid` 来自 catalog 资产的 `id` 字段
- `ASSET_NAME` 取 `name`，空格替换为 `_`
- 在 SQL 中用反引号 `` ` `` 包裹整个 id
- **必须在所有阶段(生成 prompt / 校验 mock / 评分 prompt / 持久化)保持字节级一致**

源代码：`schema_rendering.qualified_table_id`。

示例：

```
`01J5RMXBT8GZYPCFK4AVRPDB29.TABLE.MSB_DEV_CONNECT_TEST_02`
```

## 2. DDL 渲染

入口：`schema_rendering.render_ddl(search_results, dialect="bq"|"duckdb")`，`render_ddl_per_table()`(返回 list)。

### 通用规则

- 每个有 `id` 的资产渲染为一段 `CREATE TABLE` 块
- 表的**第一列**永远是 `RAMP_ID <STRING|VARCHAR> NOT NULL`(遗留引擎约定：每个 leaf SELECT 必须返回 RAMP_ID)
- 其它列直接取 `schema[].name` + `schema[].dataType`，按 dialect 映射类型
- 没有 `id` 的资产**跳过**(无法构造合法 table id)
- 块之间用空行分隔，返回字符串不带尾分号

### 类型映射

| catalog 原始 | BigQuery (`bq`) | DuckDB (`duckdb`) |
|------------|----------------|-------------------|
| STRING / TEXT / VARCHAR | STRING | VARCHAR |
| INT / INTEGER | INT64 | INTEGER |
| BIGINT / INT64 | INT64 | BIGINT |
| FLOAT / DOUBLE / FLOAT64 | FLOAT64 | DOUBLE |
| NUMERIC / DECIMAL | NUMERIC | DOUBLE |
| BOOLEAN / BOOL | BOOL | BOOLEAN |
| DATE | DATE | DATE |
| TIMESTAMP / DATETIME | TIMESTAMP | TIMESTAMP |
| 未知 | STRING | VARCHAR |

### Dialect 用途

- **BQ**：`segment_generate_rules_constrained` 与 `rule_evaluation.score_candidates` 的 LLM prompt 里的 DDL 块。生成器与评分器**必须看到同一字节串**。
- **DuckDB**：`segment_validate_rule_syntax` 在内存中创建 mock 表用，做表 / 列引用校验。在塞进 DuckDB 前把反引号 `` ` `` 改写为双引号 `"`。

### Field Semantics 块

`schema_rendering.render_semantics(search_results)` 额外渲染列的 description / examples(BQ 与 DuckDB 通用)。

- 描述为空且 examples 为空的字段**跳过**
- 输出形如：

```
## Field Semantics

`01J...UUID.TABLE.MY_TABLE` — 表描述

  - PROD_CATEGORY: 商品大类 | examples: ["beverage", "snack"]
  - PRICE: 单价 | examples: [3.5, 12.0]
```

## 3. Binary Tree(`SegmentDefinition`)

入口：`tools/sql_to_tree.py` 的 `sql_to_binary_tree(sql, column_type_map, table_uuid_map)`。

### 顶层结构

```jsonc
{
  "segment_definition": {
    "include": <Node | null>,
    "exclude": <Node | null>
  },
  "not_supported_reasons": ["EXCEPT_NOT_AT_TOP_LEVEL", ...]
}
```

- `include`：必须存在(不能两边都为 null)
- `exclude`：可选 —— 当原始 SQL 含**顶层** `EXCEPT` 时填充

### 节点形状

**SegmentLogic**(组合节点)：

```jsonc
{
  "type": "SegmentLogic",
  "logic": "and" | "or",      // UNION→or, INTERSECT→and
  "left":  <Node>,
  "right": <Node>,
  "isGroup": <bool>            // 见 §4
}
```

**Segmentation**(leaf 节点 —— 单个表上的一组过滤)：

```jsonc
{
  "type": "Segmentation",
  "audienceId": "<asset_uuid>",     // FROM 的第一段
  "audienceType": "TABLE",          // 第二段
  "audienceName": "<TABLE_NAME>",   // 第三段
  "filters": <Filter | Filter[]> | { "field": "All members in the table", "operator": "isSet", "type": "entire_table_column" }
}
```

**Filter** (单个 WHERE/HAVING 条件)：

```jsonc
{
  "field": "<column_name>",
  "operator": "equals|notEquals|greaterThan|greaterThanOrEqual|lessThan|lessThanOrEqual|between|in|notIn|contains|notContains|isSet|isNotSet",
  "value":   <scalar | array | {"start":..., "end":...} | null>,
  "type":    "string|integer|numeric|date",
  "logic":   "and|or"            // 仅多条件时
}
```

### Operator 映射(`sql_to_tree._parse_single_condition`)

| SQL | operator | 备注 |
|-----|---------|-----|
| `x = v` | equals | string 等值用 `IN` 单元素更稳；保持兼容 |
| `x != v`, `x <> v` | notEquals | |
| `x > v` | greaterThan | string 类型时禁止(见下) |
| `x >= v` | greaterThanOrEqual | 同上 |
| `x < v` | lessThan | 同上 |
| `x <= v` | lessThanOrEqual | 同上 |
| `x BETWEEN a AND b` | between | value = `{start, end}` |
| `x IS NULL` | isNotSet | 反语义：NULL → 没值 → isNotSet |
| `x IS NOT NULL` | isSet | |
| `x LIKE 'a%'` | contains | 自动去掉 `%` |
| `x NOT LIKE '...'` | notContains | |
| `x IN (a,b)` | in | value 是数组 |
| `x NOT IN (a,b)` | notIn | |

`type` 由 `_infer_type_from_value` 推断，或由 `column_type_map` 强制覆盖。

### `column_type_map` 与 `table_uuid_map`

`segment_compile_rules` 内部从 `state["resources"]["segment_search_metadata"]` 自动构造：

- `table_uuid_map = {tableName: assetUUID}`：FROM 之前剥离 `` ` `` 后查得
- `column_type_map = {col, COL, table:col, uuid.TABLE.TABLE:COL: TYPE}`：覆盖多种大小写 / 限定名变体

planner **不需要**显式传这两个 map —— 仅当需要覆盖时(几乎不需要)才传。

## 4. `isGroup` 语义

`isGroup` 由 `_update_is_group(node, parent_logic)` 递归计算：

- 当前节点 logic 与父节点 logic 不同 → `isGroup = True`(表示这是一个"嵌套子组"，UI 渲染时加括号)
- 相同 logic 链 → `isGroup = False`(扁平展开)
- 根节点(无 parent_logic)永远 `isGroup = False`

`isGroup` 仅在"扁平 / 并列层"为 true（即同层多个 `Segmentation` 节点的容器层）。

## 5. `not_supported_reasons`

`sql_to_binary_tree` 把无法干净转换的语义记到 `result["not_supported_reasons"]`，常见值：

| 原因 | 触发条件 | 后果 |
|------|---------|------|
| `EXCEPT_NOT_AT_TOP_LEVEL` | EXCEPT 嵌套在括号内或不是最末 | 生成阶段就该被 evaluator 否决；仍漏掉时 USB 会报错 |

`segment_compile_rules` 把这个列表回传给 planner —— 如果 `not_supported_reasons` 非空，planner 应**先**把这些原因告诉用户，再问要不要修改 SQL/regenerate。

## 6. 端到端字节一致性原则

DDL 与 qualified table id 在以下 4 个位置出现，**必须完全一致**：

1. `segment_generate_rules_constrained` 给 LLM 的生成 prompt(`render_ddl(sr, dialect="bq")`)
2. `rule_evaluation.score_candidates` 给 LLM 的评分 prompt(同上的字符串，**直接复用**，不重新渲染)
3. `segment_validate_rule_syntax` 在 DuckDB 注册的 mock 表 DDL(`render_ddl_per_table(sr, dialect="duckdb")`，反引号→双引号)
4. 生成 SQL 实际跑到的 BigQuery / 遗留引擎(production)

任何一处不一致都会触发"生成 SQL 跑不通" / "评分对不上 schema" 这类难排查的 bug —— 改任何 DDL 渲染逻辑时务必跑 `core/tests/unit/test_prompts.py` 与 segmentation_agent 自带单测。
