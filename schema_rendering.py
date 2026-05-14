"""Shared schema-to-DDL rendering for the Segment Builder Agent.

Single source of truth for turning `search_results` (catalog JSON) into DDL
and field-semantics blocks. Used by:

  - segment_generate_rules_constrained  (BQ dialect, LLM prompt)
  - segment_validate_rule_syntax        (DuckDB dialect, mock table registration)
  - rule_evaluation.score_candidates    (BQ dialect, LLM prompt)

Generator and scorer must see byte-identical schema strings so the scorer
judges SQL against the same representation the generator was given.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Literal

Dialect = Literal["bq", "duckdb"]

# BigQuery type map — what the generated SQL will run against in prod.
_BQ_TYPES: Dict[str, str] = {
    "STRING": "STRING", "TEXT": "STRING", "VARCHAR": "STRING",
    "INT": "INT64", "INTEGER": "INT64", "BIGINT": "INT64", "INT64": "INT64",
    "FLOAT": "FLOAT64", "DOUBLE": "FLOAT64", "FLOAT64": "FLOAT64",
    "NUMERIC": "NUMERIC", "DECIMAL": "NUMERIC",
    "BOOLEAN": "BOOL", "BOOL": "BOOL",
    "DATE": "DATE", "TIMESTAMP": "TIMESTAMP", "DATETIME": "TIMESTAMP",
}

# DuckDB type map — for in-memory mock tables that validate table/column refs.
_DUCKDB_TYPES: Dict[str, str] = {
    "STRING": "VARCHAR", "TEXT": "VARCHAR", "VARCHAR": "VARCHAR",
    "INT": "INTEGER", "INTEGER": "INTEGER",
    "BIGINT": "BIGINT", "INT64": "BIGINT",
    "FLOAT": "FLOAT", "DOUBLE": "DOUBLE", "FLOAT64": "DOUBLE",
    "NUMERIC": "DOUBLE", "DECIMAL": "DOUBLE",
    "BOOLEAN": "BOOLEAN", "BOOL": "BOOLEAN",
    "DATE": "DATE", "TIMESTAMP": "TIMESTAMP", "DATETIME": "TIMESTAMP",
}


def qualified_table_id(t: Dict[str, Any]) -> str:
    """Legacy-engine table id: {asset_id}.TABLE.{sanitized_name}.

    Must be identical across generator, validator, scorer, and production
    execution — any drift means the generated SQL won't match mock tables.
    """
    tid = str(t.get("id", "unknown"))
    name = (t.get("name") or "unknown").replace(" ", "_")
    return f"{tid}.TABLE.{name}"


def _map_type(raw: str, dialect: Dialect) -> str:
    m = _BQ_TYPES if dialect == "bq" else _DUCKDB_TYPES
    default = "STRING" if dialect == "bq" else "VARCHAR"
    return m.get((raw or "").upper(), default)


def render_ddl_per_table(
    search_results: List[Dict[str, Any]], *, dialect: Dialect = "bq"
) -> List[str]:
    """One CREATE TABLE block per asset, typed for the requested dialect.

    RAMP_ID {STRING|VARCHAR} NOT NULL is always the first column (legacy
    convention — every leaf SELECT must return RAMP_ID). Assets without an
    `id` are skipped.
    """
    blocks: List[str] = []
    ramp_type = "STRING" if dialect == "bq" else "VARCHAR"
    for t in search_results:
        if not t.get("id"):
            continue
        tid = qualified_table_id(t)
        col_lines: List[str] = [f"  RAMP_ID {ramp_type} NOT NULL"]
        for f in (t.get("schema") or []):
            fn = f.get("field") or f.get("name") or ""
            if not fn or fn.upper() == "RAMP_ID":
                continue
            col_lines.append(f"  {fn} {_map_type(f.get('type') or '', dialect)}")
        cols = ",\n".join(col_lines)
        blocks.append(f"CREATE TABLE `{tid}` (\n{cols}\n)")
    return blocks


def render_ddl(search_results: List[Dict[str, Any]], *, dialect: Dialect = "bq") -> str:
    """DDL as a single string — CREATE TABLE blocks separated by blank lines.

    Suitable for embedding in an LLM prompt. No trailing semicolons; callers
    that need executable SQL should iterate `render_ddl_per_table`.
    """
    blocks = render_ddl_per_table(search_results, dialect=dialect)
    return "\n\n".join(blocks) if blocks else "(no tables)"


def render_semantics(search_results: List[Dict[str, Any]]) -> str:
    """Per-table field descriptions + examples; dialect-agnostic.

    Fields with neither description nor examples are skipped to keep the
    block tight. Returns an empty string if nothing renderable.
    """
    sections: List[str] = []
    for t in search_results:
        if not t.get("id"):
            continue
        tid = qualified_table_id(t)
        tdesc = (t.get("description") or "").strip()
        header = f"`{tid}`" + (f" — {tdesc}" if tdesc else "")
        field_lines: List[str] = []
        for f in (t.get("schema") or []):
            fn = f.get("field") or f.get("name") or ""
            if not fn:
                continue
            fdesc = (f.get("description") or "").strip()
            examples = f.get("examples") or []
            if not fdesc and not examples:
                continue
            parts: List[str] = []
            if fdesc:
                parts.append(fdesc)
            if examples:
                parts.append(f"examples: {json.dumps(examples, ensure_ascii=False)}")
            field_lines.append(f"  - {fn}: " + " | ".join(parts))
        if field_lines:
            sections.append(header + "\n" + "\n".join(field_lines))
    if not sections:
        return ""
    return "## Field Semantics\n\n" + "\n\n".join(sections)
