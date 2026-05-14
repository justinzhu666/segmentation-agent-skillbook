"""Tool: segment_load_edited_definition — ingest UI-edited segment definition back into agent state.

Use case: UI displays the binary_tree from segment_compile_rules, user manually edits it
(adds/removes filter conditions), and sends the edited definition back via this tool.

The tool:
  1. Validates basic shape of the binary tree (must have include and/or exclude keys).
  2. Fetches schema for all tables referenced in the definition via catalog bulkget API,
     renders DDL so segment_generate_rules_constrained has the correct schema context.
  3. Converts the binary tree back to SQL (binary_tree_to_sql) as the exact base SQL
     for subsequent LLM-based SQL regeneration.
  4. Returns Command that overwrites resources['segment_compile_rules'] AND stores under
     its own name so:
       - downstream count/preview/persist still work via segment_definition_resource_ref='segment_compile_rules'
       - segment_generate_rules_constrained can pick up base SQL and DDL via resource refs
"""

import json
import logging
import os
from typing import Annotated, Any, Dict, List, Optional, Set

import httpx
from langchain_core.messages import ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import InjectedToolCallId, tool
from langgraph.prebuilt import InjectedState
from langgraph.types import Command

from agents.segmentation_agent.schema_rendering import render_ddl
from agents.segmentation_agent.tools._lr_auth import resolve_lr_token, resolve_org_id
from agents.segmentation_agent.tools.sql_to_tree import binary_tree_to_sql, render_definition_as_text
from agents.segmentation_agent.tools.segment_search_metadata import SEMANTIC_SEARCH_LR_ORG_ID

logger = logging.getLogger(__name__)

CATALOG_API_BASE_URL = os.getenv(
    "CATALOG_API_BASE_URL",
    "https://catalog-api-internal-dmz.dev.liveramp.net",
)


def _extract_asset_ids(node: Any, result: Set[str]) -> None:
    if not isinstance(node, dict):
        return
    if node.get("type") == "Segmentation":
        aid = node.get("audienceId")
        if aid:
            result.add(aid)
        return
    _extract_asset_ids(node.get("left"), result)
    _extract_asset_ids(node.get("right"), result)


def _fetch_assets_by_ids(
    asset_ids: Set[str],
    lr_token: str,
    org_id: str,
) -> List[Dict[str, Any]]:
    """Call catalog bulkget API and return a list of asset dicts in search_results format."""
    url = f"{CATALOG_API_BASE_URL}/v3/assets/actions/bulkget"
    headers = {
        "LR-Org-ID": SEMANTIC_SEARCH_LR_ORG_ID,
        "Content-Type": "application/json",
        "Authorization": f"Bearer {lr_token}",
        "Accept": "*/*",
    }
    payload = {
        "orgID": org_id,
        "includes": ["schema"],
        "assetIDs": [{"idType": "uuid", "id": aid} for aid in asset_ids],
    }
    try:
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(url, headers=headers, json=payload)
        if resp.status_code != 200:
            logger.warning("bulkget returned %d: %s", resp.status_code, resp.text[:200])
            return []
        data = resp.json()
    except Exception as e:
        logger.warning("bulkget request failed: %s", e)
        return []

    results = []
    for item in data.get("assets", []):
        status = (item.get("status") or {}).get("httpStatus", 0)
        asset = item.get("asset")
        if status == 200 and isinstance(asset, dict):
            properties = asset.get("properties") or {}
            dataset_meta = properties.get("datasetMetadata")
            cleanroom_meta = properties.get("cleanRoomMetadata")
            if isinstance(dataset_meta, dict) and dataset_meta.get("name"):
                source_type = "dataset"
                source_name = dataset_meta.get("name")
            elif isinstance(cleanroom_meta, dict) and cleanroom_meta.get("cleanRoomName"):
                source_type = "cleanroom"
                source_name = cleanroom_meta.get("cleanRoomName")
            else:
                source_type = "unknown"
                source_name = None
            enriched = dict(asset)
            enriched["_source_type"] = source_type
            enriched["_source_name"] = source_name
            enriched["score"] = 1.0
            results.append(enriched)
        else:
            logger.warning("bulkget: asset %s not OK (status %d)", item.get("id"), status)
    return results


def _validate_definition(definition: Any) -> str:
    """Return error string if invalid, empty string if OK."""
    if not isinstance(definition, dict):
        return "definition must be a JSON object"
    if "include" not in definition and "exclude" not in definition:
        return "definition must contain 'include' and/or 'exclude' keys"
    for side in ("include", "exclude"):
        node = definition.get(side)
        if node is None:
            continue
        if not isinstance(node, dict):
            return f"definition.{side} must be a JSON object or null"
        if "type" not in node:
            return f"definition.{side} must contain 'type' field (Segmentation or SegmentLogic)"
    return ""


@tool(
    description=(
        "Load a user-edited segment definition (binary tree) from the UI back into agent state. "
        "Call this when the user message contains an [EDITED_DEFINITION_BEGIN]...[EDITED_DEFINITION_END] block "
        "with a JSON binary tree. After loading, downstream tools (count/preview/persist) automatically pick up "
        "the edited version via segment_definition_resource_ref='segment_compile_rules'. "
        "For subsequent SQL generation, pass base_sql_resource_ref='segment_load_edited_definition' "
        "and search_results_resource_ref='segment_load_edited_definition' "
        "to segment_generate_rules_constrained so the LLM has the exact base SQL and correct DDL. "
        "Input: definition (binary tree dict with 'include' and optional 'exclude'). "
        "Output: status + readable summary of loaded rules."
    ),
)
def segment_load_edited_definition(
    definition: Dict[str, Any],
    config: RunnableConfig,
    tool_call_id: Annotated[str, InjectedToolCallId],
    state: Annotated[Dict[str, Any], InjectedState] = None,
) -> Command:
    """Validate, fetch DDL for referenced tables, convert to SQL, overwrite resources['segment_compile_rules']."""
    err = _validate_definition(definition)
    if err:
        logger.warning("segment_load_edited_definition: invalid definition: %s", err)
        return Command(update={
            "messages": [
                ToolMessage(
                    content=json.dumps({"status": "error", "error": err}),
                    tool_call_id=tool_call_id,
                    name="segment_load_edited_definition",
                )
            ],
        })

    # Extract all asset IDs referenced in the binary tree
    asset_ids: Set[str] = set()
    _extract_asset_ids(definition.get("include"), asset_ids)
    _extract_asset_ids(definition.get("exclude"), asset_ids)

    # Fetch schema for those assets from catalog
    search_results: List[Dict[str, Any]] = []
    if asset_ids:
        lr_token = resolve_lr_token(config)
        org_id, _ = resolve_org_id(config)
        if lr_token and org_id:
            search_results = _fetch_assets_by_ids(asset_ids, lr_token, org_id)
            logger.info(
                "segment_load_edited_definition: fetched %d/%d assets from catalog",
                len(search_results), len(asset_ids),
            )
        else:
            logger.warning("segment_load_edited_definition: no token/org_id, skipping DDL fetch")

    ddl_block = render_ddl(search_results, dialect="bq") if search_results else None

    summary_text = render_definition_as_text(definition)
    base_sql = binary_tree_to_sql(definition)
    payload: Dict[str, Any] = {
        "success": True,
        "segment_definition": definition,
        "sql": base_sql,
        "search_results": search_results,
        "edited_definition_summary": summary_text,
        "not_supported_reasons": [],
    }

    existing_resources = (state or {}).get("resources") or {}
    new_resources = {
        **existing_resources,
        "segment_compile_rules": payload,
        "segment_load_edited_definition": payload,
    }

    response_msg = json.dumps({
        "status": "ok",
        "summary": summary_text,
        "tables_fetched": len(search_results),
        "ddl_available": ddl_block is not None,
        "stored_under": ["segment_compile_rules", "segment_load_edited_definition"],
        "next_step": (
            "When calling segment_generate_rules_constrained for further refinements, pass: "
            "base_sql_resource_ref='segment_load_edited_definition' and "
            "search_results_resource_ref='segment_load_edited_definition' "
            "so the new SQL preserves existing conditions and uses the correct table schemas."
        ),
    }, indent=2)

    logger.info(
        "segment_load_edited_definition: loaded definition, %d tables, base_sql=%s",
        len(search_results),
        bool(base_sql),
    )

    return Command(update={
        "resources": new_resources,
        "messages": [
            ToolMessage(
                content=response_msg,
                tool_call_id=tool_call_id,
                name="segment_load_edited_definition",
            )
        ],
    })
