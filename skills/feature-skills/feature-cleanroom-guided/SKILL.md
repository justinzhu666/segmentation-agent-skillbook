---
name: feature-cleanroom-guided
description: "用户没明确数据源时, 引导用户从 cleanroom 列表中选一个. Trigger: 'user 表达建段意图但完全没说 dataset/cleanroom/asset 名', '看不到 search_metadata 结果或 search 0 命中'。"
user-invocable: true
disable-model-invocation: false
---

# Feature: Cleanroom Guided Flow

## 目标

当用户在对话里完全没指明数据源(dataset / cleanroom / asset)时，主动让用户在可见的 cleanroom 中选一个，避免 agent 凭空挑数据源(失败概率高且让用户困惑)。

## 触发条件

满足**任意**一条进入：

- 用户输入足够具体的人群描述，但**没有任何**数据源词(`my data`, `1p`, `dataset X`, `cleanroom Y`, `from CR_...`)
- `segment_search_metadata(query=<user_summary>)` 返回 0 结果或 top_score < 0.3，且用户上下文没暗示数据源
- 用户首次进入对话，第一句就是 "help me build a segment" 这种纯意图

## 前置依赖

需要一个 `list_cleanrooms_for_org()` 能力，列出用户可见的 cleanroom(name + id + party type + 数据完整性)。当前 agentic-core 没有内置工具，建议：

1. 短期 fallback：调 `segment_search_metadata(query="cleanroom")` 让结果只包含 `_source_type=cleanroom` 的 assets，从 `_source_name` 字段抽 distinct cleanroom 名
2. 长期方案：引入专门工具（命名建议 `list_cleanrooms`）替代 search fallback

## 工作流

```
[Phase 1: 列 cleanroom 候选]
  调用 list_cleanrooms_for_org()  (或 fallback: search_metadata(query="cleanroom") + group by _source_name)
  收集 cleanroom 列表 [(name, id, party_type)]
  若为空 → 失败处理(用户没有任何 cleanroom 可访问 → 让用户走 dataset 路线)

[Phase 2: 给用户选项]
  以表格 / 列表呈现候选, 每条含:
    - name
    - party_type(SECOND_PARTY / THIRD_PARTY)
    - 简要描述(若有)
  问: "你想用哪个 cleanroom 建段?"

[Phase 3: 用户选择后]
  规范化 selected_data: [{"id": "...", "name": "...", "type": "cleanroom"}]
  在 user_summary 中加 "using cleanroom <name>"
  → 走 feature-create-segment 的 Phase 2(search_metadata 限定该 cleanroom)
```

## 决策树

```
user 进入对话
├── 用户消息含具体数据源词 ?
│   ├── 是 → 不进入本 feature, 走正常流程
│   └── 否 ↓
├── 用户消息含具体人群描述 ?
│   ├── 否 → 走"低置信度澄清"(常规)
│   └── 是 ↓
├── Phase 1: list cleanrooms
│   ├── empty → 提示用户没有 cleanroom → 走 dataset 路线
│   └── non-empty ↓
├── Phase 2: 给用户列出选项
└── 用户选后 → Phase 3 → feature-create-segment
```

## 示例

### 示例 1 —— 标准引导

```
user: 帮我做一个 last quarter 买过运动鞋的客户群

planner:
  rewrite: "在 2026-01-01 至 2026-03-31 期间购买过运动鞋的客户"
  user 没提数据源 → 进入本 feature
  list_cleanrooms:
    - CR_Retail_2P_2026 (SECOND_PARTY)
    - CR_3P_Lifestyle (THIRD_PARTY)
    - CR_Self_Serve_1029 (THIRD_PARTY)
  回话:
    "我看到你可以访问 3 个 cleanroom:
       1. CR_Retail_2P_2026 (2P)
       2. CR_3P_Lifestyle (3P)
       3. CR_Self_Serve_1029 (3P)
     你想用哪个? 也可以直接说 'use my dataset' 切到 first-party 数据."

user: 用 CR_Retail_2P_2026

planner:
  selected_data: [{"id":"<lookup-id>", "name":"CR_Retail_2P_2026", "type":"cleanroom"}]
  user_summary 加注: "using cleanroom CR_Retail_2P_2026"
  → segment_search_metadata(query="<user_summary>")
  → 继续 feature-create-segment
```

### 示例 2 —— cleanroom 列表为空

```
user: 帮我做 segment

planner:
  list_cleanrooms → empty
  回话:
    "当前你的 org 没有可访问的 cleanroom. 我们可以:
       (a) 用你的 first-party dataset 建段(需要你指定 dataset 名),
       (b) 直接告诉我目标受众, 我帮你在 catalog 内搜索可用的 dataset."
```

### 示例 3 —— 用户说 "use my data"

```
user: 用我的 data 建一个 health 买家群

planner:
  不进入本 feature(用户已隐式选择 dataset 路线)
  user_summary 包含 "using first-party dataset"
  → segment_search_metadata(query="<user_summary>")
```

## 与混源警告(`source_warning`)的区别

| 场景 | 流程 |
|------|------|
| **没指明数据源** → 进入本 feature 主动引导 | 本 feature |
| **search 返回 dataset + cleanroom 混合** → 提示用户选源 | failure-modes #5 |
| **已选数据源但 search 0 结果** → 拓展搜索词 | failure-modes #3 |

## 约束

- **不要**凭空假设用户用哪个 cleanroom
- 列表中**不要**显示 ID(noise)；只显示 name + party type + 简描述；ID 在用户选后内部用
- 用户回复"都不要 / use my data" → 退出本 feature 进 dataset 路线
- 用户选 cleanroom 后，**不要**在同一 segment 内混入 dataset 资产 —— 由 [feature-dataset-combination](../feature-dataset-combination/SKILL.md) 校验

## 失败模式

- `list_cleanrooms` 返回 403 → 让用户检查权限
- 用户拒绝选 → 提供 dataset 路线
- 用户名字含混("用 retail 那个") → 把 candidates 重读一遍让用户精确选

## 相关代码 / 文档

- 当前: `tools/segment_search_metadata.py` 自动加 `_source_type` / `_source_name`，可在 fallback 阶段把 cleanroom 抽出
- 计划: 引入 `list_cleanrooms` 工具后，以该工具为 Phase 1 首选实现
