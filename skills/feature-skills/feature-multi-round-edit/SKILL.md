---
name: feature-multi-round-edit
description: "多轮对话 + UI 手动编辑回灌 + 增量 refine。Trigger: 'UI 把编辑过的 binary tree 写回(标记 [EDITED_DEFINITION_BEGIN])', '用户在后续轮添加/修改/移除条件', '用户引用已存在的 segment 做 Direct Action Goal'。"
user-invocable: true
disable-model-invocation: false
---

# Feature: 多轮编辑与同步

## 目标

让用户在 USB UI 上**手动改**过 binary tree 之后(增加 / 删除 / 修改某个条件)再继续和 agent 对话，agent 必须感知"当前 segment 状态已被改"，并把后续指令(自然语言 refine)正确地与编辑后的 tree **合并**。

## 触发条件

planner 在以下情况进入本 feature：

1. **UI 编辑回写**：用户消息含 `[EDITED_DEFINITION_BEGIN]...[EDITED_DEFINITION_END]` 标记
2. **Direct Action Goal**：用户引用已存在 segment 名("把 Q4_VIPs 加上 California")—— 按「人类在对话中首次给出的 catalog 名」与「AI 草稿名」区分（见下文 Principle of Origin）
3. **同 thread 内追加条件**：previously 已经 compile_rules 成功，用户在新轮要 "加 / 改 / 减" 条件

## 三个子流程

### A. UI 编辑回写后立刻同步(无新条件)

```
user: [EDITED_DEFINITION_BEGIN]{"include":{...},"exclude":null}[EDITED_DEFINITION_END]

planner:
  segment_load_edited_definition(definition=<parsed>)
    → 写 resources["segment_compile_rules"] + resources["segment_load_edited_definition"]
  回话: "已同步你的编辑(N 条规则). 接下来可以保存 / 估算人数 / 继续修改."
```

下一轮如果用户问 count / 保存，直接走 count / persist 用 `segment_definition_resource_ref="segment_compile_rules"`。

### B. UI 编辑回写后再增量 refine

```
user: [EDITED_DEFINITION_BEGIN]{...}[EDITED_DEFINITION_END] 再加上 gender=female AND age between 25 and 40

planner:
  step 1: segment_load_edited_definition(definition=<parsed>)
  step 2: segment_generate_rules_constrained(
            user_summary="add gender='female' and age between 25 and 40 to the existing segment (AND merge)",
            search_results_resource_ref="segment_load_edited_definition",   # ← 关键
            base_sql_resource_ref="segment_load_edited_definition"          # ← 关键
          )
  step 3: segment_compile_rules(sql=<best_sql>)
  step 4: 给 confirmation → segment_persist(...)
```

**关键**：

- `search_results_resource_ref` 一定指向 `segment_load_edited_definition` 而不是 `segment_search_metadata`。原因：用户编辑后的 tree 引用的表可能**不在**先前 search 的结果里 —— `segment_load_edited_definition` 内部已 catalog bulkget 拉了所有引用表的 schema。
- `base_sql_resource_ref` 给生成器一个**已存在 SQL**作为锚点，避免幻觉删除旧条件。

### C. 同 thread 内追加条件(无 UI 编辑)

(用户没改 UI，但和 agent 接着说话)

```
[round 1] segment_persist 成功后 ↓
[round 2] user: 再加上 income > 100k

planner:
  这是 multi-round refine: 当前 thread 还保留 resources["segment_compile_rules"] = <已 persist 的 tree>
  segment_generate_rules_constrained(
    user_summary="add income > 100k to the existing segment (AND merge)",
    search_results_resource_ref="segment_search_metadata",   # 复用 round 1 的 cache
    base_sql_resource_ref="segment_compile_rules"            # 用上一轮 compile 的反向 SQL 当 base
  )
  ...
```

注：base_sql 在 `segment_compile_rules` 的 payload 里没有 `sql` 字段(只有 segment_load_edited 的 payload 有)。如果要用 `base_sql_resource_ref="segment_compile_rules"`，需要先调 `segment_load_edited_definition(definition=<round 1 的 segment_definition>)` 做一遍反向 —— 这是 "fake 用户在 UI 编辑过" 的同等效果。

**简化版**：planner 在 round 2 直接走 `segment_load_edited_definition` 先反向，再 generate；总是把 base SQL 显式化。

## 决策树

```
新 message 进
├── 含 [EDITED_DEFINITION_BEGIN] ?
│   ├── 是 → 子流程 A 或 B
│   └── 否 ↓
├── 引用已存在 segment 名(Direct Action Goal) ?
│   ├── 是 → 子流程: 先 GET segment, 转 segment_definition, 走 segment_load_edited_definition + refine
│   └── 否 ↓
├── 当前 thread 已有 resources["segment_compile_rules"] ?
│   ├── 是, 且用户在加/改/减条件 → 子流程 C
│   └── 否 → 走 feature-create-segment(新建)
```

## 合并语义(决定 generator 怎么 refine)

planner 必须根据用户用词推断"合并语义"，写进 `user_summary`：

| 用户措辞 | 合并语义 | user_summary 写法 |
|---------|---------|-------------------|
| `加 / 再加 / also / and` | AND merge(默认) | `"add X to the existing segment (AND merge)"` |
| `or` 显式 | OR merge | `"union X to the existing segment (OR merge)"` |
| `去掉 / 移除 / drop / remove` | 删除某节点 | `"remove X from the existing segment"` |
| `换成 / 改成 / replace ... with` | 替换节点 | `"replace condition Y with X in the existing segment"` |
| `but not / except` | EXCEPT(放在顶层) | `"exclude X from the existing segment (top-level EXCEPT)"` |

避免幻觉删除：默认是 AND merge —— 除非用户明确说 remove/replace，否则保留所有 base 条件。

## Direct Action Goal 与 Creation Goal 区分

**Principle of Origin**（本仓 planner 约定）：

- **Direct Action Goal**：用户引用的 segment 名 **由人类** 在对话中第一次提及(在 catalog 中存在) → action verb 用 "update" / "delete"，保留 segment 名
- **Creation Goal**：用户引用的 segment 名 **由 AI** 在前面消息中临时生成("draft_segment_name=Foo_20251204") → 即使后面用户提"修改 Foo"，仍按 Creation Goal 处理 —— **忽略**这个临时名，按当前所有条件创建

planner 必须搜索**所有 AI 历史消息**：

- 用户提到的精确 name(case-insensitive)若在任何 AI 消息中出现 → Creation Goal(AI 临时名)
- 否则 → Direct Action Goal(人类提供 catalog 名)

```
user: "把 Health_2026_Test 中加 California"
planner: 在 AI 历史中查 "Health_2026_Test" → 找不到 → Direct Action Goal
         → 通过 segment id 拉 segment → 触发 segment_load_edited_definition(definition=<拉到的 tree>) → refine
```

## 示例

### 示例 1 —— UI 编辑后仅同步

```
user (UI 自动发送):
[EDITED_DEFINITION_BEGIN]
{"include":{"type":"Segmentation","audienceId":"01J","audienceType":"TABLE","audienceName":"TXN","filters":{"field":"PROD_CAT","operator":"in","value":["health","wellness"],"type":"string"}},"exclude":null}
[EDITED_DEFINITION_END]

planner:
  segment_load_edited_definition(definition=<parsed>)
  → 已同步, summary: "Include: 在 TXN 表 PROD_CAT IN ('health','wellness')"
  回话: "已同步你的编辑(1 条规则). 是否要估算人数 / 保存?"
```

### 示例 2 —— Direct Action Goal

```
user: 在 Q4_VIPs 这个 segment 上加 California 限制

planner:
  在 AI 历史中查 "Q4_VIPs" → 找不到 → Direct Action Goal
  GET segment by name → 拿到 segment_definition
  segment_load_edited_definition(definition=<拉到的 tree>)
  segment_generate_rules_constrained(
    user_summary="update segment 'Q4_VIPs' by adding STATE='CA' (AND merge)",
    search_results_resource_ref="segment_load_edited_definition",
    base_sql_resource_ref="segment_load_edited_definition"
  )
  segment_compile_rules(...)
  confirmation: "即将更新 Q4_VIPs: 在原条件基础上加 STATE='CA'. 确认?"
  user: yes
  segment_persist(name="Q4_VIPs", ...)   # 同名 → facade 更新 / 同名失败时另存
```

### 示例 3 —— Creation Goal(AI 临时名)

```
ai: 已为你草拟 segment "Profiled_Tags_20251106" ...
user: Profiled_Tags_20251106 加 premium buyers

planner:
  在 AI 历史中查 "Profiled_Tags_20251106" → 找到 → Creation Goal
  → 当作新建 segment 走 feature-create-segment, 不去 catalog 拉这个临时名
  user_summary: "create a segment of profiled tags AND premium buyers"
```

## 约束

- **必须**优先识别 `[EDITED_DEFINITION_BEGIN]` 标记 —— 比任何其它意图判断都重要
- **必须**在 UI 编辑后用 `search_results_resource_ref="segment_load_edited_definition"`(不是 `segment_search_metadata`)
- **必须**默认 AND merge —— 除非用户明确 remove/replace
- **不可**因为用户没明示就丢弃 base 条件
- **不可**给 AI 临时名当成 catalog 真实段(Creation vs Direct Action 必须按 Principle of Origin 判别)
- **建议**多轮中始终把"当前条件"在 confirmation 时复述给用户，防止误差累积

## 失败模式

| 场景 | 处理 |
|------|------|
| `segment_load_edited_definition` 返回 error | 见 failure-modes #12；不要继续 generate |
| 增量 refine 后 generator 漏掉 base 条件 | 看 evaluation_notes 里是否提到 "missing phrase"；retry 时显式列出 base 条件 |
| Direct Action 中找不到 segment name | 让用户提供 segment id 或更精确名 |
| 双方对"当前条件"理解不一 | 主动调 segment_preview 让用户先看 binary tree |

## 相关代码 / 文档

- `tools/segment_load_edited_definition.py`
- `prompts.yaml::segmentation-agent/planner` "UI-Edited Definition Round-Trip" 段
