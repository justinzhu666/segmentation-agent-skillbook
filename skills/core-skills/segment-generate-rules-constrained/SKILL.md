---
name: segment-generate-rules-constrained
description: "一次性产出 n 条候选 SQL → DuckDB 校验语法 → LLM 5 维评分 → 返回 best_sql。Prerequisite: segment_search_metadata 已写入 resource。Triggers: '需要把 user_summary 翻成 SQL', '编辑回写后增量 refine', '低分 retry'。"
user-invocable: false
disable-model-invocation: false
---

# segment-generate-rules-constrained

## 目标

把 `user_summary` + catalog `search_results` 翻译成**遗留引擎可执行**的 SQL，并给出可信度分数。**一次 tool call 内**完成"生成 → 校验 → 评分"全链路。

这是 `segmentation_agent` 工具链最复杂的一步 —— 历史上曾拆成独立的 generation 与 evaluation 工具；本仓合并为单一 sub-agent，以减少 planner 决策次数、提高稳定性：

> "Sql generation and Computation are fixed flows. They can be merged into one agent to reduce the number of decisions made by LLM tools and enhance stability."

## 触发条件

- planner 拿到 `segment_search_metadata` 的 hint 后第一次调用
- 上一次调用 `passes_threshold=false`，且 retry 预算未用完
- `segment_load_edited_definition` 之后用户给了新条件 → 用 `base_sql_resource_ref` 走增量 refine

**不要触发**的情况：

- 上一次返回 `status: max_retries_exceeded` —— 立即停手，走 fallback(见 [../../shared/failure-modes.md](../../shared/failure-modes.md) #9)
- 用户已直接给出 SQL —— 跳过此步直接 `segment_compile_rules`
- 用户在编辑回写后没有新条件 —— 跳过，直接 `segment_count` / `segment_persist`

## 输入

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `user_summary` | str | 是 | `segment_rewrite_input` 输出的纯文本 **原样转发**(planner 不许加 catalog 字段名) |
| `search_results_resource_ref` | str | 是 | 通常是 `"segment_search_metadata"`；编辑回写后是 `"segment_load_edited_definition"` |
| `base_sql_resource_ref` | str | 否 | 仅在编辑回写后传入 `"segment_load_edited_definition"`；告诉生成器"在已有 SQL 上 AND 增量" |

由 `ResourceMiddleware` 注入后，工具内部实际拿到：

```python
search_results: List[Dict[str, Any]]
base_sql: str  # 可选
```

## 输出

```jsonc
{
  "status": "ok" | "error" | "max_retries_exceeded",
  "candidate_sqls": ["...", "...", "..."],
  "tables_found": 5,
  "evaluation": {
    "best_sql": "<最高分 SQL>",
    "overall_score": 4.2,
    "passes_threshold": true,
    "threshold": 3.5,
    "evaluation_notes": "...",
    "suggested_fix": "",
    "candidate_scores": [
      {
        "index": 1, "sql": "...", "overall_score": 4.2,
        "semantic_coverage": 4.5, "semantic_faithfulness": 4.5,
        "logical_operator_accuracy": 4.0, "grouping_correctness": 4.0,
        "engine_compliance": 5.0,
        "evaluation_notes": "...", "suggested_fix": ""
      }
    ],
    "ranking_rationale": "...",
    "validation": {            // DuckDB 校验结果, 只列被采纳进评分的
      "validation_mode": "full (table+column)",
      "results": [...]
    }
  }
}
```

payload 通常 > 2000 字符 → 被 `ResourceMiddleware` 缓存到 `state["resources"]["segment_generate_rules_constrained"]`。

## 工具调用规范

**标准**(初次)：

```
segment_generate_rules_constrained(
  user_summary="<rewrite 输出>",
  search_results_resource_ref="segment_search_metadata"
)
```

**编辑回写后的增量 refine**：

```
segment_generate_rules_constrained(
  user_summary="<用户新条件描述>",
  search_results_resource_ref="segment_load_edited_definition",
  base_sql_resource_ref="segment_load_edited_definition"
)
```

**严禁**：

- 把 `search_results` 当 list 参数直传(违反 middleware 约定)
- 自己拼 `user_summary` 加 catalog 列名 / SQL 关键字(系统 prompt 的 "Faithful argument passing" 明令禁止)
- 在收到 `max_retries_exceeded` 后继续调

## 内部行为

(参见 `subagents/segment_generate_rules_constrained.py` + `rule_evaluation.py` + `tools/segment_validate_rule_syntax.py`)

```
拿到 user_summary + search_results
├── render_ddl(sr, dialect="bq")             # 字节级 1 次, 同时供生成+评分
├── render_semantics(sr)                     # 描述与示例
├── _generate_sql_candidates(n=3)            # 1 次 LLM 调用, n=3 候选
│   ├── system = SQL_GENERATION_SYSTEM_PROMPT + get_data_constraints_prompt()
│   ├── human  = "Current date | DDL | Semantics | user_request: <user_summary>"
│   └── temperature=0.5, n=3, dedupe(归一空格+大写)
├── evaluate_candidates(...)
│   ├── segment_validate_rule_syntax (DuckDB mock-tables 模式) 过滤掉语法/schema 失败的
│   ├── 若全部失败 → 返回 passes_threshold=false, best_sql="", validation=...
│   └── score_candidates (LLM batch 一次给所有候选打分)
│       ├── 5 维分 (engine_compliance 否决型)
│       └── overall = mean 或 min(否决时)
└── 返回 best_sql / overall_score / passes_threshold
```

**Retry 预算**：

- `SEGMENT_MAX_SQL_ATTEMPTS=3`(env 可改)
- 范围：自最近一条 `HumanMessage` 起的"本轮"
- 用 `_count_attempts_in_current_turn(messages)` 数自身在 messages 中出现的 `ToolMessage(name="segment_generate_rules_constrained")` 数量
- 超限 → 立即返回 `status: max_retries_exceeded`，**不**再调 LLM

## 决策树

```
工具返回了
├── status == "ok" ?
│   ├── 是 ↓
│   │   ├── passes_threshold == true ?
│   │   │   ├── 是 → 用 evaluation.best_sql 调 segment_compile_rules
│   │   │   └── 否 (overall < 3.5)
│   │   │       ├── 看 evaluation_notes / suggested_fix
│   │   │       ├── 调整 user_summary(参考 failure-modes #8)
│   │   │       └── 重新调本工具 (仍在 retry 预算内)
│   │   └── candidate_sqls 为空 ? → 走 failure-modes #6
│   └── 否 ↓
├── status == "error" ?
│   └── 看 error 字段, 进 failure-modes
└── status == "max_retries_exceeded" ?
    ├── 找 messages 里上次的 evaluation.best_sql
    │   ├── 存在且非空 → 用它继续 compile_rules(走 acceptance fallback)
    │   └── 否 → 升级澄清(告诉用户 catalog 不覆盖 / 意图模糊)
    └── 严禁重新调本工具
```

## 示例

### 示例 1 —— 高置信度直通

```
segment_generate_rules_constrained(
  user_summary="在 2026-02-13 至 2026-05-13 之间购买过 health 类目商品的客户",
  search_results_resource_ref="segment_search_metadata"
)
→ status: ok, passes_threshold: true, overall_score: 4.3, best_sql: "..."
```

### 示例 2 —— 低分 + retry

第 1 次：

```
overall_score: 2.8
evaluation_notes: "Candidate 1 missing 'health'; candidate 2 uses YEAR() — engine violation"
suggested_fix: "Replace YEAR() with literal date range; ensure PROD_CAT='health' is present"
```

planner 行动：

1. 在 `user_summary` 末尾追加 `("注意：只用 PROD_CAT 字段的 'health' 值，禁止函数")`
2. 第 2 次 retry：

```
segment_generate_rules_constrained(
  user_summary="<改进版>",
  search_results_resource_ref="segment_search_metadata"
)
```

### 示例 3 —— 超限 fallback

第 4 次会拒绝：

```
{ "status": "max_retries_exceeded", "attempts": 3, "max_attempts": 3,
  "error": "Already tried 3 times without passing the quality threshold. Do NOT call segment_generate_rules_constrained again for this user request. ..." }
```

planner 必须二选一(error message 已点明)：

- (a) 找 messages 里最近一次 best_sql ≠ "" 的 ToolMessage → `segment_compile_rules(sql=...)`
- (b) 告诉用户 "经过 3 次尝试都未达可信度阈值。请重新描述目标人群或换更精确的字段。"

### 示例 4 —— 编辑回写后增量

```
user: [EDITED_DEFINITION_BEGIN]{...}[EDITED_DEFINITION_END] 再加上 gender=female AND age between 25 and 40

planner:
  1. segment_load_edited_definition(definition=<解析的 JSON>)
  2. segment_generate_rules_constrained(
       user_summary="add gender='female' and age between 25 and 40 to the existing segment",
       search_results_resource_ref="segment_load_edited_definition",
       base_sql_resource_ref="segment_load_edited_definition"
     )
```

生成器拿到 base_sql 后做 **AND 合并**：默认保留所有已有条件，把新条件 INTERSECT 上去。

## 约束

参考 [../../shared/prompts-reference.md](../../shared/prompts-reference.md) §3 列出的遗留引擎硬约束 —— 都被本工具的 `engine_compliance` 维度否决型评分覆盖。

特别提示：

- **不可** mix 2P/3P，也**不可** mix dataset/cleanroom —— `constraints.get_data_constraints_prompt()` 已挂在 system prompt
- **不可** 使用 search_results 之外的表 / 列
- **不可** 输出非 SQL(LLM 偶尔会加解释 —— 已用 `_strip_code_fence` 兜底，但若没有围栏会直接被采纳)
- 生成器与评分器使用**完全相同**的 `ddl_block` / `semantics_block` 字符串(`schema_rendering` 渲染 1 次后透传)

## 失败模式

参考 [../../shared/failure-modes.md](../../shared/failure-modes.md) #6, #7, #8, #9。

## 相关代码

- 实现：`subagents/segment_generate_rules_constrained.py`
- 评估：`rule_evaluation.py`
- Prompts：`prompts.yaml::segmentation-agent/sql-generation` + `.../sql-evaluation`
- 数据约束：`constraints.py`
- DDL 渲染：`schema_rendering.py`
