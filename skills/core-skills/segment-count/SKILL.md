---
name: segment-count
description: "可选 — 估算 segment 命中人数, 调 USB facade /v4/segments/binaryTree/count. 仅在用户明确询问 audience size / count / 多少人 / 估算时调用. Prerequisite: segment_compile_rules 已成功(或 segment_load_edited_definition 已覆盖该 key). Trigger: '用户问 size / count / 多少 RampID / 估人数 / how many'."
user-invocable: false
disable-model-invocation: false
---

# segment-count

## 目标

调用 USB Segment Builder Facade `POST /v4/segments/binaryTree/count` 估算 segment 命中的 RampID 人数。结果用于：

## 触发条件

planner 主动调用本工具的**全部触发**：

- 用户文本含 `size`, `count`, `多少`, `估算`, `audience`, `how many`, `规模`, `人数`, `命中`, `覆盖`
- governance checkpoint 之前 planner 想给用户主动报数(可选 — 不报也合法)
- dual options Phase C 时分别给 A / B 报数(可选)

**不要触发**：

- 用户没问 size —— 不要主动 count(浪费 token + facade 调用)
- `segment_compile_rules` 失败 / `not_supported_reasons` 非空 —— 先解决 compile

## 输入

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `segment_definition_resource_ref` | str | 推荐 | 通常 `"segment_compile_rules"`(也包含被 `segment_load_edited_definition` 双写覆盖的情况) |
| `config` | `RunnableConfig` | 自动 | LR token / org id |

由 `ResourceMiddleware` 注入后工具内部拿到 `segment_definition: Dict`。

## 输出

成功：

```jsonc
{ "success": true, "count": 12345 }
```

失败：

```jsonc
{ "success": false, "error": "HTTP 5xx: ..." }
```

## 调用规范

```
segment_count(segment_definition_resource_ref="segment_compile_rules")
```

返回响应通常 < 500 字符(只有一个数字)，**不会**被 `ResourceMiddleware` 缓存 —— planner 直接读 `count` 字段即可。

## 决策树

```
用户问 "多少人 / size / 多大量 / how many" ?
├── segment_compile_rules 已成功(payload 含 segment_definition) ?
│   ├── 是 → segment_count(segment_definition_resource_ref="segment_compile_rules")
│   └── 否 → 先 compile, 再 count
├── segment_count 返回 success == true ?
│   ├── 是 → 直接告诉用户 count(可加千分位)
│   └── 否 → 看 HTTP 状态码, 进 failure-modes #11
```

## 示例

```
user: 这条 segment 大约多少人?
planner:
  segment_count(segment_definition_resource_ref="segment_compile_rules")
  → {"success": true, "count": 8754}
回话: "当前 segment 估计命中 ~8,754 个 RampID."
```

## 约束

- **不是 persist 的前置** —— 用户没问就不调
- 同一 thread 内多次 count 通常返回同一值(facade 内部缓存)；如果 segment_definition 被 `segment_load_edited_definition` 改了，会重新算
- 同一轮 dual options 中可对 A / B 分别 count(每次 compile 后立刻 count，再编译下一个)
- 不要把 count 结果传给其它工具(它只用于显示)

## 失败模式

参考 [../../shared/failure-modes.md](../../shared/failure-modes.md) #11。

- 401/403 不重试
- 5xx 重试 1 次
- 404(罕见 —— 通常是 segment_definition 缺失或非法) → 检查 compile_rules 是否真成功

## References

- [references/edge-cases.md](references/edge-cases.md) — 大数 / 空段 / privacy minimum / mixed source 边界

## 相关代码

- `tools/segment_count.py`
- 鉴权 `tools/_lr_auth.py`
- facade: `${SEGMENT_BUILDER_URL}/v4/segments/binaryTree/count`
