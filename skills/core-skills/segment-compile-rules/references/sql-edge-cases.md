# Reference: SQL → tree 边界

`sql_to_binary_tree` 在 `tools/sql_to_tree.py` 中。本文档列已知 corner cases 与对应处理。SKILL.md 仅保留主线。

## 1. 顶层 EXCEPT —— 支持

```sql
(SELECT ... UNION SELECT ...) EXCEPT SELECT ...
```

输出：

```jsonc
{ "include": <UNION 部分>, "exclude": <最后 SELECT 部分> }
```

无 `not_supported_reasons`。

## 2. 嵌套 EXCEPT —— 部分支持但加 reason

```sql
(SELECT ... EXCEPT SELECT ...) INTERSECT SELECT ...
```

`_parse_sql_to_tree(is_top_level=False)` 时若遇到 EXCEPT → 写 `not_supported_reasons.append("EXCEPT_NOT_AT_TOP_LEVEL")`，仍尽力转成 tree，但 USB facade 通常会拒。

Planner 必须检查 `not_supported_reasons`，让用户决定重生成。

## 3. 多个 EXCEPT —— 取第一个为切分点

```sql
SELECT ... EXCEPT SELECT ... EXCEPT SELECT ...
```

`_parse_sql_to_tree` 从左到右扫第一个 ` except ` 作切分点 → 左侧成 include，右侧成 exclude。再含 EXCEPT 时第二个 EXCEPT 会被吸进右半的 `_parse_left_to_right`，再次触发 `EXCEPT_NOT_AT_TOP_LEVEL`。

引擎本身只允许 1 个 EXCEPT，所以正常生成器不会输出 —— 这里只是 defense in depth。

## 4. UNION 与 INTERSECT 优先级 —— 从左到右

`_parse_left_to_right` 不区分 UNION/INTERSECT 优先级，按出现顺序串成左偏二叉树：

```sql
A UNION B INTERSECT C  →  ((A UNION B) INTERSECT C)
```

这与遗留引擎语义可能**不一致** —— prompt 已强制生成器**用括号显式分组**，所以正常 SQL 不会有歧义。

如果用户手写 SQL 没加括号 → 解析结果与用户意图可能不符，但**仍是合法 tree**，不报错。

## 5. 单条 WHERE 含 AND / OR 混合

```sql
WHERE A=1 AND (B=2 OR C=3)
```

`_parse_where_clause` 把括号内当作整体：

- `filters` 中产生 `[{"field":"A","logic":"and"}, <整体 (B=2 OR C=3) 作为单条 filter, 但实际 _parse_single_condition 拿不到>]`
- 当前实现对带括号的 OR 子句**不展开嵌套**(只识别同级 AND/OR)
- 实践中遗留引擎建议把这种情况拆成多个 SELECT 用 UNION/INTERSECT，**不要**在单 WHERE 内 OR

→ Planner 若看到 generate 输出含单 WHERE 内 OR + 嵌套括号 → suggested_fix 应建议拆 SELECT。

## 6. BETWEEN 与同名歧义

```sql
WHERE PURCHASE_DATE BETWEEN '2025-01-01' AND '2025-12-31' AND PROD_CAT='health'
```

`_parse_where_clause` 用启发式：当条件含 `BETWEEN` 且 `AND` 数 < `BETWEEN` 数 + 1 时，**当前 AND 是 BETWEEN 的一部分**(不是新条件)。这是 hard-coded 的 hack，复杂叠用时可能误判。

测试覆盖：`test_filter_logic.py`(用户已在 git status 中有此文件)。

## 7. IN / NOT IN 列表项

```sql
WHERE PROD_CAT IN ('health', 'wellness', 'fitness')
```

`_parse_single_condition` 用正则匹配 `IN (...)`，按逗号 split，每项用 `_parse_value` 解(支持引号字符串 / 整数 / 浮点)。

边界：

- 含逗号的字符串值 `'a, b'` —— 正则不识别(会拆错)。生产 SQL 罕见
- 大小写不敏感的 IN(MySQL 风格 `IN BINARY ...`)—— **不支持**

## 8. LIKE 通配符 → contains

```sql
WHERE PRODUCT_NAME LIKE '%shampoo%'
```

→ `{"operator":"contains", "value": "shampoo"}`(去掉所有 `%`)

只支持双侧通配的 LIKE。单侧通配(`'shampoo%'` 前缀 / `'%shampoo'` 后缀)当前都被 normalize 成 contains —— **有信息损失**，但 USB 当前不区分。

## 9. NULL 处理

```sql
WHERE X IS NULL          →  {"operator":"isNotSet"}
WHERE X IS NOT NULL      →  {"operator":"isSet"}
```

注意语义反转 —— NULL 在 USB 语义是"没值"，对应 `isNotSet`(不是 isSet)。

## 10. HAVING 子句

```sql
SELECT RAMP_ID FROM ... WHERE A=1 HAVING B=2
```

虽然遗留引擎禁聚合(没有 HAVING 的合法使用场景)，`sql_to_binary_tree` 仍会解析 HAVING(`_convert_sql_to_segmentation` 单独提取 HAVING 子句)并把条件 append 到 WHERE filters 后(都用 `logic=and`)。

这是**遗留兼容**：万一 generator 写了 HAVING(本身违反 engine_compliance), 解析层不报错而是把它当 WHERE 续接。`engine_compliance` 评分会先把这种 SQL 否决，所以正常情况下走不到这里。

## 11. 无 WHERE 的 leaf

```sql
SELECT RAMP_ID FROM `T1.TABLE.MY_TBL`
```

→ `filters = {"field": "All members in the table", "operator": "isSet", "type": "entire_table_column"}`

代表"整表所有用户"。UI 上应渲染成特殊 chip(见 [../../msb-visualization/SKILL.md](../../msb-visualization/SKILL.md))。

## 12. `audienceId` 解析

```sql
FROM `01J5...UUID.TABLE.MY_TBL`     → audienceId="01J5...UUID", audienceType="TABLE", audienceName="MY_TBL"
FROM MY_TBL                          → audienceId="MY_TBL", audienceType="TABLE", audienceName="MY_TBL"
```

裸表名(无 UUID 前缀)→ audienceId 退化为表名本身。这种 SQL **不能** persist 到 USB(facade 会拒)，但 compile 不报错。

→ Planner 应在调 compile 前确保 generator 输出了限定 id；如果没有 → 多半是 search_results 没拿到正确 catalog assets。

## 13. `column_type_map` 不覆盖时

`_infer_type_from_value` 兜底推断：

| value | 推断类型 |
|-------|--------|
| `int` | `integer` |
| `float` | `numeric` |
| 匹配 `YYYY-MM-DD` 正则 | `date` |
| 其它 | `string` |

如果 catalog schema 中明明是 `NUMERIC` 但 value 是字符串 `"100"` —— 当前推为 `string`，USB 端可能拒绝。**强烈推荐**调用时让 `column_type_map` 自动构造(默认行为)，不要手传不完整的 map。

## 14. `binary_tree_to_sql`(反向)

`segment_load_edited_definition` 用 `binary_tree_to_sql(definition)` 把 tree 转回 SQL 当 base。

边界：

- 复杂嵌套深 → 输出 SQL 嵌套很深，但仍合法
- `filters` 含 `between` → 反向输出 `BETWEEN X AND Y`
- `filters` 含 `contains` → 反向输出 `LIKE '%X%'`(双侧通配)
- 空 filters(`{"field":"All members in the table"...}`)→ 反向输出 `SELECT RAMP_ID FROM <table>` 无 WHERE

非完美的 round-trip：`SQL → tree → SQL` 后 SQL 字符串可能不一致(但语义等价)。这就是为什么 `payload.sql` 字段被标注为"反向反演的"。

## 测试覆盖参考

git status 显示用户已添加：

- `test_compile_rules_column_types.py` —— column_type_map 推断
- `test_filter_logic.py` —— WHERE 子句解析
- `test_sql_to_tree_uuid.py` —— audienceId 解析

补 evals 时建议覆盖：

- 嵌套 EXCEPT 报 `not_supported_reasons`
- IN 多值
- LIKE 双侧通配
- 无 WHERE 整表
- 跨表 INTERSECT/UNION

## 相关代码

- `tools/sql_to_tree.py`(主体)
- `tools/segment_compile_rules.py`(入口 + maps 构造)
- 已有 unit test：`tests/unit/test_sql_to_tree_uuid.py`、`test_compile_rules_column_types.py`、`test_filter_logic.py`
