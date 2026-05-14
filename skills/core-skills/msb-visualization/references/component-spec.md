# Reference: FE Component Spec

给前端工程师的完整 component 契约。SKILL.md 仅列基础映射规则；此处给 props / 状态 / 交互细节。

## 顶层 Renderer

```tsx
<SegmentDefinitionRenderer
  definition={resources["segment_compile_rules"].segment_definition}
  status={facadeSegmentStatus}      // "Calculating Size" | "READY" | "Failed"
  count={resources["segment_count"]?.count}
  notSupportedReasons={resources["segment_compile_rules"].not_supported_reasons}
  tc={resources["segment_persist_test_control"]?.tc}
  onEdit={(newDefinition) => sendToAgent(`[EDITED_DEFINITION_BEGIN]${JSON.stringify(newDefinition)}[EDITED_DEFINITION_END]`)}
/>
```

Props:

| prop | type | required | 说明 |
|------|------|---------|------|
| `definition` | `SegmentDefinition` | yes | `{include, exclude}` |
| `status` | enum | no | facade `segment.status` |
| `count` | number | no | `segment_count.count` |
| `notSupportedReasons` | string[] | no | tree 上方 warning banner |
| `tc` | `TcBlock` | no | 标题旁 chip |
| `onEdit` | callback | yes | UI 编辑后回调, 发回标记字符串 |

## IncludeSection / ExcludeSection

```tsx
<IncludeSection>
  {/* 主区域 */}
  <Node node={definition.include} />
</IncludeSection>

{definition.exclude && (
  <ExcludeSection variant="muted">
    {/* 视觉区分: 减号符 / 边框 / 半透明 */}
    <Node node={definition.exclude} />
  </ExcludeSection>
)}
```

样式建议:

- `<IncludeSection>`: 默认色调(主色)
- `<ExcludeSection>`: 浅红 / 描边减号 chip; 标题 "Exclude"
- 中间不画连接线 —— 概念上是"先 include，再去除 exclude"

## LogicNode

```tsx
<LogicNode kind="AND" | "OR" isGroup={node.isGroup}>
  <Node node={node.left} />
  <LogicSeparator kind={kind} />
  <Node node={node.right} />
</LogicNode>
```

视觉：

- `kind="AND"`: 节点之间显示"AND"或符号 `∩`，背景偏暖色
- `kind="OR"`: 显示"OR"或 `∪`，背景偏冷色
- `isGroup=true`: 加视觉括号(实线 / 虚线 / 缩进一层); 用户编辑时可单独拖动该 group
- `isGroup=false`: 节点扁平展开, 同 logic 链不嵌套

## LeafNode

```tsx
<LeafNode>
  <TableChip
    name={node.audienceName}
    audienceId={node.audienceId}        // hover 显示 UUID
    onClick={() => openSchemaDrawer(node.audienceId)}
  />
  <FiltersBlock>
    {filtersToArray(node.filters).map((f, i) => (
      <React.Fragment key={i}>
        {i > 0 && <LogicSeparator kind={f.logic === "or" ? "OR" : "AND"} />}
        <FilterRow filter={f} />
      </React.Fragment>
    ))}
  </FiltersBlock>
</LeafNode>
```

`filtersToArray`:

```ts
function filtersToArray(filters: Filter | Filter[] | EntireTable): Filter[] | "entire_table" {
  if (filters?.type === "entire_table_column") return "entire_table";
  return Array.isArray(filters) ? filters : [filters];
}
```

特殊状态 `"entire_table"`:

```tsx
<EntireTableChip>All members in {node.audienceName}</EntireTableChip>
```

## FilterRow

按 `filter.type` 与 `filter.operator` 选输入控件：

| `type` | `operator` | Component |
|--------|-----------|-----------|
| string | equals / notEquals | `<TextInput single>` |
| string | in / notIn | `<MultiSelectChip>` |
| string | contains / notContains | `<TextInput single>` + `%X%` hint |
| string | isSet / isNotSet | 无输入, 只显示标签 |
| integer / numeric | =, !=, >, <, >=, <= | `<NumberInput>` |
| integer / numeric | between | `<NumberRangeInput>`(value `{start, end}`) |
| date | =, !=, >, < ... | `<DatePicker>` |
| date | between | `<DateRangeInput>` |

```tsx
<FilterRow filter={f}>
  <FieldChip name={f.field} />
  <OperatorChip op={f.operator} type={f.type} />
  <ValueDisplay value={f.value} operator={f.operator} type={f.type} />
</FilterRow>
```

## 状态映射(详细)

| state | 显示 |
|-------|------|
| `notSupportedReasons` 非空 | tree 上方红色 warning banner 列出每条 reason |
| `status === "Calculating Size"` | 顶部 count 位置显示 spinner + "计算中..." |
| `status === "READY"` | 绿色 chip "Ready" + count |
| `status === "Failed"` | 红色 chip + facade error message |
| `tc` 存在且 `enabled=true` | 标题旁 chip: "Test {test}% / Control {control}%" |

## 交互

| 用户动作 | UI 响应 |
|---------|--------|
| 点击 `<FilterRow>` 编辑按钮 | 编辑面板, 修改后 onEdit |
| 拖拽 `<LogicNode>` 子节点 | 重排 left/right |
| 添加节点 | 弹出表/字段选择器, 完成后 onEdit |
| 删除节点 | 移除该子树, onEdit |

所有 onEdit 触发时把 **整个新 definition** JSON 序列化, 包在 `[EDITED_DEFINITION_BEGIN]...[EDITED_DEFINITION_END]` 标记之间作为下一条 user message 发给 agent.

## 序列化注意

JSON 必须**严格**：

- 不要省略 null(`"exclude": null` 必须保留, 不要变成不存在)
- `isGroup` 字段必须保留(即使 false)
- 字段顺序不重要(`_find_field` 不依赖顺序)

## 版本兼容

| segment_definition 字段 | FE 是否必须支持 |
|----------------------|-------------|
| `type` (Segmentation / SegmentLogic) | 必须 |
| `logic` (and/or) | 必须 |
| `isGroup` | 必须(影响渲染) |
| `audienceId` / `audienceType` / `audienceName` | 必须 |
| `filters` (object / array / entire_table sentinel) | 必须 |
| `operator` 全部 12 种 | 必须(否则降级为只读显示) |
| `displayName`(filter.displayName) | 可选 - FE 显示用 |
| 未知 type | fallback 显示 "Unsupported node type: {type}" + raw JSON |

## 相关代码

- `tools/visualizer.py`(server-side HTML 兜底实现)
- msb-fe 的 `<SegmentDefinitionRenderer />`(待对齐本 spec)
