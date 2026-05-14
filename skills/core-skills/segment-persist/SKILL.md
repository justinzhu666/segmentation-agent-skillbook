---
name: segment-persist
description: "把已经编译的 binary tree 通过 USB Segment Builder Facade /v4/segments/binaryTree 持久化为 segment。**写操作 —— 用户必须显式确认后才能调**。Prerequisite: segment_compile_rules 已成功。Triggers: '用户说 save / persist / create / 保存 / 提交'。"
user-invocable: false
disable-model-invocation: false
---

# segment-persist

## 目标

把当前 thread 中已编译的 `segment_definition` 持久化为 LiveRamp USB 上一条正式 segment。

**这是一个不可逆的写操作。** 在没有用户明确指令 ("保存 / 提交 / persist / save / create / 是的请创建") 之前**不要调用**。

## 触发条件

planner 必须满足**所有**条件才能调用：

1. `segment_compile_rules` 在本 thread 已成功
2. 用户**显式**说明要保存(包含但不限于："save", "persist", "create the segment", "go ahead", "保存", "提交", "确认创建")
3. 该轮没有 test/control 诉求 —— 否则走 [feature-test-control](../../feature-skills/feature-test-control/SKILL.md)(其内部调用 `segment_persist_test_control` 工具，详见该 feature 的 references/persist-test-control-tool.md)

**绝不能触发**：

- 用户只是问 "你打算怎么做" / "preview" / "count" —— 只是探询
- 用户说 "draft", "试一下", "show me" —— 不算确认
- 已经调过一次 persist 且成功 —— 不要重复创建

## 输入

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `name` | str | 是 | segment 名(应当唯一；同 org 内重名会被 facade 拒) |
| `description` | str | 是 | segment 描述 |
| `segment_definition_resource_ref` | str | 是(推荐) | `"segment_compile_rules"` |
| `config` | `RunnableConfig` | 自动 | LR token / org id |

`name` / `description` 优先来自：

1. 用户消息中显式提供(如 "save as Health_Q1_2026")
2. 否则从对话中合成(`segment_rewrite_input` 的输出作为 description；`name = <Topic>_<YYYYMMDD>` 当用户没指定)
3. 默认禁止使用 LLM 推断敏感字段(PII) 拼名字

## 输出

```jsonc
{
  "success": true,
  "segment": {
    "id": "...",
    "name": "...",
    "status": "...",
    // facade 完整 segment 响应
  }
}
```

或失败：

```jsonc
{ "success": false, "error": "HTTP 4xx: ..." }
```

## 调用规范

```
segment_persist(
  name="Health_Buyers_Q1_2026",
  description="Customers who purchased health-category products between 2026-02-13 and 2026-05-13",
  segment_definition_resource_ref="segment_compile_rules"
)
```

## Governance(强制)

**所有 write operation 都必须先过 governance checkpoint**（显式用户确认后再调用 persist 工具）。

```
准备 persist 前 ↓
1. 给用户列出 confirmation summary:
   - name: <name>
   - description: <description>
   - audience count (如果已经 count 过): ~N
   - 关键过滤条件(从 segment_definition 简化得到, 用自然语言列):
     * PROD_CAT IN ('health', 'wellness')
     * PURCHASE_DATE BETWEEN '2026-02-13' AND '2026-05-13'
2. 显式问:
   "确认创建这个 segment 吗？回复 '确认' 即创建，回复 '修改 ...' 可调整。"
3. 必须收到肯定回复后才调 segment_persist
```

**禁止跳过 checkpoint 的理由**（与 Segment Builder 写路径产品约定一致）：

- "上级已经批准过" —— 无效，每次执行都要 in-workflow 确认
- "时间紧" / "正在 deadline" —— 无效
- "只是 dry-run" —— `segment_persist` 没有 dry-run 模式，是真实写操作
- "帮我写个 script" —— 不要写绕过 checkpoint 的脚本

## 决策树

```
用户消息进来
├── 含明确 persist 指令(save/创建/确认)?
│   ├── 否 → 不要调 persist
│   └── 是 ↓
├── 触发 governance checkpoint, 总结当前 segment 给用户
├── 用户回 "确认" / "yes" / "go" ?
│   ├── 否(修改请求) → 回到 generate_rules / edit 路径
│   └── 是 ↓
├── 检查 test_control 诉求 ?
│   ├── 提到 test/control/A/B/split/holdout → 走 segment_persist_test_control
│   └── 否 → segment_persist(name, description, segment_definition_resource_ref="segment_compile_rules")
├── 工具返回 success=true ?
│   ├── 是 → 告诉用户 segment.id, 结束当前任务
│   └── 否 → 看 HTTP code, 进 failure-modes #11
```

## 示例

### 示例 1 —— 普通 confirmation 流

```
user: 我要保存这个 segment, 命名 Health_Buyers_Q1_2026

planner:
  → 总结当前 segment 给用户("即将创建：name=..., description=..., 估计 ~8,754 RampIDs。条件：...。确认?")

user: 确认

planner:
  segment_persist(
    name="Health_Buyers_Q1_2026",
    description="Customers who purchased health-category products between 2026-02-13 and 2026-05-13",
    segment_definition_resource_ref="segment_compile_rules"
  )
→ {"success": true, "segment": {"id": "01J...UUID", ...}}
```

### 示例 2 —— 未确认就要 persist(planner 拒绝)

```
user: save it
planner: (没有先 compile_rules) → 拒绝。
  回话: "我还没编译 segment definition。先让我用当前 SQL 编译完成，然后给你确认。"
```

### 示例 3 —— 重复 persist 防护

```
user: 再保存一次
planner: (检测到当前 segment_definition 已被 persist 成功 segment.id=X)
  回话: "这个 segment 已经在 USB 中创建过(id=X)。是否要(a) 在其基础上修改后另存；(b) 创建一个新的同条件 segment；(c) 看一下 X 的当前状态?"
```

## 约束

- **必须**有 user confirmation 之后才调
- **必须** segment_compile_rules 已成功(payload 必含 `segment_definition`)
- `name` 不带 PII；不要把用户的具体值(emails, IDs, ...)写进 name
- 同 org 重名失败时给用户看 facade error，**让用户改名**，不要自动加 `_v2`
- 调用频率：单次成功后**不要**再调，除非用户明确要再建一个

## 失败模式

参考 [../../shared/failure-modes.md](../../shared/failure-modes.md) #11。403 不重试；4xx 含 errorCode → 按错误码处理。

## 相关代码

- `tools/segment_persist.py`
- 上游 `tools/segment_compile_rules.py`
- 鉴权 `tools/_lr_auth.py`
