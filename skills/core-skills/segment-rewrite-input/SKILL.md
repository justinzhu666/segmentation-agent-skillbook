---
name: segment-rewrite-input
description: "对原始用户输入做归一化：相对日期 → 绝对日期，同义词扩展，保留所有用户原意。无 prerequisite。Triggers: '用户首次描述受众', '出现 last/last N days/recent/this month 等相对时间', '出现行业泛称需要扩展(如 grocery shoppers / health enthusiasts)', '需要送 search_metadata 之前'。"
user-invocable: false
disable-model-invocation: false
---

# segment-rewrite-input

## 目标

把含糊的、相对的、口语化的用户输入归一化为**对下游 search / SQL 生成器友好**的明确文本。这是 `segmentation_agent` 工具链的可选第一步 —— 任何时候用户输入足够精确(具体表名 + 具体日期)就**跳过**。

## 触发条件

planner 在以下条件至少满足一条时调用此 sub-agent：

- 用户首次进入对话，未指定具体表 / 资产
- 输入含相对时间：`last`, `recent`, `this month`, `past quarter`, `Q4`, `holiday season` 等
- 输入含行业 / 类别泛称：`grocery shoppers`, `health enthusiasts`, `luxury buyers`
- 输入是一段松散叙述(自然语言段落)，不是结构化指令

**跳过条件**(planner 直接进入 `segment_search_metadata`)：

- 输入已经包含完整限定表 id(形如 `01J...UUID.TABLE.SOMETHING`)
- 用户给出 `YYYY-MM-DD` 绝对日期 + 字段名
- 用户的诉求是"修改 / 删除"已存在 segment(直接走 Direct Action Goal —— 见 [../../feature-skills/feature-multi-round-edit/SKILL.md](../../feature-skills/feature-multi-round-edit/SKILL.md))

## 输入

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `user_input` | str | 是 | 原样的用户消息文本(不预处理) |

## 输出

返回**纯文本字符串**(不是 JSON)，即归一化后的 `user_summary`。

特征：

- 相对日期被替换为 `YYYY-MM-DD` 绝对范围(以 `time.strftime("%Y-%m-%d")` 为基准)
- 同义词扩展(如 `grocery shoppers` → `consumers who purchased items in grocery/supermarket/food categories`)
- **保留**用户的所有原始意图、条件、约束
- 不带 markdown、不带前缀、不带"以下是改写"之类的废话

## 工具调用规范

```
segment_rewrite_input(user_input="<用户原话>")
```

- **不要**把 `segment_search_metadata` 之后看到的表名 / 列名塞回这次调用
- **不要**把工程缩写(`USB`, `RAMP_ID`)挂进 `user_input` —— 让 user_input 保持用户语义

## 决策树

```
新对话首条 user message 进来
├── 是否含相对时间(last, recent, this month, ...) ?
│   ├── 是 → 调 segment_rewrite_input
│   └── 否 ↓
├── 是否含行业泛称需要扩展 ?
│   ├── 是 → 调 segment_rewrite_input
│   └── 否 ↓
├── 是否已经包含具体 asset/table id ?
│   ├── 是 → 直接跳到 segment_search_metadata
│   └── 否 ↓
└── 默认调 segment_rewrite_input 一次(更安全)
```

后续轮次:

```
用户在中途发新条件
├── 是否对已有 segment_definition 做增量修改 ?
│   ├── 是 → 跳过 rewrite, 直接 segment_generate_rules_constrained(merge 语义)
│   └── 否 → 走默认路径
```

## 示例

### 示例 1 —— 相对日期 + 泛称

输入：

```
last 3 months 内买过 health 类商品的客户
```

调用：

```
segment_rewrite_input(user_input="last 3 months 内买过 health 类商品的客户")
```

输出(假设 today = `2026-05-13`)：

```
在 2026-02-13 至 2026-05-13 之间购买过 health/wellness/nutrition 类目商品的客户
```

下游：`segment_search_metadata(query="...上面输出...")`。

### 示例 2 —— 跳过

输入：

```
SELECT RAMP_ID FROM `01J5RMXBT8GZYPCFK4AVRPDB29.TABLE.TXN_2025` WHERE PROD_CAT='RUNNING_SHOES'
```

planner 检测到完整 SQL → **跳过** `segment_rewrite_input`，直接 `segment_search_metadata(query="RUNNING_SHOES purchase 2025")` 或直接 `segment_compile_rules(sql=...)`。

### 示例 3 —— 模糊意图(rewrite 也救不了)

输入：

```
好客户
```

rewrite 后大概率还是 `优质客户(忠诚度高 / 购买频率高 / 客单价高)`。

→ 触发"低置信度澄清"路径(见 [../../shared/failure-modes.md](../../shared/failure-modes.md) #3)；不要直接进 search。

## 约束

- **不许新增条件**：rewrite 只能扩同义词、补绝对日期。**禁止**加用户没说的限制(如自动加 "active in last 30 days")。
- **不许丢条件**：用户提到的每条约束必须出现在输出里。
- **不许 hallucinate 表名**：rewrite 只看用户输入，看不到 catalog —— 不能把表名写进结果。

## 失败模式

| 信号 | 处理 |
|------|------|
| LLM 返回空字符串 | 用户输入太短/有 safety 风险 —— 用原 `user_input` 进入下一步(`segment_search_metadata`) |
| LLM 加了用户没说的条件 | 在 prompt 里强化"DO NOT add"；考虑降温度到 0.0 |
| LLM 抹掉了用户原意 | 在 prompt 里强化"保留用户全部条件" |

## 相关代码

- 实现：`subagents/segment_rewrite_input.py`
- Prompt：`prompts.yaml::segmentation-agent/rewrite-input`
- 调用入口：`segment_build_graph.SYSTEM_PROMPT` 中由 planner 自主决定
