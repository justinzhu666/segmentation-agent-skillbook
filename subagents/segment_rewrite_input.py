"""Sub-agent: segment_rewrite_input — normalise user input before processing.

Prompt + model config live in Langfuse (`segmentation-agent/rewrite-input`).
See core/agents/segmentation_agent/prompts.yaml.
"""

import logging
import time

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import tool

from agents.segmentation_agent.llm_response import extract_text
from shared.prompts import get_model_for_prompt

logger = logging.getLogger(__name__)


@tool(
    description=(
        "Normalise the user's raw segment request: expand relative dates to concrete ranges, "
        "expand category synonyms. Input: user_input (verbatim user message). "
        "Output: plain-text user_summary (not JSON). "
        "Prerequisites: none. Skip if user input is already precise (specific table names, concrete dates)."
    ),
)
def segment_rewrite_input(user_input: str) -> str:
    """Normalise dates and expand synonyms; returns user_summary plain text."""
    messages, llm = get_model_for_prompt(
        "segmentation-agent/rewrite-input",
        date=time.strftime("%Y-%m-%d"),
    )
    system_prompt = messages[0]["content"]
    response = llm.invoke([
        SystemMessage(content=system_prompt),
        HumanMessage(content=user_input),
    ])
    # Gemini 3 reasoning models can return a list of content parts, not a plain
    # string — extract_text handles both shapes (see agents/.../llm_response.py).
    result = extract_text(response).strip()
    logger.info(f"segment_rewrite_input: '{user_input[:60]}' → '{result[:60]}'")
    return result
