"""Segmentation agent — sub-agent exports.

Only tools that the planner LLM should see are exported here. Internal helpers
like evaluate_candidates (in agents/segmentation_agent/rule_evaluation.py) are
imported directly by the tools that use them — they are NOT tools themselves.
"""

from agents.segmentation_agent.subagents.segment_generate_rules_constrained import segment_generate_rules_constrained
from agents.segmentation_agent.subagents.segment_rewrite_input import segment_rewrite_input

__all__ = [
    "segment_rewrite_input",
    "segment_generate_rules_constrained",
    "SUBAGENTS_THIN",
    "ALL_SUBAGENTS",
]

SUBAGENTS_THIN = [
    segment_rewrite_input,
    segment_generate_rules_constrained,
]

ALL_SUBAGENTS = SUBAGENTS_THIN
