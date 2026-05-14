# Prompts Reference

`prompts.yaml` 在 `core/agents/segmentation_agent/prompts.yaml`，由 `shared.prompts.get_model_for_prompt(name)` 读取。本文件不是 prompt 全文(请直接看 yaml)，而是每个 prompt 的**用途、触发点、关键不变量**，便于改造或迁移。

## 总览

| Prompt 名 | 模型 | 温度 | 调用者 | 用途 |
|-----------|------|------|--------|------|
| `segmentation-agent/planner` | `gemini-3-flash-preview` | 0.1 | `build_graph()` 的 `system_prompt` | 顶层 planner —— 选工具、组装 `_resource_ref`、处理 UI 编辑回写 |
| `segmentation-agent/rewrite-input` | `gemini-3-flash-preview` | 0.1 | `segment_rewrite_input` | 归一化用户输入(相对日期 → 绝对、同义词扩展) |
| `segmentation-agent/sql-generation` | `gemini-3.1-flash-lite-preview` | 0.5 | `_generate_sql_candidates` in `segment_generate_rules_constrained` | n 候选 SQL 生成(`n=SQL_NUM_CANDIDATES`, 默认 3) |
| `segmentation-agent/sql-evaluation` | `gemini-3.1-flash-lite-preview` | 0.0 | `_call_llm_batch` in `rule_evaluation` | 一次性给所有候选打 5 维分(JSON 输出) |

注：当前 codebase 里 `segment_generate_rules_constrained.py` 仍直接读 `SQL_GENERATION_SYSTEM_PROMPT`(已被移除的常量名)。完整字符串只存在于 `prompts.yaml`。新版调用入口走 `shared.prompts.get_model_for_prompt("segmentation-agent/sql-generation")` —— 详见 `rule_evaluation._call_llm_batch`。

## 1. `segmentation-agent/planner`

**核心不变量**：

- 用 native function-calling，**不**手写 JSON / code-style 调用
- 工具的 prerequisite 由工具自己声明，planner 不**固定**步骤顺序
- 看到 `hint` 字段才用 `_resource_ref`；否则直接读响应
- `user_summary` 必须忠实转发用户原意 —— **禁止**把 search 结果的字段名 / SELECT 关键字塞回 `user_summary`
- 检测 UI 编辑回写标记：`[EDITED_DEFINITION_BEGIN]...[EDITED_DEFINITION_END]` → 先调 `segment_load_edited_definition(definition=<parsed JSON>)`

**UI 编辑回写后**的固定动作：

1. 同时传 `search_results_resource_ref='segment_load_edited_definition'` 和 `base_sql_resource_ref='segment_load_edited_definition'` 给 `segment_generate_rules_constrained`
2. 默认 AND 合并语义；只有用户明确说 "remove / replace / change" 才丢旧条件
3. 如果用户当前轮没有新条件 → 跳过 `segment_generate_rules_constrained`，直接 count / persist

## 2. `segmentation-agent/rewrite-input`

**触发**：planner 一开始(或新对话轮次)就调一次，除非用户输入已经完全精确(具体表名 + 具体日期)。

**变量**：模板里有 `{{date}}` —— 调用时用 `time.strftime("%Y-%m-%d")` 替换。代码里的旧实现用 `_SYSTEM_PROMPT.format(date=...)`，新实现走 prompt registry 时由 langfuse / 本地 yaml 自动注入。

**约束**：

- 只输出归一化后的纯文本，**不**带 JSON、不带解释。
- 必须保留用户的原始意图 / 条件 / 约束 —— 不能新增或删除条件。

## 3. `segmentation-agent/sql-generation`

**目标**：把 `user_summary` + DDL + Field Semantics 翻译成**遗留引擎可执行**的 SQL。

**遗留引擎硬约束**(被 prompt 与 `sql-evaluation` 的 `engine_compliance` 维度共同强制)：

| 禁止 | 例子 |
|------|------|
| 任何 SQL 函数 | `YEAR()`, `DATE()`, `LOWER()`, `ROUND()`, `CAST()`, `SUBSTR()`, `COALESCE()` |
| 任何算术 / 表达式 | `0.5 * price`, `amount + 100`, `(a + b)/c` |
| 任何聚合 | `GROUP BY`, `SUM`, `COUNT`, `AVG`, `HAVING` |
| 任何 JOIN | INNER / LEFT / RIGHT / FULL / CROSS / NATURAL |
| WHERE 内子查询 | `WHERE col IN (SELECT ...)` |
| 多于一个 EXCEPT、EXCEPT 不在最末尾、EXCEPT 包在括号里 | —— |
| 字符串列上的 `>`, `<`, `BETWEEN` | —— |
| 最终 SELECT 出现 `RAMP_ID` 以外的列 | —— |
| 引用 DDL 之外的表 / 列 | —— |

**结构合同**：

- 顶层只能由 `(...SELECT...)` 通过 `UNION` / `INTERSECT` / `EXCEPT` 组合
- 多于 2 个 SELECT 时必须**显式加括号**
- 同表多条件优先在**一个 WHERE 里**用 `AND`/`OR` 合并 —— 不要拆成多个 SELECT 再 INTERSECT
- 表名用反引号 `` ` ``，列名不必加
- 输出**纯 SQL** —— 不要 markdown 围栏

数据混合规则附在 `get_data_constraints_prompt()`(`constraints.py`)中拼到 system prompt 末尾：

- 2P 与 3P 不能在同一 SQL 内混
- dataset 表与 cleanroom 表不能在同一 segment 内混
- 用户两者都要 → 建两条 segment

## 4. `segmentation-agent/sql-evaluation`

**目标**：对 n 个候选 SQL 一次性评分 + 排名，输出严格 JSON(无 markdown 围栏)。

**5 维评分** (每维 0-5 含小数)：

1. **semantic_coverage** —— 每条用户短语是否都映射到一条 SQL 分支(覆盖)
2. **semantic_faithfulness** —— SQL 没幻觉新条件；polarity 正确(用户 "买了" 不能变成 EXCEPT)
3. **logical_operator_accuracy** —— "or → UNION"、"and → INTERSECT"、"but not / excluding → EXCEPT" 是否吻合
4. **grouping_correctness** —— 括号顺序是否正确
5. **engine_compliance** —— 遗留引擎硬约束是否全部满足(违反任意一条直接降分)

**`overall_score` 不由 LLM 输出**，由 `rule_evaluation._compute_overall` 计算：

```
if engine_compliance < 4.0           -> overall = min(all 5 dims)   # 否决
elif any non-compliance dim <= 2.0   -> overall = min(all 5 dims)   # 否决
else                                  -> overall = mean(all 5 dims)
```

阈值 `THRESHOLD = 3.5`：低于则 `passes_threshold = false` → planner 必须重试 or 升级澄清。

**JSON 输出形状**(严格)：

```json
{
  "evaluations": [
    {
      "index": 1,
      "semantic_coverage": 4.0,
      "semantic_faithfulness": 4.0,
      "logical_operator_accuracy": 4.0,
      "grouping_correctness": 4.0,
      "engine_compliance": 5.0,
      "evaluation_notes": "...",
      "suggested_fix": "..."
    }
  ],
  "ranking_rationale": "..."
}
```

**索引** 1-based；缺失或解析失败时每个维度默认 3.0(`_compute_overall` 仍生效)。

## 5. 触发关系图(谁调谁)

```
user message
  └─► planner (segmentation-agent/planner)
        ├─► segment_rewrite_input ──► rewrite-input
        ├─► segment_search_metadata ──► [HTTP, no LLM]
        ├─► segment_generate_rules_constrained
        │     ├─► sql-generation     [n candidates]
        │     ├─► segment_validate_rule_syntax [DuckDB]
        │     └─► sql-evaluation     [score + rank]
        ├─► segment_compile_rules ──► [sql_to_tree, no LLM]
        ├─► segment_count / segment_preview / segment_persist / segment_persist_test_control [HTTP]
        └─► segment_load_edited_definition [HTTP bulkget + no LLM]
```

## 6. 修改 prompt 的 SOP

1. **不要**直接改 hardcoded 字符串(`segment_rewrite_input._SYSTEM_PROMPT` 之类)。所有 prompt 文本只放在 `prompts.yaml`。
2. 改完 yaml 后 `local_stack/scripts/seed_prompts.py` 重新种入 langfuse(本地)。
3. 若新增 prompt，记得在 `prompts.yaml` 起一条 entry，模型与 temperature 跟现有保持一致风格(0.0 评估 / 0.1 改写 / 0.5 生成)。
4. 改完后跑 `compatibility/eval/` 里的 SQL-evaluation 评估，确认评分稳定。
