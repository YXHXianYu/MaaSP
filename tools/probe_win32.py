"""
Win32 window, screencap, OCR, and input probe script for MaaSP (Silver Palace).
Run with:
    .venv/Scripts/python.exe tools/probe_win32.py [--keyword SilverPalace] [--ocr] [--out-dir samples/probe]
"""

from __future__ import annotations

import argparse
import ctypes
import json
import sys
from pathlib import Path
from typing import Any

import cv2
import numpy as np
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


def get_window_metrics(hwnd: int) -> dict[str, Any]:
    user32 = ctypes.windll.user32
    win_rect = RECT()
    cli_rect = RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(win_rect))
    user32.GetClientRect(hwnd, ctypes.byref(cli_rect))
    is_visible = bool(user32.IsWindowVisible(hwnd))
    is_iconic = bool(user32.IsIconic(hwnd))
    pid = ctypes.c_ulong(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return {
        "pid": pid.value,
        "visible": is_visible,
        "minimized": is_iconic,
        "window_rect": [win_rect.left, win_rect.top, win_rect.right - win_rect.left, win_rect.bottom - win_rect.top],
        "client_size": [cli_rect.right - cli_rect.left, cli_rect.bottom - cli_rect.top],
    }


def list_matching_windows(keyword: str) -> list[dict[str, Any]]:
    windows = Toolkit.find_desktop_windows()
    matched = []
    kw = keyword.lower()
    for w in windows:
        name = w.window_name or ""
        cls = w.class_name or ""
        if not kw or kw in name.lower() or kw in cls.lower() or "silver" in name.lower() or "silver" in cls.lower() or "unreal" in cls.lower():
            m = get_window_metrics(w.hwnd)
            matched.append(
                {
                    "hwnd": w.hwnd,
                    "hwnd_hex": hex(w.hwnd),
                    "class_name": cls,
                    "window_name": name,
                    **m,
                }
            )
    return matched


def probe_screencap(hwnd: int, save_dir: Path) -> list[dict[str, Any]]:
    save_dir.mkdir(parents=True, exist_ok=True)
    methods = [
        ("FramePool", MaaWin32ScreencapMethodEnum.FramePool),
        ("DXGI_DesktopDup_Window", MaaWin32ScreencapMethodEnum.DXGI_DesktopDup_Window),
        ("DXGI_DesktopDup", MaaWin32ScreencapMethodEnum.DXGI_DesktopDup),
        ("PrintWindow", MaaWin32ScreencapMethodEnum.PrintWindow),
        ("GDI", MaaWin32ScreencapMethodEnum.GDI),
    ]
    results = []
    for label, method in methods:
        try:
            ctrl = Win32Controller(
                hWnd=hwnd,
                screencap_method=method,
                mouse_method=MaaWin32InputMethodEnum.Seize,
                keyboard_method=MaaWin32InputMethodEnum.Seize,
            )
            connected = ctrl.post_connection().wait().succeeded
            if not connected:
                results.append({"method": label, "ok": False, "error": "connect failed"})
                continue
            cap_job = ctrl.post_screencap().wait()
            if not cap_job.succeeded:
                results.append({"method": label, "ok": False, "error": "screencap failed"})
                continue
            img = ctrl.cached_image
            if img is None or img.size == 0:
                results.append({"method": label, "ok": False, "error": "empty image"})
                continue
            h, w = img.shape[:2]
            mean_val = float(np.mean(img))
            std_val = float(np.std(img))
            out_path = save_dir / f"probe_{label}.png"
            cv2.imwrite(str(out_path), img)
            results.append(
                {
                    "method": label,
                    "ok": True,
                    "size": [w, h],
                    "mean": round(mean_val, 2),
                    "std": round(std_val, 2),
                    "non_black": mean_val > 2.0 and std_val > 1.0,
                    "saved": str(out_path),
                }
            )
        except Exception as e:
            results.append({"method": label, "ok": False, "error": repr(e)})
    return results


def run_ocr_check(hwnd: int, screencap_name: str = "FramePool") -> dict[str, Any]:
    method = getattr(MaaWin32ScreencapMethodEnum, screencap_name)
    ctrl = Win32Controller(
        hWnd=hwnd,
        screencap_method=method,
        mouse_method=MaaWin32InputMethodEnum.Seize,
        keyboard_method=MaaWin32InputMethodEnum.Seize,
    )
    if not ctrl.post_connection().wait().succeeded:
        return {"ok": False, "error": "connect failed"}

    res = Resource()
    res_dir = ROOT / "assets" / "resource"
    if not res.post_bundle(res_dir).wait().succeeded:
        return {"ok": False, "error": f"load bundle failed: {res_dir}"}

    tasker = Tasker()
    tasker.bind(res, ctrl)
    if not tasker.inited:
        return {"ok": False, "error": "tasker init failed"}

    # Capture once and run a full-screen OCR recognition without clicking
    override = {
        "ProbeOCR": {
            "recognition": "OCR",
            "expected": "",
            "action": "DoNothing",
        }
    }
    detail = tasker.post_task("ProbeOCR", override).wait().get()
    if not detail or not detail.nodes:
        return {"ok": False, "error": "no task detail"}

    node = detail.nodes[0]
    reco = node.recognition
    items = []
    if reco and reco.all_results:
        for r in reco.all_results:
            items.append(
                {
                    "text": getattr(r, "text", ""),
                    "score": round(float(getattr(r, "score", 0.0)), 3),
                    "box": list(getattr(r, "box", [])),
                }
            )
    return {"ok": True, "count": len(items), "items": items}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keyword", default="白银之城", help="Window title/class filter")
    parser.add_argument("--hwnd", type=lambda s: int(s, 0), default=0, help="Explicit HWND (dec or 0x hex)")
    parser.add_argument("--screencap", action="store_true", help="Probe all screencap methods")
    parser.add_argument("--ocr", action="store_true", help="Run OCR probe on target window")
    parser.add_argument("--method", default="FramePool", help="Screencap method for OCR")
    args = parser.parse_args()

    Toolkit.init_option(ROOT)

    windows = list_matching_windows(args.keyword)
    print("=== MATCHING WINDOWS ===")
    print(json.dumps(windows, ensure_ascii=False, indent=2))

    target_hwnd = args.hwnd
    if not target_hwnd:
        # Pick largest visible matching window
        vis = [w for w in windows if w["visible"] and w["client_size"][0] >= 300 and w["client_size"][1] >= 200]
        if vis:
            vis.sort(key=lambda x: x["client_size"][0] * x["client_size"][1], reverse=True)
            target_hwnd = vis[0]["hwnd"]

    if not target_hwnd:
        print("No suitable target window found.")
        return 0

    print(f"\nSelected target HWND: {target_hwnd} ({hex(target_hwnd)})")

    if args.screencap:
        print("\n=== SCREENCAP PROBE ===")
        res = probe_screencap(target_hwnd, ROOT / "samples" / "probe")
        print(json.dumps(res, ensure_ascii=False, indent=2))

    if args.ocr:
        print(f"\n=== OCR PROBE ({args.method}) ===")
        ocr_res = run_ocr_check(target_hwnd, args.method)
        print(json.dumps(ocr_res, ensure_ascii=False, indent=2))

    return 0


if __name__ == "__main__":
    sys.exit(main())
