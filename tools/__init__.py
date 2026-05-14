"""Segmentation agent — tool exports.

Only @tool-decorated modules live here. Plain-Python helpers
(rule_evaluation, schema_rendering) live at agent root.
"""

from agents.segmentation_agent.tools.segment_compile_rules import segment_compile_rules
from agents.segmentation_agent.tools.segment_count import segment_count
from agents.segmentation_agent.tools.segment_load_edited_definition import segment_load_edited_definition
from agents.segmentation_agent.tools.segment_persist import segment_persist
from agents.segmentation_agent.tools.segment_preview import segment_preview
from agents.segmentation_agent.tools.segment_search_metadata import segment_search_metadata
from agents.segmentation_agent.tools.segment_validate_rule_syntax import segment_validate_rule_syntax

# Context tools (no LLM, called by parent or sub-agents)
TOOLS_CONTEXT = [
    segment_search_metadata,
    segment_validate_rule_syntax,
]

# Action tools (side effects: compile / count / preview / persist / load edited definition)
TOOLS_ACTION = [
    segment_compile_rules,
    segment_preview,
    segment_count,
    segment_persist,
    segment_load_edited_definition,
]

ALL_TOOLS = TOOLS_CONTEXT + TOOLS_ACTION

__all__ = [
    "segment_search_metadata",
    "segment_validate_rule_syntax",
    "segment_compile_rules",
    "segment_preview",
    "segment_count",
    "segment_persist",
    "segment_load_edited_definition",
    "TOOLS_CONTEXT",
    "TOOLS_ACTION",
    "ALL_TOOLS",
]
