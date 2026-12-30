"""Static graph integrity, 16:10 ROI bounds, and anti-leak tests for MaaSP pipelines & interface.json."""

from __future__ import annotations

import json
import re
from pathlib import Path

from validate_schema import strip_jsonc_comments

ROOT = Path(__file__).resolve().parent.parent
PIPELINE_DIR = ROOT / "assets" / "resource" / "pipeline"
INTERFACE_FILE = ROOT / "assets" / "interface.json"


def _load_all_nodes() -> tuple[dict[str, dict], dict[str, str]]:
    nodes: dict[str, dict] = {}
    owners: dict[str, str] = {}
    for p in sorted(PIPELINE_DIR.glob("*.json")):
        data = json.loads(strip_jsonc_comments(p.read_text(encoding="utf-8")))
        for name, body in data.items():
            assert name not in nodes, f"Duplicate node '{name}' in {p.name} and {owners[name]}"
            nodes[name] = body
            owners[name] = p.name
    return nodes, owners


def _clean_ref(ref: str) -> str:
    return re.sub(r"^\[[^\]]+\]", "", ref)


def test_pipeline_references_and_no_orphan_nodes() -> None:
    nodes, owners = _load_all_nodes()
    iface = json.loads(strip_jsonc_comments(INTERFACE_FILE.read_text(encoding="utf-8")))

    # Collect all entry points referenced from interface.json (tasks, overrides) and pretask_launch.py
    roots: set[str] = {"SP_StartGame"}
    for task in iface.get("task", []):
        entry = task.get("entry")
        if entry:
            roots.add(entry)
    for opt in iface.get("option", {}).values():
        for case in opt.get("cases", []):
            for node_name in (case.get("pipeline_override") or {}):
                roots.add(node_name)

    # Check every edge target exists
    for name, body in nodes.items():
        for field in ("next", "on_error"):
            for raw_ref in body.get(field, []) or []:
                target = _clean_ref(raw_ref)
                assert target in nodes, f"{owners[name]}:{name}.{field} references missing node '{target}'"

    # BFS reachability from roots (plus config nodes attached via interface.json)
    visited: set[str] = set()
    stack = list(roots)
    while stack:
        cur = stack.pop()
        if cur in visited or cur not in nodes:
            continue
        visited.add(cur)
        for field in ("next", "on_error"):
            for raw_ref in nodes[cur].get(field, []) or []:
                stack.append(_clean_ref(raw_ref))

    # Also mark SP_Stamina_Cfg*, SP_Coffee_Cfg*, SP_Gift_Cfg* & SP_CloseGame_Cfg nodes read directly by CustomActions
    for name in nodes:
        if name.startswith(("SP_Stamina_Cfg", "SP_Coffee_Cfg", "SP_Gift_Cfg", "SP_CloseGame_Cfg")):
            visited.add(name)

    orphans = sorted(set(nodes) - visited)
    assert not orphans, f"Unreachable orphan pipeline nodes detected: {orphans}"


def test_all_rois_fit_16_10_resolution() -> None:
    """Every static ROI in pipelines must fit inside 1152x720 (16:10 short-side 720)."""
    nodes, owners = _load_all_nodes()
    violations: list[str] = []
    for name, body in nodes.items():
        roi = body.get("roi")
        if isinstance(roi, list) and len(roi) == 4:
            x, y, w, h = roi
            if x < 0 or y < 0 or x >= 1152 or y >= 720:
                violations.append(f"{owners[name]}:{name} roi={roi} origin out of 1152x720")
            if w > 0 and x + w > 1152:
                violations.append(f"{owners[name]}:{name} roi={roi} x+w={x + w} > 1152")
            if h > 0 and y + h > 720:
                violations.append(f"{owners[name]}:{name} roi={roi} y+h={y + h} > 720")
    assert not violations, "16:10 ROI bound violations:\n" + "\n".join(violations)


def test_no_hardcoded_personal_paths() -> None:
    pattern = re.compile(r"([A-Za-z]:\\\\(Games|Users)|/Users/)")
    leaks: list[str] = []
    for folder in (ROOT / "assets", ROOT / "agent"):
        for path in folder.rglob("*"):
            if path.is_file() and path.suffix in (".json", ".py"):
                text = path.read_text(encoding="utf-8")
                if pattern.search(text):
                    leaks.append(str(path.relative_to(ROOT)))
    assert not leaks, f"Hardcoded machine-specific paths found in: {leaks}"
