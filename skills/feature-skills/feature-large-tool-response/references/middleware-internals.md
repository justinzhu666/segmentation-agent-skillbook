# Reference: ResourceMiddleware 内部细节

`shared.middleware.ResourceMiddleware` 与配套 `compact_resource_tool_message` / `expand_tool_call_args_for_executor` / `_find_field` 的实现细节. 给排查 "_resource_ref 注入失败 / 缓存没生效 / available_fields 形状奇怪" 的工程师用.

## 模块结构

```
core/shared/middleware/
├── __init__.py                            # exports
├── resource_middleware.py                 # ResourceMiddleware 主类
├── tool_resource_payload.py               # 工具函数 _find_field / _summarize_fields / compact_resource_tool_message / expand_tool_call_args_for_executor
└── (其它 middleware)
```

入口:

```python
from shared.middleware import (
    ResourceMiddleware,
    compact_resource_tool_message,
    expand_tool_call_args_for_executor,
)
```

## ResourceMiddleware 行为

LangGraph `create_deep_agent` 接受 `middleware: List[Middleware]`. `ResourceMiddleware` 在 ToolNode 前后挂钩:

```
[Planner LLM] → AIMessage(tool_calls=...) → [ResourceMiddleware.before_tool] → [ToolNode] → [ResourceMiddleware.after_tool] → [Planner LLM]
```

`before_tool`:
- 扫 AIMessage.tool_calls[*].args
- 对每个以 `_resource_ref` 结尾的 key, 用 `expand_tool_call_args_for_executor` 把它替换为 cached payload 内部字段

`after_tool`:
- 拿 ToolMessage.content (JSON 字符串)
- `len(content) > self._size_threshold` (默认 2000) ?
  - 是: 把 parsed payload 写入 state["resources"][tool_name]; 替换 ToolMessage.content 为 `compact_resource_tool_message(...)`
  - 否: 不动

## `_find_field(field_name, payload)`

递归找字段:

```python
def _find_field(field_name, payload):
    if isinstance(payload, dict):
        if field_name in payload:
            return payload[field_name]
        for v in payload.values():
            result = _find_field(field_name, v)
            if result is not None:
                return result
    elif isinstance(payload, list):
        for item in payload:
            result = _find_field(field_name, item)
            if result is not None:
                return result
    return None
```

**严格按字段名匹配**, 不支持:

- 点号路径 (`output_data.search_results` 不行 — 直接传 `search_results` 即可)
- 通配符
- 类型过滤(找到第一个匹配就返回, 不论类型)

→ 命名冲突时(payload 中多处出现同名字段)只返回**第一个**(BFS 顺序由 dict iteration 决定, 实际上是 insertion order).

## `_summarize_fields(payload, depth=3)`

自动生成 `available_fields` 描述, 供 planner 看 compact message 时知道 payload 里有什么:

```python
# 简化版
def _summarize_fields(payload, depth=3):
    if depth <= 0:
        return "..."
    if isinstance(payload, dict):
        return {k: _summarize_fields(v, depth-1) for k, v in payload.items()}
    elif isinstance(payload, list):
        if not payload: return []
        return [_summarize_fields(payload[0], depth-1), "..."]
    else:
        return type(payload).__name__
```

输出形如:

```jsonc
{
  "output_data": {
    "search_results": ["dict", "..."],
    "ddl_schemas": ["str", "..."],
    "total_results": "int"
  },
  "source_warning": "str"
}
```

让 planner 知道:

- `search_results` 是 list of dict → 可用 `search_results_resource_ref`
- `total_results` 是 int → 可读但不必传 `_resource_ref`(int 不能引用)

## `compact_resource_tool_message(tool_name, payload, size_threshold)`

返回**新的** ToolMessage.content(JSON string):

```jsonc
{
  "tool_name": "segment_search_metadata",
  "cached": true,
  "size_bytes": 5432,
  "available_fields": {
    "output_data": { "search_results": ["dict", "..."], ... }
  },
  "hint": "Response cached as resource. To pass cached fields to the next tool, use <field>_resource_ref='segment_search_metadata'. Example: search_results_resource_ref='segment_search_metadata' to pass output_data.search_results into the next tool's search_results param."
}
```

`hint` 是给 planner LLM 看的 —— 注意它显式说 `<field>_resource_ref` 这种用法.

## `expand_tool_call_args_for_executor(tool_name, args, resources)`

```python
def expand_tool_call_args_for_executor(tool_name, args, resources):
    new_args = {}
    for key, val in args.items():
        if key.endswith("_resource_ref") and isinstance(val, str):
            field_name = key[:-len("_resource_ref")]   # strip suffix
            resource_payload = resources.get(val)
            if resource_payload is None:
                # cached resource not found - keep original (will likely error in tool)
                new_args[field_name] = val
                continue
            found = _find_field(field_name, resource_payload)
            if found is None:
                new_args[field_name] = None
            else:
                new_args[field_name] = found
        else:
            new_args[key] = val
    return new_args
```

注意:

- key 严格 `_resource_ref` 后缀(单数, 小写)
- 找不到 resource → 保留原始字符串作为参数(工具会得到 string 而不是预期 type → 报错)
- 找不到字段 → 传 None 进工具(工具应处理 None case 或显式抛错)

## size_threshold 调优

默认 2000 字符. 调整理由:

| 场景 | 建议 |
|------|-----|
| 小型部署, context 不紧张 | 提高到 5000 — 减少 cache 间接性 |
| 大型 thread, 多轮调用 | 降低到 1000 — 更多缓存, 更少 messages 累积 |
| 单测 / debug | 设 0 — 强制缓存所有响应; 便于测 cache 路径 |

env 暴露(若需要):

```python
RESOURCE_MIDDLEWARE_SIZE_THRESHOLD = int(os.getenv("RESOURCE_MIDDLEWARE_SIZE_THRESHOLD", "2000"))
```

(当前实现可能 hard-code; 改造时加 env override)

## 与 InjectedState 的区别

| 机制 | 用法 | 何时选 |
|------|------|------|
| `*_resource_ref` + middleware | planner 显式传 ref | 跨工具传 cached payload 主流 |
| `Annotated[Dict, InjectedState("resources")]` | 工具签名直接拿 state | 工具内部需访问多个资源 / 不让 planner 显式管时 |

当前 segmentation_agent 用法:

- `*_resource_ref`: `segment_generate_rules_constrained` (search_results, base_sql), `segment_count` / `segment_preview` / `segment_persist` / `segment_persist_test_control` (segment_definition)
- `InjectedState`: `segment_compile_rules` (从 resources 自动构造 maps), `segment_load_edited_definition` (用 Command 写 resources)

## 调试 checklist

| 症状 | 排查 |
|------|------|
| compact 没出现 | payload 长度 < 2000? 检查实际长度 |
| 工具收到字符串而非 list | resource_ref 字符串错; 或 resource 没生成(前序工具失败) |
| 工具收到 None | `_find_field` 找不到该字段 — 检查 payload 实际结构(读 state) |
| `available_fields` 缺字段 | `_summarize_fields` depth 不够; 当前 depth=3 应够大多数 case |
| 同 thread 多次 search 后, 旧 search 数据被覆盖 | 这是设计 — 同名工具 cache 只保留最新; planner 想保留多个 search 结果, 用不同 query 一次性收集 |

## Snapshot for evals

在 evals/fixtures/ 中可以放 cached payload 的 mock JSON, 让评估时无需真调下游 service. 模拟过程:

1. 让 evaluator 把 `state["resources"]["segment_search_metadata"]` 预设为 fixture JSON
2. 跑 planner 后续步骤
3. 断言 planner 用 `search_results_resource_ref="segment_search_metadata"`

详见 [../../../eval-schema.yaml](../../../eval-schema.yaml).

## 相关代码

- `core/shared/middleware/resource_middleware.py`
- `core/shared/middleware/tool_resource_payload.py`
- `agents/segmentation_agent/segment_build_graph._state_with_expanded_resource_refs` (有些 legacy 路径)
- `agents/segmentation_agent/segment_build_graph.SYSTEM_PROMPT` Resource Caching 段(给 LLM 的提示)
