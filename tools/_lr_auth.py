"""Shared LR auth helpers for segment_search_metadata / segment_count / segment_persist.

Resolution priority (production → local dev fallback):

Token:
  1. Aegra auth_ctx (set by core/aegra_auth.py from auth-token header) — prod
  2. config["configurable"]["access_token"]                                          — SDK clients / tests
  3. GET TOKEN_ENDPOINT (localhost:10030)                                            — local dev token server

Org ID:
  1. Aegra auth_ctx ("org_id" from lr-org-id header)
  2. config["configurable"]["org_id"]
  3. caller-supplied default
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, Optional, Tuple  # Any/Dict used in _from_auth_ctx

import httpx
from langchain_core.runnables import RunnableConfig

logger = logging.getLogger(__name__)

TOKEN_ENDPOINT = os.getenv("TOKEN_ENDPOINT", "http://localhost:10030/token")
TOKEN_TTL_SECONDS = int(os.getenv("TOKEN_TTL_SECONDS", "300"))

_token_cache: Dict[str, Any] = {"token": None, "fetched_at": 0.0}


def _strip_bearer(token: str) -> str:
    return token[7:] if token.startswith("Bearer ") else token


def _from_auth_ctx() -> Tuple[Optional[str], Optional[str]]:
    """Pull (access_token, org_id) from Aegra's per-request auth context.

    Returns (None, None) if Aegra isn't the runtime (e.g. unit tests, local
    ad-hoc invocation) or no user is bound to the current request.
    """
    try:
        from aegra_api.core.auth_ctx import get_auth_ctx  # type: ignore
    except ImportError:
        return None, None
    ctx = get_auth_ctx()
    if ctx is None:
        return None, None
    user = getattr(ctx, "user", None)
    if user is None:
        return None, None
    # LangGraphUser exposes .to_dict() from MinimalUserDict; also supports attr access.
    data: Dict[str, Any] = {}
    try:
        if hasattr(user, "to_dict"):
            data = user.to_dict() or {}
    except Exception:
        pass
    token = data.get("access_token") or getattr(user, "access_token", None)
    org_id = data.get("org_id") or getattr(user, "org_id", None)
    if isinstance(token, str) and token:
        token = _strip_bearer(token.strip()).strip() or None
    else:
        token = None
    org_id = org_id.strip() if isinstance(org_id, str) and org_id.strip() else None
    return token, org_id


def _fetch_from_token_endpoint() -> Optional[str]:
    now = time.time()
    if _token_cache["token"] and (now - _token_cache["fetched_at"]) < TOKEN_TTL_SECONDS:
        return _token_cache["token"]
    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(TOKEN_ENDPOINT)
            resp.raise_for_status()
            raw = resp.text.strip()
            if not raw:
                return _token_cache.get("token")
            token = _strip_bearer(raw)
            _token_cache["token"] = token
            _token_cache["fetched_at"] = now
            logger.info("LR token fetched from %s (%d chars)", TOKEN_ENDPOINT, len(token))
            return token
    except Exception as e:
        logger.warning("TOKEN_ENDPOINT unavailable (%s): %s", TOKEN_ENDPOINT, e)
        return _token_cache.get("token")


def resolve_lr_token(config: Optional[RunnableConfig] = None) -> Optional[str]:
    """Return the raw LR bearer token (no 'Bearer ' prefix), or None."""
    # 1. Aegra auth context (auth-token header, per-request)
    token, _ = _from_auth_ctx()
    if token:
        return token

    # 2. config.configurable (SDK clients / tests passing token in run body)
    if config:
        cfg_token = (config.get("configurable") or {}).get("access_token")
        if cfg_token:
            return _strip_bearer(cfg_token.strip())

    # 3. Local dev token server
    return _fetch_from_token_endpoint()


def resolve_org_id(
    config: Optional[RunnableConfig] = None,
    default: Optional[str] = None,
) -> Tuple[Optional[str], str]:
    """Return (org_id, source). source ∈ {AUTH_CTX, CONFIG, DEFAULT}."""
    # 1. Aegra auth context (lr-org-id header)
    _, org = _from_auth_ctx()
    if org:
        return org, "AUTH_CTX"

    # 2. config.configurable
    if config:
        cfg_org = (config.get("configurable") or {}).get("org_id")
        if cfg_org:
            return cfg_org, "CONFIG"

    return default, "DEFAULT"
