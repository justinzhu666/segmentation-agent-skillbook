"""Segment Agent — Thin graph.

Tool inventory (7 items):

  Sub-agents (2):
    1. segment_rewrite_input              normalise dates / expand synonyms
    2. segment_generate_rules_constrained constrain + generate SQL + evaluate (syntax + LLM score) inline

  Direct tools (5):
    3. segment_search_metadata            catalog search → search_results
                                         (result shared with sub-agent 2)
    4. segment_compile_rules              SQL → binary tree
    5. segment_preview                    binary tree → HTML (optional)
    6. segment_count                      estimated audience size (optional)
    7. segment_persist                    save to LiveRamp

Workflow:
  rewrite_input → search_metadata(once) → executor stores full JSON in state.resources[tool_name],
  replaces ToolMessage with compact {resource_ref, ...} for the planner
  → generate_rules_constrained(user_summary)  # internally runs evaluate → returns best_sql
  → compile_rules → [count] → [preview] → persist

Any tool whose response exceeds size_threshold is auto-cached: full payload → resources[tool_name],
planner sees compact ToolMessage with available_fields + hint.
LLM passes <field>_resource_ref='<tool_name>' (e.g. search_results_resource_ref='segment_search_metadata');
middleware finds the field in the cached payload and injects it before tool execution.
DDL conversion happens inside sub-agents as pure Python when needed.

Topology:
  START → planner ──tool_calls──► executor (ToolNode)
              ▲                        │
              └────────────────────────┘  (loop until no tool_calls)
"""

import json
import logging
import os
import uuid
from pathlib import Path
from typing import Any, Dict, List
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from shared.prompts import get_model_for_prompt
# from checkpointers import postgresql, memory_saver
from langgraph.graph import END, StateGraph  # kept for _router / legacy fallback
from langgraph.prebuilt import ToolNode      # kept for _executor_node legacy
from deepagents import create_deep_agent
from shared.middleware import (
    ResourceMiddleware,
    compact_resource_tool_message,
    expand_tool_call_args_for_executor,
)
from agents.segmentation_agent.state import SegmentState
from agents.segmentation_agent.subagents import SUBAGENTS_THIN
# CAC enforcement happens at the @auth.on.* layer in core/aegra_auth.py — it
# reads the active aegra.json's _metadata.agent_config.auth and gates writes
# (threads.create / .update) and assistants accordingly. The agent module
# itself stays CAC-unaware.
from agents.segmentation_agent.tools import (
    segment_compile_rules,
    segment_count,
    segment_load_edited_definition,
    segment_persist,
    segment_preview,
    segment_search_metadata,
)

logger = logging.getLogger(__name__)

_RECURSION_LIMIT = int(os.getenv("SEGMENT_RECURSION_LIMIT", "100"))

TOOLS_THIN = SUBAGENTS_THIN + [
    segment_search_metadata,
    segment_compile_rules,
    segment_persist,
    segment_load_edited_definition,
]

_LEGACY_SYSTEM_PROMPT = """You are a Segment Builder Agent that helps users create LiveRamp audience segments.
Your goal: turn a user's audience description into a persisted segment, using the tools available to you.
Use ONLY native function/tool calling. Never output JSON manually or use code-style calls.

Each tool declares its own prerequisites. You do not need to follow a fixed sequence — adapt based on the situation.

## Faithful argument passing

When you call a tool, pass user-facing strings (especially `user_summary` for segment_generate_rules_constrained) **as a faithful relay of what the user / upstream tool produced**. Specifically:

- DO pass through table names, column names, and SQL keywords IF they came from the user's request or from segment_rewrite_input's output.
- DO NOT inject catalog details (table names from segment_search_metadata, column names you saw in search results, SELECT/FROM/WHERE keywords) that the user / segment_rewrite_input did not mention. The tools that need catalog context already receive it internally — duplicating it in your arguments biases generation and overrides the user's actual intent.
- Test: if you find yourself rewriting `user_summary` after calling segment_search_metadata, stop. Pass the original user_summary unchanged unless the user has refined their request.

## Resource Caching

When a tool response is too large, the system auto-caches it. You will see a compact message with a `hint` field instead of the full response. When this happens — and ONLY when you see a `hint` field — follow the `hint` instructions to construct `_resource_ref` arguments for the next tool call.
If a tool response does NOT contain a `hint` field, it was not cached — use the returned data directly.

## UI-Edited Definition Round-Trip

The UI may send back a manually-edited segment definition (binary tree) wrapped in markers like:

```
[EDITED_DEFINITION_BEGIN]
{"include": {...}, "exclude": null}
[EDITED_DEFINITION_END]

<the user's new request, e.g. "also add gender = female">
```

When you detect this pattern in the user message:

1. **First**, parse the JSON between the markers and call `segment_load_edited_definition(definition=<the parsed JSON>)`. This loads the UI-edited definition into agent state and overwrites the cached compile_rules result.

2. **Then**, if the user has a follow-up request, call `segment_generate_rules_constrained` with **all three**:
   - `search_results_resource_ref='segment_load_edited_definition'` — uses the DDL fetched for the tables in the edited definition (not the previous semantic search results, which may not cover all tables)
   - `base_sql_resource_ref='segment_load_edited_definition'` — the exact base SQL of the edited definition so the generator preserves all existing conditions

3. **Default merge semantics**: the new request is AND'd with existing rules. Only drop or modify an existing rule when the user explicitly says "remove", "replace", or "change".

4. After regeneration, continue with the normal `segment_compile_rules` → `segment_count`/`segment_preview`/`segment_persist` flow. Downstream tools auto-pick up the edited definition because `segment_load_edited_definition` overwrote `resources['segment_compile_rules']`.

If the user's new request is purely about persisting/counting the already-edited definition (no new conditions), skip `segment_generate_rules_constrained` and go directly to `segment_count` / `segment_persist` with `segment_definition_resource_ref='segment_compile_rules'`.
"""


def _router(state: SegmentState) -> str:
    last = state["messages"][-1] if state["messages"] else None
    if last and hasattr(last, "tool_calls") and last.tool_calls:
        return "executor"
    return "__end__"


def _state_with_expanded_resource_refs(state: SegmentState) -> SegmentState:
    """Copy of ``state`` with last ``AIMessage.tool_calls[*].args`` resolved via :func:`expand_tool_call_args_for_executor`.

    Any tool can use ``*_resource_ref`` keys pointing at ``state["resources"]``; the generic
    :mod:`shared.middleware` resolver finds the named field via :func:`find_field`. Used only
    as input to ``ToolNode``; checkpointed history unchanged.
    """
    msgs = list(state.get("messages") or [])
    if not msgs:
        return state
    last = msgs[-1]
    if not isinstance(last, AIMessage) or not last.tool_calls:
        return state
    res_dict = state.get("resources")
    res_dict = res_dict if isinstance(res_dict, dict) else {}
    new_calls: List[Any] = []
    for tc in last.tool_calls:
        if isinstance(tc, dict):
            name = tc.get("name")
            args = tc.get("args") or {}
            call_id = tc.get("id")
            call_type = tc.get("type", "tool_call")
        else:
            name = getattr(tc, "name", None)
            args = getattr(tc, "args", None) or {}
            call_id = getattr(tc, "id", None)
            call_type = getattr(tc, "type", "tool_call")
        expanded = expand_tool_call_args_for_executor(name or "", dict(args), res_dict)
        new_calls.append(
            {"name": name, "args": expanded, "id": call_id, "type": call_type}
        )
    new_last = last.model_copy(update={"tool_calls": new_calls})
    new_msgs = msgs[:-1] + [new_last]
    out = dict(state)
    out["messages"] = new_msgs
    return out  # type: ignore[return-value]


def build_graph(checkpointer=None):
    # Prompt + model are managed in Langfuse; see core/agents/segmentation_agent/prompts.yaml.
    # _LEGACY_SYSTEM_PROMPT above is retained for reference / offline review only.
    messages, model = get_model_for_prompt("segmentation-agent/planner")
    system_prompt = messages[0]["content"]
    resource_middleware = ResourceMiddleware()
    agent = create_deep_agent(
        model=model,
        tools=TOOLS_THIN,
        system_prompt=system_prompt,
        middleware=[resource_middleware],
        checkpointer=checkpointer,
    )
    logger.info(
        f"graph compiled with create_deep_agent: {len(TOOLS_THIN)} tools; "
        f"auto-cache size_threshold={resource_middleware._size_threshold}"
    )
    return agent

def create_initial_state(user_input: str, thread_id: str | None = None) -> SegmentState:
    from langchain_core.messages import HumanMessage
    tid = thread_id or str(uuid.uuid4())
    return SegmentState(
        messages=[HumanMessage(content=user_input)],
        thread_id=tid, user_input=user_input,
        intent=None, history=[], resources={},
        error=None, attempt_count=0, final_output=None,
    )


def get_config(thread_id: str) -> Dict[str, Any]:
    return {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": _RECURSION_LIMIT,
    }


graph = build_graph()


