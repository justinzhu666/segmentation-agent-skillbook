# Reference: 数据源混合规则细节

`feature-dataset-combination` 强制的三条混源规则的完整决策逻辑 + 边界。SKILL.md 给主线; 此文档给 corner cases.

## 三条规则(来自 `constraints.get_data_constraints_prompt`)

1. **2P 数据 不能** 与 **3P 数据** 在同一 SQL 内组合
2. **dataset 表 不能** 与 **cleanroom 表** 在同一 segment 内
3. 用户要混 → 拆两条 segment

## `_source_type` 与 `party_type` 的关系

| catalog 元数据 | `_source_type` | `party_type` |
|--------------|----------------|--------------|
| `properties.datasetMetadata` 非空 | `dataset` | 通常是 first-party(`1P`), 但偶尔 metadata 不全 |
| `properties.cleanRoomMetadata` 非空 | `cleanroom` | `SECOND_PARTY` (`2P`) 或 `THIRD_PARTY` (`3P`) |
| 两者都空 | `unknown` | 未知 |

→ `_source_type` 只区分 dataset / cleanroom; **party_type** 单独要从 cleanroom 元数据 / 命名约定推。

## 完整决策表

| 混源类型 | 允许? | 检测信号 | planner 动作 |
|---------|------|---------|------------|
| 全 dataset | 允许 | `_source_type` 全 dataset | 继续 |
| 全 cleanroom 且同 party_type | 允许 | `_source_type` 全 cleanroom + party 一致 | 继续 |
| 全 cleanroom 但跨 party(2P + 3P) | **禁** | cleanroom 但 party 不同 | 让用户选一个 party |
| dataset + cleanroom | **禁** | source_warning 触发 | 让用户选源 |
| dataset + unknown | **禁**(unknown 当不可信) | search 结果含 unknown | 让用户确认 / 重新查 |
| cleanroom + unknown | **禁** | 同上 | 同上 |

## 检查点 A: search_metadata 之后

`segment_search_metadata` 自动设 `source_warning`:

```python
mixed_sources = len(dataset_tables) > 0 and len(cleanroom_tables) > 0
if mixed_sources:
    source_warning = "WARNING: Results contain BOTH dataset and cleanroom tables. ..."
```

注意：当前实现**只**检 dataset vs cleanroom, **不**检 2P vs 3P 跨 party_type. 这是缺陷 —— 若 search 返回两个不同 party 的 cleanroom 表(都 `_source_type=cleanroom`), `source_warning` 不会触发. 需要 planner 二次检查.

二次检查伪代码:

```python
cleanroom_tables = [r for r in sr if r["_source_type"] == "cleanroom"]
if cleanroom_tables:
    parties = set()
    for r in cleanroom_tables:
        cr_meta = r.get("properties", {}).get("cleanRoomMetadata", {})
        party = cr_meta.get("partyType") or infer_from_name(r["_source_name"])
        parties.add(party)
    if len(parties) > 1:
        # 触发 2P/3P 混合警告
        planner_warn_user(...)
```

## 检查点 B: generate 之后

`engine_compliance` 评分维度会把跨源 SQL 判 ≤ 3 分(违反 `data constraints`). 多数情况下生成器会避免 —— 因为 prompt 末尾已附 `get_data_constraints_prompt()`.

但 generator 偶尔会犯错 → evaluator 否决 → retry。Planner 可在 evaluator notes 中看到具体违反点.

## 检查点 C: compile 之后

`segment_compile_rules` 不主动检查混源 —— compile 阶段拿到的就已是 best_sql, 引用的表 / source 应该都已被 evaluator 校验过. 但作为防御性:

```python
# planner 可选 防御性检查
audience_ids = extract_all_audience_ids(segment_definition)
sources = [search_results_lookup(aid)._source_type for aid in audience_ids]
if len(set(sources)) > 1:
    # 报错给用户, 拒绝 persist
```

## 拆两条 segment 的标准流程

用户两者都要时:

```
user: 我两个 cleanroom 都用, CR_A (2P) 和 CR_B (3P)

planner:
  - 提示: "2P 和 3P 不能混在同一 segment, 但可以分两条创建后在 DSP 端合并"
  - 反问: "先建哪一条? CR_A (2P) 还是 CR_B (3P)?"
user: CR_A

planner:
  - 走 feature-create-segment, 限定 CR_A
  - segment_persist(name="X_2P", ...)
  - 询问: "X_2P 已创建. 现在建 CR_B (3P) 的那条吗?"
user: 是

planner:
  - 走 feature-create-segment, 限定 CR_B
  - segment_persist(name="X_3P", ...)
  - 告诉用户两个 segment_id, 让其在 DSP 端做 union
```

**禁止**: 在同一 thread 内强行合并两个不同 source —— 不论用户怎么说.

## party_type 推断

cleanroom party_type 不在 search_results 顶层, 要从 cleanroom 元数据拿:

```python
cleanroom_meta = asset.get("properties", {}).get("cleanRoomMetadata", {})
party = cleanroom_meta.get("partyType")  # "SECOND_PARTY" / "THIRD_PARTY" / 缺失
```

缺失时按命名约定推:

| 名字含 | 推 party |
|--------|---------|
| `_2P_` / `_SP_` / `2nd_party` | SECOND_PARTY |
| `_3P_` / `_TP_` / `3rd_party` | THIRD_PARTY |
| 其它 | unknown |

→ planner 给用户列时显式标注:

```
1. CR_Retail_2P_2026 (推测 2P, 基于命名)
2. CR_3P_Lifestyle (推测 3P, 基于命名)
```

让用户纠错.

## 与其它 feature 的协同

- [feature-cleanroom-guided](../../feature-cleanroom-guided/SKILL.md): 用户没数据源时, 把 cleanroom 列表呈现, 强制只选一个
- [feature-create-segment](../../feature-create-segment/SKILL.md): main flow 中检查点 A 触发本规则
- [feature-multi-round-edit](../../feature-multi-round-edit/SKILL.md): 编辑回写后不可加跨源条件 —— 让用户检查 base segment 来源

## constraints.py 配置点

```python
_DEFAULT_DATA_RULES = (
    "2P (second-party) data CANNOT be combined with 3P (third-party) data in the same SQL query.",
    "Dataset tables and Cleanroom tables CANNOT be mixed in the same segment. ...",
    "If the user needs both 2P and 3P data, or both dataset and cleanroom tables, create TWO separate segments instead of one.",
)

def get_data_constraints_prompt(custom_rules: Optional[List[str]] = None) -> str:
    ...
```

`custom_rules` 钩子允许未来按 org / 按请求注入额外约束 —— 例如某 org 禁某些数据源组合.

## 测试覆盖

evals scenarios:

- search 返回纯 dataset → 继续, 无 source_warning
- search 返回 dataset+cleanroom → 触发 source_warning, planner 让用户选
- 用户选 dataset → 继续, 第二次 search 中已无 cleanroom
- 用户说"两个都要" → planner 拆两条 segment, 各自走 governance + persist
- 多个 cleanroom 跨 party → planner 二次检查触发警告
