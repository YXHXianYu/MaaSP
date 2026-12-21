"""Build a self-contained Windows x86_64 portable release archive for MaaSP.

Output: dist/MaaSP-win-x86_64-<version>.zip

Bundle layout (unzip anywhere and run MaaSP.exe as Administrator):
  - MaaSP.exe
  - maafw/             (MaaFramework runtime DLLs & MaaAgentBinary)
  - resource/          (pipelines, templates, and ppocr_v6-small OCR models)
  - agent/             (Python AgentServer & PreTask scripts)
  - python/            (relocatable standalone Python 3.12 + maafw/cv2/numpy)
  - config/            (default MXU config with minimizeToTray=true)
  - interface.json     (patched to use ./python/python.exe & portable auto-detect paths)
  - README.md, LICENSE
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import jsonc


ROOT = Path(__file__).resolve().parent.parent

# Exclude dev/test bloat when copying standalone Python & site-packages
PYTHON_BASE_IGNORE = shutil.ignore_patterns(
    "__pycache__",
    "*.pyc",
    "*.pyo",
    "*.pdb",
    "test",
    "tests",
    "idlelib",
    "tkinter",
    "turtledemo",
    "ensurepip",
    "venv",
    "tcl*",
    "tk*",
    "include",
    "libs",
    "Doc",
    "Scripts",
)

SITE_PKGS_EXCLUDE_PREFIXES = (
    "__pycache__",
    "pip",
    "setuptools",
    "wheel",
    "jsonschema",
    "referencing",
    "rpds",
    "attrs",
    "attr",
    "jsonc",
    "json_with_comments",
    "PIL",
    "pillow",
    "pytest",
    "_pytest",
)


def _should_skip_site_pkg(name: str) -> bool:
    low = name.lower()
    if low.endswith(".pyc") or low.endswith(".pyo") or low == "__pycache__":
        return True
    for pref in SITE_PKGS_EXCLUDE_PREFIXES:
        p = pref.lower()
        if low == p or low.startswith(p + "-") or low.startswith(p + "."):
            return True
    return False


def build_release(version: str) -> Path:
    mxu_dir = ROOT / "mxu"
    app_exe = mxu_dir / "MaaSP.exe"
    if not app_exe.exists():
        app_exe = mxu_dir / "mxu.exe"
    maafw_dir = mxu_dir / "maafw"
    ocr_dir = ROOT / "assets" / "resource" / "model" / "ocr"

    for req_path, label in (
        (app_exe, "mxu/MaaSP.exe (or mxu/mxu.exe)"),
        (maafw_dir, "mxu/maafw"),
        (ocr_dir / "det.onnx", "OCR model det.onnx"),
        (ocr_dir / "rec.onnx", "OCR model rec.onnx"),
        (ocr_dir / "keys.txt", "OCR model keys.txt"),
    ):
        if not req_path.exists():
            raise FileNotFoundError(f"Missing required release asset: {label} ({req_path})")

    dist_dir = ROOT / "dist"
    stage_dir = dist_dir / f"MaaSP-win-x86_64-{version}"
    zip_path = dist_dir / f"MaaSP-win-x86_64-{version}.zip"

    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    if zip_path.exists():
        zip_path.unlink()
    stage_dir.mkdir(parents=True, exist_ok=True)

    print(f"[1/6] Staging MaaSP.exe (MXU) & MaaFramework runtime -> {stage_dir}")
    staged_exe = stage_dir / "MaaSP.exe"
    shutil.copy2(app_exe, staged_exe)
    ico_path = ROOT / "assets" / "resource" / "icon.ico"
    rcedit_path = ROOT / "deps" / "tools" / "rcedit-x64.exe"
    if ico_path.exists() and rcedit_path.exists():
        res = subprocess.run(
            [str(rcedit_path), str(staged_exe), "--set-icon", str(ico_path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if res.returncode != 0:
            raise RuntimeError(f"rcedit --set-icon failed: {res.stderr or res.stdout}")
        print("  Embedded multi-size icon into MaaSP.exe")
    shutil.copytree(maafw_dir, stage_dir / "maafw", dirs_exist_ok=True)

    print("[2/6] Staging resources (pipelines, templates, OCR models)...")
    shutil.copytree(
        ROOT / "assets" / "resource",
        stage_dir / "resource",
        ignore=shutil.ignore_patterns(".gitignore", "__pycache__"),
        dirs_exist_ok=True,
    )

    print("[3/6] Staging agent scripts...")
    shutil.copytree(
        ROOT / "agent",
        stage_dir / "agent",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        dirs_exist_ok=True,
    )

    print("[4/6] Staging relocatable standalone Python runtime...")
    base_py = Path(sys.base_prefix)
    dst_py = stage_dir / "python"
    shutil.copytree(base_py, dst_py, ignore=PYTHON_BASE_IGNORE, dirs_exist_ok=True)

    src_site = Path(sys.prefix) / "Lib" / "site-packages"
    dst_site = dst_py / "Lib" / "site-packages"
    dst_site.mkdir(parents=True, exist_ok=True)
    for item in src_site.iterdir():
        if _should_skip_site_pkg(item.name):
            continue
        target = dst_site / item.name
        if item.is_dir():
            shutil.copytree(
                item,
                target,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "tests", "test"),
                dirs_exist_ok=True,
            )
        else:
            shutil.copy2(item, target)

    print("[5/6] Writing release interface.json, README.md, LICENSE...")
    with open(ROOT / "assets" / "interface.json", "r", encoding="utf-8") as f:
        iface = jsonc.load(f)

    iface["version"] = version.lstrip("v")
    # Point AgentServer & PreTask to bundled portable python/python.exe
    if isinstance(iface.get("agent"), dict):
        iface["agent"]["child_exec"] = "./python/python.exe"
    elif isinstance(iface.get("agent"), list):
        for ag in iface["agent"]:
            if isinstance(ag, dict):
                ag["child_exec"] = "./python/python.exe"

    for pt in iface.get("pretask", []):
        if isinstance(pt, dict):
            pt["exec"] = "./python/python.exe"

    # Clear machine-specific default paths so auto-detection works on any user's PC
    opts = iface.get("option", {})
    for opt_name in ("LauncherPath", "ClientPath"):
        if opt_name in opts and isinstance(opts[opt_name].get("inputs"), list):
            for inp in opts[opt_name]["inputs"]:
                if isinstance(inp, dict) and "default" in inp:
                    inp["default"] = ""

    with open(stage_dir / "interface.json", "w", encoding="utf-8") as f:
        jsonc.dump(iface, f, ensure_ascii=False, indent=4)

    # Seed default MXU config so closing the window minimizes to system tray by default
    cfg_dir = stage_dir / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    default_mxu_cfg = {
        "version": "1.0",
        "instances": [],
        "settings": {
            "theme": "system",
            "accentColor": "emerald",
            "skinId": "default",
            "skinReducedMotion": False,
            "language": "system",
            "confirmBeforeDelete": False,
            "maxLogsPerInstance": 500,
            "autoClearLogsOnLaunch": False,
            "scheduledUpdateCheckEnabled": False,
            "scheduledUpdateCheckTime": "08:00",
            "minimizeToTray": True,
            "helpImproveSoftware": True,
        },
    }
    with open(cfg_dir / "mxu-MaaSP.json", "w", encoding="utf-8") as f:
        jsonc.dump(default_mxu_cfg, f, ensure_ascii=False, indent=2)

    shutil.copy2(ROOT / "README.md", stage_dir / "README.md")
    shutil.copy2(ROOT / "LICENSE", stage_dir / "LICENSE")

    # Verify bundled Python works standalone in BOTH AgentServer mode and PreTask (Framework) mode!
    print("[6/6] Verifying portable Python & creating release zip...")
    for label, code in (
        (
            "AgentServer mode",
            "import sys; sys.path.insert(0, 'agent'); "
            "import cv2, numpy, sp_stamina, sp_close; "
            "print('AGENT_OK')",
        ),
        (
            "PreTask/Framework mode",
            "import sys; sys.path.insert(0, 'agent'); "
            "import pretask_launch; "
            "from maa.resource import Resource; r = Resource(); "
            "assert r.post_bundle('resource').wait().succeeded; "
            "print('FRAMEWORK_OK nodes=', len(r.node_list))",
        ),
    ):
        res = subprocess.run(
            [str(dst_py / "python.exe"), "-I", "-c", code],
            cwd=str(stage_dir),
            capture_output=True,
            text=True,
            timeout=60,
        )
        if res.returncode != 0:
            raise RuntimeError(
                f"Portable verification ({label}) failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
            )
        print(f"  Self-test [{label}]: {res.stdout.strip()}")

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in sorted(stage_dir.rglob("*")):
            if file_path.is_file():
                zf.write(file_path, arcname=file_path.relative_to(stage_dir))

    mb = zip_path.stat().st_size / (1024 * 1024)
    print(f"Release archive ready: {zip_path} ({mb:.1f} MB)")
    return zip_path


if __name__ == "__main__":
    ver = sys.argv[1] if len(sys.argv) > 1 else "v0.3.1"
    if not ver.startswith("v"):
        ver = f"v{ver}"
    build_release(ver)
