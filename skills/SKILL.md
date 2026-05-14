---
name: segmentation-skill-book
description: "Root index for the segmentation_agent skill book: non-obvious orchestration, governance, and where to load deeper references. Not a leaf skill — use core-skills/ and feature-skills/ for tool-specific rules."
user-invocable: false
disable-model-invocation: true
---

# Segmentation agent — skill book root

This file exists so a planner can load **one** page of institutional rules that are easy to miss when only reading individual tools or the graph factory. For tool signatures and payloads, read the Python modules under `core/agents/segmentation_agent/`.

## What the agent is responsible for

End-to-end segment construction for LiveRamp Segment Builder: normalize intent, discover catalog assets, generate and gate-check SQL, compile to `SegmentDefinition`, optionally size or preview, then persist (with optional test/control split) only after explicit user confirmation. Orchestration lives in the deep-agent planner loop plus `ResourceMiddleware`; behavior is constrained by `constraints-and-safety.md` and `tool-invocation-rules.md`.

## Workflow invariants (not obvious from a single tool read)

**Default create path**

- After `segment_search_metadata`, always interpret `source_warning` and low-confidence signals; do not silently ignore mixed sources.
- `segment_generate_rules_constrained` retries are capped by `SEGMENT_MAX_SQL_ATTEMPTS` (3 attempts total for that step in the product sense — do not exceed the configured budget).
- After `segment_compile_rules`, surface `not_supported_reasons` before promising persistence.
- **Governance:** no `segment_persist` / `segment_persist_test_control` without a fresh, explicit user confirmation in the same execution thread; prior rounds do not carry confirmation forward.

**UI edit round-trip (`[EDITED_DEFINITION_BEGIN]` … `[EDITED_DEFINITION_END]`)**

- Skip `segment_rewrite_input` and `segment_search_metadata` when the UI sends a full edited tree; use `segment_load_edited_definition` first.
- For incremental changes, pass `search_results_resource_ref` pointing at **`segment_load_edited_definition`**, not `segment_search_metadata`, and pass **`base_sql_resource_ref`** so the generator cannot drop existing predicates.

**Test / control**

- The facade derives group names as `<base_name>_Test` and `<base_name>_Control`; arbitrary custom pair names are not supported — users change behavior by changing the base name (new segment).
- Parsing defaults: if percentages omitted but experiment enabled, use an 80/20 split; validate integer percents in `[1, 99]` summing to 100 before persist.

**Cleanroom-guided entry**

- When the user has intent but no data source, list cleanrooms (or the documented fallback) before running a full rewrite+search loop; never pick a cleanroom without user choice.

**Dual options**

- `segment_generate_rules_constrained` can return multiple viable candidates; offer two options only when scores and semantic divergence justify it — do not dual-path for show.
- `resources["segment_compile_rules"]` is **overwritten** each compile; compiling two branches requires either deferring compile until after the user picks a branch, or re-compiling the chosen SQL before persist.

## Forbidden and high-risk patterns

- Fabricating catalog fields, table IDs, or SQL fragments not grounded in tool output.
- Mixing incompatible dataset / cleanroom semantics (see `constraints-and-safety.md`).
- Skipping governance on any write path, including “user already said save last time.”
- Passing large nested structures inline when the stack expects `*_resource_ref` (see `shared/tool-behavior-guide.md`).

## Where to read next

| Topic | File |
|--------|------|
| Tool order, refs, retries | `tool-invocation-rules.md` |
| Hard safety / governance rules | `constraints-and-safety.md` |
| Middleware caching and `*_resource_ref` | `shared/tool-behavior-guide.md` |
| DDL, qualified IDs, tree shape | `shared/ddl-and-tree-conventions.md` |
| Failure signals and user-facing fallbacks | `shared/failure-modes.md` |
| Per-tool contracts | `core-skills/*/SKILL.md`, `feature-skills/*/SKILL.md` |
| Scenario-style regression | each skill’s `evals/scenarios.yaml` |
