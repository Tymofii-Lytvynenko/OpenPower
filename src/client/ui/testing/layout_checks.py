"""Geometry diagnostics independent of ImGui and the rendering backend."""
from __future__ import annotations

import math


def contains(outer: dict, inner: dict, tolerance: float = 1.0) -> bool:
    return (inner["x"] >= outer["x"] - tolerance and inner["y"] >= outer["y"] - tolerance
            and inner["x"] + inner["width"] <= outer["x"] + outer["width"] + tolerance
            and inner["y"] + inner["height"] <= outer["y"] + outer["height"] + tolerance)


def overlaps(a: dict, b: dict, tolerance: float = 1.0) -> bool:
    return (min(a["x"] + a["width"], b["x"] + b["width"]) - max(a["x"], b["x"]) > tolerance
            and min(a["y"] + a["height"], b["y"] + b["height"]) - max(a["y"], b["y"]) > tolerance)


def _is_within_table(item: dict, regions: dict) -> bool:
    parent_id = item.get("parent_id")
    while parent_id in regions:
        parent = regions[parent_id]
        if parent.get("kind") == "table":
            return True
        parent_id = parent.get("parent_id")
    return False


_EXCLUDED_CONTROL_TYPES = frozenset(
    {"tree_node_ex", "tree_node", "collapsing_header", "begin_menu", "begin_tab_item", "begin_combo"}
)
_TEXT_WIDGET_TYPES = frozenset(
    {"text", "text_colored", "text_disabled", "text_unformatted", "text_wrapped"}
)
_BUTTON_WIDGET_TYPES = frozenset({"button", "small_button", "checkbox"})


def _make_finding(
    code: str,
    item: dict,
    severity: str = "error",
    related: str | None = None,
) -> dict:
    return {
        "code": code,
        "severity": severity,
        "id": item["id"],
        "rect": item["rect"],
        "source": item.get("source", {}),
        "related_id": related,
    }


def _has_invalid_geometry(rect: dict) -> bool:
    return not all(math.isfinite(v) for v in rect.values()) or rect["width"] < 0 or rect["height"] < 0


def _check_item_geometry(
    items: list[dict],
    viewport: dict,
    regions: dict,
    findings: list[dict],
) -> None:
    for item in items:
        rect = item["rect"]
        if _has_invalid_geometry(rect):
            findings.append(_make_finding("invalid_geometry", item))
        if item.get("kind") == "window" and item["visible"] and not contains(viewport, rect):
            findings.append(_make_finding("window_outside_viewport", item))
        if item.get("interactive") and item["visible"]:
            if rect["width"] <= 0 or rect["height"] <= 0:
                findings.append(_make_finding("zero_size_control", item))
            parent = regions.get(item.get("parent_id"))
            if parent and not contains(parent["rect"], rect):
                findings.append(_make_finding("control_partially_clipped", item, "warning", parent["id"]))


def _collect_interactive_controls(widgets: list[dict]) -> list[dict]:
    return [
        w
        for w in widgets
        if w.get("present", True)
        and w["visible"]
        and w.get("interactive")
        and w["enabled"]
        and w["type"] not in _EXCLUDED_CONTROL_TYPES
    ]


def _check_control_overlaps(controls: list[dict], findings: list[dict]) -> None:
    for i, left in enumerate(controls):
        for right in controls[i + 1:]:
            if left.get("parent_id") == right.get("parent_id") and overlaps(left["rect"], right["rect"]):
                findings.append(_make_finding("controls_overlap", left, "warning", right["id"]))


def _check_text_overlaps(widgets: list[dict], regions: dict, findings: list[dict]) -> None:
    # ImGui clips table-cell drawing to each column, but item rectangles can extend
    # beyond that clip. Pairwise overlap checks on those raw bounds create false
    # findings and quadratic work for large virtualized tables.
    texts = [
        w
        for w in widgets
        if w.get("present", True)
        and w["visible"]
        and w["type"] in _TEXT_WIDGET_TYPES
        and not _is_within_table(w, regions)
    ]
    buttons = [
        w
        for w in widgets
        if w.get("present", True) and w["visible"] and w["type"] in _BUTTON_WIDGET_TYPES
    ]
    for index, text in enumerate(texts):
        for other in texts[index + 1:] + buttons:
            if text.get("parent_id") == other.get("parent_id") and overlaps(text["rect"], other["rect"], 2.0):
                findings.append(_make_finding("text_overlap", text, "error", other["id"]))


def _check_duplicate_imgui_ids(controls: list[dict], findings: list[dict]) -> None:
    native_ids: dict[int, str] = {}
    for item in controls:
        native_id = item.get("imgui_id", 0)
        if native_id and native_id in native_ids:
            findings.append(_make_finding("duplicate_imgui_id", item, "error", native_ids[native_id]))
        elif native_id:
            native_ids[native_id] = item["id"]


def analyze_layout(snapshot: dict) -> list[dict]:
    """Analyze a UI snapshot and return layout diagnostic findings."""
    viewport = {"x": 0, "y": 0, **snapshot["viewport"]}
    regions = {r["id"]: r for r in snapshot["regions"] if r.get("present", True)}
    widgets = snapshot["widgets"]
    findings: list[dict] = []

    items = list(regions.values()) + [w for w in widgets if w.get("present", True)]
    _check_item_geometry(items, viewport, regions, findings)

    controls = _collect_interactive_controls(widgets)
    _check_control_overlaps(controls, findings)
    _check_text_overlaps(widgets, regions, findings)
    _check_duplicate_imgui_ids(controls, findings)
    return findings
