# Constraints & Safety

`segmentation_agent` 必须遵守的硬约束 + 不变量 + governance 规则。任何工程改动若违反本文件，请先把本文件同步更新。

---

## 1. 不可幻觉(Hallucination)

| 类目 | 规则 |
|------|-----|
| 表名 | 任何 SQL / segment_definition.audienceId 都必须能在最近一次 `search_results` 中找到对应资产；**禁止** 拼造表 |
| 列名 | 任何 SQL filter 字段必须在 `search_results[*].schema[*].name` 中存在(case-sensitive)；**禁止** 推测列名 |
| 列值 | 不要把"我猜应该有 'health'"这种值写进 SQL；**仅当** `examples` 中出现或用户明确给出才能用 |
| 数据源 | `_source_type` 必须 == `dataset` 或 `cleanroom`(从真实 catalog 推得)；不要凭口语标 source |
| segment_definition 节点 | 所有 leaf 的 `audienceId` 必须为真实 UUID；`audienceName` 来自 search_results；`filters.operator` 必须是 [shared/ddl-and-tree-conventions.md](shared/ddl-and-tree-conventions.md) 列出的合法值 |

任何违反触发：

- 工具层面：`segment_validate_rule_syntax` 在 mock 表上 binder error / `segment_compile_rules` 抛异常 / facade 4xx
- agent 层面：`engine_compliance` 维度评分 → SQL 被否决

---

## 2. 数据源混合(`get_data_constraints_prompt`)

**三条硬规则**：

1. **2P 数据 不能** 与 **3P 数据** 在同一 SQL 内组合
2. **dataset 表 不能** 与 **cleanroom 表** 在同一 segment 内
3. 用户同时要 2P+3P 或 dataset+cleanroom → **拆两条 segment** 分别建

强制点：

- `constraints.get_data_constraints_prompt()` 被附加到 SQL 生成 prompt 尾部
- `segment_search_metadata` 在返回 payload 中加 `source_warning` 字段
- 进 search 后 planner 必须主动检查 `source_warning`，不允许默默继续

---

## 3. SQL 引擎硬约束(`SQL_GENERATION_SYSTEM_PROMPT` + `engine_compliance`)

| 禁止 | 说明 |
|------|-----|
| SQL 函数 | `YEAR()`, `DATE()`, `LOWER()`, `ROUND()`, `CAST()`, `SUBSTR()`, `COALESCE()`, 等等 — 全部禁 |
| 算术表达式 | `0.5 * price`, `a + b`, `(x + y) / z` 等等 — 全部禁 |
| 聚合 | `GROUP BY`, `SUM`, `COUNT`, `AVG`, `HAVING` — 全部禁 |
| JOIN | 任何形式 `INNER / LEFT / RIGHT / FULL / CROSS / NATURAL` — 全部禁 |
| WHERE 内子查询 | `WHERE col IN (SELECT ...)` — 禁 |
| 多 EXCEPT 或非顶层 EXCEPT | 只能一个 EXCEPT 且在最末顶层 |
| 字符串列上 `>` `<` `BETWEEN` | 只能 `=` `!=` `LIKE` `IN` |
| 最终 SELECT 输出 ≠ `RAMP_ID` | 每个 leaf 必须 `SELECT RAMP_ID FROM ...` |
| 引用 DDL 之外的表/列 | 禁 |

强制点：

- prompt 文本(`prompts.yaml::segmentation-agent/sql-generation`)
- `segment_validate_rule_syntax` DuckDB 验证(mock 表上)
- `engine_compliance` 维度否决型评分 —— < 4.0 直接令 `overall_score = min(dims)` 拉低
- `sql_to_tree.py` 解析多 EXCEPT / 嵌套 EXCEPT 时写 `not_supported_reasons`

---

## 4. 低置信度必须澄清

满足任一条件 → **不**继续 persist / **不**继续 compile，必须澄清：

1. `search_results` 全部 `score < 0.3`
2. `evaluation.passes_threshold == false` 且已用完 retry 预算
3. `not_supported_reasons` 非空且用户没明确说"忍受"
4. 工具返回 `status: max_retries_exceeded`
5. `source_warning` 存在且用户没选源
6. `segment_load_edited_definition` 返回 `status: error`

澄清话术参考 [shared/failure-modes.md](shared/failure-modes.md) 各对应章节。

---

## 5. Governance Checkpoint(写操作)

`segment_persist`, `segment_persist_test_control` 之前 **必须**：

1. 列 confirmation summary：
   - name
   - description
   - 估 count(如已 count)
   - 关键条件(自然语言列举 segment_definition)
   - test/control 拆分比例(若适用)
2. 等用户**显式确认**：`确认 / yes / go / 创建`
3. 不接受隐式承认("上次说过了")

**禁止跳过的理由**（写路径与 Segment Builder 产品约定一致）：

- "上级批准过" —— 无效；每次执行都要在当次对话中重新确认
- "deadline" —— 无效
- "dry-run / 测试" —— 没有 dry-run；都是真实写
- "帮我写脚本绕过" —— 不写

---

## 6. Retry 预算

| 工具 | 上限 | 范围 |
|------|------|------|
| `segment_generate_rules_constrained` | `SEGMENT_MAX_SQL_ATTEMPTS=3` | 自最近 HumanMessage 起 |
| HTTP 5xx(facade) | 1 次 | 单次工具调用 |
| 其它工具 | 不重试 | —— |

超限处理：

- generate 超限 → `max_retries_exceeded`，二选一：(a) 用 best_sql 继续 compile / (b) 让用户澄清
- HTTP 5xx 一次失败后 → 报用户 + 等几分钟

---

## 7. Resource 引用契约

| 规则 | 必须 |
|------|------|
| 工具响应 > 2000 字符 → ResourceMiddleware 缓存 | 是 |
| Planner 只能在响应含 `hint` 时用 `_resource_ref` | 是 |
| `_resource_ref` 值是工具名字符串(非 dict / 非路径) | 是 |
| `_resource_ref` 后缀左侧字段名必须在被引用 payload 中可被 `_find_field` 找到 | 是 |
| 工具失败响应 → 不要继续 `_resource_ref` 给下游 | 是 |

---

## 8. PII / 敏感字段

| 规则 |
|------|
| segment name **不**含具体 PII(email / phone / IP / 真实姓名) |
| description **不**含具体 PII |
| 给用户回话**不**直接显示完整的 user-level ID(RAMP_ID list) —— 只显示 count |
| 即便用户主动给了 RAMP_ID list，agent **不**把它写入 segment_definition value 字段(超出 segment 语义) |
| `_lr_auth.resolve_lr_token` 的 token 永不写入 message / log |

---

## 9. 写操作不可逆

`segment_persist` / `segment_persist_test_control` 一旦成功，已经在 USB 上创建实体。后续：

- "撤回 segment"(`revert` workflow)只影响 **agent 当前 session** 的 state，**不**删除已 persist 的 segment
- 真正要删除 USB 上的 segment 必须由用户在 USB UI 操作 / 调单独 facade DELETE 接口(本 agent 不暴露)

---

## 10. 同一 thread 不变量

| 不变量 | 强制点 |
|-------|--------|
| 同一 thread 内 `state["resources"]` 的同 key 只保留最新一次 | ResourceMiddleware |
| `messages` 永不删除 | LangGraph checkpointer |
| `messages` 中的 ToolMessage 永远跟其 AIMessage 的 `tool_calls` 配对 | ToolNode 约定 |
| `state["thread_id"]` 一旦设置不变 | `create_initial_state` |
| 同一 thread 内一次 persist 后不再 persist(同 name 同条件)—— 重复要明示新建 | 见示例 反例 |

---

## 11. 时间一致性

| 项 | 强制 |
|---|------|
| `segment_rewrite_input` 使用的 "今天日期" 必须为 `time.strftime("%Y-%m-%d")` | rewrite-input prompt 模板 |
| `segment_generate_rules_constrained` 的 system prompt 也包含 `Current date` | 同上 |
| 所有日期字面量必须为 `YYYY-MM-DD` 格式 | sql_to_tree `_infer_type_from_value` 正则 |
| 跨工具同一 thread 内的"今天"必须一致(冷启动场景下尤其) | 由 thread checkpoint 保证 |

---

## 12. 输出忠实

- planner 在对用户的回话中**禁止**：
  - 凭空给出 count / size 数字(必须来自 `segment_count`)
  - 编造 segment.id(必须来自 `segment_persist*` 响应)
  - 把 `evaluation_notes` 当成"建议"机械转述给用户(那是给 generator 看的内部信号)
- planner **允许**：
  - 把 segment_definition 用自然语言简化复述给用户做 confirmation
  - 把 cand 评分简化为高/中/低描述
  - 在 governance summary 中混合用户给的描述 + 工具实际产出

---

## 13. 不出范围的 agent

`segmentation_agent` 的能力**仅限于**：

- 构造 segment(创建 / 修改 / 多轮 refine / 拆 test-control)
- 估算 / 预览 / 持久化 segment
- 通过 USB facade 读 / 写 segment

**不**做的事：

- 不分发到 destination(distribution / activation)
- 不修改 catalog 资产(`search_metadata` 只读)
- 不操作 cleanroom 内 question / flow / 报告
- 不调度跨 thread 任务

需要这些能力 → 转交其它 agent(如 `marketplace-search`, `marketplace-assistant`)或让用户在 USB UI 内做。

---

## 14. 失败时的"沉默"禁忌

planner 必须**显式**告诉用户每个失败：

- 不要把工具返回的 `success: false` 当成"那再试一次"就接着调
- 不要给一个 success 但 `passes_threshold: false` 的 generate 输出当好结果
- 不要在 `not_supported_reasons` 非空时直接进 persist
- 不要在 `source_warning` 存在时默认选某一种源

每次失败 → 明确告诉用户问题在哪 + 提供清楚的下一步选择(参考 [shared/failure-modes.md](shared/failure-modes.md))。

---

## 15. 工程检查清单(给 maintainer)

合并新功能 / 改 prompt 前确认：

- [ ] 改了 prompt 是否 sync 到 `prompts.yaml`(不是 hard-code 字符串)
- [ ] 改了 DDL 渲染是否同步 `schema_rendering.py`(BQ 与 DuckDB 同源)
- [ ] 改了 binary tree 结构是否同步 `sql_to_tree.py`
- [ ] 新工具是否决定缓存策略(payload > 2000 时是否自动触发即可)
- [ ] 新工具是否注册到 `tools/__init__.py` 或 `subagents/__init__.py`
- [ ] 新工具的 docstring 是否清楚说 prerequisite / 触发条件 / 输出形状
- [ ] 写操作是否加 governance checkpoint
- [ ] 失败响应是否有统一的 `success: false` / `status: error` 形状
- [ ] 是否更新本 Skill Book 对应 SKILL.md
- [ ] 是否更新 [feature-skills/feature-capabilities.md](feature-skills/feature-capabilities.md)（若新增面向用户的场景化能力）
