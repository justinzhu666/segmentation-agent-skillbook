"""Tool: segment_compile_rules — compile SQL to binary tree (SegmentDefinition)."""

import json
import logging
from typing import Dict, Optional

from langchain_core.tools import tool

from agents.segmentation_agent.tools.sql_to_tree import sql_to_binary_tree

logger = logging.getLogger(__name__)


@tool(
    description=(
        "Convert the chosen SQL string into a USB binary_tree (include/exclude). "
        "Input: sql (best_sql from segment_generate_rules_constrained's evaluation.best_sql, or user-provided SQL). "
        "Output: JSON with binary_tree / segment_definition. "
        "binary_tree can be passed to segment_count, segment_preview, segment_persist. "
        "Prerequisites: segment_generate_rules_constrained must have returned a passing best_sql (or user provides SQL directly)."
    ),
)
def segment_compile_rules(
    sql: str,
    column_type_map: Optional[Dict[str, str]] = None,
) -> str:
    """Compile SQL to binary tree SegmentDefinition { include, exclude }.

    Call this with the best_sql produced by segment_generate_rules_constrained
    (its response JSON has `evaluation.best_sql`). Output binary_tree can be
    passed to segment_count, segment_preview, segment_persist.

    Args:
        sql: The best SQL from segment_generate_rules_constrained's evaluation
        column_type_map: Optional column→type hints for parse accuracy

    Returns:
        JSON with binary_tree (USB format), visual_structure, not_supported_reasons
    """
    logger.info(f"segment_compile_rules called with column_type_map: {column_type_map}")
    if not sql or not sql.strip():
        return json.dumps({"success": False, "error": "No SQL provided."})
    try:
        result = sql_to_binary_tree(sql, column_type_map or {})
        seg_def = result["segment_definition"]
        return json.dumps({
            "success": True,
            "segment_definition": seg_def,
            "not_supported_reasons": result.get("not_supported_reasons", []),
        }, indent=2)
    except Exception as e:
        logger.error(f"segment_compile_rules error: {e}")
        return json.dumps({"success": False, "error": str(e)})
