"""Tool: segment_validate_rule_syntax — DuckDB SQL syntax + schema validation.

When search_results are provided, mock tables are registered in an in-memory DuckDB
so the validator checks:
  - SQL parse structure           (ParserException   → broken SQL)
  - Table references exist        (CatalogException  → unknown table)
  - Column references exist       (BinderException   → unknown column)

Without search_results it falls back to parser-only mode (legacy behaviour).
"""

import json
import logging
from typing import Any, Dict, List, Optional

from langchain_core.tools import tool

from agents.segmentation_agent.schema_rendering import render_ddl_per_table

logger = logging.getLogger(__name__)


def _register_mock_tables(conn, search_results: List[Dict[str, Any]]) -> None:
    """Create in-memory mock tables (DuckDB dialect) so DuckDB can validate table/column references.

    Uses the shared schema_rendering module so the generator, validator, and
    scorer all agree on the table-id convention. DDL is rendered with backtick
    identifiers (matching what LLMs produce) and rewritten to double-quotes on
    the way into DuckDB — same substitution the SQL check path does below.
    """
    for ddl in render_ddl_per_table(search_results, dialect="duckdb"):
        create_sql = ddl.replace("`", '"')
        logger.info("Registering mock table in DuckDB for validation: %s", create_sql)
        try:
            conn.execute(create_sql)
        except Exception as e:
            logger.warning("Failed to register mock table: %s — stmt was: %s", e, create_sql[:200])


def _check_one(sql: str, search_results: Optional[List[Dict[str, Any]]]) -> Dict[str, Any]:
    try:
        import duckdb
        conn = duckdb.connect(":memory:")

        if search_results:
            _register_mock_tables(conn, search_results)
            # With mock tables registered, ALL exceptions indicate real problems.
            # Rewrite backtick-quoted table names to double-quoted for DuckDB compatibility.
            check_sql = sql.replace("`", '"')
            conn.execute(f"EXPLAIN {check_sql}")
            return {"valid": True, "error": None, "error_type": None}
        else:
            # Parser-only fallback: only ParserException counts as a syntax error.
            try:
                conn.execute(f"EXPLAIN {sql}")
                return {"valid": True, "error": None, "error_type": None}
            except Exception as e:
                error_type = type(e).__name__
                is_syntax_error = "ParserException" in error_type
                return {
                    "valid": not is_syntax_error,
                    "error": str(e) if is_syntax_error else None,
                    "error_type": error_type,
                }

    except Exception as e:
        error_type = type(e).__name__
        return {"valid": False, "error": str(e), "error_type": error_type}


@tool
def segment_validate_rule_syntax(
    candidate_sqls: List[str],
    search_results: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Validate SQL syntax AND table/column references using DuckDB.

    When search_results are provided, mock tables are registered so DuckDB
    also catches unknown table names and unknown column references.
    Without search_results, only parse-level syntax errors are caught.

    Args:
        candidate_sqls: List of SQL strings to validate
        search_results: output_data.search_results from segment_search_metadata
                        (enables full table/column reference validation)

    Returns:
        JSON with results list [{index, sql_preview, valid, error, error_type}]
        and summary counts
    """
    mode = "full (table+column)" if search_results else "parser-only"
    results = []
    for i, sql in enumerate(candidate_sqls):
        check = _check_one(sql, search_results)
        results.append({
            "index": i + 1,
            "sql_preview": sql[:120],
            "valid": check["valid"],
            "error": check.get("error"),
            "error_type": check.get("error_type"),
        })

    valid_count = sum(1 for r in results if r["valid"])
    logger.info(f"segment_validate_rule_syntax [{mode}]: results：{results}")
    return json.dumps({
        "validation_mode": mode,
        "results": results,
        "valid_count": valid_count,
        "total": len(results),
    }, indent=2)
