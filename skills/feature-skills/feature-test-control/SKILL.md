---
name: feature-test-control
description: "A/B 测试 / 实验 / 控制组 / holdout. 在创建/更新 segment 时拆分为 Test 组 + Control 组；比例需满足整数百分比校验。Trigger: '用户提到 A/B, test/control, experiment, holdout, split, 比例'。"
user-invocable: true
disable-model-invocation: false
---

# Feature: Test / Control 拆分

## 目标

让用户在持久化 segment 时按比例(`test_percentage` + `control_percentage`)拆为两个子 segment(`<name>_Test`, `<name>_Control`)。比例归一化与校验逻辑见 `tools/_test_control_logic.py` 与 [references/persist-test-control-tool.md](references/persist-test-control-tool.md)。

## 触发条件

planner 在 `segment_rewrite_input` / 用户消息中检测到以下信号则进入本 feature：

- 显式词：`A/B`, `AB test`, `test/control`, `test control`, `holdout`, `experiment`, `control group`, `test group`, `split`, `rollout`
- 中文同义：`实验`, `对照`, `测试组 / 对照组`, `控制组`, `分流`, `灰度`
- 显式数字：`80/20 split`, `留 10% 做对照`, `holdout 5%`
- 改组名：`update test group name to ...`, `rename control to ...` —— rephrase 把此分类为 `update_test_control`

如果用户**明确说 disable / no experiment** → 退出本 feature，走普通 `segment_persist`。

## 归一化 + 校验

完整算法见 [references/persist-test-control-tool.md](references/persist-test-control-tool.md)。简要版：

### normalize()

| 输入 | 输出 |
|------|------|
| `enabled=false` 或 缺失 | `{}`(等同 disable) |
| `enabled=true, test=80, control=None` | `{enabled:true, test:80, control:20}`(派生) |
| `enabled=true, test=None, control=15` | `{enabled:true, test:85, control:15}`(派生) |
| `enabled=true, test=None, control=None` | 默认 `{enabled:true, test:80, control:20}` |

### validate()

- `tc == {}` → 合法
- enabled=true 时，二者必须**整数**、∈ `[1, 99]`、和 == 100
- 任一违反 → 错误："Test/control split must be between 1% and 99% (e.g., 90% test / 10% control)."

## 组名约定

```
<base_name>_Test
<base_name>_Control
```

- `base_name` 来自 `segment_persist_test_control(name=<base>, ...)`，永远是当前 segment_name
- 当 base_name 改变(用户改 name)时**组名也跟着改** —— 当前 facade 没有任意组名机制；只能通过 base_name 控制
- 若 base_name 为空 → 用默认 `"Test"` / `"Control"`(实际场景不应出现)

## 工具链

```
[Phase 1-4: 同 feature-create-segment]
  rewrite → search → generate → compile

[Phase 5: 解析 test/control 意图]
  从最新 user 消息(或最近含 test/control 的消息)解析:
    - enabled (bool)
    - test_percentage / control_percentage
  normalize + validate
  失败 → 反问用户给合法数字, 不走 persist

[Phase 6: governance checkpoint]
  给用户列拆分确认:
    - 基础名: <base_name>
    - Test 组: <base_name>_Test (test_pct%)
    - Control 组: <base_name>_Control (control_pct%)
    - 估总人数 ~N (如果 count 过)
  等用户确认

[Phase 7: 持久化]
  segment_persist_test_control(
    name=<base_name>, description=<desc>,
    test_percentage=test_pct, control_percentage=control_pct,
    enabled=true,
    segment_definition_resource_ref="segment_compile_rules"
  )
```

## 决策树

```
本轮 user 消息含 test/control 信号 ?
├── 否 → 走 feature-create-segment / 普通 persist
└── 是 ↓
├── 用户说 disable / no experiment ?
│   ├── 是 → 走普通 segment_persist (不要发空 tc 块)
│   └── 否 ↓
├── 提取 test_pct / control_pct
│   ├── 都给了 → validate
│   ├── 给了一个 → 派生另一个 → validate
│   └── 都没给 → 用默认 80/20（与本 feature 约定一致）
├── validate 通过 ?
│   ├── 否 → 反问用户给合法数
│   └── 是 ↓
└── confirmation summary → 用户确认 → segment_persist_test_control(...)
```

## 示例

### 示例 1 —— 经典 80/20

```
user: 创建一条 California sneaker 买家的 segment, 按 80/20 做 test/control

planner:
  ... rewrite / search / generate / compile ...
  parse_tc: test=80, control=20, enabled=true
  validate: pass
  confirmation:
    "即将创建 'CA_Sneaker_2026Q1' 拆分:
       Test 组: CA_Sneaker_2026Q1_Test (80%)
       Control 组: CA_Sneaker_2026Q1_Control (20%)
       估总规模 ~5,200
     确认?"
user: 确认
planner:
  segment_persist_test_control(
    name="CA_Sneaker_2026Q1", description="...",
    test_percentage=80, control_percentage=20,
    segment_definition_resource_ref="segment_compile_rules"
  )
  → success
```

### 示例 2 —— 只给 control

```
user: 留 10% 做对照
planner:
  parse: control=10, test=None → 派生 test=90
  validate: 90+10=100, both in [1,99] → pass
  confirmation: "Test 90% / Control 10%, 确认?"
```

### 示例 3 —— 非法比例

```
user: 50/60
planner:
  parse: test=50, control=60
  validate: 和=110 ≠ 100 → error
  回话: "test 和 control 必须加起来等于 100%, 你给了 50+60=110. 请给合法比例(如 50/50, 90/10)."
```

### 示例 4 —— 用户后改 base name

```
[round 1] 创建 "Health_2026" Test 80/20
[round 2] user: 改名为 ExperimentA

planner:
  rephrase: latest_intent="update_segment_criteria" or "update_test_control"（意图分类示例）
  现在没有 facade endpoint 单独改 base name, 多数情况下要新建一对 → 反问用户:
    "USB 当前不支持单独重命名带 test/control 的 segment.
     可以(a) 删掉再用新名建; (b) 保持原名继续后续工作.
     选哪个?"
```

### 示例 5 —— 改 test 比例

```
[round 1] 80/20 创建成功
[round 2] user: 把 test 改成 90

planner:
  rephrase: latest_intent="update_test_control"
  → 当前 facade 不支持仅改比例; 行为同改名
```

## 约束

- **必须**先 segment_compile_rules
- **必须** governance checkpoint
- **必须**严格校验 [1,99] 整数 + 和=100
- **不可**对已 disable 的 test/control 还发空 tc 块(走普通 persist)
- **不可**在 base name 含 PII

## 失败模式

- 比例校验失败 → 工具自身阻止，反问用户
- facade 4xx (如 name 冲突) → 让用户改 name
- LR token 过期 → 见 failure-modes #1

## 相关代码 / 文档

- `tools/segment_persist_test_control.py`
- `tools/_test_control_logic.py`（`normalize` / `validate` / `to_usb_tc`）
