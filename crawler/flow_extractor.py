from __future__ import annotations

import heapq
import itertools
import logging
from collections import Counter
from urllib.parse import urlparse

from crawler.db import clear_sink_nodes, get_entry_pages, get_sink_pages, set_sink_nodes

logger = logging.getLogger(__name__)

TYPE_LABELS = {
    "product_detail": "product details",
}

TERMINAL_SINK_TYPES = {"checkout", "contact", "payment", "delivery"}
AUTH_PATH_HINTS = ["/login", "/signin", "/signup", "/register", "/account/login", "/ap/signin"]


def _node_val(node: object, key: str, default: object = "") -> object:
    if isinstance(node, dict):
        return node.get(key, default)
    try:
        return node[key]  # sqlite3.Row and mapping-like rows
    except Exception:
        return default


def _normalize_page_type(page_type: str, url: str | None = None) -> str:
    base = (page_type or "other").lower()
    path = (urlparse(url).path if url else "").lower()

    # Path-based corrections take priority so older crawls can still be normalized.
    if any(k in path for k in ["/gp/css/order-history", "/order-history", "/your-orders"]):
        return "profile"
    if any(k in path for k in ["/dp/", "/gp/product/", "/gp/aw/d/"]):
        return "product_detail"
    if any(k in path for k in ["/cart", "/basket"]):
        return "cart"
    if any(k in path for k in ["/checkout", "/onepagecheckout", "/gp/buy", "/buy/"]):
        return "checkout"

    if base in {
        "homepage",
        "category",
        "search",
        "product",
        "product_detail",
        "cart",
        "checkout",
        "delivery",
        "payment",
        "contact",
        "form",
        "support",
        "profile",
    }:
        return base

    if any(k in path for k in ["/delivery", "/shipping", "/address"]):
        return "delivery"
    if any(k in path for k in ["/payment", "/billing"]):
        return "payment"
    if any(k in path for k in ["/login", "/signin", "/signup", "/register"]):
        return "form"
    if any(k in path for k in ["/search", "?search=", "&search="]):
        return "search"
    if any(k in path for k in ["/category", "/collections", "/shop", "/catalog"]):
        return "category"
    if any(k in path for k in ["/product", "/item", "/catalogue/"]) and "/category/" not in path:
        return "product"
    if path in {"", "/"}:
        return "homepage"
    return "other"


def _is_auth_path(url: str | None) -> bool:
    path = (urlparse(url).path if url else "").lower()
    return any(hint in path for hint in AUTH_PATH_HINTS)


def _compress_type_sequence(type_sequence: list[str]) -> list[str]:
    out: list[str] = []
    for t in type_sequence:
        if not out or out[-1] != t:
            out.append(t)
    return out


def _has_type_revisit(type_sequence: list[str]) -> bool:
    seen: set[str] = set()
    for page_type in type_sequence:
        if page_type in seen:
            return True
        seen.add(page_type)
    return False


def _to_flow_string(type_sequence: list[str]) -> str:
    parts = []
    for t in _compress_type_sequence(type_sequence):
        if not t:
            continue
        label = TYPE_LABELS.get(str(t), str(t).replace("_", " "))
        parts.append(label)
    return " -> ".join(parts)


def _path_weight(path_edges: list[dict]) -> float:
    if not path_edges:
        return 0.0
    return sum(float(e.get("final_weight", 0.0)) for e in path_edges) / len(path_edges)


def _flow_quality_score(path_edges: list[dict], steps: list[dict], type_sequence: list[str]) -> float:
    if not path_edges or not steps:
        return 0.0

    avg_weight = _path_weight(path_edges)
    length_bonus = min(0.3, max(0, len(steps) - 2) * 0.05)
    terminal_type = str(steps[-1].get("page_type") or "other")
    intent_bonus = 0.15 if terminal_type in TERMINAL_SINK_TYPES else (0.05 if terminal_type == "form" else 0.0)
    repeat_penalty = max(0, len(steps) - len(type_sequence)) * 0.04
    other_ratio = sum(1 for step in steps if step.get("page_type") == "other") / max(1, len(steps))
    noise_penalty = min(0.2, other_ratio * 0.25)
    return max(0.0, min(1.0, avg_weight + length_bonus + intent_bonus - repeat_penalty - noise_penalty))


def mark_sink_nodes(conn, session_id: str, pruned_graph: dict) -> set[str]:
    edges = pruned_graph.get("edges", [])
    nodes = pruned_graph.get("nodes", {})

    in_deg = Counter(str(e["to_page_id"]) for e in edges)
    out_deg = Counter(str(e["from_page_id"]) for e in edges)

    sink_ids: set[str] = set()
    for node_id, page in nodes.items():
        ind = in_deg.get(node_id, 0)
        outd = out_deg.get(node_id, 0)
        page_url = str(_node_val(page, "url_canonical", "") or "")
        page_type = _normalize_page_type(str(_node_val(page, "page_type", "") or ""), page_url)

        if page_type in TERMINAL_SINK_TYPES:
            sink_ids.add(node_id)
            continue

        if page_type == "form":
            # Auth forms are usually navigation gates, not user-flow sinks.
            if not _is_auth_path(page_url) and (outd <= 1 or ind >= 2):
                sink_ids.add(node_id)
            continue

        if outd == 0 and page_type not in {"homepage", "category", "search"}:
            sink_ids.add(node_id)
            continue
        if page_type not in {"homepage", "category"} and ind > 0 and (ind / max(outd, 1)) > 2.5:
            sink_ids.add(node_id)

    clear_sink_nodes(conn, session_id)
    set_sink_nodes(conn, sink_ids)
    conn.commit()
    return sink_ids


def _node_template(node: object | None) -> str:
    if node is None:
        return ""
    template = str(_node_val(node, "url_template", "") or "")
    if template:
        return template
    return _normalize_page_type(
        str(_node_val(node, "page_type", "other") or "other"),
        str(_node_val(node, "url_canonical", "") or ""),
    )


def _edge_traversal_cost(
    edge: dict,
    *,
    nodes_by_id: dict[str, object],
    seen_templates: tuple[str, ...],
) -> float:
    frm = nodes_by_id.get(str(edge["from_page_id"]))
    to = nodes_by_id.get(str(edge["to_page_id"]))

    base = 1.0 - float(edge.get("final_weight") or 0.0)
    from_depth = int(_node_val(frm, "depth", 0) or 0)
    to_depth = int(_node_val(to, "depth", 0) or 0)
    if to_depth < (from_depth - 1):
        base += 0.5

    to_type = _normalize_page_type(
        str(_node_val(to, "page_type", "other") or "other"),
        str(_node_val(to, "url_canonical", "") or ""),
    )
    if to_type == "other":
        base += 0.2

    to_template = _node_template(to)
    if seen_templates and to_template and to_template == seen_templates[-1]:
        base += 0.35

    return base


def _k_shortest_paths(
    adjacency: dict[str, list[dict]],
    *,
    start: str,
    target: str,
    nodes_by_id: dict[str, object],
    max_depth: int,
    k_paths: int,
    min_edges: int,
    max_expansions: int = 2500,
) -> list[list[dict]]:
    if start == target:
        return []

    counter = itertools.count()
    start_node = nodes_by_id.get(start)
    start_template = _node_template(start_node)
    start_type = _normalize_page_type(
        str(_node_val(start_node, "page_type", "other") or "other"),
        str(_node_val(start_node, "url_canonical", "") or ""),
    )
    heap: list[tuple[float, int, int, str, list[dict], frozenset[str], tuple[str, ...], frozenset[str]]] = [
        (0.0, 0, next(counter), start, [], frozenset({start}), (start_template,), frozenset({start_type}))
    ]
    results: list[list[dict]] = []
    expansions = 0

    while heap and len(results) < k_paths and expansions < max_expansions:
        cost, depth, _, node_id, path_edges, visited_nodes, seen_templates, seen_types = heapq.heappop(heap)
        expansions += 1

        if node_id == target:
            if len(path_edges) >= min_edges:
                results.append(path_edges)
            continue
        if depth >= max_depth:
            continue

        outgoing = adjacency.get(node_id, [])
        for edge in outgoing[:12]:
            next_id = str(edge["to_page_id"])
            if next_id in visited_nodes:
                continue

            traversal_cost = _edge_traversal_cost(edge, nodes_by_id=nodes_by_id, seen_templates=seen_templates)
            next_node = nodes_by_id.get(next_id)
            next_template = _node_template(next_node)
            next_type = _normalize_page_type(
                str(_node_val(next_node, "page_type", "other") or "other"),
                str(_node_val(next_node, "url_canonical", "") or ""),
            )
            # Keep flow semantics loop-free at page-type level (e.g., product_detail revisits).
            if next_type in seen_types:
                continue
            heapq.heappush(
                heap,
                (
                    cost + traversal_cost,
                    depth + 1,
                    next(counter),
                    next_id,
                    path_edges + [edge],
                    visited_nodes | {next_id},
                    seen_templates + (next_template,),
                    seen_types | {next_type},
                ),
            )

    return results


def _build_flow(flow_id: str, path_edges: list[dict], nodes_by_id: dict[str, object], strategy: str) -> dict:
    if not path_edges:
        return {}

    node_ids = [str(path_edges[0]["from_page_id"])] + [str(e["to_page_id"]) for e in path_edges]
    type_sequence = [
        _normalize_page_type(
            str(nodes_by_id[nid]["page_type"] or "other"),
            str(nodes_by_id[nid]["url_canonical"] or ""),
        )
        for nid in node_ids
        if nid in nodes_by_id
    ]
    type_sequence = _compress_type_sequence(type_sequence)
    if _has_type_revisit(type_sequence):
        return {}

    steps = []
    for idx, nid in enumerate(node_ids):
        node = nodes_by_id.get(nid)
        if node is None:
            continue
        steps.append(
            {
                "step": idx + 1,
                "node_id": nid,
                "url": str(node["url_canonical"]),
                "page_type": _normalize_page_type(
                    str(node["page_type"] or "other"),
                    str(node["url_canonical"] or ""),
                ),
                "depth": int(node["depth"] or 0),
            }
        )

    quality_score = _flow_quality_score(path_edges, steps, type_sequence)

    return {
        "flow_id": flow_id,
        "strategy": strategy,
        "node_ids": node_ids,
        "type_sequence": type_sequence,
        "flow_string": _to_flow_string(type_sequence),
        "steps": steps,
        "avg_weight": round(_path_weight(path_edges), 3),
        "quality_score": round(quality_score, 3),
        "depth_profile": [int(step["depth"]) for step in steps],
    }


def _extract_template_flows(edges: list[dict], nodes_by_id: dict[str, object], max_flows: int = 5) -> list[dict]:
    flows = []
    grouped: dict[tuple[str, str], list[dict]] = {}
    for e in edges:
        frm = nodes_by_id.get(str(e["from_page_id"]))
        to = nodes_by_id.get(str(e["to_page_id"]))
        if frm is None or to is None:
            continue
        key = (
            str(frm["url_template"] or frm["page_type"] or "other"),
            str(to["url_template"] or to["page_type"] or "other"),
        )
        grouped.setdefault(key, []).append(e)

    ordered = sorted(grouped.items(), key=lambda kv: len(kv[1]), reverse=True)
    for idx, (_, g_edges) in enumerate(ordered[:max_flows], start=1):
        edge = max(g_edges, key=lambda e: float(e["final_weight"] or 0.0))
        flow = _build_flow(f"template-{idx}", [edge], nodes_by_id, "template")
        if flow:
            flows.append(flow)
    return flows


def _deduplicate(flows: list[dict], threshold: float = 0.7) -> list[dict]:
    kept: list[dict] = []
    for flow in sorted(
        flows,
        key=lambda f: (float(f.get("quality_score", 0.0)), float(f.get("avg_weight", 0.0))),
        reverse=True,
    ):
        node_set = set(flow.get("node_ids", []))
        type_sig = tuple(flow.get("type_sequence", []))
        flow_string = str(flow.get("flow_string") or "")
        duplicate = False
        for old in kept:
            if flow_string and flow_string == str(old.get("flow_string") or ""):
                duplicate = True
                break
            old_set = set(old.get("node_ids", []))
            if not node_set or not old_set:
                if type_sig and type_sig == tuple(old.get("type_sequence", [])):
                    duplicate = True
                    break
                continue
            overlap = len(node_set & old_set) / max(len(node_set), len(old_set))
            if overlap >= threshold:
                duplicate = True
                break
        if not duplicate:
            kept.append(flow)
    return kept


def _build_type_graph(
    edges: list[dict], nodes_by_id: dict[str, object]
) -> tuple[dict[tuple[str, str], float], dict[str, list[tuple[str, float]]], set[str]]:
    type_edge_score: dict[tuple[str, str], float] = {}
    outgoing: dict[str, list[tuple[str, float]]] = {}
    available_types: set[str] = set()

    for node in nodes_by_id.values():
        available_types.add(
            _normalize_page_type(
                str(_node_val(node, "page_type", "other") or "other"),
                str(_node_val(node, "url_canonical", "") or ""),
            )
        )

    for e in edges:
        f = nodes_by_id.get(str(e["from_page_id"]))
        t = nodes_by_id.get(str(e["to_page_id"]))
        if not f or not t:
            continue
        ft = _normalize_page_type(str(f["page_type"] or "other"), str(f["url_canonical"] or ""))
        tt = _normalize_page_type(str(t["page_type"] or "other"), str(t["url_canonical"] or ""))
        if ft == tt:
            continue
        w = float(e.get("final_weight") or 0.0) * max(1, int(e.get("discovered_count") or 1))
        key = (ft, tt)
        type_edge_score[key] = type_edge_score.get(key, 0.0) + w

    for (a, b), s in type_edge_score.items():
        outgoing.setdefault(a, []).append((b, s))

    for typ in outgoing:
        outgoing[typ].sort(key=lambda x: x[1], reverse=True)

    return type_edge_score, outgoing, available_types


def _infer_ecommerce_flow_types(outgoing: dict[str, list[tuple[str, float]]], available_types: set[str]) -> list[str]:
    def has_edge(frm: str, to: str) -> bool:
        return any(nxt == to for nxt, _ in outgoing.get(frm, []))

    has_product = "product" in available_types or "product_detail" in available_types
    if not has_product:
        return []

    has_cart = (
        "cart" in available_types
        or has_edge("product", "cart")
        or has_edge("product_detail", "cart")
    )
    has_checkout = (
        "checkout" in available_types
        or has_edge("cart", "checkout")
        or (has_cart and ("form" in available_types or "delivery" in available_types or "payment" in available_types))
        or ("form" in available_types and has_product)
    )
    if has_checkout and not has_cart:
        has_cart = True

    sequence: list[str] = []
    if "homepage" in available_types:
        sequence.append("homepage")
    sequence.append("product")
    sequence.append("product_detail")
    if has_cart:
        sequence.append("cart")
    if has_checkout:
        sequence.append("checkout")

    return _compress_type_sequence(sequence)


def _extract_type_graph_strings(edges: list[dict], nodes_by_id: dict[str, object], max_flows: int = 10) -> list[str]:
    _, outgoing, available_types = _build_type_graph(edges, nodes_by_id)

    preferred_next: dict[str, list[str]] = {
        "homepage": ["product", "product_detail", "category", "search"],
        "category": ["product", "product_detail", "search", "cart"],
        "search": ["product", "product_detail", "category", "cart"],
        "product": ["product_detail", "cart", "checkout", "delivery", "payment"],
        "product_detail": ["cart", "checkout", "delivery", "payment", "form"],
        "cart": ["checkout", "delivery", "payment", "form"],
    }
    starts = ["homepage", "category", "search"]
    endings = {"checkout", "delivery", "payment", "form", "contact"}
    strings: list[str] = []

    inferred = _infer_ecommerce_flow_types(outgoing, available_types)
    if len(inferred) >= 4:
        strings.append(_to_flow_string(inferred))

    for start in starts:
        if start not in outgoing:
            continue
        path = [start]
        seen = {start}
        cur = start
        for _ in range(6):
            candidates = [c for c in outgoing.get(cur, []) if c[0] not in seen]
            if not candidates:
                break
            nxt = None
            for pref in preferred_next.get(cur, []):
                for cand, _ in candidates:
                    if cand == pref:
                        nxt = cand
                        break
                if nxt:
                    break
            if not nxt:
                nxt = candidates[0][0]
            path.append(nxt)
            seen.add(nxt)
            cur = nxt
            if nxt in endings and len(path) >= 3:
                break
        if len(path) >= 3:
            strings.append(_to_flow_string(path))

    return list(dict.fromkeys(strings))[:max_flows]


def extract_simple_user_flows(pruned_graph: dict) -> list[str]:
    nodes_by_id = pruned_graph.get("nodes", {})
    edges = pruned_graph.get("edges", [])
    if not nodes_by_id or not edges:
        return []
    return _extract_type_graph_strings(edges, nodes_by_id)


def _sink_rank_key(sink: object) -> tuple[int, int]:
    sink_url = str(_node_val(sink, "url_canonical", "") or "")
    sink_type = _normalize_page_type(str(_node_val(sink, "page_type", "") or ""), sink_url)

    if sink_type in TERMINAL_SINK_TYPES:
        return (0, int(_node_val(sink, "depth", 0) or 0))
    if sink_type == "form" and not _is_auth_path(sink_url):
        return (1, int(_node_val(sink, "depth", 0) or 0))
    return (2, int(_node_val(sink, "depth", 0) or 0))


def extract_flows(conn, session_id: str, pruned_graph: dict, config) -> list[dict]:
    nodes_by_id = pruned_graph.get("nodes", {})
    edges = pruned_graph.get("edges", [])
    if not nodes_by_id or not edges:
        return []

    sink_ids = mark_sink_nodes(conn, session_id, pruned_graph)
    entries = get_entry_pages(conn, session_id)
    sinks = get_sink_pages(conn, session_id)
    if not entries or not sinks:
        logger.info("No entry/sink pairs found for flow extraction")

    adjacency: dict[str, list[dict]] = {}
    for e in edges:
        adjacency.setdefault(str(e["from_page_id"]), []).append(e)
    for outgoing in adjacency.values():
        outgoing.sort(key=lambda edge: float(edge.get("final_weight") or 0.0), reverse=True)

    flows = []
    counter = itertools.count(1)
    k_paths = max(1, int(getattr(config, "flow_k_paths", 1)))
    min_flow_steps = max(2, int(getattr(config, "min_flow_steps", 3)))
    min_flow_edges = max(1, min_flow_steps - 1)
    ranked_sinks = sorted([s for s in sinks if str(_node_val(s, "id", "")) in sink_ids], key=_sink_rank_key)[:60]

    for entry in entries:
        entry_id = str(entry["id"])
        for sink in ranked_sinks:
            sink_id = str(sink["id"])
            sink_url = str(_node_val(sink, "url_canonical", "") or "")
            sink_type = _normalize_page_type(str(_node_val(sink, "page_type", "") or ""), sink_url)

            if sink_type == "form" and _is_auth_path(sink_url):
                continue
            paths = _k_shortest_paths(
                adjacency,
                start=entry_id,
                target=sink_id,
                nodes_by_id=nodes_by_id,
                max_depth=int(config.max_flow_depth),
                k_paths=k_paths,
                min_edges=min_flow_edges,
            )
            if not paths and min_flow_edges > 1:
                paths = _k_shortest_paths(
                    adjacency,
                    start=entry_id,
                    target=sink_id,
                    nodes_by_id=nodes_by_id,
                    max_depth=int(config.max_flow_depth),
                    k_paths=1,
                    min_edges=1,
                )

            for path in paths:
                flow = _build_flow(f"flow-{next(counter)}", path, nodes_by_id, "entry_to_sink")
                if flow:
                    flows.append(flow)

    if len(flows) < 5:
        flows.extend(_extract_template_flows(edges, nodes_by_id, max_flows=5 - len(flows)))
    flows = _deduplicate(flows, threshold=0.7)
    flows = sorted(
        flows,
        key=lambda f: (float(f.get("quality_score", 0.0)), float(f.get("avg_weight", 0.0))),
        reverse=True,
    )
    top = flows[:10]

    simple_strings = _extract_type_graph_strings(edges, nodes_by_id, max_flows=10)

    # Backfill with synthetic type-graph flows if we don't have enough concrete paths.
    if len(top) < 4:
        for idx, s in enumerate(simple_strings, start=1):
            seq = [p.strip().replace(" ", "_") for p in s.split("->")]
            seq = [p for p in seq if p]
            steps = [{"step": i + 1, "node_id": None, "url": None, "page_type": t, "depth": i} for i, t in enumerate(seq)]
            top.append(
                {
                    "flow_id": f"type-{idx}",
                    "strategy": "type_graph",
                    "node_ids": [],
                    "type_sequence": seq,
                    "flow_string": s,
                    "steps": steps,
                    "avg_weight": 0.5,
                    "quality_score": round(_flow_quality_score([], steps, seq), 3),
                    "depth_profile": [int(step["depth"]) for step in steps],
                }
            )
            if len(top) >= 10:
                break

    # Ensure an e-commerce intent flow is surfaced when discoverable from types.
    _, outgoing, available_types = _build_type_graph(edges, nodes_by_id)
    inferred_types = _infer_ecommerce_flow_types(outgoing, available_types)
    inferred_string = _to_flow_string(inferred_types) if inferred_types else ""
    existing_strings = {str(f.get("flow_string") or "") for f in top}
    if inferred_string and len(inferred_types) >= 4 and inferred_string not in existing_strings:
        inferred_steps = [
            {"step": i + 1, "node_id": None, "url": None, "page_type": t, "depth": i}
            for i, t in enumerate(inferred_types)
        ]
        inferred_flow = {
            "flow_id": "type-ecommerce",
            "strategy": "inferred_ecommerce",
            "node_ids": [],
            "type_sequence": inferred_types,
            "flow_string": inferred_string,
            "steps": inferred_steps,
            "avg_weight": 0.55,
            "quality_score": round(_flow_quality_score([], inferred_steps, inferred_types), 3),
            "depth_profile": [int(step["depth"]) for step in inferred_steps],
        }
        if len(top) >= 10:
            top[-1] = inferred_flow
        else:
            top.append(inferred_flow)

    return top[:10]
