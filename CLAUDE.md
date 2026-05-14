/us# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Is

Segment Builder Agent — LangGraph agent that builds LiveRamp audience segments through an 8-step tool chain: rewrite input → search catalog → generate SQL → evaluate SQL → compile to binary tree → (optional count/preview) → persist.

## Commands

```bash
make mcp    # MCP server (SSE transport, port 8003)
make api    # FastAPI server
# Python venv: ../../../../.venv/bin/python
```

## Architecture

**Graph:** `planner (Gemini LLM) → executor (ToolNode + ResourceMiddleware)` loop until no tool_calls. Built via `create_deep_agent()` with `ResourceMiddleware`.

**Resource caching:** Any tool response > 2000 chars is auto-cached by `ResourceMiddleware`:
- Full payload → `state["resources"][tool_name]`
- Planner sees compact ToolMessage with `available_fields` (auto-generated payload structure) + `hint`
- Next tool gets cached data via `<field_name>_resource_ref='<tool_name>'` — middleware uses `_find_field()` to recursively locate the field by name in the payload and inject it as the parameter

**Two ways tools access cached data:**
1. **Resource ref** (via middleware): LLM passes `search_results_resource_ref='segment_search_metadata'` → middleware strips suffix, finds `search_results` in cached payload, injects it. Used by subagents.
2. **InjectedState**: Tool declares `resources: Annotated[Dict, InjectedState("resources")]` and reads directly. Used by `segment_count`, `segment_preview`, `segment_persist`.

## Key Files

| File | Role |
|------|------|
| `segment_build_graph.py` | Graph construction, system prompt, `build_graph()`, `get_graph()` |
| `resource_middleware.py` | `ResourceMiddleware`: auto-cache large responses + expand `*_resource_ref` args |
| `tool_resource_payload.py` | `_find_field()` (recursive field finder), `_summarize_fields()` (payload structure), `compact_resource_tool_message()`, `expand_resource_refs_in_args()` |
| `state.py` | `SegmentState(MessagesState)` with `resources: Dict[str, Any]` |
| `subagents/` | `segment_rewrite_input`, `segment_generate_rules_constrained`, `segment_evaluate_rules` (have internal LLM calls) |
| `tools/` | `segment_search_metadata`, `segment_compile_rules`, `segment_count`, `segment_preview`, `segment_persist` + supporting tools |

## Conventions

- All caching is size-based (threshold 2000 chars), no tool registration — `ResourceMiddleware` handles everything generically.
- `compact_resource_tool_message` produces `available_fields` showing payload structure. No hardcoded field names or counts in the compact message.
- `_find_field()` searches by field name recursively. Nested fields like `output_data.search_results` are found by just passing `search_results_resource_ref`.
- SQL must use qualified table IDs: `{asset_uuid}.TABLE.{ASSET_NAME}`.
- Constraint tools (`segment_get_data_constraints`, `segment_get_rule_constraints`) provide SQL generation rules — don't hardcode SQL rules elsewhere.
