"""Tool: segment_search_metadata — aligned with mcp-poc semantic_search (metadata.py).

Same vector-search-v2 call, score map, transform, threshold filter, and slim fields
(qualifiedName, version) as mcp-server/src/tools/metadata.py.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Dict, List, Optional

import httpx
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from agents.segmentation_agent.tools._lr_auth import resolve_lr_token, resolve_org_id

logger = logging.getLogger(__name__)

# Match mcp-poc/mcp-server/src/tools/metadata.py
SEMANTIC_SEARCH_API_URL = os.getenv(
    "SEMANTIC_SEARCH_API_URL",
    "https://catalog-api-internal-dmz.dev.liveramp.net/v3/assets/actions/vector-search-v2",
)
SEMANTIC_SEARCH_ORG_ID = "01JXHQHD1K4WRHAR1ZBZ5D1Q6Z"
SEMANTIC_SEARCH_LR_ORG_ID = "01G533NFREWBBBVZ5H56GCWK23"
SEMANTIC_SEARCH_NEIGHBOR_COUNT = int(os.getenv("SEMANTIC_SEARCH_NEIGHBOR_COUNT", "50"))
SCORE_THRESHOLD = float(os.getenv("SEMANTIC_SEARCH_SCORE_THRESHOLD", "0.5"))
MAX_RESULTS_FOR_LLM = 50
MAX_EXAMPLES_PER_FIELD = 50

def _cap_examples_in_schema(obj: Any) -> Any:
    """Truncate every ``examples`` list to at most MAX_EXAMPLES_PER_FIELD (recursive)."""
    if isinstance(obj, list):
        return [_cap_examples_in_schema(item) for item in obj]
    if isinstance(obj, dict):
        out: Dict[str, Any] = {}
        for k, v in obj.items():
            if k == "examples" and isinstance(v, list) and len(v) > MAX_EXAMPLES_PER_FIELD:
                out[k] = list(v[:MAX_EXAMPLES_PER_FIELD])
            else:
                out[k] = _cap_examples_in_schema(v)
        return out
    return obj

def _call_semantic_search_api(
    query_text: str,
    lr_token: str,
    org_id: Optional[str] = None,
) -> Dict[str, Any]:
    effective_org_id = org_id if org_id else SEMANTIC_SEARCH_ORG_ID
    headers = {
        "LR-Org-ID": SEMANTIC_SEARCH_LR_ORG_ID,
        "Content-Type": "application/json",
        "Authorization": f"Bearer {lr_token}",
        "Accept": "*/*",
        "Connection": "keep-alive",
    }

    payload = {
        "queryText": query_text,
        "orgID": effective_org_id,
        "neighborCount": SEMANTIC_SEARCH_NEIGHBOR_COUNT,
        "hidden": False,
        "sensitive": True,
        "searchType": "SEMANTIC_SEARCH_ONLY",
    }

    logger.info(
        "Calling semantic search API: org_id=%s, token_len=%s",
        effective_org_id,
        len(lr_token),
    )

    try:
        with httpx.Client(timeout=30.0) as client:
            response = client.post(SEMANTIC_SEARCH_API_URL, headers=headers, json=payload)

        if response.status_code == 401:
            logger.error("401 Unauthorized: %s", response.text[:500])
            return {
                "error": True,
                "error_type": "token_expired",
                "message": f"LR Token has expired. API response: {response.text[:300]}",
                "status_code": 401,
            }
        if response.status_code == 403:
            logger.error("403 Forbidden: %s", response.text[:500])
            return {
                "error": True,
                "error_type": "token_invalid",
                "message": f"403 Forbidden. API response: {response.text[:300]}",
                "status_code": 403,
            }
        if response.status_code != 200:
            return {
                "error": True,
                "error_type": "api_error",
                "message": f"API returned status {response.status_code}: {response.text[:200]}",
                "status_code": response.status_code,
            }
        return response.json()

    except httpx.TimeoutException:
        return {
            "error": True,
            "error_type": "timeout",
            "message": "Request timed out. Please try again.",
        }
    except httpx.RequestError as e:
        return {
            "error": True,
            "error_type": "network_error",
            "message": f"Network error: {e!s}",
        }
    except Exception as e:
        return {
            "error": True,
            "error_type": "unknown_error",
            "message": f"Unexpected error: {e!s}",
        }


def _build_asset_score_map(api_response: Dict[str, Any]) -> Dict[str, float]:
    score_map: Dict[str, float] = {}
    vector_rankings = api_response.get("vectorRanking", [])
    if not vector_rankings:
        logger.info("No vectorRanking found in API response")
        return score_map

    for entry in vector_rankings:
        vector_id = entry.get("vectorID", "")
        score = entry.get("score", 0.0)
        if not vector_id or not isinstance(score, (int, float)):
            continue
        asset_id = vector_id
        for delimiter in ["_$TABLE$_", "_$COLUMN$_"]:
            idx = vector_id.find(delimiter)
            if idx != -1:
                asset_id = vector_id[:idx]
                break
        if asset_id not in score_map or score > score_map[asset_id]:
            score_map[asset_id] = score
    return score_map


def _transform_api_response_to_results(api_response: Dict[str, Any]) -> List[Dict[str, Any]]:
    score_map = _build_asset_score_map(api_response)
    assets = api_response.get("assets", [])
    results: List[Dict[str, Any]] = []

    if assets:
        logger.info("API Response - First asset keys: %s", list(assets[0].keys()))
        if "schema" in assets[0]:
            logger.info(
                "API Response - First asset schema count: %s",
                len(assets[0].get("schema", [])),
            )
        else:
            logger.info(
                "API Response - No 'schema' key. Asset sample: %s",
                json.dumps(assets[0], default=str)[:500],
            )

    for asset in assets:
        properties = asset.get("properties", {})
        dataset_metadata = properties.get("datasetMetadata")
        cleanroom_metadata = properties.get("cleanRoomMetadata")

        if dataset_metadata and (
            isinstance(dataset_metadata, dict) and dataset_metadata.get("name")
        ):
            source_type = "dataset"
            source_name = dataset_metadata.get("name", "Unknown Dataset")
        elif cleanroom_metadata and (
            isinstance(cleanroom_metadata, dict) and cleanroom_metadata.get("cleanRoomName")
        ):
            source_type = "cleanroom"
            source_name = cleanroom_metadata.get("cleanRoomName", "Unknown Cleanroom")
        else:
            source_type = "unknown"
            source_name = None

        enriched_asset = dict(asset)
        enriched_asset["_source_type"] = source_type
        enriched_asset["_source_name"] = source_name
        enriched_asset["score"] = score_map.get(asset.get("id", ""), 0.0)
        results.append(enriched_asset)

    results.sort(key=lambda x: x.get("score", 0.0), reverse=True)
    return results




@tool(
    description="""Semantic search over the LiveRamp catalog (vector-search-v2). Input: query (typically user_summary from segment_rewrite_input). Full JSON is stored in graph state under resources["segment_search_metadata"]; the model sees a short summary with resource_ref only. Later tools read from state — do not paste search_results in tool args. If results have low relevance (scores < 0.3), try rephrasing the query and search again. If token errors, stop and ask the user to refresh auth.
Prerequisites: none (but best results when query comes from segment_rewrite_input).

Returns raw asset data for SQL generation (sub-agents apply constraints internally).
Parameters:
- query: The search query describing what tables/columns you're looking for
- lr_token: (Optional) The LiveRamp authorization token - will be auto-injected if not provided

Output Structure:
The API returns a list of asset objects in output_data.search_results. Each asset is AUTO-ENRICHED with source classification:
```json
{
  "id": "asset-uuid",
  "name": "TABLE_NAME",
  "description": "Table description",
  "assetType": "TABLE|VIEW|SEGMENT",
  "properties": {
    "displayName": "Human readable name",
    "datasetMetadata": {"name": "Dataset Name"},
    "cleanRoomMetadata": {"cleanRoomName": "Cleanroom Name"}
  },
  "schema": [
    {
      "name": "column_name",
      "dataType": "STRING|INTEGER|DATE|NUMERIC|BOOLEAN",
      "description": "Column description",
      "nullable": true,
      "examples": ["value1", "value2"],
      "properties": {"displayName": "Column Display Name"}
    }
  ],
  "_source_type": "dataset|cleanroom|unknown",
  "_source_name": "Source Name or null"
}
""")
def segment_search_metadata(
    query: str,
    config: RunnableConfig,
    lr_token: Optional[str] = None,
) -> str:
    """Search the LiveRamp catalog (vector-search-v2). Behavior matches mcp-poc `semantic_search`.

    Results are cached per LangGraph thread_id for segment_generate_rules_constrained
    (do not re-send search_results in tool args; the generator reads from cached
    resources via search_results_resource_ref).

    Token: /tmp/msb_lr_token.txt > LR_TOKEN env > optional lr_token argument.
    Org: /tmp/msb_org_id.txt > MSB_ORG_ID env > default org (same as mcp-poc).

    Args:
        query: Natural-language description (e.g. user_summary from rewrite)
        lr_token: Optional LR bearer token if not in file/env

    Returns:{
        "output_data": {
            "search_results": search_results
        }
    }
    """
    start_time = time.time()
    task_id = f"semantic_search_{int(time.time() * 1000)}"
    logger.info("[%s] Searching for: %s...", task_id, query[:100])

    token = resolve_lr_token(config)

    if not token:
        return json.dumps(
            {
                "task_id": task_id,
                "tool_id": "semantic_search",
                "status": "error",
                "error": {
                    "error_type": "token_missing",
                    "message": (
                        "LR Token is required for semantic search. "
                    ),
                },
                "output_data": {
                    "search_results": [],
                    "ddl_schemas": [],
                    "total_results": 0,
                },
                "execution_metadata": {
                    "execution_time_ms": (time.time() - start_time) * 1000,
                    "attempt_count": 1,
                    "error_info": "Token not provided",
                },
            },
            indent=2,
            ensure_ascii=False,
        )

    org_id, org_source = resolve_org_id(config, default=SEMANTIC_SEARCH_ORG_ID)
    logger.info("[%s] Org ID: %s (source: %s)", task_id, org_id, org_source)

    api_response = _call_semantic_search_api(query_text=query, lr_token=token, org_id=org_id)

    if api_response.get("error"):
        error_type = api_response.get("error_type", "unknown")
        error_message = api_response.get("message", "Unknown error occurred")
        logger.error("[%s] API error: %s - %s", task_id, error_type, error_message)
        return json.dumps(
            {
                "status": "error",
                "task_id": task_id,
                "tool_id": "semantic_search",
                "error": {
                    "error_type": error_type,
                    "message": error_message,
                    "requires_token_refresh": error_type in ("token_expired", "token_invalid"),
                },
                "output_data": {"search_results": [], "ddl_schemas": [], "total_results": 0},
                "execution_metadata": {
                    "execution_time_ms": (time.time() - start_time) * 1000,
                    "attempt_count": 1,
                },
            },
            indent=2,
            ensure_ascii=False,
        )

    all_search_results = _transform_api_response_to_results(api_response)
    execution_time_ms = (time.time() - start_time) * 1000

    top_relevance_score = 0.0
    scores_found: List[float] = []
    for result in all_search_results:
        score = result.get("score", 0.0)
        if isinstance(score, (int, float)):
            scores_found.append(float(score))
            if score > top_relevance_score:
                top_relevance_score = float(score)

    meets_threshold = top_relevance_score >= SCORE_THRESHOLD
    relevant_results = [r for r in all_search_results if r.get("score", 0.0) >= SCORE_THRESHOLD]
    if not relevant_results:
        relevant_results = all_search_results[:5]
    else:
        relevant_results = relevant_results[:MAX_RESULTS_FOR_LLM]

    search_results: List[Dict[str, Any]] = []
    for r in relevant_results:
        slim_result: Dict[str, Any] = {
            "id": r.get("id", ""),
            "qualifiedName": r.get("qualifiedName", ""),
            "name": r.get("name", ""),
            "description": r.get("description", ""),
            "assetType": r.get("assetType", ""),
            "score": r.get("score", 0.0),
            "_source_type": r.get("_source_type", "unknown"),
            "_source_name": r.get("_source_name"),
        }
        if "schema" in r:
            slim_result["schema"] = _cap_examples_in_schema(r["schema"])
        if "version" in r:
            slim_result["version"] = r["version"]
        search_results.append(slim_result)

    dataset_tables = [r for r in search_results if r.get("_source_type") == "dataset"]
    cleanroom_tables = [r for r in search_results if r.get("_source_type") == "cleanroom"]
    unknown_tables = [r for r in search_results if r.get("_source_type") == "unknown"]
    mixed_sources = len(dataset_tables) > 0 and len(cleanroom_tables) > 0
    source_warning: Optional[str] = None
    if mixed_sources:
        source_warning = (
            "WARNING: Results contain BOTH dataset and cleanroom tables. "
            "These CANNOT be mixed in the same segment. "
            "Select tables from only ONE source type."
        )

    logger.info(
        "[%s] Filtered: %s total -> %s for LLM (threshold >= %s, max %s)",
        task_id,
        len(all_search_results),
        len(search_results),
        SCORE_THRESHOLD,
        MAX_RESULTS_FOR_LLM,
    )
    logger.info(
        "[%s] Top relevance: %.3f, meets threshold: %s | dataset=%s cleanroom=%s unknown=%s",
        task_id,
        top_relevance_score,
        meets_threshold,
        len(dataset_tables),
        len(cleanroom_tables),
        len(unknown_tables),
    )

    payload: Dict[str, Any] = {
        "output_data": {
            "search_results": search_results
        }
    }
    if source_warning:
        payload["source_warning"] = source_warning

    return json.dumps(payload, indent=2, ensure_ascii=False)
