from __future__ import annotations

import json
import logging

from crawler.db import get_pages_for_session, get_transitions_for_session, update_transition_scores

logger = logging.getLogger(__name__)

_REGION_MULTIPLIERS = {
    "header": 0.3,
    "footer": 0.2,
    "sidebar": 0.5,
    "main": 1.0,
    "modal": 0.4,
}

_TYPE_MULTIPLIERS = {
    "transactional": 1.5,
    "contextual": 1.2,
    "navigational": 1.0,
    "utility": 0.3,
}


def _normalize_anchor_text(anchor_text: str) -> str:
    return " ".join((anchor_text or "").lower().split())[:80]


def _global_nav_signature(row: dict) -> tuple[str, str, str]:
    to_template = str(row.get("to_template") or "")
    to_type = str(row.get("to_page_type") or "other").lower()
    target = to_template or f"type:{to_type}"
    anchor = _normalize_anchor_text(str(row.get("anchor_text") or "")) or target
    region = str(row.get("dom_region") or "main").lower()
    return target, anchor, region


def identify_global_nav_signatures(
    transitions: list[dict],
    total_pages: int,
    coverage_threshold: float,
) -> set[tuple[str, str, str]]:
    source_pages_by_signature: dict[tuple[str, str, str], set[str]] = {}

    for row in transitions:
        region = str(row.get("dom_region") or "main").lower()
        link_type = str(row.get("link_type") or "navigational").lower()
        if region not in {"header", "footer", "sidebar"}:
            continue
        if link_type not in {"navigational", "utility"}:
            continue

        signature = _global_nav_signature(row)
        source_pages_by_signature.setdefault(signature, set()).add(str(row.get("from_page_id")))

    min_pages = max(3, int(total_pages * 0.1))
    global_nav_signatures: set[tuple[str, str, str]] = set()
    for signature, source_pages in source_pages_by_signature.items():
        source_count = len(source_pages)
        coverage_ratio = source_count / max(total_pages, 1)
        if source_count >= min_pages and coverage_ratio >= coverage_threshold:
            global_nav_signatures.add(signature)

    return global_nav_signatures


def _suppress_redundant_global_nav_edges(
    edges: list[dict],
    global_nav_signatures: set[tuple[str, str, str]],
    max_edges_per_signature: int,
) -> list[dict]:
    if not edges or not global_nav_signatures:
        return edges

    max_edges = max(1, int(max_edges_per_signature))
    kept: list[dict] = []
    global_counts: dict[tuple[str, str, str], int] = {}

    for edge in sorted(edges, key=lambda r: float(r.get("final_weight") or 0.0), reverse=True):
        signature = _global_nav_signature(edge)
        if signature not in global_nav_signatures:
            kept.append(edge)
            continue

        count = global_counts.get(signature, 0)
        if count >= max_edges:
            continue
        global_counts[signature] = count + 1
        kept.append(edge)

    return kept


def compute_noise_scores(conn, session_id: str, config) -> None:
    transitions = get_transitions_for_session(conn, session_id)
    pages = get_pages_for_session(conn, session_id)
    if not transitions or not pages:
        logger.info("No transitions/pages to score for session=%s", session_id)
        return

    transition_rows = [dict(row) for row in transitions]
    total_pages = max(1, len(pages))
    global_nav_signatures = identify_global_nav_signatures(
        transition_rows,
        total_pages,
        coverage_threshold=float(config.global_nav_coverage_threshold),
    )

    incoming: dict[str, set[str]] = {}
    for t in transition_rows:
        incoming.setdefault(str(t["to_page_id"]), set()).add(str(t["from_page_id"]))

    for t in transition_rows:
        target_id = str(t["to_page_id"])
        in_links = len(incoming.get(target_id, set()))
        coverage_ratio = in_links / total_pages
        coverage_score = max(0.0, 1.0 - (coverage_ratio / 0.6))

        from_depth = int(t["from_depth"] or 0)
        to_depth = int(t["to_depth"] or 0)
        delta = to_depth - from_depth
        depth_score = 1.0 if delta > 0 else (0.5 if delta == 0 else 0.2)

        sitemap_raw = t["to_sitemap_priority"]
        sitemap_score = float(sitemap_raw) if sitemap_raw is not None else 0.5

        dom_region = str(t["dom_region"] or "main")
        link_type = str(t["link_type"] or "navigational")
        region_m = _REGION_MULTIPLIERS.get(dom_region, 1.0)
        type_m = _TYPE_MULTIPLIERS.get(link_type, 1.0)
        is_global_nav = _global_nav_signature(t) in global_nav_signatures
        global_nav_m = float(config.global_nav_weight_multiplier) if is_global_nav else 1.0

        base = (
            coverage_score * config.weight_coverage
            + depth_score * config.weight_depth
            + sitemap_score * config.weight_sitemap
        )
        final = min(1.0, max(0.0, base * region_m * type_m * global_nav_m))

        breakdown = json.dumps(
            {
                "coverage_ratio": round(coverage_ratio, 3),
                "coverage_score": round(coverage_score, 3),
                "depth_delta": delta,
                "sitemap_priority": sitemap_raw,
                "dom_region": dom_region,
                "link_type": link_type,
                "global_nav": is_global_nav,
                "final_weight": round(final, 3),
            }
        )

        update_transition_scores(
            conn,
            str(t["id"]),
            coverage_score=coverage_score,
            depth_score=depth_score,
            region_multiplier=region_m,
            type_multiplier=type_m,
            final_weight=final,
            score_breakdown=breakdown,
        )

    conn.commit()
    logger.info("Scored %d transitions (global-nav signatures=%d)", len(transition_rows), len(global_nav_signatures))


def prune_graph(conn, session_id: str, config) -> dict:
    rows = get_transitions_for_session(conn, session_id)
    if not rows:
        return {"nodes": {}, "edges": [], "threshold": config.pruning_threshold}
    row_dicts = [dict(r) for r in rows]
    page_rows = get_pages_for_session(conn, session_id)
    total_pages = max(1, len(page_rows))
    global_nav_signatures = identify_global_nav_signatures(
        row_dicts,
        total_pages,
        coverage_threshold=float(config.global_nav_coverage_threshold),
    )

    threshold = config.pruning_threshold
    selected = []
    nodes: set[str] = set()

    for _ in range(20):
        selected = [r for r in row_dicts if float(r["final_weight"] or 0.0) >= threshold]
        selected = _suppress_redundant_global_nav_edges(
            selected,
            global_nav_signatures,
            max_edges_per_signature=int(config.global_nav_max_edges_per_signature),
        )
        nodes = {str(r["from_page_id"]) for r in selected} | {str(r["to_page_id"]) for r in selected}
        if len(nodes) <= config.max_output_nodes:
            break
        threshold = min(0.95, threshold + 0.03)

    pages_by_id = {str(p["id"]): p for p in page_rows}
    node_map = {nid: pages_by_id[nid] for nid in nodes if nid in pages_by_id}

    return {
        "nodes": node_map,
        "edges": selected,
        "threshold": threshold,
    }
