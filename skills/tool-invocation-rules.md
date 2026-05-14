# Tool Invocation Rules

planner 与 7 个核心工具(2 sub-agent + 5 tool) + UI 回写工具 + test/control 持久化工具之间的所有调用规则汇总。任何工程改动都要先回到这里确认是否破坏既有约定。

## 1. 工具清单与触发表

| 工具 | 何时**主动调用** | 何时**禁止调用** |
|------|----------------|----------------|
| `segment_rewrite_input` | 用户首条 / 含相对时间 / 含行业泛称 | 已有具体表 id + 具体日期 / Direct Action Goal |
| `segment_search_metadata` | 拿到 user_summary 后 / 用户切换数据源 | UI 编辑回写后(用 `segment_load_edited_definition` 的 cache) |
| `segment_generate_rules_constrained` | 有 search_results / 用户在编辑后追加条件 / 上次低分 retry | `max_retries_exceeded` 后 / 用户没新条件的编辑回写 / 用户已提供完整 SQL |
| `segment_validate_rule_syntax` | 调试 / 用户直接给 SQL 想验证 | 主流程不直接调，`evaluate_candidates` 内部自动调 |
| `segment_compile_rules` | 拿到 best_sql 后 / 用户直接给 SQL | best_sql 为空 / `passes_threshold=false` 且**未**到 `max_retries_exceeded` |
| `segment_count` | 用户问 audience size / count / 多少人 | 主动炫耀(不要没问就 count) |
| `segment_preview` | 用户问 preview / 看一下 / visualize | 主动塞 HTML(浪费 token) |
| `segment_persist` | 用户**显式**确认且无 test/control 诉求 | 未 confirm / 已 persist 成功后再调 / test/control 信号存在 |
| `segment_persist_test_control` | 用户**显式**确认 + test/control 信号存在 | 比例非法 / disable test/control(走普通 persist) |
| `segment_load_edited_definition` | 用户消息含 `[EDITED_DEFINITION_BEGIN]...[EDITED_DEFINITION_END]` 标记 / build-similar 场景拉历史 segment | 标记不完整 / definition 不合法 / 一轮内多次调用 |

## 2. Orchestration 模式(完整决策图)

```
new user message
├── 含 [EDITED_DEFINITION_BEGIN] ?
│   └── 是 → segment_load_edited_definition → (有剩余文本 ? generate : count/persist)
├── Direct Action Goal(引用人类提供的 catalog name) ?
│   └── 是 → GET segment → segment_load_edited_definition → refine
├── "build similar to ..." / 引用 last ?
│   └── 是 → GET segment → segment_load_edited_definition → refine 为新 segment
├── 无数据源 + 含意图 ?
│   └── 是 → cleanroom-guided
├── 默认从零创建路径:
│   ├── (条件)→ segment_rewrite_input
│   ├── segment_search_metadata
│   │     检查 source_warning / top_score
│   ├── segment_generate_rules_constrained
│   │     ├── passes_threshold=false → retry(≤ 3)
│   │     ├── max_retries_exceeded → fallback
│   │     └── dual_options 触发条件满足 → 走 dual flow
│   ├── segment_compile_rules
│   │     检查 not_supported_reasons
│   ├── (用户问)→ segment_count / segment_preview
│   ├── governance checkpoint
│   └── test/control 信号 ? segment_persist_test_control : segment_persist
└── 工具失败 → failure-modes 对应分支
```

## 3. 资源引用规则(完整列表)

| 参数名 | 引用 resource key | 注入字段 | 调用方 |
|--------|------------------|---------|--------|
| `search_results_resource_ref` | `segment_search_metadata` 或 `segment_load_edited_definition` | `search_results: List[Dict]` | `segment_generate_rules_constrained` |
| `base_sql_resource_ref` | `segment_load_edited_definition` | `sql: str`(payload 中字段) | `segment_generate_rules_constrained`(仅在编辑回写 / build-similar 后) |
| `segment_definition_resource_ref` | `segment_compile_rules`(包括被 `segment_load_edited_definition` 双写覆盖的情况) | `segment_definition: Dict` | `segment_count`, `segment_preview`, `segment_persist`, `segment_persist_test_control` |

**严禁的反模式**：

- 把 list / dict 直接当参数 plain 传 —— 触发 `ResourceMiddleware` 校验失败
- 把字符串字段路径写为 `"output_data.search_results"` —— `_find_field` 不支持点号路径，只支持字段名
- 在没有 cached resource 时引用 —— 工具会拿到原始字符串 `_resource_ref` 触发 type error

## 4. Fallback orchestration 速查

| 失败类型 | 上一工具 | 下一动作 |
|---------|--------|---------|
| token_missing / token_expired | 任意 facade 工具 | 停止 + 让用户重登 |
| search 0 结果 | `segment_search_metadata` | rewrite 重写 query / 让用户给具体表名 |
| top_score < 0.3 | `segment_search_metadata` | 列 top 3 给用户确认 / 让用户给具体表名 |
| source_warning | `segment_search_metadata` | 让用户选 dataset / cleanroom |
| 0 候选 | `segment_generate_rules_constrained` | 重试 1 次；仍 0 → 让用户简化 |
| 全部 invalid | evaluate 内 validate | 反问字段名 / 缩窄 query |
| 评分低 | `segment_generate_rules_constrained` | 调整 user_summary 后 retry |
| max_retries_exceeded | `segment_generate_rules_constrained` | (a) best_sql → compile / (b) 让用户澄清；**严禁** retry |
| not_supported_reasons | `segment_compile_rules` | 告诉用户原因 + 询问 regenerate |
| facade 4xx | `segment_count` / `segment_persist` / ... | 看错误码；403 不重试；name 冲突让用户改 |
| edit definition 不合法 | `segment_load_edited_definition` | 报具体 error；不要 generate |

## 5. 参数忠实(Faithful Argument Passing)

planner 在所有工具调用中**必须**保持参数忠实于上游：

| 来源 | 处理 |
|------|------|
| 用户原话 | 可以传给 `segment_rewrite_input.user_input` |
| `segment_rewrite_input` 输出 | 原样转发给 `segment_generate_rules_constrained.user_summary` |
| `segment_search_metadata` 输出 | 通过 `_resource_ref` 注入；**不要**把 table 名 / 列名拼回 user_summary |
| `segment_generate_rules_constrained` 输出 | 取 `evaluation.best_sql` 传给 `segment_compile_rules.sql` —— 原样、不修改 |
| `segment_compile_rules` 输出 | 通过 `segment_definition_resource_ref` 传给下游；**不要**取 segment_definition 再包一层 |

违反"忠实"原则的典型反模式：

```
反例 1:
  user_summary = "find sneaker buyers" + "(可能用 TXN_2025 表的 PROD_CAT 字段)"   ← 不要加
反例 2:
  segment_compile_rules(sql=best_sql + " LIMIT 1000")                              ← 不要加 LIMIT
反例 3:
  segment_persist(segment_definition=<手工拼的 dict>)                              ← 必须用 _resource_ref
```

## 6. Retry 预算管理

| 工具 | 预算 | 计数范围 |
|------|------|---------|
| `segment_generate_rules_constrained` | `SEGMENT_MAX_SQL_ATTEMPTS=3` | 自最近 HumanMessage 起 |
| HTTP 5xx 重试(`segment_count` / `segment_persist` / facade) | 推荐 1 次 | 单次工具调用 |
| `segment_search_metadata` | 不内建 retry | 失败直接报 |
| `segment_rewrite_input` | 不内建 retry | 失败直接用原 input |

planner **必须**：

- 调 `segment_generate_rules_constrained` 之前看 messages 里已有的同名 ToolMessage 数量
- 达 `SEGMENT_MAX_SQL_ATTEMPTS-1` 时**警告**自己下次是最后一次 retry
- 收到 `max_retries_exceeded` 后**禁止**再调

## 7. Governance(强制 checkpoint)

`segment_persist` 与 `segment_persist_test_control` 是**写操作**。每次调用前**必须**：

1. 给用户列 confirmation summary(name / description / 估 count / 关键条件 / (test/control 比例))
2. 等用户明示"确认 / yes / go" 之类
3. 没有确认就**绝不**调

**禁止的捷径**：

- "用户上轮说了 save 一次就够" —— 不够；每次执行都要在当次对话中重新确认
- "时间紧" / "deadline" —— 无效
- "这是 dry-run / 测试一下" —— 没有 dry-run；都是真实写
- "写个脚本绕过 confirm" —— 不要

## 8. 一次 thread 内的全局不变量

- `state["resources"]["segment_search_metadata"]` —— 至多一次最新 search
- `state["resources"]["segment_compile_rules"]` —— 至多一次最新 compile(可被 `segment_load_edited_definition` 覆盖)
- `state["resources"]["segment_load_edited_definition"]` —— 仅在 UI 编辑后存在
- `state["resources"]["segment_generate_rules_constrained"]` —— 最近一次 generate 完整 payload
- `messages` —— 永不删除任何 message；revert 仅覆盖 resources，不动 messages
- `state["history"]`(SegmentState 自带字段) —— 当前实现未用，预留给 revert / audit
