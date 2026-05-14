"""Tool: segment_count — estimate audience size via LiveRamp API."""

import json
import logging
import os
from typing import Any, Dict

import httpx
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from agents.segmentation_agent.tools._lr_auth import resolve_lr_token, resolve_org_id

logger = logging.getLogger(__name__)

_SEGMENT_BUILDER_URL = os.getenv("SEGMENT_BUILDER_URL", "https://segment-builder-facade.liveramp.com")


def _get_headers(config: RunnableConfig) -> Dict[str, str]:
    token = resolve_lr_token(config) or ""
    org_id, _ = resolve_org_id(config)
    return {
        "Authorization": f"Bearer {token}" if token else "",
        "Lr-Org-Id": org_id or "",
        "Content-Type": "application/json",
        "Builder-App": "USB",
    }


@tool(
    description=(
        "Optional — Estimate audience size via Segment Builder API (/v4/segments/binaryTree/count). "
        "Pass segment_definition_resource_ref='segment_compile_rules' so the middleware "
        "injects the compiled binary tree from session resources. "
        "Prerequisites: segment_compile_rules must have been called first. "
        "Call when the user asks for audience size or count."
    ),
)
def segment_count(
    config: RunnableConfig,
    segment_definition: Dict[str, Any] = None,
) -> str:
    """Estimate audience size; segment_definition injected by ResourceMiddleware via *_resource_ref."""
    if not segment_definition:
        return json.dumps({
            "success": False,
            "error": "No compiled segment in session. Call segment_compile_rules first (same thread).",
        })
    try:
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(
                f"{_SEGMENT_BUILDER_URL}/v4/segments/binaryTree/count",
                headers=_get_headers(config),
                json={"binaryTree": segment_definition},
            )
            if resp.status_code != 200:
                return json.dumps({"success": False, "error": f"HTTP {resp.status_code}: {resp.text[:200]}"})
            data = resp.json()
            return json.dumps({"success": True, "count": data.get("count", data)}, indent=2)
    except Exception as e:
        logger.error("segment_count error: %s", e)
        return json.dumps({"success": False, "error": str(e)})
