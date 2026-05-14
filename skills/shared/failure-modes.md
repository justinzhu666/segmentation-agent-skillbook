# Failure Modes

12 类已知失败的**检测信号 + fallback 路径 + 用户提示话术**。所有信号都可以从工具 JSON 响应中直接观察 —— 无需让 LLM 推断"是不是失败"。

## 速查表

| # | 失败类型 | 检测信号(JSON 字段) | Fallback 路径 |
|---|--------|---------------------|-------------|
| 1 | LR Token 缺失 / 过期 | `error.error_type == "token_missing"` 或 `"token_expired"` 或 `"token_invalid"`；`requires_token_refresh: true` | 立刻停止；让用户刷 token |
| 2 | Org ID 缺失 | `lr_org_id` 为空 / facade 401 | 同上 |
| 3 | 语义搜索 0 结果 | `output_data.search_results == []` | rephrase query 或要求澄清 |
| 4 | 语义搜索全部低分(top < 0.3) | `output_data.search_results` 非空但所有 score < 0.3；payload 含 `top_relevance_score` | 给用户列出最相关 top-3 + 询问是否其中之一；否则要求新 query |
| 5 | 数据源混合警告 | `source_warning` 字段存在 | 给用户列出 dataset / cleanroom 各几张表 + 让其选一个源 |
| 6 | SQL 生成 0 候选 | `status == "error"`，`error == "LLM returned no SQL candidates"` | 重跑 1 次；仍 0 → 让用户简化请求 |
| 7 | SQL 全部语法不合法 | `validation.results` 中所有 `valid: false` | 检查 catalog 是否真覆盖 → 让用户澄清 |
| 8 | SQL 评分未过 threshold | `passes_threshold: false`，`overall_score < 3.5` | retry(最多 `SEGMENT_MAX_SQL_ATTEMPTS=3` 次)；超限走 `max_retries_exceeded` |
| 9 | 评分重试超限 | `status == "max_retries_exceeded"` | **二选一**：(a) 用最近 best_sql 继续 compile；(b) 让用户澄清 |
| 10 | binary tree 不支持的 SQL | `not_supported_reasons` 非空 | 把原因明确告诉用户，问要不要修改 SQL |
| 11 | facade HTTP 非 2xx | `success: false`, `error: "HTTP 4xx: ..."` | 显示返回体；403 不自动重试 |
| 12 | UI 编辑 definition 不合法 | `segment_load_edited_definition` 返回 `status: "error"` | 显示具体 error；不要继续调 generate |

下面逐项详述。

---

## 1. LR Token 缺失 / 过期

**信号**

`segment_search_metadata` 返回：

```json
{
  "status": "error",
  "error": {
    "error_type": "token_missing" | "token_expired" | "token_invalid",
    "requires_token_refresh": true,
    "message": "..."
  }
}
```

或 facade 调用 (`segment_count`, `segment_persist`, `segment_persist_test_control`, `segment_load_edited_definition` 内部 bulkget) 返回 `HTTP 401` / `403`。

**Fallback**

- **立刻**停止当前工具链
- 不要 retry —— retry 只会重复失败
- 让用户**刷新 token**(`/tmp/msb_lr_token.txt` 或重新登录 USB)
- 用户给出新 token 后，重启对话或重发请求

**话术**

> "你的 LiveRamp token 已过期或缺失。请重新登录获取新 token 后再试。如果你正在 USB 内使用，刷新页面即可重新获取。"

---

## 2. Org ID 缺失

**信号**：同 1，或 facade 401 `Lr-Org-Id` 头为空。

**Fallback**：让用户在 USB 内选 org，或在 config 里指定 `org_id`。

---

## 3. 语义搜索 0 结果

**信号**：

```json
{ "output_data": { "search_results": [] } }
```

**Fallback**：

1. 检查 `user_summary` —— 是不是太抽象(如 "好客户")
2. 触发 `segment_rewrite_input` 再跑一次 search
3. 仍 0 结果 → 列 catalog 内可见的资产种类(dataset / cleanroom)询问用户偏好

**话术**

> "在你可用的 catalog 里找不到与 '<user_summary>' 相关的资产。可以试着：(a) 用更具体的字段名(比如 'purchase amount', 'loyalty tier');(b) 指明数据源类型(dataset / cleanroom);(c) 告诉我你想用的具体表名。"

---

## 4. 全部低分(top < 0.3)

**信号**：`search_results` 非空，但 `score` 最高仍 < `SCORE_THRESHOLD=0.3`。

```python
top_relevance_score < 0.3 and len(search_results) > 0
```

代码里此时仍会返回 top 5 给 LLM 兜底，但 planner 不能盲信。

**Fallback**：

1. 列出 top 3 candidates(表名 + description + score)，询问用户是否其一
2. 用户拒绝 → 走"3 语义搜索 0 结果"的话术

---

## 5. dataset / cleanroom 混合警告

**信号**：

```json
{ "source_warning": "WARNING: Results contain BOTH dataset and cleanroom tables. ..." }
```

**Fallback**：

1. 在 `search_results` 上分别统计 `_source_type == "dataset"` 与 `_source_type == "cleanroom"` 的表名
2. 让用户**显式选**一种源
3. 用户选定后，**裁剪** `search_results`(planner 在调 generate 前自行裁剪 list 后塞回 resource_ref 是不可行的 —— middleware 不允许写)。改为：调 `segment_search_metadata` 时让用户给出更精确的 query(如加 "from dataset only")
4. 或：给用户提两个候选 segment(分别用 dataset / cleanroom)，引向 dual-options

**约束**(参考 `constraints.py`)：

- 2P 数据与 3P 数据不能混
- dataset 表与 cleanroom 表不能混
- 都要 → 起两条 segment

---

## 6. SQL 生成 0 候选

**信号**：

```json
{ "status": "error", "error": "LLM returned no SQL candidates" }
```

通常是 LLM 拒绝输出 / 输出全部为 fenced 之外的废话 / `_strip_code_fence` 没找到代码块。

**Fallback**：

- 重新调 `segment_generate_rules_constrained` 一次(不算重试预算的"主动重试" —— 看实现)
- 仍失败 → 让用户简化请求(如分段提供条件)

---

## 7. SQL 全部语法不合法

**信号**：`segment_validate_rule_syntax` 在 evaluate 内部跑完，所有候选 `valid: false`。`evaluate_candidates` 会直接返回：

```json
{ "best_sql": "", "overall_score": 0.0, "passes_threshold": false, "candidate_scores": [], "validation": {...} }
```

(注意 没有 `status` 字段，所以靠 `passes_threshold == false && best_sql == ""` 识别)

**Fallback**：

1. 读 `validation.results[*].error` —— 通常是 `BinderException: column X does not exist` 或 `CatalogException`
2. 报给用户 + 让其澄清字段名
3. 如果是模型把表名认错 → 重跑(预算允许时)

---

## 8. SQL 评分未过 threshold

**信号**：

```json
{ "evaluation": { "passes_threshold": false, "overall_score": 2.8, "evaluation_notes": "..." } }
```

**Fallback**：

- planner **必须**根据 `evaluation_notes` 与 `suggested_fix` 调整 `user_summary` 后再 retry
- **不要**简单地 re-run 同样的 `user_summary` —— 会一样失败

**判断 "怎么改 user_summary"**：

| `evaluation_notes` 关键词 | 行动 |
|---------------------------|------|
| "missing phrase X" | 在 user_summary 中补充 X |
| "hallucinated predicate" | 在 user_summary 加 "不要包含 ..." |
| "polarity inverted" | 显式标 "exclude" / "include" |
| "wrong operator" | 用 and / or / except 显式描述 |
| "engine violation" | 重读 `shared/prompts-reference.md` §3 的硬约束，要求用户改诉求 |

---

## 9. 评分重试超限

**信号**：

```json
{ "status": "max_retries_exceeded", "attempts": 3, "max_attempts": 3, "error": "..." }
```

**Fallback**(**必须**二选一，工具会在 error message 里告诉你)：

- **(a) 接受 best_sql**：找到上一次成功返回的 `evaluation.best_sql`(不论是否过 threshold)，直接调 `segment_compile_rules(sql=...)`
- **(b) 升级澄清**：告诉用户"经过 3 次尝试仍未能产出高置信度 SQL；要么 catalog 不覆盖，要么意图模糊。请重新描述目标人群。"

**严禁**：再次调用 `segment_generate_rules_constrained`。工具会立即返回相同 error。

---

## 10. binary tree 不支持的 SQL

**信号**：

```json
{
  "success": true,
  "segment_definition": {...},
  "not_supported_reasons": ["EXCEPT_NOT_AT_TOP_LEVEL"]
}
```

**Fallback**：

- USB facade 通常会拒绝这类 tree
- 把 `not_supported_reasons` 列给用户 + 询问是否允许重新生成一版**不带嵌套 EXCEPT** 的 SQL
- 用户同意 → 重新调 `segment_generate_rules_constrained`，在 `user_summary` 里加 "排除条件只放在最末顶层"

---

## 11. facade HTTP 非 2xx

**信号**：

```json
{ "success": false, "error": "HTTP 403: Forbidden ..." }
```

**Fallback**：

| HTTP 码 | 处理 |
|---------|------|
| 401 | token 过期(走 #1) |
| 403 | 权限不足 —— **不要**自动重试，让用户检查 org / segment 权限 |
| 404 | segment id 不存在(revert / load 场景) |
| 4xx 含 errorCode | 把 errorCode 解析后给用户(如 `101017 MULTI_TABLE_IN_GROUP` —— 见 lauren-skill-book `liveramp-shared/asset-builder-errors.md` 中的同名错误码) |
| 5xx | 重试 1 次(简单的瞬时故障)；仍失败 → 给用户 + 等几分钟 |

---

## 12. UI 编辑 definition 不合法

**信号**：

```json
{ "status": "error", "error": "definition must contain 'include' and/or 'exclude' keys" }
```

或：

```json
{ "status": "error", "error": "definition.include must contain 'type' field (Segmentation or SegmentLogic)" }
```

**Fallback**：

- 让用户检查 UI 发回的 JSON 是否完整(`[EDITED_DEFINITION_BEGIN] ... [EDITED_DEFINITION_END]` 之间)
- **不要**调用下游 `segment_generate_rules_constrained` —— state 中并没有 segment_load_edited_definition 这条资源

---

## Governance 失败(非工具错误)

以下"失败"由 planner 主动产生，不来自工具：

| 场景 | 触发 | 动作 |
|------|------|-----|
| 用户没确认就调 `segment_persist` | 用户从未明确说 "保存 / persist / 创建" | **拒绝**调用 ；先反问 "确认要保存这个 segment 吗?" |
| 用户从未提到 test/control，planner 却选 `segment_persist_test_control` | —— | 走 `segment_persist`(普通) |
| `segment_search_metadata` 都没跑，planner 直接 generate | —— | 先 `segment_rewrite_input` → `segment_search_metadata` —— 工具会拒绝 |
| 已经持久化成功，仍继续 generate | —— | 提示用户当前对话已完成 |

---

## 用一个表格收尾：fallback 决策

每次工具返回时按顺序执行：

1. 检查 `success` / `status` —— 否则进 fallback
2. 如果是搜索类 —— 看 `search_results` 是否空/低分
3. 如果是生成类 —— 看 `passes_threshold` 是否 true
4. 如果是 facade —— 看 HTTP 状态码
5. 如果是 UI 编辑回写 —— 检查 definition 合法性

> Planner 永远不要"乐观"地把失败响应当作部分成功喂给下一个工具。失败必须**显式**进入 fallback 路径。
