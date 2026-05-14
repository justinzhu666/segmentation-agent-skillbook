# Reference: segment 命名与描述规范

`segment_persist` / `segment_persist_test_control` 的 `name` 与 `description` 写法规范。SKILL.md 仅有"不带 PII"一行约束；本文档展开。

## name 规则

### 必须

- ASCII 字母数字 + `_` —— 不接受空格 / 中文 / emoji / 特殊字符
- 长度 ≤ 80 字符(facade 限制)
- 同 org 内**唯一** —— 重复会被 facade 拒(4xx)；不要自动加 `_v2` 覆盖, 让用户改
- 不含 PII(email / phone / IP / 姓名 / 身份证号)

### 推荐格式

```
<Topic>_<Geo?>_<Period?>_<Suffix?>
```

例：

| name | 解读 |
|------|-----|
| `Health_Buyers_Q1_2026` | 主题 + 时间窗 |
| `CA_Sneaker_Buyers_2026Q1` | 地域 + 主题 + 时间窗 |
| `Lapsed_HighValue_180d` | 主题(多概念) + 时间窗 |
| `Loyalty_GE80_Sample_AB` | 主题 + 阈值 + test/control 标记 |

### test/control 派生

`segment_persist_test_control(name=<base>, ...)` 自动生成两段：

```
<base>_Test
<base>_Control
```

→ base name 总长度 ≤ 80 - 8(`_Control` 后缀)= **72** 字符。超出 → facade 截断 or 拒。

### 不推荐

| 反例 | 原因 |
|------|-----|
| `My Segment` | 含空格 |
| `segment-test/2026` | 含 `-` 与 `/` |
| `Sneaker买家2026` | 含中文 |
| `john.doe_lookalike` | 含 PII |
| `Q1_2026_segment_v2_FINAL_use_this_one` | 啰嗦 + 风格不统一 |

### 命名 generated 时

planner 在用户没明确给 name 时自己合成。规则：

1. 主题词从 user_summary 抽核心 noun(`sneaker buyers` / `health customers`)
2. 加时间窗(`Q1_2026` / `Last_30d`)
3. 加地域 / 阈值(`CA` / `Loyalty_GE80`)
4. 不重复用户的"全句描述" —— 别把 description 当 name

→ governance summary 中**显示给用户**, 让其改名。

## description 规则

### 必须

- 任意 unicode 字符(`description` 字段限制比 `name` 宽松)
- 长度建议 ≤ 500 字符
- 不含 PII

### 推荐格式

一段**自然语言**描述 segment 的人群条件 + 数据源 + 用途：

```
{人群描述} based on {数据源} for {用途 / campaign}
```

例：

| description |
|------------|
| `Customers in California who purchased sneakers in Q1 2026, based on TXN_2025 and USER_DEMO datasets, for spring footwear campaign.` |
| `Lapsed buyers (180 days inactive) from loyalty program, for re-engagement email sequence.` |
| `Health-category buyers in last quarter, used for cross-sell to wellness product line.` |

### 自动生成

planner 在用户没给 description 时合成 = `<原 user_summary>` + `, based on <数据源 names>` + `(可选: <用途>)`.

避免在 description 中：

- 列具体 SQL —— 那是给 USB UI 内部用的, 不放 description
- 列具体 RAMP_ID 数 —— count 会变, description 是不变的
- 列 segment_id 自引用 —— 没意义

## name 冲突处理

facade 返回：

```jsonc
{ "success": false, "error": "HTTP 409: Segment name already exists in org" }
```

planner **必须**：

1. 告诉用户冲突 + 显示已存在的 segment 信息(可选: 调 facade GET 拿)
2. 让用户：(a) 改名 / (b) 更新已存在的(走 multi-round-edit Direct Action Goal) / (c) 取消
3. **不要**自己加 `_v2` 自动改名

## 已 persist 后

成功后 facade 返回：

```jsonc
{
  "success": true,
  "segment": {
    "id": "01J5...UUID",
    "name": "<echo>",
    "status": "Calculating Size"
  }
}
```

| `status` | 含义 | 后续 |
|----------|------|------|
| `Calculating Size` | 正在算 count | 不能立即激活；等 `READY` |
| `READY` | 可激活 | 可分发到 destination(由其它 agent 处理, 不在本 agent 范围) |
| `Failed` | 失败 | 看 facade 后续 reason；通常是 segment_definition 有问题 |

planner 在 success 后告诉用户：

> "Segment '{name}' 已创建 (id={id}), 状态 '{status}'. {计算中提示}"

## 与已存在 segment 同名(Direct Action Goal)

如果用户**明确**说"更新 segment X"(name=X 已存在), 走 [feature-multi-round-edit](../../../feature-skills/feature-multi-round-edit/SKILL.md) Direct Action Goal 路径 —— 拉旧 segment + load_edited + refine, 然后用**相同 name** persist 会触发 facade upsert 还是新建, 取决于 facade 配置：

- 当前实现：facade 拒绝同名 → 用户需先删旧 segment, 或用新 name
- 后续若改造为支持就地 PATCH，description 可表达"version bumped"（当前仍是创建语义）
