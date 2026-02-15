from __future__ import annotations

from typing import Iterable


def validate_output(payload: dict) -> list[str]:
    warnings: list[str] = []

    flows = payload.get("flows", [])
    sink_nodes = payload.get("sink_nodes", [])

    # 1) No consecutive same-template pages in any flow.
    for flow in flows:
        steps = flow.get("steps", [])
        prev_tpl = None
        for step in steps:
            tpl = step.get("url_template")
            if tpl and prev_tpl and tpl == prev_tpl:
                warnings.append(f"flow {flow.get('flow_id')}: consecutive identical templates")
                break
            prev_tpl = tpl

    # 2) Entry points should be homepage/category type.
    valid_entry_types = {"homepage", "category"}
    for flow in flows:
        types = flow.get("type_sequence", [])
        if types and types[0] not in valid_entry_types:
            warnings.append(f"flow {flow.get('flow_id')}: entry type is {types[0]}")

    # 3) Flows should have non-decreasing depth (allow one-level backstep).
    for flow in flows:
        depths = [int(step.get("depth", 0)) for step in flow.get("steps", [])]
        for a, b in zip(depths, depths[1:]):
            if b < (a - 1):
                warnings.append(f"flow {flow.get('flow_id')}: depth backstep too large ({a}->{b})")
                break

    # 4) At least 1 flow should reach transactional/form sink.
    sink_ids = {s.get("node_id") for s in sink_nodes}
    reached_sink = False
    for flow in flows:
        for step in flow.get("steps", []):
            if step.get("node_id") in sink_ids and step.get("page_type") in {"checkout", "contact", "form"}:
                reached_sink = True
                break
        if reached_sink:
            break
    if not reached_sink and flows:
        warnings.append("no flow reaches a transactional/form sink")

    # 5) Homepage should not be a sink node.
    for sink in sink_nodes:
        if sink.get("page_type") == "homepage":
            warnings.append("homepage marked as sink node")
            break

    return warnings
