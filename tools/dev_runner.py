"""
Local MaaFramework runner & interactive test utility for MaaSP.

Usage:
    # Run a pipeline task on the detected Silver Palace window:
    .venv/Scripts/python.exe tools/dev_runner.py run --task SP_ClaimMail

    # Capture a single screenshot to samples/:
    .venv/Scripts/python.exe tools/dev_runner.py snap --out samples/screen.png

    # Send a test click or key to verify input delivery (global flags go before subcommand):
    .venv/Scripts/python.exe tools/dev_runner.py --mouse Seize click --x 960 --y 540
    .venv/Scripts/python.exe tools/dev_runner.py --keyboard Seize key --vk 27
"""

from __future__ import annotations

import argparse
import ctypes
import json
import sys
from pathlib import Path
from typing import Any

import cv2
import jsonc
from maa.controller import Win32Controller
from maa.define import MaaWin32InputMethodEnum, MaaWin32ScreencapMethodEnum
from maa.resource import Resource
from maa.tasker import Tasker
from maa.toolkit import Toolkit

ROOT = Path(__file__).resolve().parent.parent


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


def find_target_hwnd(title_sub: str, class_sub: str = "", explicit_hwnd: int = 0) -> tuple[int, dict[str, Any]]:
    if explicit_hwnd:
        return explicit_hwnd, {"hwnd": explicit_hwnd, "manual": True}

    user32 = ctypes.windll.user32
    candidates = []
    for w in Toolkit.find_desktop_windows():
        if not user32.IsWindowVisible(w.hwnd):
            continue
        name = w.window_name or ""
        cls = w.class_name or ""
        if title_sub and title_sub.lower() not in name.lower():
            continue
        if class_sub and class_sub.lower() not in cls.lower():
            continue
        cli = RECT()
        user32.GetClientRect(w.hwnd, ctypes.byref(cli))
        cw, ch = cli.right - cli.left, cli.bottom - cli.top
        if cw < 300 or ch < 200:
            continue
        candidates.append(
            {
                "hwnd": w.hwnd,
                "class_name": cls,
                "window_name": name,
                "client_size": [cw, ch],
            }
        )
    if not candidates:
        raise RuntimeError(f"No matching visible window for title='{title_sub}', class='{class_sub}'")
    candidates.sort(key=lambda x: x["client_size"][0] * x["client_size"][1], reverse=True)
    best = candidates[0]
    return best["hwnd"], best


def build_controller(hwnd: int, screencap: str, mouse: str, keyboard: str) -> Win32Controller:
    ctrl = Win32Controller(
        hWnd=hwnd,
        screencap_method=getattr(MaaWin32ScreencapMethodEnum, screencap),
        mouse_method=getattr(MaaWin32InputMethodEnum, mouse),
        keyboard_method=getattr(MaaWin32InputMethodEnum, keyboard),
    )
    if not ctrl.post_connection().wait().succeeded:
        raise RuntimeError(f"Failed to connect Win32Controller to hwnd={hex(hwnd)}")
    return ctrl


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--title", default="SilverPalace")
    parser.add_argument("--cls", default="UnrealWindow")
    parser.add_argument("--hwnd", type=lambda s: int(s, 0), default=0)
    parser.add_argument("--screencap", default="FramePool")
    parser.add_argument("--mouse", default="Seize")
    parser.add_argument("--keyboard", default="Seize")

    sub = parser.add_subparsers(dest="cmd", required=True)

    p_snap = sub.add_parser("snap")
    p_snap.add_argument("--out", default="samples/snap.png")
    p_snap.add_argument("--ocr", action="store_true")

    p_click = sub.add_parser("click")
    p_click.add_argument("--x", type=int, required=True)
    p_click.add_argument("--y", type=int, required=True)

    p_key = sub.add_parser("key")
    p_key.add_argument("--vk", type=int, required=True, help="Win32 VK code, e.g. 27=ESC, 32=SPACE, 70=F")

    p_run = sub.add_parser("run")
    p_run.add_argument("--task", required=True)
    p_run.add_argument("--override", default="{}")

    p_iface = sub.add_parser("run-interface")
    p_iface.add_argument("--name", required=True, help="Task name in assets/interface.json")

    args = parser.parse_args()

    Toolkit.init_option(ROOT)
    Tasker.set_debug_mode(True)

    hwnd, info = find_target_hwnd(args.title, args.cls, args.hwnd)
    print(f"Connected target: {json.dumps(info, ensure_ascii=False)}")
    ctrl = build_controller(hwnd, args.screencap, args.mouse, args.keyboard)

    if args.cmd == "snap":
        job = ctrl.post_screencap().wait()
        if not job.succeeded:
            print("Screencap failed", file=sys.stderr)
            return 1
        img = ctrl.cached_image
        out_path = ROOT / args.out if not Path(args.out).is_absolute() else Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(out_path), img)
        h, w = img.shape[:2]
        print(f"Saved {w}x{h} screenshot to {out_path}")
        if args.ocr:
            res = Resource()
            if not res.post_bundle(ROOT / "assets" / "resource").wait().succeeded:
                raise RuntimeError("Failed to load resource bundle from assets/resource")
            tasker = Tasker()
            tasker.bind(res, ctrl)
            detail = tasker.post_task(
                "DevOCR",
                {"DevOCR": {"recognition": "OCR", "expected": "", "action": "DoNothing"}},
            ).wait().get()
            items = []
            if detail and detail.nodes and detail.nodes[0].recognition and detail.nodes[0].recognition.all_results:
                for r in detail.nodes[0].recognition.all_results:
                    items.append({"text": r.text, "score": round(float(r.score), 3), "box": list(r.box)})
            print(json.dumps(items, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "click":
        ok = ctrl.post_click(args.x, args.y).wait().succeeded
        print(f"Click ({args.x}, {args.y}) via {args.mouse}: ok={ok}")
        return 0 if ok else 1

    if args.cmd == "key":
        ok = ctrl.post_click_key(args.vk).wait().succeeded
        print(f"Key VK={args.vk} via {args.keyboard}: ok={ok}")
        return 0 if ok else 1

    if args.cmd in ("run", "run-interface"):
        res = Resource()
        if not res.post_bundle(ROOT / "assets" / "resource").wait().succeeded:
            print("Failed to load resource bundle", file=sys.stderr)
            return 1
        tasker = Tasker()
        tasker.bind(res, ctrl)
        if args.cmd == "run-interface":
            with open(ROOT / "assets" / "interface.json", encoding="utf-8") as f:
                iface = jsonc.load(f)
            matched = [t for t in iface.get("task", []) if t.get("name") == args.name]
            if not matched:
                print(f"Task '{args.name}' not found in assets/interface.json", file=sys.stderr)
                return 1
            tcfg = matched[0]
            entry = tcfg["entry"]
            override = tcfg.get("pipeline_override", {})
        else:
            entry = args.task
            override = json.loads(args.override)
        job = tasker.post_task(entry, override).wait()
        detail = job.get()
        print(f"Task '{entry}' succeeded={job.succeeded}, nodes={len(detail.nodes) if detail else 0}")
        if detail:
            for n in detail.nodes:
                print(f"  - [{n.name}] completed={n.completed}")
        return 0 if job.succeeded else 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
