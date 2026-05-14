"""Tool: segment_persist — save segment to LiveRamp."""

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
        "Persist segment to LiveRamp. Only call after explicit user confirmation. "
        "Inputs: name, description; pass segment_definition_resource_ref='segment_compile_rules' so "
        "the middleware injects the compiled binary tree from session resources. "
        "Prerequisites: segment_compile_rules must have been called first."
    ),
)
def segment_persist(
    name: str,
    description: str,
    config: RunnableConfig,
    segment_definition: Dict[str, Any] = None,
) -> str:
    """Persist segment to LiveRamp; segment_definition injected by ResourceMiddleware via *_resource_ref."""
    if not segment_definition:
        return json.dumps({
            "success": False,
            "error": "No compiled segment in session. Call segment_compile_rules first (same thread).",
        })
    try:
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(
                f"{_SEGMENT_BUILDER_URL}/v4/segments/binaryTree",
                headers=_get_headers(config),
                json={"name": name, "description": description, "binaryTree": segment_definition},
            )
            if resp.status_code not in (200, 201):
                return json.dumps({"success": False, "error": f"HTTP {resp.status_code}: {resp.text[:200]}"})
            return json.dumps({"success": True, "segment": resp.json()}, indent=2)
    except Exception as e:
        logger.error("segment_persist error: %s", e)
        return json.dumps({"success": False, "error": str(e)})
