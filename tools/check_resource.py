"""
Validate that MaaFramework can load all MaaSP resource bundles (pipelines + OCR models + templates).

Usage:
    .venv/Scripts/python.exe tools/check_resource.py assets/resource
"""

from __future__ import annotations

import sys
from pathlib import Path

from maa.resource import Resource
from maa.toolkit import Toolkit


def check_bundles(dirs: list[Path]) -> bool:
    root = Path(__file__).resolve().parent.parent
    Toolkit.init_option(root)

    res = Resource()
    for d in dirs:
        if not d.exists():
            print(f"[FAIL] Directory does not exist: {d}")
            return False
        job = res.post_bundle(d).wait()
        if not job.succeeded:
            print(f"[FAIL] Failed to load bundle: {d}")
            return False
        print(f"[OK] Loaded bundle: {d} (total nodes: {len(res.node_list)})")
    return True


def main() -> int:
    args = sys.argv[1:] or ["assets/resource"]
    dirs = [Path(a).resolve() for a in args]
    return 0 if check_bundles(dirs) else 1


if __name__ == "__main__":
    sys.exit(main())
