"""Sub-agent: segment_generate_rules_constrained.

Architecture: plain @tool (deterministic flow, no mini graph needed).

The parent Segment Agent calls:
  1. segment_search_metadata(query)  → full JSON in graph state resources["segment_search_metadata"]
  2. THIS TOOL(user_summary, search_results_resource_ref) — middleware finds search_results in cached payload

Internally:
  a. Reads data-mixing constraints (get_data_constraints_prompt) and the SQL
     syntax rules — system prompt + model config fetched from Langfuse
     (`segmentation-agent/sql-generation`), see prompts.yaml.
  b. Renders search_results into a BigQuery DDL block (CREATE TABLE per asset) plus a
     separate field-semantics block (descriptions + examples). The DDL gives the LLM a
     strong SQL prior and bakes the fully-qualified `{id}.TABLE.{name}` identifier into
     FROM/JOIN by construction; the semantics block preserves the description/example
     hints the LLM needs for segmentation reasoning.
  c. Calls LLM (n=num_candidates) to generate diverse SQL candidates against that prompt.
  d. Hands candidates + pre-rendered DDL/semantics to evaluate_candidates (plain
     function, rule_evaluation.py) for DuckDB validation + LLM scoring in one shot.
"""

import json
import logging
import os
import re
import time
from typing import Annotated, Any, Dict, List, Optional

from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import InjectedToolArg, tool
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.prebuilt import InjectedState

from agents.segmentation_agent.constraints import get_data_constraints_prompt
from agents.segmentation_agent.llm_response import extract_text
from agents.segmentation_agent.rule_evaluation import evaluate_candidates
from agents.segmentation_agent.schema_rendering import render_ddl, render_semantics
from shared.prompts import get_prompt

logger = logging.getLogger(__name__)

_PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "eng-genai-pilot")
_LOCATION = os.getenv("GOOGLE_CLOUD_LOCATION", "global")
_NUM_CANDIDATES = int(os.getenv("SQL_NUM_CANDIDATES", "3"))
_MAX_SQL_ATTEMPTS = int(os.getenv("SEGMENT_MAX_SQL_ATTEMPTS", "3"))


# First fenced code block (``` or ~~~), with optional language tag.
# Tolerates LLM output that wraps SQL in fences anywhere in the response.
_FENCE_RE = re.compile(
    r"[`~]{3}[a-zA-Z]*\s*\n(?P<body>.*?)\n[`~]{3}",
    re.DOTALL,
)


def _strip_code_fence(text: str) -> str:
    """Return the inside of the first fenced code block; otherwise return text trimmed."""
    s = text.strip()
    m = _FENCE_RE.search(s)
    return m.group("body").strip() if m else s


def _generate_sql_candidates(
    user_summary: str,
    ddl_block: str,
    semantics_block: str,
    data_constraints_prompt: str,
    num_candidates: int = _NUM_CANDIDATES,
    base_sql: Optional[str] = None,
) -> List[str]:
    """Call Gemini n=num_candidates to generate diverse SQL candidates in one API call.

    Takes pre-rendered `ddl_block` and `semantics_block` strings. The caller renders
    them once and reuses them later for the scoring prompt, so generator and scorer
    both evaluate against byte-identical schema text.

    If `base_sql` is provided, it is the exact SQL of the user's UI-edited segment
    definition and MUST be preserved / extended in the new SQL.
    """
    # Fetch prompt + model config from Langfuse. We instantiate the LLM manually
    # (instead of using get_model_for_prompt) because we need n=num_candidates
    # for diverse candidate generation, which get_gemini_model does not expose.
    compiled, cfg, _ = get_prompt("segmentation-agent/sql-generation")
    rule_system_prompt = compiled[0]["content"]
    model_id = cfg.get("model", "gemini-3.1-flash-lite-preview")
    temperature = float(cfg.get("temperature", 0.5))

    current_date = time.strftime("%Y-%m-%d")
    system_content = rule_system_prompt.rstrip() + "\n\n" + data_constraints_prompt.strip()
    parts: List[str] = [
        f"Current date: {current_date}",
        "## Available Tables (schema)\n" + ddl_block,
    ]
    if semantics_block:
        parts.append(semantics_block)
    if base_sql and base_sql.strip():
        parts.append(
            "## Current Segment SQL (user-edited via UI, MUST be preserved)\n"
            "```sql\n" + base_sql.strip() + "\n```\n\n"
            "Merge semantics: by default AND/INTERSECT the user's new request with the existing SQL above. "
            "Only drop or modify an existing condition if the user explicitly says 'remove', 'replace', or 'change'. "
            "Otherwise the generated SQL must include all existing conditions plus the user's new request."
        )
    parts.append(f"user_request: {user_summary}")
    human_content = "\n\n".join(parts)
    llm = ChatGoogleGenerativeAI(
        model=model_id, temperature=temperature,
        location=_LOCATION, project=_PROJECT,
        n=num_candidates,
    )
    logging.info("Calling LLM to generate SQL candidates with prompt:\n%s\n%s", system_content, human_content)
    response = llm.generate(
        [[SystemMessage(content=system_content), HumanMessage(content=human_content)]]
    )
    candidates: List[str] = []
    seen: set = set()
    for gen in response.generations[0]:
        # gen.text proxies message.content; Gemini 3 can make that a list of
        # parts. extract_text normalises across shapes.
        sql = _strip_code_fence(extract_text(gen))
        if sql:
            norm = " ".join(sql.upper().split())
            if norm not in seen:
                seen.add(norm)
                candidates.append(sql)
    return candidates


def _count_attempts_in_current_turn(messages: Optional[List[AnyMessage]]) -> int:
    """Count prior segment_generate_rules_constrained invocations since the most recent HumanMessage.

    Scoping to the current user turn means a retry cap applies to one user request at a time —
    if the user sends a new message (clarification / refinement), the counter resets.
    """
    if not messages:
        return 0
    count = 0
    for m in reversed(messages):
        if isinstance(m, HumanMessage):
            break
        if isinstance(m, ToolMessage) and getattr(m, "name", "") == "segment_generate_rules_constrained":
            count += 1
    return count


@tool(
    description=(
        "Generate SQL candidates AND evaluate them (DuckDB syntax check + LLM scoring) in one step. "
        "Inputs: user_summary (verbatim output of segment_rewrite_input — see the planner system prompt for rules on what to pass); "
        "Inputs search_results_resource_ref — string key into cached resources to inject search_results "
        "(e.g. 'segment_search_metadata'). "
        "Optional: base_sql_resource_ref='segment_load_edited_definition' — when the user has "
        "previously edited a segment definition via the UI, pass this so the generator receives the exact base SQL "
        "and merges the new request with it (default AND/INTERSECT semantics). "
        "Output: JSON with candidate_sqls and evaluation {best_sql, overall_score, passes_threshold, candidate_scores}. "
        "If passes_threshold is false, check evaluation_notes and retry with adjusted user_summary. "
        "SQL must use qualified table ids: {asset_uuid}.TABLE.{ASSET_NAME} (not bare table names). "
        "Prerequisites: segment_search_metadata must have been called first. "
        "Retry budget: capped at SEGMENT_MAX_SQL_ATTEMPTS (default 3) per user turn; once exceeded this tool will refuse further calls and instruct you to either proceed with the best prior best_sql or ask the user to clarify."
    ),
)
def segment_generate_rules_constrained(
    user_summary: str,
    search_results: List[Dict[str, Any]] = None,
    base_sql: Optional[str] = None,
    messages: Annotated[List[AnyMessage], InjectedState("messages")] = None,
) -> str:
    """Generate SQL candidates then run evaluation (syntax + LLM score) inline; see @tool description."""
    prior_attempts = _count_attempts_in_current_turn(messages)
    if prior_attempts >= _MAX_SQL_ATTEMPTS:
        logger.warning(
            "segment_generate_rules_constrained: retry cap hit (%d >= %d); refusing further attempts",
            prior_attempts, _MAX_SQL_ATTEMPTS,
        )
        return json.dumps({
            "status": "max_retries_exceeded",
            "attempts": prior_attempts,
            "max_attempts": _MAX_SQL_ATTEMPTS,
            "error": (
                f"Already tried {prior_attempts} times without passing the quality threshold. "
                f"Do NOT call segment_generate_rules_constrained again for this user request. "
                f"Choose ONE of: (a) proceed with the best_sql from the most recent attempt and call segment_compile_rules; "
                f"or (b) tell the user the request appears ambiguous or the catalog may not contain the required tables, "
                f"and ask them to clarify or refine the audience description."
            ),
        })

    logger.info(
        "segment_generate_rules_constrained: attempt %d/%d; search_results=%s tables",
        prior_attempts + 1, _MAX_SQL_ATTEMPTS,
        len(search_results) if isinstance(search_results, list) else 0,
    )
    sr = search_results if isinstance(search_results, list) else []
    if not sr:
        return json.dumps({
            "status": "error",
            "error": (
                "No catalog search results in session. Call segment_search_metadata first."
            ),
        })

    data_constraints_prompt = get_data_constraints_prompt()

    # Render schema ONCE — same strings flow into generation prompt and scoring prompt,
    # so generator and scorer evaluate against byte-identical DDL.
    ddl_block = render_ddl(sr, dialect="bq")
    semantics_block = render_semantics(sr)

    candidates = _generate_sql_candidates(
        user_summary=user_summary,
        ddl_block=ddl_block,
        semantics_block=semantics_block,
        data_constraints_prompt=data_constraints_prompt,
        base_sql=base_sql,
    )

    if not candidates:
        return json.dumps({"status": "error", "error": "LLM returned no SQL candidates"})

    logger.info(f"Generated {len(candidates)} SQL candidates for: {user_summary[:80]}")

    # Deterministic chain: evaluate immediately so the planner gets best_sql in one round-trip.
    # evaluate_candidates is a plain function (not a tool) — it returns a dict directly,
    # and reuses the pre-rendered DDL/semantics rather than re-rendering.
    evaluation = evaluate_candidates(
        user_request=user_summary,
        search_results=sr,
        candidate_sqls=candidates,
        ddl_block=ddl_block,
        semantics_block=semantics_block,
    )

    return json.dumps({
        "status": "ok",
        "candidate_sqls": candidates,
        "tables_found": len(sr),
        "evaluation": evaluation,
    }, indent=2)
