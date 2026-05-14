# Reference: 增量合并语义

multi-round-edit 中"用户在已有 segment 上加 / 减 / 改条件"如何映射到 generator 输出的 SQL。SKILL.md 给了一个速查表；本文档展开规则、决策、与 generator 提示词怎么写。

## 4 种合并语义

| 用户措辞 | 合并语义 | SQL 变化 |
|---------|---------|---------|
| `加 X` / `再加` / `also include` | **AND merge**(默认) | 在 base SQL 上 INTERSECT 新分支 |
| `or X` / `要么 X` / `union with` | **OR merge** | 在 base SQL 上 UNION 新分支 |
| `去掉 X` / `remove` / `去除 ...` | **DROP node** | 从 base tree 中删除指定 leaf / filter |
| `换成 X` / `replace ... with` | **REPLACE node** | 用新 leaf / filter 替换指定 |
| `but not X` / `except X` / `排除 X` | **EXCEPT merge**(顶层) | 在 base SQL 末尾加 `EXCEPT ...` |

**默认** = AND merge。当用户措辞模糊时按 AND 处理 + 在 confirmation summary 中明确显示, 让用户纠正。

## user_summary 写法

generator 看不到原始用户消息, 只看 `user_summary` + base_sql. **planner 必须把语义显式表达** 在 user_summary 里. 模板：

| 语义 | user_summary 模板 |
|------|-------------------|
| AND merge | `"add <new condition> to the existing segment (AND merge)"` |
| OR merge | `"union <new condition> with the existing segment (OR merge)"` |
| DROP | `"remove the <field>=<value> condition from the existing segment"` |
| REPLACE | `"replace the <field>=<old_value> condition with <field>=<new_value> in the existing segment"` |
| EXCEPT | `"exclude <new condition> from the existing segment (top-level EXCEPT)"` |

显式表达的好处：

- generator 不会幻觉删除 base 条件(AND merge 默认)
- evaluator 评分时能正确判断 polarity(避免 EXCEPT 与 AND 错位)
- evals scenario 中 expected.user_summary 可断言此模板

## 决策树(planner 怎么选)

```
用户消息中
├── 含"加 / 再加 / also / and / plus" 而无负向词 ?
│   ├── 是 → AND merge
│   └── 否 ↓
├── 含"or / 要么 / 任一" ?
│   ├── 是 → OR merge
│   └── 否 ↓
├── 含"去掉 / 移除 / drop / remove / 去除" ?
│   ├── 是 → DROP node
│   └── 否 ↓
├── 含"换成 / 改成 / replace / 替换" ?
│   ├── 是 → REPLACE node
│   └── 否 ↓
├── 含"but not / except / 排除 / 除...外" ?
│   ├── 是 → EXCEPT merge
│   └── 否 ↓
└── 默认 AND merge + 在 summary 中标 "(assumed AND merge)"
```

## DROP / REPLACE 的特殊性

generator 看到 `base_sql` + 用户要求 DROP / REPLACE 时, 必须**精确识别** base SQL 中的目标条件:

- 用户说 "去掉 age 限制" → generator 找 base SQL 中所有 `AGE` 相关 predicate, 全删
- 用户说 "把 state=CA 换成 state in (CA, NV)" → generator 找 STATE='CA' predicate, 替换

如果 generator 误判(删错或留错), evaluator 会给 `semantic_faithfulness` 低分 → 触发 retry。

为减少误判, planner 在 user_summary 中**复述目标条件的精确形式**:

```
不推荐: "去掉年龄"
推荐:    "remove the AGE BETWEEN 25 AND 40 condition from the existing segment"
```

## EXCEPT merge 的限制

base SQL 已经有 `EXCEPT` 时(顶层) → 不能再加一个 EXCEPT(引擎只允许 1 个). 处理：

1. planner 检测 base_sql 中已有 EXCEPT
2. 让 generator 把**新 exclude 条件 UNION 进现有 exclude 部分**:
   ```
   base: A INTERSECT B EXCEPT (SELECT ... WHERE X='a')
   user 要新加 EXCEPT Y='b'
   →
   new:  A INTERSECT B EXCEPT (SELECT ... WHERE X='a' UNION SELECT ... WHERE Y='b')
   ```
3. user_summary 表达: `"extend the existing exclude clause to also exclude Y='b'"`

## 多步合并

用户一句话可能含多个合并指令:

```
user: 加 income > 100k, 去掉 age 限制, 把 state 改成 in (CA, NV)
```

planner 应在 user_summary 中按顺序写明:

```
"apply 3 changes to the existing segment:
 (1) add INCOME > 100000 (AND merge)
 (2) remove the AGE BETWEEN 25 AND 40 condition
 (3) replace STATE='CA' with STATE IN ('CA','NV')"
```

generator 依次执行。evaluator 检查每条是否落地。

## 确认 summary 必含

multi-round-edit governance summary 必须**显式列出"变更"** 而不仅是"新条件":

```
即将在 segment 'CA_Sneaker_2026Q1' 上做以下变更:
  + 添加: INCOME > 100,000  (AND merge)
  - 删除: AGE BETWEEN 25 AND 40
  ~ 替换: STATE='CA' → STATE IN ('CA','NV')

变更后的完整条件:
  - PROD_CAT 含 'sneaker'
  - PURCHASE_DATE BETWEEN 2026-01-01 AND 2026-03-31
  - STATE IN ('CA','NV')     (替换后)
  - INCOME > 100,000          (新加)

估总人数 (重新算后): ~3,800
确认?
```

带"diff" 视角让用户避免误差累积。

## 与 build-similar 的区别

build-similar(已并入此 feature 的扩展用例)是**新建** 一条 segment(同时保留原 segment), 不是修改原 segment. 但内部流程几乎一致 —— 都通过 `segment_load_edited_definition` 把"已有 tree 当 base", 让 generator 在 base 上 refine.

差别仅在最终 persist：

- multi-round-edit (默认): 通常 **同 name** persist → facade 更新(或拒同名, 让用户改名)
- build-similar: **新 name** persist → 创建新 segment, 旧的不动

## 测试覆盖

evals scenario 建议覆盖：

- AND merge 多条件 → tree.include 出现新 SegmentLogic
- DROP → tree 中缺少指定 leaf
- REPLACE → 指定 filter 的 value 变化
- EXCEPT merge → tree.exclude 不为 null
- 模糊措辞 → planner 假设 AND merge + summary 标注

详见 [../../../examples.md](../../../examples.md) 中的多轮 edit 示例。
