# Reference: 5 维评分细则

`segment_generate_rules_constrained` 内部 `rule_evaluation.score_candidates` 用 `segmentation-agent/sql-evaluation` prompt 一次性给所有候选打 5 维分，并由 `_compute_overall` 计算 `overall_score`。本文档拆解这个评分体系，方便：

- 调试"为什么 best candidate 才 3.0 分"
- 改 prompt 时不破坏既有评分分布
- 写 evals scenarios 时知道 expected 区间

## 5 个维度

每个维度 0-5 分(小数允许)。

### 1. semantic_coverage(用户意图覆盖度)

- **5.0**：所有 user 短语都在 SQL 中找到对应分支
- **3.0**：核心意图捕到，1-2 处次要遗漏
- **1.0**：主要条件缺失
- **0.0**：跑题(选错表 / 完全无关)

### 2. semantic_faithfulness(忠实度 / 反幻觉)

- **5.0**：没加任何 user 没说的条件；polarity 全对
- **3.0**：加了 1 处"看起来合理但 user 没说"的限制；或 1 处 polarity 错
- **1.0**：多处幻觉条件 / 多处 polarity 错
- **0.0**:完全反向(user 要 X 给了 NOT X)

⚠ 覆盖度可以满分但 faithfulness 仍可低 —— 覆盖说"该有的有了"，faithfulness 说"不该有的没多"。

### 3. logical_operator_accuracy(集合操作符匹配)

| user 短语 | 期望 |
|----------|------|
| `or` / `任一` / `or` | UNION |
| `and` / `同时` | INTERSECT 或同 WHERE AND |
| `but not` / `excluding` / `除...外` | EXCEPT(顶层) |

- **5.0**: 全部匹配
- **3.0**: 1 处误用(or → and 之类)
- **0.0**: 整体语义反了

### 4. grouping_correctness(括号 / 嵌套层次)

- **5.0**: 用户表达的分组(如 "(A or B) and C")在 SQL 中正确包裹
- **3.0**: 输出无歧义但缩进 / 括号风格次优
- **1.0**: 不加括号导致 SQL 语义模糊或错(如 `A UNION B INTERSECT C`)
- **0.0**: 缺关键括号导致结果完全错

### 5. engine_compliance(遗留引擎硬约束)

否决型。任意违反 → 全 SQL 不可用。详见 [../../../shared/prompts-reference.md](../../../shared/prompts-reference.md) §3：

- 禁 SQL 函数 / 算术 / 聚合 / JOIN / WHERE 子查询
- 顶层只能 SELECT RAMP_ID
- 多 EXCEPT / 非顶层 EXCEPT / 括号内 EXCEPT 禁
- 引用 DDL 之外的表/列禁
- string 列上不能 `>` `<` `BETWEEN`

- **5.0**: 全部合规
- **4.0**: 1 处样式问题(如忘加反引号) —— 不致命
- **≤3.0**: 至少 1 处硬违反
- **0.0**: 多处严重违反(函数 + JOIN + 子查询 等)

## `_compute_overall` 否决型聚合

```python
def _compute_overall(ev):
    dims = [ev[k] for k in DIMENSIONS]   # 5 维
    compliance = dims[-1]                 # engine_compliance
    if compliance < 4.0 or any(d <= 2.0 for d in dims[:-1]):
        return min(dims)                  # 否决: 取最小
    return mean(dims)                     # 否则: 平均
```

含义：

- **engine_compliance < 4.0** → overall 直接拉低到 min(几乎等于该违规维度本身)
- **任意非 compliance 维度 ≤ 2.0** → 同上(防止 4 个 5 分 1 个 2 分被平均成 4.4 蒙混过关)
- 其它情况 → 平均

阈值 `THRESHOLD = 3.5`(`rule_evaluation.THRESHOLD`)：低于则 `passes_threshold=false`。

## 缺失维度的默认值

LLM 偶尔会漏掉某维度或 JSON 解析失败 —— `_eval_for_index` 找不到时各维度默认 **3.0**。后果：

- 5 个都默认 → mean = 3.0 < 3.5 → `passes_threshold=false` → 触发 retry
- 这是有意设计(LLM 没说就是不可信) —— 改 prompt 时不要去掉这个默认值

## 示例评估输出

LLM 严格返回 JSON(无 markdown 围栏):

```json
{
  "evaluations": [
    {
      "index": 1,
      "semantic_coverage": 4.5,
      "semantic_faithfulness": 4.0,
      "logical_operator_accuracy": 4.5,
      "grouping_correctness": 4.5,
      "engine_compliance": 5.0,
      "evaluation_notes": "Covers PROD_CAT and date range. Slight faithfulness ding for adding AMOUNT > 0 which user did not request.",
      "suggested_fix": ""
    },
    {
      "index": 2,
      "semantic_coverage": 4.5,
      "semantic_faithfulness": 4.5,
      "logical_operator_accuracy": 3.0,
      "grouping_correctness": 3.0,
      "engine_compliance": 3.0,
      "evaluation_notes": "Uses YEAR() function — engine violation. Also missing parens around UNION+INTERSECT.",
      "suggested_fix": "Replace YEAR(PURCHASE_DATE)=2025 with PURCHASE_DATE BETWEEN '2025-01-01' AND '2025-12-31'; wrap UNION in parens."
    }
  ],
  "ranking_rationale": "Candidate 1 is clearly best. Candidate 2 has engine violations."
}
```

Planner 拿 `evaluation.candidate_scores[0]` 是已排序后的 best。

## evals scenarios 怎么写

在每个 generate 用例的 `expected.evaluation` 中，建议给区间而不是精确值：

```yaml
expected:
  evaluation:
    passes_threshold: true
    overall_score: { min: 3.8, max: 5.0 }
    best_sql:
      contains: ["RAMP_ID", "PROD_CAT"]
      not_contains: ["YEAR(", "JOIN"]
```

避免硬绑死单一分数 —— LLM 评分有抖动。

## 改 prompt 的 SOP

1. 改 `prompts.yaml::segmentation-agent/sql-evaluation` 后，跑 `compatibility/eval/` 中的 SQL-evaluation 套件
2. 比较改前改后**多个候选 SQL 的相对排序**(绝对分变化可接受，但相对排序倒过来要警惕)
3. 抽样人工 review 5 条 evaluation_notes —— 看是不是命中了我们 care 的维度

## 相关代码

- `rule_evaluation.py`（`score_candidates`, `_call_llm_batch`, `_compute_overall`）
- `prompts.yaml::segmentation-agent/sql-evaluation`
