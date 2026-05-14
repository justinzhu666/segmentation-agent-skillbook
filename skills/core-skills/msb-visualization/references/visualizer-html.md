# Reference: server-side HTML 兜底

`segment_preview` 工具 (`tools/segment_preview.py` + `tools/visualizer.py`) 在 FE 没集成时生成自包含 HTML。本文档说明输出结构，便于排查 / 嵌入第三方场景(Slack / BI / 邮件)。

## 何时用

- 当前 USB UI 内**不需要** —— FE 直接读 `segment_definition` 自行渲染(见 [component-spec.md](component-spec.md))
- 用于：
  - Slack bot 把 segment 截图给团队
  - BI 报表导出 segment 结构
  - 邮件分享 segment 给非 USB 用户
  - debug 时快速 visual check

## 调用

```
segment_preview(
  segment_definition_resource_ref="segment_compile_rules",
  segment_name="<可选>",
  segment_description="<可选>"
) -> {"success": true, "html": "<!DOCTYPE html>..."}
```

`html` 通常 > 2000 字符 → 被 `ResourceMiddleware` 缓存到 `state["resources"]["segment_preview"]`. Planner 看到 compact + hint, 但本工具的 HTML 没字段供下游引用 —— hint 通常被 planner 忽略, 直接告诉前端 "HTML 在 resources['segment_preview'].html 里".

## HTML 结构(由 `visualize_binary_tree_impl` 生成)

```html
<!DOCTYPE html>
<html>
<head>
  <meta charset="UTF-8">
  <title>{segment_name | "Segment Preview"}</title>
  <style>
    /* 内嵌 CSS, 不依赖外部资源 */
  </style>
</head>
<body>
  <header>
    <h1>{segment_name}</h1>
    <p>{segment_description}</p>
  </header>
  <main>
    <section class="include">
      <h2>Include</h2>
      <!-- 递归渲染 definition.include -->
    </section>
    {% if definition.exclude %}
    <section class="exclude">
      <h2>Exclude</h2>
      <!-- 递归渲染 definition.exclude -->
    </section>
    {% endif %}
  </main>
</body>
</html>
```

## 节点渲染规则(server-side)

| 节点 type | HTML |
|----------|------|
| `SegmentLogic` (and/or) | `<div class="logic logic-{logic}">`, 子节点缩进 |
| `Segmentation` (leaf) | `<div class="leaf"><span class="table">{audienceName}</span> ... filters ...</div>` |
| `entire_table_column` filter | `<span class="entire-table">All members</span>` |

## CSS 类名(供二次定制)

- `.logic-and`: AND 节点
- `.logic-or`: OR 节点
- `.include`: include 区域
- `.exclude`: exclude 区域 (默认浅红描边)
- `.leaf`: leaf 节点
- `.table`: 表名 chip
- `.filter-row`: 单条 filter
- `.operator`: 操作符 chip
- `.value`: 值显示

## 限制

- **无交互**：static HTML，不能编辑
- **无服务端字体**：依赖系统默认字体
- **无外部图片**：embedded SVG / unicode 符号
- **打印友好**：CSS 已加 `@media print` rules

## 嵌入 iframe 示例

```html
<iframe srcdoc="<resources_preview_html_escaped>" sandbox="allow-same-origin"></iframe>
```

或 base64：

```html
<iframe src="data:text/html;base64,<base64-encoded-html>"></iframe>
```

## 改 visualizer 的 SOP

`tools/visualizer.py` 中函数：

- `visualize_binary_tree_impl(binary_tree, segment_name?, segment_description?) -> Dict`
- 内部递归 `_render_node` / `_render_logic` / `_render_leaf` / `_render_filter`

改动注意：

1. 任何 schema / 节点结构变化 → 同步 [component-spec.md](component-spec.md) 与 [../../../shared/ddl-and-tree-conventions.md](../../../shared/ddl-and-tree-conventions.md)
2. CSS class 名 → 别人可能在外面引用 / override, 不要破坏命名
3. HTML 仍是自包含 → 不要引入外链 `<script src="...">` / `<link href="..." rel="stylesheet">`

## 测试

无单测覆盖(HTML 输出测试成本高) —— 改完手动渲染样例 binary tree 看效果。建议在 `tests/unit/` 加 snapshot test 检查 HTML diff。
