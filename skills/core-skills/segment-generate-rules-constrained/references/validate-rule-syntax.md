# Reference: validate-rule-syntax(内部子工具)

`segment_validate_rule_syntax` 是 `segment_generate_rules_constrained` 内部的**校验子工具** —— 由 `rule_evaluation.evaluate_candidates` 在打分前调，把语法/schema 不合法的候选过滤掉。Planner **不直接调**(除非用户给了一段手写 SQL 想先验证)。

本文档说明它的工作模式与错误码，方便：

- 排查 "为何 candidate 全被剔除 / `valid_count == 0`"
- 调试用户手写 SQL 失败原因
- 改 `schema_rendering.py` 时确认与 DuckDB mock 表一致

## 输入 / 输出

| 参数 | 类型 | 必填 |
|------|------|------|
| `candidate_sqls` | List[str] | 是 |
| `search_results` | Optional[List[Dict]] | 否 |

输出：

```jsonc
{
  "validation_mode": "full (table+column)" | "parser-only",
  "results": [
    {"index": 1, "sql_preview": "<前 120 字符>", "valid": true|false, "error": "...", "error_type": "..."}
  ],
  "valid_count": 2, "total": 3
}
```

## 内部行为

```
对每条 sql:
  conn = duckdb.connect(":memory:")
  search_results 非空:
    _register_mock_tables: render_ddl_per_table(sr, dialect="duckdb"), 反引号→双引号
    conn.execute("EXPLAIN " + sql.replace("`", '"'))
    任意 Exception → invalid
  search_results 为空 (parser-only fallback):
    ParserException 才算 invalid
    CatalogException/BinderException 在此模式下被忽略
```

DDL 渲染走 `schema_rendering.render_ddl_per_table(dialect="duckdb")` —— 与生成器 / 评分器使用的 BQ-dialect 同源(只是类型映射不同)。

## 错误类型解读

| `error_type` | 含义 | 修复方向 |
|-------------|-----|---------|
| `ParserException` | SQL 语法本身错(关键字、括号、分号) | 让生成器重写 |
| `CatalogException` | FROM 的表在 DuckDB 中找不到 → catalog 没这张表 | 让用户澄清表名 / 重新 search_metadata |
| `BinderException` | 列引用不在 schema 中(大小写也算) | 让生成器看完整 schema 后重写 |
| `Invalid Input` | DuckDB 不支持的字段类型(罕见) | 检查 `_DUCKDB_TYPES` 映射 |

## 决策树(调试时用)

```
拿到 validate 返回
├── valid_count == total → 所有候选通过, 进 score_candidates
├── 0 < valid_count < total → 取 valid, 把 invalid 报给上层
└── valid_count == 0 → evaluate_candidates 提前返回 best_sql="", passes_threshold=false
```

## 何时 planner 直接调

仅在用户给了**一段手写 SQL** 想先验证不持久化：

```
segment_validate_rule_syntax(
  candidate_sqls=["SELECT RAMP_ID FROM `01J...UUID.TABLE.A` WHERE PROD_CAT='health'"],
  search_results_resource_ref="segment_search_metadata"
)
```

通常 planner 跳过这一步，直接 `segment_compile_rules` —— compile 内部仍依赖 search_results 构造 maps，schema 不对会在 leaf 解析时显式报错。

## 关键约束

- **不许**修改 DDL 渲染逻辑而不同步 `schema_rendering.py` —— 见 [../../../shared/ddl-and-tree-conventions.md](../../../shared/ddl-and-tree-conventions.md) §6
- **不许**在 parser-only 模式下当 valid_count > 0 就放行去 facade —— parser 不查表/列
- mock 表是内存级 —— 不会留 schema 到下次调用；每次重建

## 失败模式

参考 [../../../shared/failure-modes.md](../../../shared/failure-modes.md) #7。

## 相关代码

- `tools/segment_validate_rule_syntax.py`
- `schema_rendering.render_ddl_per_table(dialect="duckdb")`
- 调用方：`rule_evaluation.evaluate_candidates`
