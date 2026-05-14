"""Tool: segment_preview — generate HTML visualization of the binary tree."""

import json
import logging
from typing import Any, Dict, Optional

from langchain_core.tools import tool

from agents.segmentation_agent.tools.visualizer import visualize_binary_tree_impl

logger = logging.getLogger(__name__)


@tool(
    description=(
        "Optional — Build an HTML visualization of the compiled segment. "
        "Pass segment_definition_resource_ref='segment_compile_rules' so the middleware "
        "injects the compiled binary tree from session resources. "
        "Optional: segment_name, segment_description for the page header. "
        "Output: JSON with html (full HTML string). Call when the user asks for preview/visual."
    ),
)
def segment_preview(
    segment_definition: Dict[str, Any] = None,
    segment_name: Optional[str] = None,
    segment_description: Optional[str] = None,
) -> str:
    """Generate a self-contained HTML visualization; segment_definition injected by ResourceMiddleware."""
    if not segment_definition:
        return json.dumps({
            "success": False,
            "error": (
                "No compiled segment in session. Call segment_compile_rules first in this conversation thread."
            ),
            "html": None,
        })
    result = visualize_binary_tree_impl(
        binary_tree=segment_definition,
        segment_name=segment_name,
        segment_description=segment_description,
    )
    return json.dumps(result, indent=2)
