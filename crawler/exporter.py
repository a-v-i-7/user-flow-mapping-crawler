from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from crawler.db import (
    get_page_type_summary,
    get_session,
    get_site_templates,
    get_sink_pages,
)
from crawler.flow_extractor import extract_simple_user_flows
from crawler.validator import validate_output


def _serialize_page(row) -> dict:
    return {
        "node_id": str(row["id"]),
        "url": str(row["url_canonical"]),
        "url_template": row["url_template"],
        "title": row["title"],
        "page_type": row["page_type"],
        "depth": int(row["depth"] or 0),
        "is_entry_point": bool(row["is_entry_point"]),
        "is_sink_node": bool(row["is_sink_node"]),
        "sitemap_priority": row["sitemap_priority"],
    }


def _serialize_edge(edge: dict) -> dict:
    return {
        "edge_id": str(edge["id"]),
        "from_page_id": str(edge["from_page_id"]),
        "to_page_id": str(edge["to_page_id"]),
        "anchor_text": edge.get("anchor_text"),
        "dom_region": edge.get("dom_region"),
        "link_type": edge.get("link_type"),
        "final_weight": float(edge.get("final_weight") or 0.0),
        "score_breakdown": edge.get("score_breakdown"),
    }


def _unique_flow_strings(flows: list[dict]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for flow in flows:
        s = str(flow.get("flow_string") or "")
        if not s:
            seq = [str(t).replace("_", " ") for t in flow.get("type_sequence", []) if t]
            s = " -> ".join(seq)
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def export_output_json(conn, session_id: str, pruned_graph: dict, flows: list[dict], output_path: str) -> dict:
    session = get_session(conn, session_id)
    if session is None:
        raise ValueError(f"session not found: {session_id}")

    nodes_by_id = pruned_graph.get("nodes", {})
    edges = pruned_graph.get("edges", [])
    sink_pages = get_sink_pages(conn, session_id)

    in_deg = Counter(str(e["to_page_id"]) for e in edges)
    out_deg = Counter(str(e["from_page_id"]) for e in edges)

    sink_nodes = [
        {
            "node_id": str(p["id"]),
            "url": str(p["url_canonical"]),
            "page_type": str(p["page_type"] or "other"),
            "in_degree": int(in_deg.get(str(p["id"]), 0)),
            "out_degree": int(out_deg.get(str(p["id"]), 0)),
        }
        for p in sink_pages
    ]

    templates = []
    for t in get_site_templates(conn, str(session["site_id"])):
        templates.append(
            {
                "pattern": str(t["pattern"]),
                "count": int(t["page_count"] or 0),
                "avg_depth": t["avg_depth"],
                "sample_urls": json.loads(t["sample_urls"] or "[]"),
                "dominant_page_type": t["dominant_page_type"],
            }
        )

    flow_steps_with_templates = []
    for flow in flows:
        updated_steps = []
        for step in flow.get("steps", []):
            row = nodes_by_id.get(step.get("node_id"))
            step = dict(step)
            step["url_template"] = row["url_template"] if row is not None else None
            updated_steps.append(step)
        flow = dict(flow)
        flow["steps"] = updated_steps
        flow_steps_with_templates.append(flow)

    payload = {
        "site_id": str(session["site_id"]),
        "crawl_metadata": {
            "session_id": str(session["id"]),
            "status": str(session["status"]),
            "start_time": session["start_time"],
            "end_time": session["end_time"],
            "pages_crawled": int(session["pages_crawled"] or 0),
            "edges_discovered": int(session["edges_discovered"] or 0),
            "robots_txt_blocks": int(session["robots_txt_blocks"] or 0),
        },
        "graph_stats": {
            "total_nodes": len(nodes_by_id),
            "edges_after_pruning": len(edges),
            "sink_nodes": len(sink_nodes),
            "pruning_threshold": pruned_graph.get("threshold"),
        },
        "templates": templates,
        "page_type_summary": get_page_type_summary(conn, session_id),
        "sink_nodes": sink_nodes,
        "flows": flow_steps_with_templates,
        "user_flow_strings": _unique_flow_strings(flow_steps_with_templates),
        "user_flow_strings_simple": extract_simple_user_flows(pruned_graph),
        "nodes": [_serialize_page(r) for r in nodes_by_id.values()],
        "edges": [_serialize_edge(e) for e in edges],
    }

    warnings = validate_output(payload)
    payload["validation_warnings"] = warnings

    Path(output_path).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload
