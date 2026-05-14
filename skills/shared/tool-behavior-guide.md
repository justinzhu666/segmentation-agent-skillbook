# Tool Behavior Guide

`segmentation_agent` 使用 `deepagents.create_deep_agent()` 构图，由 `shared.middleware.ResourceMiddleware` 透明管理工具响应。本文件记录 model 不能从工具 schema 推断、但又必须遵守的行为。

## 1. Resource Caching(`ResourceMiddleware`)

**触发条件**：任何 `ToolMessage.content` 长度 > `size_threshold`(默认 2000 字符)。

**行为**：

1. 完整 payload 写入 `state["resources"][tool_name]`。
2. Planner 看到的 `ToolMessage` 被替换为 *compact* 版本，包含：
   - `available_fields`：自动从 payload 推出的字段结构(无硬编码)
   - `hint`：告诉 planner 如何引用缓存
3. 下一次调用同一工具时 `state["resources"][tool_name]` 被覆盖。

**判断规则**：

- 工具响应中包含 `hint` 字段 → 已缓存 → 必须用 `_resource_ref` 引用
- 工具响应不含 `hint` 字段 → 未缓存 → 直接读返回数据即可

## 2. `*_resource_ref` 参数注入

任何工具入参以 `_resource_ref` 结尾时，middleware(`expand_tool_call_args_for_executor` + `_find_field`)在工具执行**前**把它解开：

```
search_results_resource_ref='segment_search_metadata'
```

含义：

1. 去掉 `_resource_ref` 后缀 → 寻找字段名 `search_results`
2. 在 `state["resources"]["segment_search_metadata"]` 中**递归**搜索字段名 `search_results`
3. 找到后用其值替换原参数，工具收到的就是真正的 `search_results: List[Dict]`

**重要约束**：

- 后缀必须严格是 `_resource_ref`(单数、小写)。
- 后缀左侧必须能在被引用 payload 内**递归**找到 —— `_find_field` 会深入 nested dict / list。例：`segment_search_metadata` 的真实结构是 `{"output_data": {"search_results": [...]}}`，传 `search_results_resource_ref='segment_search_metadata'` 即可，**不要**写 `output_data.search_results_resource_ref`。
- 一次工具调用可以同时传多个 `_resource_ref`(如 `segment_load_edited_definition` 之后调 `segment_generate_rules_constrained` 时同时传 `search_results_resource_ref` 和 `base_sql_resource_ref`)。

## 3. `InjectedState` 模式

部分工具直接从 state 取数据(无需 planner 显式传 `_resource_ref`)：

| 工具 | 注入字段 | 用途 |
|------|---------|------|
| `segment_compile_rules` | `resources: Annotated[Dict, InjectedState("resources")]` | 内部自动从 `resources["segment_search_metadata"]` 构造 `table_uuid_map` / `column_type_map` |
| `segment_load_edited_definition` | `state: Annotated[Dict, InjectedState]` | 写回 `state["resources"]` 覆盖 `segment_compile_rules` 与 `segment_load_edited_definition` 两个 key |
| `segment_generate_rules_constrained` | `messages: Annotated[List, InjectedState("messages")]` | 用 `_count_attempts_in_current_turn` 统计本轮重试次数 |

**Planner 不需要也不能显式传这些参数** —— middleware 自动注入。

## 4. 工具调用语义速查表

| 工具名 | 类型 | 是否 LLM | 缓存(默认>2000) | 资源读取方式 | 资源写出 key |
|--------|------|---------|----------------|------------|-------------|
| `segment_rewrite_input` | sub-agent | 是(Gemini) | 否(短文本) | —— | —— |
| `segment_search_metadata` | tool | 否(HTTP) | 是 | —— | `segment_search_metadata` |
| `segment_generate_rules_constrained` | sub-agent | 是(Gemini ×2) | 是 | `search_results_resource_ref='segment_search_metadata'` 或 `'segment_load_edited_definition'`；可选 `base_sql_resource_ref` | `segment_generate_rules_constrained` |
| `segment_validate_rule_syntax` | tool | 否(DuckDB) | 否(摘要) | 直接传 `search_results` 或不传 | —— |
| `segment_compile_rules` | tool | 否 | 是(含 segment_definition) | `InjectedState("resources")` | `segment_compile_rules`(payload 包含 `segment_definition`) |
| `segment_count` | tool | 否(HTTP) | 否 | `segment_definition_resource_ref='segment_compile_rules'` | —— |
| `segment_preview` | tool | 否(HTML 生成) | 是(HTML 巨大) | `segment_definition_resource_ref='segment_compile_rules'` | `segment_preview` |
| `segment_persist` | tool | 否(HTTP) | 否 | `segment_definition_resource_ref='segment_compile_rules'` | —— |
| `segment_persist_test_control` | tool | 否(HTTP) | 否 | 同上 | —— |
| `segment_load_edited_definition` | tool | 否 | 是(包含 segment_definition + search_results + SQL) | 入参 `definition` 直接由 planner 解析 UI 标记后传入 | `segment_compile_rules` **和** `segment_load_edited_definition`(双写) |

## 5. `segment_load_edited_definition` 的双写约定

该工具是唯一一个**通过 `Command(update=...)` 同时写两个 resource key** 的工具：

```python
new_resources = {
    **existing_resources,
    "segment_compile_rules": payload,       # 让 count/preview/persist 透明地读到编辑后版本
    "segment_load_edited_definition": payload,  # 让 generate 拿到 base_sql 与 search_results
}
```

后果：

- 下游 `segment_count` / `segment_preview` / `segment_persist` 用 `segment_definition_resource_ref='segment_compile_rules'` 自动拿到 UI 编辑后的版本，**无须感知**这条 edited 路径。
- 上游 `segment_generate_rules_constrained` 用 `search_results_resource_ref='segment_load_edited_definition'` + `base_sql_resource_ref='segment_load_edited_definition'` 才能拿到正确的 DDL(只覆盖 edited 中引用的表)与 base SQL。
- 把 base SQL 喂给生成器是为了"AND 合并"语义：新条件默认与已有 SQL 取交集；只有当用户明确说"删除 / 替换 / 修改"才丢弃旧条件。

## 6. 重试预算

`segment_generate_rules_constrained` 内置 `SEGMENT_MAX_SQL_ATTEMPTS`(默认 3)的"本轮"重试上限：

- "本轮"定义：自最近一条 `HumanMessage` 之后。新的用户消息会重置计数。
- 超限后工具返回 `status: max_retries_exceeded`，**显式要求** planner：
  - 走 (a) 用最近一次 `evaluation.best_sql` 继续调 `segment_compile_rules`，**或**
  - (b) 把 catalog 缺失 / 意图模糊原因告诉用户，请求澄清。

切勿无限重试 —— 输入是模糊或 catalog 不覆盖时，反复重试只会浪费 token。

## 7. Planner 在 `system_prompt` 里的硬约束

`prompts.yaml` 的 `segmentation-agent/planner` 中规定了两条 planner 行为：

1. **Faithful argument passing**：
   - `segment_search_metadata` 之后**不要**改写 `user_summary`。
   - **不要**把搜索结果里的表名 / 列名 / SELECT/FROM/WHERE 关键字塞回 `user_summary` —— 那些上下文工具内部自己拿。
2. **Resource Caching**：仅当看到 `hint` 字段时才用 `_resource_ref`；否则直接读响应。

planner 必须严格遵守 —— 见 `segment_build_graph.py` 第 80-98 行的 `SYSTEM_PROMPT`。

## 8. 错误响应统一形状

所有工具返回 JSON 字符串。失败响应统一为：

```json
{ "success": false, "error": "<message>" }
```

或语义化失败：

```json
{ "status": "error", "error": "..." }
{ "status": "max_retries_exceeded", "attempts": 3, "max_attempts": 3, "error": "..." }
```

Planner 必须**首先**检查 `success` / `status`，再决定是 retry / 切换 fallback / 还是向用户报错。**禁止**对失败响应继续传递 `_resource_ref` 给下游。

## 9. Token / Org 解析顺序

`tools/_lr_auth.py` 中：

| 资源 | 解析顺序 |
|------|---------|
| LR Token | `config["configurable"]["lr_token"]` → `/tmp/msb_lr_token.txt` → `LR_TOKEN` env → 函数入参 `lr_token` |
| Org ID | `config["configurable"]["org_id"]` → `/tmp/msb_org_id.txt` → `MSB_ORG_ID` env → 默认 `SEMANTIC_SEARCH_ORG_ID` |

任意一项为空时，调用 facade / catalog 的工具(`segment_search_metadata`, `segment_count`, `segment_persist`, `segment_persist_test_control`, `segment_load_edited_definition` 的 bulkget 分支)会返回 `token_missing` / `org_missing`，planner 应让用户刷新认证。
