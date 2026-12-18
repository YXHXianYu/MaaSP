"""MaaSP Graceful Game Close Agent (MaaEnd-style Win32 WM_CLOSE + exit verification).

Closes the Silver Palace PC client reliably instead of only logging out to the title screen.
Supports an optional `close_launcher` flag (configured via interface.json CloseGameCloseLauncher).
"""

from __future__ import annotations

import ctypes
import json
import subprocess
import time
from typing import Any

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction

_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32

WM_CLOSE = 0x0010
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259


def _log(msg: str) -> None:
    ts = time.strftime("%H:%M:%S")
    print(f"[MaaSP.Close {ts}] {msg}", flush=True)


def _get_window_pid(hwnd: int) -> int:
    pid = ctypes.c_ulong(0)
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        code = ctypes.c_ulong(0)
        if _kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return int(code.value) == STILL_ACTIVE
        return False
    finally:
        _kernel32.CloseHandle(handle)


def _find_windows(predicate) -> list[int]:
    matched: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _cb(hwnd: int, _lparam: int) -> bool:
        cls_buf = ctypes.create_unicode_buffer(128)
        title_buf = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(hwnd, cls_buf, 128)
        _user32.GetWindowTextW(hwnd, title_buf, 256)
        if predicate(hwnd, cls_buf.value, title_buf.value):
            matched.append(hwnd)
        return True

    _user32.EnumWindows(_cb, 0)
    return matched


def _find_game_windows() -> list[int]:
    return _find_windows(
        lambda hwnd, cls, title: cls == "UnrealWindow" and title.strip() == "SilverPalace"
    )


def _find_launcher_windows() -> list[int]:
    return _find_windows(
        lambda hwnd, cls, title: cls.startswith("Qt") and title.strip() == "白银之城"
    )


def _taskkill_pid(pid: int) -> None:
    subprocess.run(
        ["taskkill", "/PID", str(pid), "/T", "/F"],
        capture_output=True,
        text=True,
        timeout=10,
    )


def _taskkill_image(image_name: str) -> None:
    subprocess.run(
        ["taskkill", "/IM", image_name, "/T", "/F"],
        capture_output=True,
        text=True,
        timeout=10,
    )


@AgentServer.custom_action("SP_CloseGamePC")
class SPCloseGamePC(CustomAction):
    """Gracefully close Silver Palace PC client via WM_CLOSE, with confirmation & fallback."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> CustomAction.RunResult:
        params: dict[str, Any] = {}
        try:
            cfg = context.get_node_data("SP_CloseGame_Cfg")
            if isinstance(cfg, dict) and isinstance(cfg.get("attach"), dict):
                params.update(cfg["attach"])
        except Exception:
            pass
        try:
            direct = json.loads(argv.custom_action_param) if argv.custom_action_param else {}
            if isinstance(direct, dict):
                params.update(direct)
        except Exception:
            pass

        close_launcher = bool(params.get("close_launcher", False))
        _log(f"Start SP_CloseGamePC (close_launcher={close_launcher})")

        game_hwnds = _find_game_windows()
        if not game_hwnds:
            _log("未检测到运行中的《白银之城》游戏窗口。")
        else:
            pids = sorted({pid for pid in (_get_window_pid(h) for h in game_hwnds) if pid > 0})
            for hwnd in game_hwnds:
                _log(f"发送 WM_CLOSE 请求游戏窗口优雅退出 (HWND={hex(hwnd)})...")
                _user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)

            # Wait up to 10s for graceful exit; handle potential in-game confirm dialog if one pops up
            deadline = time.monotonic() + 10.0
            clicked_confirm = False
            while time.monotonic() < deadline:
                if context.tasker.stopping:
                    return CustomAction.RunResult(success=False)
                if not any(_is_pid_alive(p) for p in pids):
                    _log("《白银之城》客户端进程已优雅退出。")
                    break
                # After 1.5s, check once if an exit confirmation modal appeared
                if not clicked_confirm and (deadline - time.monotonic()) < 8.5:
                    try:
                        img = context.tasker.controller.post_screencap().wait().get()
                        if img is not None:
                            det = context.run_recognition(
                                "_sp_close_confirm_ocr",
                                img,
                                {
                                    "_sp_close_confirm_ocr": {
                                        "recognition": "OCR",
                                        "roi": [420, 340, 460, 220],
                                        "expected": "确认|确定|退出游戏",
                                    }
                                },
                            )
                            if det and det.best_result:
                                b = det.best_result.box
                                cx, cy = b[0] + b[2] // 2, b[1] + b[3] // 2
                                _log(f"检测到退出确认弹窗「{det.best_result.text}」，点击 ({cx}, {cy})...")
                                context.tasker.controller.post_click(cx, cy).wait()
                                clicked_confirm = True
                    except Exception:
                        # Window may already be closing; ignore screencap failure
                        pass
                time.sleep(0.6)

            # Fallback if process still alive after 10s
            still_alive = [p for p in pids if _is_pid_alive(p)]
            if still_alive:
                _log(f"游戏进程 {still_alive} 未在 10 秒内退出，执行强制清理...")
                for p in still_alive:
                    _taskkill_pid(p)
                time.sleep(1.0)
                _log("游戏客户端进程已关闭。")

        if close_launcher:
            launcher_hwnds = _find_launcher_windows()
            for hwnd in launcher_hwnds:
                _log(f"发送 WM_CLOSE 关闭官方启动器窗口 (HWND={hex(hwnd)})...")
                _user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            time.sleep(1.5)
            # Launcher often minimizes to tray on WM_CLOSE, so clean up launcher process cleanly
            _taskkill_image("SilverPalaceLauncherCN.exe")
            _log("已关闭官方启动器。")

        return CustomAction.RunResult(success=True)
