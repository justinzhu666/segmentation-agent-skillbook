"""Plain-Python helpers: evaluate_candidates + score_candidates.

Single module for the evaluate -> score pipeline. Not exposed as @tool —
called only by segment_generate_rules_constrained after it generates SQL
candidates. Keeping the full chain (DuckDB validate -> LLM score) in one
module removes an indirection and makes the orchestration + veto logic
easy to read top-to-bottom.

Public entry point: `evaluate_candidates(user_request, search_results, candidate_sqls)`.
`score_candidates` is reusable on its own but normally invoked from within
`evaluate_candidates`.
"""

import json
import logging
import time
from typing import Any, Dict, List

from langchain_core.messages import HumanMessage, SystemMessage

from agents.segmentation_agent.llm_response import extract_text
from agents.segmentation_agent.tools.segment_validate_rule_syntax import segment_validate_rule_syntax
from shared.prompts import get_model_for_prompt

logger = logging.getLogger(__name__)

THRESHOLD = 3.5

_DIMENSIONS = (
    "semantic_coverage",
    "semantic_faithfulness",
    "logical_operator_accuracy",
    "grouping_correctness",
    "engine_compliance",
)


# -----------------------------------------------------------------------------
# Scoring (LLM judgement over candidate SQLs)
# -----------------------------------------------------------------------------

def _call_llm_batch(
    sqls: List[str],
    user_request: str,
    ddl_block: str,
    semantics_block: str,
) -> Dict[str, Any]:
    """One LLM call that scores every candidate and ranks them relative to each other.

    Takes pre-rendered DDL / semantics strings (the generator already rendered them
    once for its own prompt — passing them through avoids re-rendering identical
    bytes here).

    Returns dict with {"evaluations": [...], "ranking_rationale": "..."}; on parse
    error returns a shell with empty evaluations so the caller falls back to
    per-candidate defaults (each dim defaults to 3.0 -> veto -> retry).
    """
    current_date = time.strftime("%Y-%m-%d")
    candidates_block = "\n\n".join(
        f"### Candidate {i+1}\n```sql\n{s}\n```" for i, s in enumerate(sqls)
    )
    parts = [
        f"Current date: {current_date}",
        f"User input:\n{user_request}",
        "## Available Tables (schema)\n" + ddl_block,
    ]
    if semantics_block:
        parts.append(semantics_block)
    parts.append(
        "**Candidates to evaluate (score each, then give a ranking_rationale):**\n\n"
        + candidates_block
    )
    human = "\n\n".join(parts)
    eval_messages, llm = get_model_for_prompt("segmentation-agent/sql-evaluation")
    system_prompt = eval_messages[0]["content"]
    response = llm.invoke([SystemMessage(content=system_prompt), HumanMessage(content=human)])
    text = (extract_text(response).strip()
            .removeprefix("```json\n").removeprefix("```\n")
            .removesuffix("\n```").removesuffix("```"))
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        logger.warning("score_candidates: batch JSON parse failed; first 200 chars: %s", text[:200])
        return {"evaluations": [], "ranking_rationale": f"Parse error: {text[:200]}"}
    if not isinstance(parsed, dict) or "evaluations" not in parsed:
        logger.warning("score_candidates: unexpected response shape: %r", str(parsed)[:200])
        return {"evaluations": [], "ranking_rationale": "Unexpected response shape"}
    return parsed


def _eval_for_index(evaluations: List[Dict[str, Any]], one_based_index: int) -> Dict[str, Any]:
    """Look up the evaluation dict matching a 1-based candidate index, or empty dict."""
    for ev in evaluations:
        try:
            if int(ev.get("index", -1)) == one_based_index:
                return ev
        except (TypeError, ValueError):
            continue
    return {}


def _compute_overall(ev: Dict[str, Any]) -> float:
    """Compute overall_score deterministically from the five dimension scores.

    Two-tier veto so serious issues can't get averaged away:

      1. engine_compliance < 4  -> overall = min(dims). Legacy engine will reject
         the SQL outright (forbidden function / JOIN / WHERE-subquery / etc.).
      2. Any OTHER dim <= 2     -> overall = min(dims). A <=2 per our rubric means
         a serious defect (missing phrase, hallucinated predicate, inverted
         polarity, wrong set operator, broken grouping) — averaging over 5s would
         dilute it to ~4.2 and falsely pass the 3.5 threshold.
      3. Otherwise              -> mean of the five dimensions.

    Missing/parse-error scores default to 3.0 per dim, which yields overall 3.0
    < threshold, triggering retry.
    """
    dims = [float(ev.get(k, 3.0)) for k in _DIMENSIONS]
    compliance = dims[-1]
    if compliance < 4.0 or any(d <= 2.0 for d in dims[:-1]):
        return min(dims)
    return sum(dims) / len(dims)


def score_candidates(
    user_request: str,
    candidate_sqls: List[str],
    ddl_block: str,
    semantics_block: str = "",
) -> Dict[str, Any]:
    """Score SQL candidates using LLM (semantic + logical + engine-compliance).

    Takes pre-rendered schema strings (ddl_block / semantics_block) — does NOT
    render from search_results. The generator renders once for its own prompt
    and passes the same strings through to keep generator and scorer viewing a
    byte-identical schema.

    Returns a dict (not a JSON string); caller must not re-parse.
    """
    if not candidate_sqls:
        return {"best_sql": "", "passes_threshold": False, "candidate_scores": [], "ranking_rationale": ""}

    batch = _call_llm_batch(candidate_sqls, user_request, ddl_block, semantics_block)
    evaluations = batch.get("evaluations") or []
    ranking_rationale = batch.get("ranking_rationale", "")

    scored: List[Dict[str, Any]] = []
    for i, sql in enumerate(candidate_sqls):
        ev = _eval_for_index(evaluations, i + 1)
        score = _compute_overall(ev)
        scored.append({
            "index": i + 1, "sql": sql,
            "overall_score": round(score, 2),
            **{k: round(float(ev.get(k, 3)), 2) for k in _DIMENSIONS},
            "evaluation_notes": ev.get("evaluation_notes", ""),
            "suggested_fix": ev.get("suggested_fix", ""),
        })

    best = max(scored, key=lambda x: x["overall_score"])
    logger.info(
        "score_candidates: best overall=%.2f (index %d of %d); passes_threshold=%s",
        best["overall_score"], best["index"], len(scored), best["overall_score"] >= THRESHOLD,
    )
    return {
        "best_sql": best["sql"],
        "overall_score": best["overall_score"],
        "passes_threshold": best["overall_score"] >= THRESHOLD,
        "threshold": THRESHOLD,
        "evaluation_notes": best.get("evaluation_notes", ""),
        "suggested_fix": best.get("suggested_fix", ""),
        "candidate_scores": scored,
        "ranking_rationale": ranking_rationale,
    }


# -----------------------------------------------------------------------------
# Evaluation (orchestration: DuckDB validate then LLM score)
# -----------------------------------------------------------------------------

def evaluate_candidates(
    user_request: str,
    search_results: List[Dict[str, Any]],
    candidate_sqls: List[str],
    ddl_block: str,
    semantics_block: str = "",
) -> Dict[str, Any]:
    """Validate SQL (DuckDB + schema) then LLM-score valid candidates.

    `search_results` is still required because segment_validate_rule_syntax
    internally renders a DuckDB-dialect DDL from it (different types from the
    BQ-dialect block the scorer uses, so they can't share a single render).
    `ddl_block` and `semantics_block` are the BQ-dialect strings the generator
    already rendered for its own prompt; passing them through avoids a
    redundant second render inside score_candidates.

    Returns a dict with status/best_sql/overall_score/passes_threshold/candidate_scores.
    """
    sr = search_results if isinstance(search_results, list) else []
    if not sr:
        return {
            "status": "error",
            "error": "No catalog search results. Call segment_search_metadata first.",
        }

    cqs = [s for s in (candidate_sqls or []) if isinstance(s, str)]
    if not cqs:
        return {
            "status": "error",
            "best_sql": "",
            "overall_score": 0.0,
            "passes_threshold": False,
            "candidate_scores": [],
            "error": "No SQL candidates provided to evaluate.",
        }

    raw_val = segment_validate_rule_syntax.invoke({
        "candidate_sqls": cqs,
        "search_results": sr,
    })
    try:
        val = json.loads(raw_val) if isinstance(raw_val, str) else raw_val
    except json.JSONDecodeError:
        return {"status": "error", "error": f"validate parse error: {raw_val!r}"}

    valid_sqls: List[str] = []
    for r in val.get("results", []):
        idx = r.get("index")
        if r.get("valid") and isinstance(idx, int) and 1 <= idx <= len(cqs):
            valid_sqls.append(cqs[idx - 1])

    if not valid_sqls:
        logger.warning("evaluate_candidates: no syntax-valid SQL after DuckDB check")
        return {
            "best_sql": "",
            "overall_score": 0.0,
            "passes_threshold": False,
            "candidate_scores": [],
            "validation": val,
        }

    logger.info("evaluate_candidates: scoring %d valid candidates", len(valid_sqls))
    return score_candidates(
        user_request=user_request,
        candidate_sqls=valid_sqls,
        ddl_block=ddl_block,
        semantics_block=semantics_block,
    )
