# Reference: rewrite-input 边界

`segment_rewrite_input` 的边界与典型 corner case 集合，按需查阅 —— SKILL.md 仅保留主线规则。

## 1. 相对日期 corner cases

| 用户表达 | 归一化后 |
|---------|---------|
| `last 3 months` | `<today-90d> 到 <today>`(三个月按 90 天近似) |
| `last quarter` | 上一季度的具体首末日(2026-01-01 到 2026-03-31 类) |
| `this quarter` | 当前季度起点 到 `<today>` |
| `Q4 2025` | `2025-10-01` 到 `2025-12-31`(固定) |
| `last fiscal year` | 公司财年(避免假设；rewrite 应**保留原词** + 后置标注 `(fiscal year boundaries unspecified)`) |
| `holiday season` | 不归一(过于模糊) —— **保留原词**，让用户后续澄清 |
| `since launch` | 不归一 —— 同上 |
| `recent` 单独使用 | 默认 `last 30 days` 并显式标注 `(assumed 30 days)` |

## 2. 同义词扩展 corner cases

| 用户表达 | 不扩展 / 扩展为 |
|---------|--------------|
| `grocery shoppers` | `consumers who purchased items in grocery / supermarket / food categories` |
| `runners` | `consumers who buy running shoes / athletic wear / fitness gear` —— 扩 |
| `Apple buyers` | **不扩**(品牌名歧义大 —— 水果 vs 公司？保留原词) |
| `健康人群` | `with interests in health / wellness / fitness`(中→英扩展) |
| `年轻人` | 不扩到具体年龄段(应让用户给) |

## 3. 必须保留的用户结构

**Principle of Structural Fidelity** —— 必须保留用户原句中的分组括号与并列结构：

```
原: customers (churned or lapsed or former) who buy (sparkling water or flavored water or seltzer)
归一化后必须保留括号结构:
   customers (churned customers or lapsed customers or former customers) who buy (sparkling water or flavored water or seltzer)
```

不可拍平为 `... churned OR lapsed OR former who ...` —— 损失分组。

## 4. 否定 / EXCEPT 短语

| 用户表达 | 归一化 |
|---------|------|
| `not in California` | 保留 `not` —— 不要改写成"exclude California users" |
| `excluding returns` | 保留 `excluding`/`but not` |
| `unsubscribed users 除外` | 中→英时保留 `excluding unsubscribed users` |

否定的明示有助于 generator 用 EXCEPT 而非反 IN。

## 5. 模型偶发问题

| 现象 | 处理 |
|------|------|
| 返回带 markdown 围栏 ``` | 不处理(直接拿来用，下游也能识别)，理想是让 prompt 加约束 |
| 返回 "Sure, here is..." 前缀 | 升级 prompt 强调 "Return ONLY the rewritten description" |
| 返回比原文短(可能丢条件) | 直接用原 user_input 进下一步 |
| LLM 抛 safety 违规 | 用原 user_input 进下一步, 不阻塞 |

## 6. 跳过场景速查

planner 跳过本工具的全部场景：

- 用户已含完整限定表 id `01J...UUID.TABLE.NAME`
- 用户已含 `YYYY-MM-DD` 绝对日期 + 字段名
- 用户在做 Direct Action Goal(`update segment X by ...`)
- 用户在 dual-options 选项中回 `'A' / 'B'`（属于"已选定一个候选"分支，不再走 rewrite）
- 用户在编辑回写后追加条件(走 multi-round-edit 直接 generate)

## 7. 职责边界

`segment_rewrite_input` **只做纯文本归一化**：相对日期→绝对日期、同义词扩展、否定保留、结构忠实。

结构化解析（数据源、test/control 比例、意图分类、`segment_summary` 拆分等）由 planner 或独立工具承担，**不要**塞进本工具。

若未来需要补结构化输出，建议保持 `segment_rewrite_input` 单一职责，另建 `segment_classify_intent` 之类的工具。
