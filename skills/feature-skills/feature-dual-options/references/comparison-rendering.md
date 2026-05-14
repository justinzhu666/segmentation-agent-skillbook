# Reference: A/B 候选呈现格式

dual-options 给用户呈现两个候选 segment 时的标准格式。该格式被 planner 在后续回合用于解析 —— 用户回 "I prefer Segment B" 时，planner 必须能从历史 AIMessage 中**精确解析**出选中候选的 SQL。

## 标准格式

```
Segment A:
  Name: <生成的 name A>
  Description: <一句话差异描述>
  SQL: <完整 SQL, 单行或多行均可>
  DDL (可选): <相关表的 DDL 段>

Segment B:
  Name: <生成的 name B>
  Description: <一句话差异描述>
  SQL: <完整 SQL>
  DDL (可选): <相关表的 DDL 段>

你选哪个? 回 'A' / 'B' / '都不对'.
```

**关键约束**(让 rephrase 能精确解析):

1. 标题行 **必须**`Segment A:` / `Segment B:` (大写 Segment + 单字母 + 冒号)
2. `Name:`, `Description:`, `SQL:`, `DDL:` 关键字 **必须**出现且后接内容
3. `SQL:` 后内容**直到下一个**`Segment X:` 或末尾
4. SQL 可跨行; 但建议 markdown 围栏```sql ... ``` 包裹更稳

## 简化示例(单行 SQL)

```
Segment A:
  Name: Electronics_Q1_2026_Strict
  Description: 严格只要 PROD_CAT='electronics'
  SQL: SELECT RAMP_ID FROM `T1.TABLE.TXN_2025` WHERE PROD_CAT='electronics' AND PURCHASE_DATE BETWEEN '2026-01-01' AND '2026-03-31'

Segment B:
  Name: Electronics_Q1_2026_Broad
  Description: 宽口径 PROD_CAT IN ('electronics','consumer_electronics','tech_gadgets')
  SQL: SELECT RAMP_ID FROM `T1.TABLE.TXN_2025` WHERE PROD_CAT IN ('electronics','consumer_electronics','tech_gadgets') AND PURCHASE_DATE BETWEEN '2026-01-01' AND '2026-03-31'

你选哪个? 回 'A' / 'B' / '都不对'.
```

## 详细示例(多行 SQL + DDL)

```
Segment A:
  Name: Loyal_PrePandemic_Customers_20251216131238_A
  Description: 严格定义 — loyalty_score >= 75 AND signup_date <= '2020-03-01'
  SQL:
  ```sql
  SELECT RAMP_ID
  FROM `T1.TABLE.CUSTOMERS`
  WHERE LOYALTY_SCORE >= 75
    AND SIGNUP_DATE <= '2020-03-01'
  ```
  DDL:
  ```sql
  CREATE TABLE `T1.TABLE.CUSTOMERS` (
    RAMP_ID STRING NOT NULL,
    LOYALTY_SCORE INT64,
    SIGNUP_DATE DATE
  )
  ```

Segment B:
  Name: Loyal_PrePandemic_Customers_20251216131238_B
  Description: 更严格 — loyalty_score >= 80 AND signup_date < '2020-03-01'
  SQL:
  ```sql
  SELECT RAMP_ID
  FROM `T1.TABLE.CUSTOMERS`
  WHERE LOYALTY_SCORE >= 80
    AND SIGNUP_DATE < '2020-03-01'
  ```
  DDL:
  (同 A)

你选哪个? 回 'A' / 'B' / '都不对'.
```

## planner 解析规则

用户回简单选择短语（"I prefer Segment B" / "use A" / "选 B"）时，planner **回头扫历史 AI 消息**找上一次列出 Segment A/B 的，**抽出选中那个的 SQL** 作为 base SQL。

抽取正则（伪）：`r"Segment\s+{选}.*?SQL:\s*```sql\n(.*?)\n```|SQL:\s*(.+?)(?=\n\s*\n|$)"`（实际更宽松）。

按上面"用户选项格式"呈现，然后：

```
user 回 "B"
planner:
  - 找历史最新一条 AIMessage 含"Segment A:" + "Segment B:"
  - 抽 Segment B 下的 SQL 块
  - segment_compile_rules(sql=<抽到的 SQL>)
  - segment_persist(name=<对应 name>, ...)
```

## 不推荐的格式

```
方案一: PROD_CAT='electronics'
方案二: PROD_CAT IN (...)
```

**错** — 用 "方案" 而非 "Segment", 不带 SQL: 关键字, rephrase 抽不到.

```
1. SELECT RAMP_ID FROM ... PROD_CAT='electronics'
2. SELECT RAMP_ID FROM ... PROD_CAT IN (...)
```

**错** — 用数字而非字母, 没 Name / Description 元信息.

## DDL 是否必给

| 场景 | DDL 给? |
|------|-------|
| 用户是 SQL 老手 | 给 — 便于 review |
| 用户是产品/营销人员 | 不给 — 太多噪声; 用 Description 替代 |
| 两候选用同一表 | 只在 A 给, B 写 "(同 A)" |
| 两候选用不同表 | 各自给 |

默认行为: 给 DDL 但简写(只列被引用的表 + 关键列, 不全 schema).

## Count 是否带

dual-options Phase C 推荐**给两个候选估 count**, 让用户更好对比:

```
Segment A:
  ... SQL ...
  估人数: ~3,200

Segment B:
  ... SQL ...
  估人数: ~7,800

你选哪个?
```

但 count 调用成本(facade HTTP + token), planner 可按场景跳过. 见 [../SKILL.md](../SKILL.md) 中的"延迟编译策略".

## 衔接 governance

用户选定后:

```
user: B
planner:
  抽 Segment B 的 SQL
  segment_compile_rules(sql=<B>)
  governance summary (含选中候选的差异说明):
    "你选了 Segment B (宽口径). 即将创建 'Electronics_Q1_2026_Broad', 估 ~7,800 RampIDs. 条件: ... . 确认?"
  user 确认 → segment_persist(...)
```

## 测试覆盖

evals scenarios:

- dual 触发: best=4.3, second=4.1, 显著语义差异 → 检查 AIMessage 含 "Segment A:" + "Segment B:" + 两个 SQL
- user 回 "A" → 抽到 Segment A 的 SQL, compile + persist
- user 回 "都不对" → 重新 generate
- best >= 4.8 → dual 不触发, 直 persist (检查 final messages 无 "Segment A:" 字样)
