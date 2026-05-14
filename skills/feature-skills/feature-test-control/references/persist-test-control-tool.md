# Reference: persist-test-control 工具细节

`segment_persist_test_control` 是 `feature-test-control` 的最终执行工具，单独抽出参数 / 校验 / 派生规则在此。Planner 主流程见 [../SKILL.md](../SKILL.md)。

## 工具签名

```
segment_persist_test_control(
  name: str,                                          # 基础 segment 名
  description: str,
  segment_definition_resource_ref: str,               # "segment_compile_rules"
  test_percentage: Optional[int] = None,              # 1-99
  control_percentage: Optional[int] = None,           # 1-99
  enabled: bool = True
) -> str  # JSON
```

## 归一化(`_test_control_logic.normalize`)

| 用户输入 | 归一化结果 |
|---------|-----------|
| `enabled=false` | `{}` (等同普通 persist) |
| `test=80, control=None` | `test=80, control=20`(派生) |
| `test=None, control=20` | `test=80, control=20`(派生) |
| `test=None, control=None, enabled=true` | 默认 `test=80, control=20` |

实现在 `tools/_test_control_logic.normalize_test_control`。

## 校验（`_test_control_logic.validate`）

- `tc == {}` → 合法(等价 disable)
- enabled=true 时，`test` 和 `control` **同时**必须在 `[1, 99]` 区间内(整数)；任一为 0 / 100 / 非整数 → error
- `test + control` 必须 == 100

校验失败工具自身拦截：

```jsonc
{ "success": false, "error": "Test/control split must be between 1% and 99% (e.g., 90% test / 10% control)." }
```

## 组名派生(`_test_control_logic.to_usb_tc`)

```
<base_name>_Test
<base_name>_Control
```

`base_name` 来自 `name` 参数。base 为空时退化为 `"Test"` / `"Control"`(不应出现)。

当前 facade 不支持任意组名 —— 派生逻辑见 `tools/_test_control_logic.to_usb_tc`。

## 输出形状(成功)

```jsonc
{
  "success": true,
  "is_test_control": true,
  "tc": {
    "enabled": true,
    "input": [
      {"name": "<base>_Test",    "ratio": 0.8},
      {"name": "<base>_Control", "ratio": 0.2}
    ]
  },
  "segment": { /* facade 完整返回 */ }
}
```

## 与 `segment_persist` 的差异

| 维度 | `segment_persist` | `segment_persist_test_control` |
|------|-------------------|-------------------------------|
| HTTP endpoint | `POST /v4/segments/binaryTree` | 同 |
| body | `{name, description, binaryTree}` | `{name, description, binaryTree, tc}` |
| facade 返回 | 单个 segment | 父 segment + 两个子段(Test/Control)关联 |

二者**不可同时调用** —— 要么 enabled=false 走普通 persist，要么 enabled=true 走 test-control。

## 边界与错误

- 比例校验失败 → 工具不调 facade，直接返回 error
- facade 4xx 同名冲突 → 让用户改 base name
- facade 5xx → 重试 1 次
- segment_definition 必须**已编译** —— 通过 `_resource_ref` 注入

## 改组名的现实

| 用户诉求 | 当前可行 |
|---------|---------|
| 单独改 Test 组名 | 不可 —— 组名由 base name 派生 |
| 改整段 base name 同步改组名 | 可 —— 用新 base name 再调一次 persist_test_control 创建一对新段 |
| 单独改比例 | 当前 facade 不支持就地更新；只能重建一对 |

planner 收到这类请求应明示限制，让用户选(新建 / 保持) —— 不要默默执行 |

## 相关代码

- `tools/segment_persist_test_control.py`
- `tools/_test_control_logic.py`（`normalize` / `validate` / `to_usb_tc`）
