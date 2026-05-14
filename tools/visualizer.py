"""Visualization helpers — ported from mcp-poc/mcp-server/src/tools/visualizer.py."""

from typing import Any, Dict, Optional

from agents.segmentation_agent.tools.sql_to_tree import build_visual_structure

OP_LABELS = {
    "equals": "equals", "notEquals": "does not equal",
    "greaterThan": "is greater than", "greaterThanOrEqual": "is greater than or equal to",
    "lessThan": "is less than", "lessThanOrEqual": "is less than or equal to",
    "between": "is between", "in": "is one of", "notIn": "is not one of",
    "contains": "contains", "notContains": "does not contain",
    "isSet": "is set", "isNotSet": "is not set",
}


def _escape_html(s: Any) -> str:
    if s is None:
        return ""
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _build_rule_html(rule: Dict[str, Any]) -> str:
    op = rule.get("operator", "equals")
    op_label = OP_LABELS.get(op, op)
    value = rule.get("value")
    if op in ("isSet", "isNotSet"):
        value_html = ""
    elif op == "between" and isinstance(value, dict):
        value_html = (
            f'<div class="rule-value-between">'
            f'<span class="rule-value">{_escape_html(value.get("start",""))}</span>'
            f'<span>and</span>'
            f'<span class="rule-value">{_escape_html(value.get("end",""))}</span></div>'
        )
    elif isinstance(value, list):
        value_html = f'<span class="rule-value">{_escape_html(", ".join(str(v) for v in value))}</span>'
    elif value is not None and value != "":
        value_html = f'<span class="rule-value">{_escape_html(value)}</span>'
    else:
        value_html = ""

    t = (rule.get("type") or "string").lower()
    if t in ("date", "timestamp"):
        icon_path = 'M8 7V3m8 4V3m-9 8h10M5 21h14a2 2 0 002-2V7a2 2 0 00-2-2H5a2 2 0 00-2 2v12a2 2 0 002 2z'
    elif t in ("integer", "numeric", "decimal"):
        icon_path = 'M7 20l4-16m2 16l4-16M6 9h14M4 15h14'
    else:
        icon_path = 'M4 6h16M4 12h16m-7 6h7'
    icon_svg = f'<svg fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="{icon_path}"/></svg>'

    return (
        f'<div class="rule-card">'
        f'<div class="rule-type-icon">{icon_svg}</div>'
        f'<span class="rule-field">{_escape_html(rule.get("field",""))}</span>'
        f'<span class="rule-operator">{_escape_html(op_label)}</span>'
        f'{value_html}</div>'
    )


def generate_visualization_html(bt: Dict[str, Any], name: str = "Segment Definition", desc: str = "") -> str:
    vs = build_visual_structure(bt)
    inc_html = "".join(_build_rule_html(r) for r in vs.get("include_rules", [])) or '<div class="empty-rules">No include rules</div>'
    exc_html = "".join(_build_rule_html(r) for r in vs.get("exclude_rules", [])) or '<div class="empty-rules">No exclude rules</div>'
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0">
    <title>Segment: {_escape_html(name)}</title>
    <style>
        :root{{--bg:#f9fafb;--panel:#fff;--border:#e5e7eb;--text:#1a1a1a;--muted:#6b7280}}
        *{{margin:0;padding:0;box-sizing:border-box}}
        body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;background:var(--bg);color:var(--text);padding:1.5rem}}
        .container{{max-width:900px;margin:0 auto}}
        h1{{font-size:1.5rem;margin-bottom:1rem}}
        .panel{{background:var(--panel);border:1px solid var(--border);border-radius:12px;overflow:hidden;font-size:.875rem;margin-top:1rem;box-shadow:0 4px 12px rgba(0,0,0,.08)}}
        .header{{display:flex;padding:1.25rem 1.5rem;border-bottom:1px solid var(--border)}}
        .body{{padding:1.5rem}}
        .section{{margin-bottom:1.5rem}}
        .section-title{{font-size:.9375rem;font-weight:500;margin-bottom:1rem}}
        .rules{{display:flex;flex-direction:column;gap:.75rem;padding:1rem;background:#f9fafb;border:1px solid var(--border);border-radius:8px}}
        .rule-card{{display:flex;align-items:center;gap:.75rem;padding:.75rem 1rem;background:#fff;border:1px solid var(--border);border-radius:8px}}
        .rule-type-icon{{width:24px;height:24px;display:flex;align-items:center;justify-content:center;color:var(--muted);flex-shrink:0}}
        .rule-type-icon svg{{width:18px;height:18px}}
        .rule-field{{font-weight:500;font-size:.875rem}}
        .rule-operator{{color:var(--muted);font-size:.875rem}}
        .rule-value{{padding:.375rem .75rem;background:#f3f4f6;border:1px solid var(--border);border-radius:6px;font-size:.875rem}}
        .rule-value-between{{display:flex;align-items:center;gap:.5rem}}
        .empty-rules{{color:var(--muted);font-style:italic;padding:.5rem 0}}
        .divider{{height:1px;background:var(--border);margin:1.5rem 0}}
    </style>
</head>
<body>
<div class="container">
    <h1>Segment Binary Tree</h1>
    <div class="panel">
        <div class="header"><b>{_escape_html(name)}</b>&nbsp;<span style="color:var(--muted)">{_escape_html(desc)}</span></div>
        <div class="body">
            <div class="section"><div class="section-title">Include rules</div><div class="rules">{inc_html}</div></div>
            <div class="divider"></div>
            <div class="section"><div class="section-title">Exclude rules</div><div class="rules">{exc_html}</div></div>
        </div>
    </div>
</div>
</body>
</html>"""


def visualize_binary_tree_impl(
    binary_tree: Dict[str, Any],
    segment_name: Optional[str] = None,
    segment_description: Optional[str] = None,
) -> Dict[str, Any]:
    bt = binary_tree.get("binary_tree") if isinstance(binary_tree.get("binary_tree"), dict) else binary_tree
    if not bt or (not bt.get("include") and not bt.get("exclude")):
        return {"success": False, "error": "Invalid binary_tree: expected {include, exclude}", "html": None}
    name = segment_name or "Segment Definition"
    desc = segment_description or ""
    try:
        html = generate_visualization_html(bt, str(name), str(desc))
        vs = build_visual_structure(bt)
        return {
            "success": True,
            "message": "Save html to a .html file and open in browser.",
            "html": html,
            "include_rules_count": len(vs.get("include_rules", [])),
            "exclude_rules_count": len(vs.get("exclude_rules", [])),
        }
    except Exception as e:
        return {"success": False, "error": str(e), "html": None}
