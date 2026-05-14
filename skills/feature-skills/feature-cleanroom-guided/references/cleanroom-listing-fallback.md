# Reference: cleanroom 列表 fallback

`feature-cleanroom-guided` SKILL.md 假定有 `list_cleanrooms_for_org()` 工具，但当前 agentic-core **没有**抽出。本文档说明 fallback 实现，以及未来引入专用 `list_cleanrooms` 工具后的替换路径。

## 当前 fallback: 用 search_metadata

```
segment_search_metadata(query="cleanroom")
  → results 中 _source_type=='cleanroom' 的资产
  → group_by _source_name → distinct cleanroom 列表
```

特点 / 限制：

- 只能拿到**有资产**的 cleanroom；空 cleanroom 看不到
- 拿不到 cleanroom 元数据（party_type / 描述 / 数据完整性）
- score 由 search 决定 —— 与 cleanroom 实际"主题"无关

→ 仅用于 cold-start 阶段给用户大致选，不保证完整覆盖。

### 实现伪代码

```python
def list_cleanrooms_fallback(query="cleanroom"):
    raw = call_tool("segment_search_metadata", {"query": query})
    cleanrooms = {}
    for r in raw["output_data"]["search_results"]:
        if r["_source_type"] == "cleanroom":
            name = r["_source_name"]
            if name and name not in cleanrooms:
                cleanrooms[name] = {
                    "name": name,
                    "asset_count": 0,
                    "any_asset_id": r["id"],
                }
            if name:
                cleanrooms[name]["asset_count"] += 1
    return list(cleanrooms.values())
```

### Fallback 输出形状

```jsonc
[
  {"name": "CR_Retail_2P_2026", "asset_count": 5, "any_asset_id": "01J..."},
  {"name": "CR_3P_Lifestyle",   "asset_count": 12, "any_asset_id": "01J..."},
  {"name": "CR_Self_Serve_1029","asset_count": 3,  "any_asset_id": "01J..."}
]
```

`party_type` 缺失 —— planner 可在文案中标 "(party type unknown)" 让用户自己根据名字判断（`_2P` / `_3P` 等命名约定）。

### 多次 fallback 查询

如果一次 `search_metadata(query="cleanroom")` 命中不到所有 cleanroom（catalog index 限制），planner 可：

1. 用更通用的 query 再查一次：`query="data"` / `query="dataset"`
2. 合并去重 by name

但这是兜底 —— 全覆盖需要专用 endpoint。

## 未来的目标 API

预期专门工具 `list_cleanrooms`：

```
list_cleanrooms(org_id?: str, party_types?: List[str]) -> str (JSON)
```

返回：

```jsonc
{
  "cleanrooms": [
    {
      "id": "01J...UUID",
      "name": "CR_Retail_2P_2026",
      "party_type": "SECOND_PARTY",
      "status": "READY",
      "asset_count": 12,
      "owner_org": "...",
      "description": "...",
      "last_updated": "2026-05-01"
    }
  ]
}
```

planner 行为切换：

| 当前 fallback | 专用 endpoint 后 |
|------|----------|
| `segment_search_metadata(query="cleanroom")` + 抽取 | `list_cleanrooms()` 直接 |
| 拿不到 party_type → 标 unknown | 直接显示 SECOND_PARTY / THIRD_PARTY |
| 拿不到完整列表 | 完整列表 |

## 切换 SOP

1. 工具实现完成后，添加 `tools/list_cleanrooms.py` 与导出
2. 把本 feature SKILL.md 中"Phase 1" 步骤从 fallback 改为 `list_cleanrooms()`
3. 把本 reference 标为 deprecated，保留作为 endpoint 不可用时的兜底
4. 更新 evals scenarios.yaml 用真实 endpoint

## 用户视角文案

不论用哪个 endpoint，给用户的展示都应统一：

```
我看到你可以访问 N 个 cleanroom:
  1. <name1> (party_type, 简要描述)
  2. <name2> (party_type, 简要描述)
  ...

你想用哪一个? 也可以说 'use my data' 切到 dataset 路线.
```

当前 fallback 时，party_type 与描述可能缺失，用 "未指明" 占位：

```
1. CR_Retail_2P_2026 (party_type: 未指明 — 从名字推测可能是 2P)
```

## 决策点：看不到任何 cleanroom 时

| 原因 | 处理 |
|------|------|
| 当前 org 没 cleanroom | 提示 + 提供 dataset 路线 |
| token / org id 缺失 | failure-modes #1，让用户重登 |
| `segment_search_metadata` 失败 | 同上 |
| catalog 中 cleanroom 都没 BUILD_SEGMENTS 权限 | 让用户找 admin 申请权限 |

## 与 source_warning 检查的协同

`feature-cleanroom-guided` 与 `feature-dataset-combination` 是互补的：

1. **cleanroom-guided** 在用户**还没**选数据源时帮选
2. **dataset-combination** 在用户选完 + 搜索后发现**混源**时让其重选

两者都用 `_source_type` 字段做决策 —— 该字段由 `segment_search_metadata` 自动注入（基于 catalog `properties.datasetMetadata` / `cleanRoomMetadata`）。

## 测试

evals scenarios 建议：

- cold-start 给用户列 3 个 cleanroom
- 用户回 "1" → planner 正确解析编号 → user_summary 加 cleanroom 名
- 用户回 "都不要" → 切到 dataset 路线
- token 失效 → 报错并停下
