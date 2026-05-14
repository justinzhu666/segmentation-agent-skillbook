"""SQL to binary tree - parse SQL into SegmentDefinition (include/exclude)."""

import logging
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger("segment-mcp-server")


class SQLNode:
    """Binary tree node for SQL parsing (UNION/INTERSECT/EXCEPT or leaf)."""

    def __init__(self, value: str, left=None, right=None):
        self.value = value
        self.left = left
        self.right = right


def _normalize_sql(sql: str) -> str:
    sql = sql.replace("\\n", " ").replace("\n", " ").replace("\t", " ")
    sql = re.sub(r"\s{2,}", " ", sql)
    sql = sql.replace("`", "")
    sql = sql.strip()
    if sql.endswith(";"):
        sql = sql[:-1]
    return sql


def _is_wrapped(sql: str) -> bool:
    sql = sql.strip()
    if not sql.startswith("(") or not sql.endswith(")"):
        return False
    level = 0
    for i, c in enumerate(sql):
        if c == "(":
            level += 1
        elif c == ")":
            level -= 1
        if level == 0 and i < len(sql) - 1:
            return False
    return True


def _strip_outer(sql: str) -> str:
    def balanced(s):
        count = 0
        for c in s:
            if c == "(":
                count += 1
            elif c == ")":
                count -= 1
            if count < 0:
                return False
        return count == 0

    while sql.startswith("(") and sql.endswith(")") and balanced(sql[1:-1]):
        sql = sql[1:-1].strip()
    return sql


def _parse_sql_to_tree(
    sql: str, leaf_map: dict, abstract_id: list, is_top_level: bool = True, not_supported_reasons: list = None
) -> SQLNode:
    if not_supported_reasons is None:
        not_supported_reasons = []
    sql = sql.strip()
    sql = _strip_outer(sql)
    level = 0
    for i in range(len(sql)):
        if sql[i] == "(":
            level += 1
        elif sql[i] == ")":
            level -= 1
        elif level == 0 and sql[i:].lower().startswith(" except "):
            left = sql[:i].strip()
            right = sql[i + 8 :].strip()
            if not is_top_level:
                not_supported_reasons.append("EXCEPT_NOT_AT_TOP_LEVEL")
            return SQLNode(
                "EXCEPT",
                _parse_left_to_right(left, leaf_map, abstract_id, not_supported_reasons),
                _parse_left_to_right(right, leaf_map, abstract_id, not_supported_reasons),
            )
    return _parse_left_to_right(sql, leaf_map, abstract_id, not_supported_reasons)


def _parse_left_to_right(
    sql: str, leaf_map: dict, abstract_id: list, not_supported_reasons: list
) -> SQLNode:
    sql = _strip_outer(sql)
    tokens = []
    ops = []
    level = 0
    last = 0
    i = 0
    while i < len(sql):
        c = sql[i]
        if c == "(":
            level += 1
        elif c == ")":
            level -= 1
        elif level == 0:
            for op in [" union ", " intersect "]:
                if sql[i:].lower().startswith(op):
                    tokens.append(sql[last:i].strip())
                    ops.append(op.strip().upper())
                    i += len(op) - 1
                    last = i + 1
                    break
        i += 1
    tokens.append(sql[last:].strip())
    nodes = []
    for token in tokens:
        if _is_wrapped(token):
            nodes.append(
                _parse_sql_to_tree(token, leaf_map, abstract_id, False, not_supported_reasons)
            )
        else:
            name = chr(ord("a") + abstract_id[0])
            abstract_id[0] += 1
            leaf_map[name] = _strip_outer(token)
            nodes.append(SQLNode(name))
    root = nodes[0]
    for i, op in enumerate(ops):
        root = SQLNode(op, root, nodes[i + 1])
    return root


def _parse_value(raw: str):
    raw = raw.strip()
    if (raw.startswith("'") and raw.endswith("'")) or (
        raw.startswith('"') and raw.endswith('"')
    ):
        return raw[1:-1]
    if re.match(r"^-?\d+$", raw):
        return int(raw)
    if re.match(r"^-?\d+\.\d+$", raw):
        return float(raw)
    return raw


def _infer_type_from_value(value) -> str:
    if value is None:
        return "string"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "numeric"
    if re.match(r"\d{4}-\d{2}-\d{2}", str(value)):
        return "date"
    return "string"


def _parse_single_condition(
    condition: str, column_type_map: dict = None
) -> Optional[Dict[str, Any]]:
    if not condition or not condition.strip():
        return None
    condition = condition.strip()
    between_match = re.match(
        r"(.+?)\s+BETWEEN\s+(.+?)\s+AND\s+(.+)", condition, re.IGNORECASE
    )
    if between_match:
        field = between_match.group(1).strip()
        start_val = _parse_value(between_match.group(2).strip())
        end_val = _parse_value(between_match.group(3).strip())
        return {
            "field": field,
            "operator": "between",
            "value": {"start": start_val, "end": end_val},
            "type": _infer_type_from_value(start_val),
        }
    is_not_null_match = re.match(r"(.+?)\s+IS\s+NOT\s+NULL", condition, re.IGNORECASE)
    if is_not_null_match:
        field = is_not_null_match.group(1).strip()
        return {"field": field, "operator": "isSet", "value": None, "type": "string"}
    is_null_match = re.match(r"(.+?)\s+IS\s+NULL", condition, re.IGNORECASE)
    if is_null_match:
        field = is_null_match.group(1).strip()
        return {"field": field, "operator": "isNotSet", "value": None, "type": "string"}
    not_in_match = re.match(r"(.+?)\s+NOT\s+IN\s*\(([^)]+)\)", condition, re.IGNORECASE)
    if not_in_match:
        field = not_in_match.group(1).strip()
        values = [_parse_value(v.strip()) for v in not_in_match.group(2).split(",")]
        return {"field": field, "operator": "notIn", "value": values, "type": "string"}
    in_match = re.match(r"(.+?)\s+IN\s*\(([^)]+)\)", condition, re.IGNORECASE)
    if in_match:
        field = in_match.group(1).strip()
        values = [_parse_value(v.strip()) for v in in_match.group(2).split(",")]
        return {"field": field, "operator": "in", "value": values, "type": "string"}
    not_like_match = re.match(r"(.+?)\s+NOT\s+LIKE\s+(.+)", condition, re.IGNORECASE)
    if not_like_match:
        field = not_like_match.group(1).strip()
        value = _parse_value(not_like_match.group(2).strip())
        if isinstance(value, str):
            value = value.replace("%", "")
        return {"field": field, "operator": "notContains", "value": value, "type": "string"}
    like_match = re.match(r"(.+?)\s+LIKE\s+(.+)", condition, re.IGNORECASE)
    if like_match:
        field = like_match.group(1).strip()
        value = _parse_value(like_match.group(2).strip())
        if isinstance(value, str):
            value = value.replace("%", "")
        return {"field": field, "operator": "contains", "value": value, "type": "string"}
    operators = [
        (r"(.+?)\s*>=\s*(.+)", "greaterThanOrEqual"),
        (r"(.+?)\s*<=\s*(.+)", "lessThanOrEqual"),
        (r"(.+?)\s*!=\s*(.+)", "notEquals"),
        (r"(.+?)\s*<>\s*(.+)", "notEquals"),
        (r"(.+?)\s*=\s*(.+)", "equals"),
        (r"(.+?)\s*>\s*(.+)", "greaterThan"),
        (r"(.+?)\s*<\s*(.+)", "lessThan"),
    ]
    for pattern, op_name in operators:
        match = re.match(pattern, condition)
        if match:
            field = match.group(1).strip()
            value = _parse_value(match.group(2).strip())
            return {
                "field": field,
                "operator": op_name,
                "value": value,
                "type": _infer_type_from_value(value),
            }
    return None


def _parse_where_clause(
    where_clause: str, column_type_map: dict = None
) -> List[Dict[str, Any]]:
    if not where_clause or not where_clause.strip():
        return []
    where_clause = where_clause.strip()
    conditions = []
    current = ""
    paren_level = 0
    i = 0
    while i < len(where_clause):
        char = where_clause[i]
        if char == "(":
            paren_level += 1
            current += char
        elif char == ")":
            paren_level -= 1
            current += char
        elif paren_level == 0:
            rest = where_clause[i:].upper()
            if rest.startswith(" AND "):
                if (
                    " BETWEEN " in current.upper()
                    and current.upper().count(" AND ") < current.upper().count(" BETWEEN ")
                ):
                    current += char
                else:
                    if current.strip():
                        conditions.append(("and", current.strip()))
                    current = ""
                    i += 4
            elif rest.startswith(" OR "):
                if current.strip():
                    conditions.append(("or", current.strip()))
                current = ""
                i += 3
            else:
                current += char
        else:
            current += char
        i += 1
    if current.strip():
        conditions.append(("and", current.strip()))
    filters = []
    for idx, (logic, cond_str) in enumerate(conditions):
        filter_obj = _parse_single_condition(cond_str, column_type_map)
        if filter_obj:
            filter_obj["logic"] = logic if idx > 0 else "and"
            filters.append(filter_obj)
    return filters


def _convert_sql_to_segmentation(
    sql: str,
    column_type_map: dict = None,
    not_supported_reasons: list = None,
) -> Dict[str, Any]:
    if not_supported_reasons is None:
        not_supported_reasons = []
    table_match = re.search(
        r"FROM\s+([^\s]+)(?:\s+WHERE|\s+GROUP|\s*$)", sql, re.IGNORECASE
    )
    if not table_match:
        return {"type": "Segmentation", "audienceId": "", "audienceName": "UNKNOWN", "filters": None}
    table_full = table_match.group(1).strip()
    where_match = re.search(
        r"WHERE\s+(.+?)(?:\s+GROUP\s+BY|\s+HAVING|\s*$)", sql, re.IGNORECASE
    )
    where_clause = where_match.group(1).strip() if where_match else ""
    having_match = re.search(
        r"HAVING\s+(.+?)(?:\s+ORDER\s+BY|\s+LIMIT|\s*$)", sql, re.IGNORECASE
    )
    having_clause = having_match.group(1).strip() if having_match else ""
    parts = table_full.split(".")
    if len(parts) >= 3:
        audience_id = parts[0]
        audience_type = parts[1]
        audience_name = parts[2]
    else:
        audience_id = table_full
        audience_type = "TABLE"
        audience_name = table_full
    filter_list = _parse_where_clause(where_clause, column_type_map)
    having_filters = _parse_where_clause(having_clause, column_type_map)
    if having_filters:
        for hf in having_filters:
            hf["logic"] = "and"
        filter_list.extend(having_filters)
    if len(filter_list) == 0 and not where_clause and not having_clause:
        filters = {"field": "All members in the table", "operator": "isSet", "type": "entire_table_column"}
    elif len(filter_list) == 1:
        filters = filter_list[0]
    else:
        filters = filter_list
    return {
        "type": "Segmentation",
        "audienceId": audience_id,
        "audienceType": audience_type,
        "audienceName": audience_name,
        "filters": filters,
    }


def _convert_node_to_segment_like(
    node: SQLNode, leaf_map: dict, column_type_map: dict, not_supported_reasons: list
) -> Dict[str, Any]:
    if node.left is None and node.right is None:
        sql = leaf_map.get(node.value, "")
        return _convert_sql_to_segmentation(sql, column_type_map, not_supported_reasons)
    logic = node.value.lower()
    if logic == "union":
        logic = "or"
    elif logic == "intersect":
        logic = "and"
    left_result = _convert_node_to_segment_like(
        node.left, leaf_map, column_type_map, not_supported_reasons
    )
    right_result = _convert_node_to_segment_like(
        node.right, leaf_map, column_type_map, not_supported_reasons
    )
    return {
        "type": "SegmentLogic",
        "logic": logic,
        "left": left_result,
        "right": right_result,
        "isGroup": False,
    }


def _update_is_group(node: Dict[str, Any], parent_logic: str = None):
    if node.get("type") != "SegmentLogic":
        return
    current_logic = node.get("logic", "and")
    _update_is_group(node.get("left", {}), current_logic)
    _update_is_group(node.get("right", {}), current_logic)
    if parent_logic is not None and current_logic != parent_logic:
        node["isGroup"] = True
    else:
        node["isGroup"] = False


def _flatten_rules_from_segment(
    segment: Optional[Dict[str, Any]], logic_context: str = "and"
) -> List[Dict[str, Any]]:
    """
    Flatten SegmentLike structure into a list of rules for UI visualization.
    Each rule contains: field, operator, value, type, source_table, logic.
    Used to produce visual_structure for binary-tree-visualizer (ported from msb-ui).
    """
    rules: List[Dict[str, Any]] = []

    if segment is None:
        return rules

    seg_type = segment.get("type", "")

    if seg_type == "Segmentation":
        filters = segment.get("filters")
        if filters is None:
            return rules
        # filters can be single object or list
        filter_list = filters if isinstance(filters, list) else [filters]
        for idx, f in enumerate(filter_list):
            rule = {
                "id": f"rule_{idx}_{segment.get('audienceId', '')}",
                "field": f.get("field", ""),
                "operator": f.get("operator", "equals"),
                "value": f.get("value"),
                "type": f.get("type", "string"),
                "displayName": f.get("displayName"),
                "source_table": segment.get("audienceName", ""),
                "audience_id": segment.get("audienceId", ""),
                "logic": f.get("logic", "and") if idx > 0 else logic_context,
            }
            rules.append(rule)
        return rules
    elif seg_type == "SegmentLogic":
        logic = segment.get("logic", "and")
        left_rules = _flatten_rules_from_segment(segment.get("left"), logic)
        right_rules = _flatten_rules_from_segment(segment.get("right"), logic)
        rules.extend(left_rules)
        rules.extend(right_rules)
    return rules


def build_visual_structure(segment_definition: Dict[str, Any]) -> Dict[str, Any]:
    """
    Build visual_structure from segment_definition for UI rendering.
    Matches the format expected by binary-tree-visualizer.html and msb_mcp_poc.
    """
    include_rules = _flatten_rules_from_segment(segment_definition.get("include"))
    exclude_rules = _flatten_rules_from_segment(segment_definition.get("exclude"))
    return {
        "segment_info": {"name": "", "description": "", "editable": False},
        "include_rules": include_rules,
        "exclude_rules": exclude_rules,
        "available_operators": [
            {"id": "equals", "label": "equals"},
            {"id": "notEquals", "label": "does not equal"},
            {"id": "greaterThan", "label": "is greater than"},
            {"id": "greaterThanOrEqual", "label": "is greater than or equal to"},
            {"id": "lessThan", "label": "is less than"},
            {"id": "lessThanOrEqual", "label": "is less than or equal to"},
            {"id": "between", "label": "is between"},
            {"id": "in", "label": "is one of"},
            {"id": "notIn", "label": "is not one of"},
            {"id": "contains", "label": "contains"},
            {"id": "notContains", "label": "does not contain"},
            {"id": "isSet", "label": "is set"},
            {"id": "isNotSet", "label": "is not set"},
        ],
        "available_logic": [{"id": "and", "label": "AND"}, {"id": "or", "label": "OR"}],
    }


def _format_filter_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, dict) and "start" in value and "end" in value:
        return f"[{value['start']}, {value['end']}]"
    if isinstance(value, list):
        return "[" + ", ".join(repr(v) for v in value) + "]"
    if isinstance(value, str):
        return f"'{value}'"
    return str(value)


def _format_rule_line(rule: Dict[str, Any], idx: int) -> str:
    field = rule.get("field", "")
    op = rule.get("operator", "equals")
    val = _format_filter_value(rule.get("value"))
    logic = rule.get("logic", "and").upper()
    table = rule.get("source_table", "")
    prefix = f"  - [{logic}]" if idx > 0 else "  -"
    val_part = f" {val}" if val else ""
    table_part = f"  (table: {table})" if table else ""
    return f"{prefix} {field} {op}{val_part}{table_part}"


def render_definition_as_text(segment_definition: Dict[str, Any]) -> str:
    """Flatten binary tree into human/LLM-readable rule text.

    Reuses build_visual_structure() to produce a flat list of include/exclude rules,
    then formats them as a multi-line text block. Used by segment_load_edited_definition
    to expose UI-edited definition state to subsequent SQL generation.
    """
    if not isinstance(segment_definition, dict):
        return "(empty definition)"
    visual = build_visual_structure(segment_definition)
    include_rules = visual.get("include_rules", []) or []
    exclude_rules = visual.get("exclude_rules", []) or []
    lines: List[str] = []
    if include_rules:
        lines.append("Include rules:")
        for i, r in enumerate(include_rules):
            lines.append(_format_rule_line(r, i))
    else:
        lines.append("Include rules: (none)")
    if exclude_rules:
        lines.append("Exclude rules:")
        for i, r in enumerate(exclude_rules):
            lines.append(_format_rule_line(r, i))
    else:
        lines.append("Exclude rules: (none)")
    return "\n".join(lines)


_NUMERIC_TYPES = frozenset(
    {"numeric", "long", "integer", "double", "decimal", "int", "bignumeric",
     "int64", "smallint", "bigint", "tinyint", "byteint", "float64", "float"}
)


def _sql_name(name: str) -> str:
    if name is None:
        return ""
    return name.replace(" ", "_").replace(".", "_")


def _format_sql_value(value: Any, type_str: str) -> str:
    if value is None:
        return "NULL"
    if (type_str or "").lower() in _NUMERIC_TYPES:
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def _format_in_values(value: Any, type_str: str) -> str:
    if value is None:
        return "()"
    items = value if isinstance(value, list) else [value]
    if not items:
        return "()"
    return "(" + ", ".join(_format_sql_value(v, type_str) for v in items) + ")"


def _filter_to_sql(f: Dict[str, Any]) -> Optional[str]:
    field = f.get("field", "")
    if field == "All members in the table":
        return "1=1"
    op = (f.get("operator") or "equals").lower()
    value = f.get("value")
    type_str = f.get("type", "string")

    if type_str == "boolean":
        if value is None:
            return f"{field} IS NULL"
        items = value if isinstance(value, list) else [value]
        parts = []
        for v in items:
            if v is None:
                parts.append(f"{field} IS NULL")
            else:
                parts.append(f"{field} = {'TRUE' if v else 'FALSE'}")
        return "(" + " OR ".join(parts) + ")" if len(parts) > 1 else parts[0]

    if op == "isset":
        return f"{field} IS NOT NULL"
    if op == "isnotset":
        return f"{field} IS NULL"
    if op == "in":
        return f"{field} IN {_format_in_values(value, type_str)}"
    if op == "notin":
        return f"{field} NOT IN {_format_in_values(value, type_str)}"
    if op == "contains":
        return f"{field} LIKE '%{str(value).replace(chr(39), chr(39)+chr(39))}%'"
    if op == "notcontains":
        return f"{field} NOT LIKE '%{str(value).replace(chr(39), chr(39)+chr(39))}%'"
    if op == "startswith":
        return f"{field} LIKE '{str(value).replace(chr(39), chr(39)+chr(39))}%'"
    if op == "endswith":
        return f"{field} LIKE '%{str(value).replace(chr(39), chr(39)+chr(39))}'"
    if op == "equals":
        return f"{field} = {_format_sql_value(value, type_str)}"
    if op == "notequals":
        return f"{field} != {_format_sql_value(value, type_str)}"
    if op == "greaterthan":
        return f"{field} > {_format_sql_value(value, type_str)}"
    if op == "greaterthanorequal":
        return f"{field} >= {_format_sql_value(value, type_str)}"
    if op == "lessthan":
        return f"{field} < {_format_sql_value(value, type_str)}"
    if op == "lessthanorequal":
        return f"{field} <= {_format_sql_value(value, type_str)}"
    if op == "between":
        if isinstance(value, dict):
            start = _format_sql_value(value.get("start"), type_str)
            end = _format_sql_value(value.get("end"), type_str)
        else:
            start = end = "NULL"
        return f"{field} BETWEEN {start} AND {end}"
    return None


def _filters_to_where(filters: Any) -> str:
    if filters is None:
        return ""
    items = filters if isinstance(filters, list) else [filters]
    clauses = []
    for i, f in enumerate(items):
        sql = _filter_to_sql(f)
        if sql is None:
            continue
        if not clauses:
            clauses.append(sql)
        else:
            connector = (f.get("logic") or "and").upper()
            clauses.append(f"{connector} {sql}")
    return " ".join(clauses)


def _node_to_sql(node: Dict[str, Any]) -> Optional[str]:
    if node is None:
        return None
    node_type = node.get("type")
    if node_type == "SegmentLogic":
        left = _node_to_sql(node.get("left"))
        right = _node_to_sql(node.get("right"))
        if left is None and right is None:
            return None
        if left is None:
            return right
        if right is None:
            return left
        op = "INTERSECT" if (node.get("logic") or "and").lower() == "and" else "UNION"
        combined = f"{left} {op} {right}"
        return f"({combined})" if node.get("isGroup") else combined
    if node_type == "Segmentation":
        audience_id = node.get("audienceId", "")
        audience_type = node.get("audienceType", "TABLE")
        audience_name = _sql_name(node.get("audienceName", ""))
        table = f"`{audience_id}.{audience_type}.{audience_name}`"
        where = _filters_to_where(node.get("filters"))
        if where and where.strip() != "1=1":
            return f"SELECT RAMP_ID FROM {table} WHERE {where}"
        return f"SELECT RAMP_ID FROM {table}"
    return None


def binary_tree_to_sql(segment_definition: Dict[str, Any]) -> Optional[str]:
    """Convert a SegmentDefinition binary tree back to SQL.

    Inverse of sql_to_binary_tree(). Ported from Java BinaryTreeToSqlConverter.
    """
    if not isinstance(segment_definition, dict):
        return None
    include = segment_definition.get("include")
    if include is None:
        return None
    include_sql = _node_to_sql(include)
    if not include_sql:
        return None
    exclude = segment_definition.get("exclude")
    if exclude:
        exclude_sql = _node_to_sql(exclude)
        if exclude_sql:
            return f"{include_sql} EXCEPT ({exclude_sql})"
    return include_sql


def sql_to_binary_tree(
    sql: str, column_type_map: dict = None
) -> Dict[str, Any]:
    """Convert SQL to SegmentDefinition { include, exclude }."""
    if column_type_map is None:
        column_type_map = {}
    logger.info(f"[sql_to_binary_tree] Input SQL: {sql[:300]}...")
    sql = _normalize_sql(sql)
    leaf_map = {}
    abstract_id = [0]
    not_supported_reasons = []
    root = _parse_sql_to_tree(sql, leaf_map, abstract_id, True, not_supported_reasons)
    segment_definition = {"include": None, "exclude": None}
    if root.value == "EXCEPT":
        segment_definition["include"] = _convert_node_to_segment_like(
            root.left, leaf_map, column_type_map, not_supported_reasons
        )
        segment_definition["exclude"] = _convert_node_to_segment_like(
            root.right, leaf_map, column_type_map, not_supported_reasons
        )
    else:
        segment_definition["include"] = _convert_node_to_segment_like(
            root, leaf_map, column_type_map, not_supported_reasons
        )
    if segment_definition["include"]:
        _update_is_group(segment_definition["include"])
    if segment_definition["exclude"]:
        _update_is_group(segment_definition["exclude"])
    return {
        "segment_definition": segment_definition,
        "leaf_map": leaf_map,
        "not_supported_reasons": not_supported_reasons,
    }
