# Reference: count 边界

`segment_count` 调 USB facade `/v4/segments/binaryTree/count` 时可能遇到的边界响应。

## 1. 大数 / 小数

| count 范围 | planner 显示话术 |
|-----------|---------------|
| 0 | "估算 0 RampID —— segment 当前条件没有匹配的客户. 建议拓宽条件." |
| 1 - 100 | "估算 ~N RampIDs —— 规模偏小, 可能不利于激活. 建议拓宽." |
| 100 - 10,000 | "估算 ~N,NNN RampIDs." |
| 10,000 - 1,000,000 | "估算 ~N.NK / N.NM RampIDs."(千分位) |
| > 1,000,000 | "估算 ~N.NM RampIDs —— 规模较大. 是否要收紧?" |

## 2. Privacy Minimum

USB facade 在 count < privacy threshold(通常 50 或 100)时返回：

```jsonc
{ "count": <small>, "below_privacy_minimum": true }
```

或某些版本只返回：

```jsonc
{ "below_privacy_minimum": true }
```

(无 count 字段)

planner 处理：

- **必须**告知用户："segment 触发隐私下限, 不能激活. 必须拓宽条件."
- 触发 [feature-enrichment-segment-recommendation](../../../feature-skills/feature-enrichment-segment-recommendation/SKILL.md) 的 **强制** 分支(不是可选推荐)
- **禁止**对外伪造 count 数字给用户

## 3. facade `status: pending`(异步)

某些 facade 版本对未计算完的 segment 返回：

```jsonc
{ "status": "pending", "job_status": "running", "retry_after_seconds": 30 }
```

当前 `segment_count` 实现是**同步阻塞 30s**，HTTPX timeout 后返回 5xx。改造方案（若引入异步轮询）：

- 工具自身做最多 90s polling
- planner 不要循环调 count(浪费 token 又被 facade dedup 30s)

## 4. HTTP 错误码

| 码 | 含义 | 处理 |
|----|------|------|
| 200 | success | 读 count |
| 400 | segment_definition 非法 | 检查 compile_rules 输出是否真合法 |
| 401 | token 过期 | failure-modes #1 |
| 403 | org 无权限对该资产做 count | 让用户换数据源 |
| 404 | endpoint 不存在(罕见) | 检查 SEGMENT_BUILDER_URL env |
| 408 / 504 | facade 超时 | 重试 1 次；仍超时 → 提示用户稍后再试 |
| 500 / 502 / 503 | facade 内部错 | 重试 1 次 |

## 5. count 与 estimate_segment_size 的关系

两种估算路径并存：

- **同步 `binaryTree/count`**（本工具）：不依赖 segment 已创建；适合"创建前预估"
- **异步 `estimate_segment_size(segment_id)`**：依赖 segment 已 persist；用于"创建后看真实计算"

本工具走前者，仅"预估"。Persist 之后真实人数以 USB UI 显示为准。

## 6. 同 thread 内多次 count

facade 内部 dedupe 5 分钟内同 segment_definition 的 count 请求。所以：

- 短时间内重复调返回相同值 —— 不要以为 facade 慢，可能 cache 命中
- segment_definition 改了(`segment_load_edited_definition` 写入)→ cache miss, 重新算

planner 不需要主动管缓存 —— facade 替你做。

## 7. 当 segment_definition 含 not_supported_reasons

```jsonc
state["resources"]["segment_compile_rules"] = {
  "success": true,
  "segment_definition": {...},
  "not_supported_reasons": ["EXCEPT_NOT_AT_TOP_LEVEL"]
}
```

facade 通常会拒接(4xx)。Planner 在调 count 前应**先**告知用户 `not_supported_reasons`，问要不要 regenerate。直接调 count 多半 4xx。

## 8. 边界小数 / 整数

facade 偶尔返回 `count` 为字符串 `"1234"`(legacy json 序列化)。`segment_count` 当前实现：

```python
return json.dumps({"success": True, "count": data.get("count", data)})
```

把整个 `data` 当 count 返回是 fallback。Planner 拿到 count 字段时应做 type 检查：

```
if isinstance(count, int): ...
elif isinstance(count, str): int(count)
else: 报错
```

## 测试覆盖

git status 中已有 `test_segment_count.py`(用户已加单元测试)。覆盖范围：

- 正常 count 返回
- 失败响应形状
- segment_definition 缺失时的 error path

补充推荐：

- 添加 privacy_minimum mock(facade 返回此字段)
- 添加 timeout / 5xx 重试
