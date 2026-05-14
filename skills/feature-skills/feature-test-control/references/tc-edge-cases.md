# Reference: test/control 边界

`feature-test-control` 与 `segment_persist_test_control` 的 corner cases。SKILL.md 给主线；此处展开。

## 1. disable 后再 enable

```
[round 1] user: 用 80/20 创建
        → segment_persist_test_control(test=80, control=20, enabled=true)
        → 创建一对 _Test + _Control 段
[round 2] user: 不要 test/control 了
        → 用户意图: disable
        → planner 行为:
            - 当前 facade 不能"就地禁用一对 test/control"
            - 选项 A: 让用户先在 USB UI 删除现有 _Test / _Control, 再用同 base name 走普通 segment_persist
            - 选项 B: 用新 base name 走普通 segment_persist, 旧的保留
        → 反问用户选 A 还是 B
[round 3] user: 选 B, 命名 X_NoTC
        → segment_persist(name="X_NoTC", ...) — 普通 persist, 旧 _Test/_Control 保留
```

**禁止**: 发空 `tc` 块给 segment_persist_test_control —— facade 行为未定义。

## 2. 改比例

`segment_persist_test_control` 是**写**操作, 不是更新。改比例 = 创建一对新段, 不能修改旧的。

| user 意图 | planner 行为 |
|---------|------------|
| "把 test 改成 90" | 同 disable 一样: 让用户选(删旧 / 用新 name) |
| "再 60/40 跑一组" | 让用户给新 base name; 用 60/40 创建一对新段 |

## 3. 改组名

当前 facade 派生组名 = `<base>_Test` / `<base>_Control`. 任意组名**不支持**.

| user 意图 | planner 回答 |
|----------|-------------|
| "test 组改名 ExperimentA" | "组名是从 base name 自动派生 '_Test' / '_Control' 后缀. 要让 test 组叫 'ExperimentA_Test', 请把 base name 改为 'ExperimentA'." |
| "control 组叫 Holdout" | 同上 — 不支持自定义后缀 |

`rephrase.py` 的 `latest_intent="update_test_control"` 会被触发, 但 facade 不支持; planner 必须明示限制.

## 4. 比例校验失败的话术

`validate` 返回的标准 error: `"Test/control split must be between 1% and 99% (e.g., 90% test / 10% control)."`

planner 转给用户时**保留**该话术 + 加上下文:

```
"你给的比例(test=120, control=-20) 不合法.
 测试/对照拆分必须满足:
   - 两个比例都在 1-99 之间
   - 加起来等于 100
 请给合法的比例, 例如 80/20 / 90/10 / 50/50."
```

## 5. 默认 80/20 的来源

| 用户消息 | 推断的 (test, control) |
|---------|----------------------|
| "做 test/control" + 无数字 | 80/20 (默认) |
| "做实验" + 无数字 | 80/20 |
| "做 A/B" + 无数字 | 50/50? **不要**，仍按 80/20 默认（本仓约定） |
| "做 holdout 10%" | test=90, control=10 |
| "control 留 5%" | test=95, control=5 |

（默认行为实现在 `tools/_test_control_logic.normalize_test_control`）

## 6. 多次 confirmation

governance summary 中显式列拆分:

```
即将创建 'Health_2026Q1' 拆分:
  Test 组: Health_2026Q1_Test (80%)
  Control 组: Health_2026Q1_Control (20%)
  估总规模 ~8,754
确认?
```

用户回 "降到 70/30" → 不算 confirmation, 走 normalize/validate(更新 → confirmation 重发).
用户回 "确认" → 调 persist.

**不要**省 confirmation summary。即使用户明确给了 test/control 数字, 也要先看一遍。

## 7. base name 含 _Test / _Control 后缀

用户给 `name="MySegment_Test"` —— 是冲突? 还是用户故意?

planner 行为:

- 派生时 facade 会得到 `MySegment_Test_Test` / `MySegment_Test_Control` —— 命名很怪
- 反问用户: "你给的 base name 已经包含 '_Test' 后缀. 派生出来会是 'MySegment_Test_Test'. 是否想去掉后缀, 用 'MySegment'?"

不要自动去掉 —— 让用户决定。

## 8. base name 长度边界

facade name 上限 80 字符. `<base>_Control` 后缀 8 字符 → base ≤ 72。

planner 检查:

- `len(name) > 72` + 用户要 test/control → 反问让用户缩短

## 9. count 与 test/control 的关系

调 `segment_count(segment_definition_resource_ref="segment_compile_rules")` 返回的 count 是**总 segment**(未拆分前). 拆分后:

- Test 段实际人数 ≈ total × (test_pct / 100)
- Control 段实际人数 ≈ total × (control_pct / 100)

facade 计算时会 deterministic hash by RAMP_ID, 所以分配稳定。planner 在 governance summary 中可显示估计:

```
估总规模 ~10,000
  → Test 组 ~8,000 (80%)
  → Control 组 ~2,000 (20%)
```

## 10. 持久化失败回滚

如果 segment_persist_test_control 返回 facade 4xx, 没有创建任何东西(原子性). planner 报错给用户即可, **不需要**手动清理.

## 11. 与 distribution 的边界

本 feature **不**做激活 / distribution. test/control 段 persist 完后:

- 两个子段都进入 `Calculating Size`
- 等 `READY` 后由其它 agent 或 USB UI 做 distribution
- distribution 时, 两个子段独立投放(用户在 DSP 端配置不同 creative)

不要在本 feature 内涉及 `create_distribution` —— 出本 agent 范围。
