"""Data-mixing constraint suffix for SQL generation prompts.

Plain Python — not a @tool. Called by segment_generate_rules_constrained
when building the generation prompt. The `custom_rules` hook lets future
per-org / per-request config append rules without modifying code.
"""

from typing import List, Optional

_DEFAULT_DATA_RULES: tuple = (
    "2P (second-party) data CANNOT be combined with 3P (third-party) data in the same SQL query.",
    "Dataset tables and Cleanroom tables CANNOT be mixed in the same segment. "
    "Use tables from only ONE source type (all dataset OR all cleanroom).",
    "If the user needs both 2P and 3P data, or both dataset and cleanroom tables, "
    "create TWO separate segments instead of one.",
)


def get_data_constraints_prompt(custom_rules: Optional[List[str]] = None) -> str:
    """Build the data-restriction prompt suffix (defaults + optional custom rules)."""
    rules = list(_DEFAULT_DATA_RULES)
    if custom_rules:
        rules.extend(custom_rules)
    rules_text = "\n".join(f"- {r}" for r in rules)
    return f"**CRITICAL DATA RESTRICTION RULES (MUST FOLLOW):**\n{rules_text}\n"
