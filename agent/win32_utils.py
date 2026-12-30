"""Shared 64-bit-safe Win32 window, process, and foreground input helpers for MaaSP.

Safe to import on non-Windows platforms (e.g. Linux CI running unit tests):
Win32 DLL bindings are initialized only when `sys.platform == "win32"`.
"""

from __future__ import annotations

import ctypes
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"

WM_CLOSE = 0x0010
SW_RESTORE = 9
SM_CMONITORS = 80
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION_CLASS = 20
ERROR_ACCESS_DENIED = 5
STILL_ACTIVE = 259

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

# Hardware scancodes (Set 1) for reliable UE5 foreground input
VK_LSHIFT = 0xA0
VK_1 = 0x31
VK_2 = 0x32
VK_3 = 0x33
VK_4 = 0x34
SCAN_1 = 0x02
SCAN_2 = 0x03
SCAN_3 = 0x04
SCAN_4 = 0x05
SCAN_LSHIFT = 0x2A
SCAN_W = 0x11
SCAN_A = 0x1E
SCAN_S = 0x1F
SCAN_D = 0x20
SCAN_E = 0x12
SCAN_Q = 0x10

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("union", _INPUT_UNION)]


if IS_WINDOWS:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    _user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    _user32.IsWindowVisible.restype = ctypes.c_bool
    _user32.IsIconic.argtypes = [ctypes.c_void_p]
    _user32.IsIconic.restype = ctypes.c_bool
    _user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    _user32.ShowWindow.restype = ctypes.c_bool
    _user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    _user32.SetForegroundWindow.restype = ctypes.c_bool
    _user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.GetClientRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
    _user32.GetClientRect.restype = ctypes.c_bool
    _user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
    _user32.GetWindowRect.restype = ctypes.c_bool
    _user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    _user32.SetCursorPos.restype = ctypes.c_bool
    _user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    _user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
    _user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    _user32.PostMessageW.restype = ctypes.c_bool
    _user32.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(_INPUT), ctypes.c_int]
    _user32.SendInput.restype = ctypes.c_uint
    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.restype = ctypes.c_int

    _kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_bool, ctypes.c_ulong]
    _kernel32.OpenProcess.restype = ctypes.c_void_p
    _kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    _kernel32.GetExitCodeProcess.restype = ctypes.c_bool
    _kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    _kernel32.CloseHandle.restype = ctypes.c_bool

    _advapi32.OpenProcessToken.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_void_p)]
    _advapi32.OpenProcessToken.restype = ctypes.c_bool
    _advapi32.GetTokenInformation.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
    ]
    _advapi32.GetTokenInformation.restype = ctypes.c_bool

    _shell32.IsUserAnAdmin.argtypes = []
    _shell32.IsUserAnAdmin.restype = ctypes.c_bool
    _shell32.ShellExecuteW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_int,
    ]
    _shell32.ShellExecuteW.restype = ctypes.c_void_p
else:  # pragma: no cover - non-Windows CI imports
    _user32 = None
    _kernel32 = None
    _advapi32 = None
    _shell32 = None


def is_admin() -> bool:
    """Return True if running with Administrator privileges (or on non-Windows)."""
    if not IS_WINDOWS:
        return True
    try:
        return bool(_shell32.IsUserAnAdmin())
    except Exception:
        return False


def has_active_monitor() -> bool:
    """Return True if at least one display monitor is active (or on non-Windows)."""
    if not IS_WINDOWS:
        return True
    try:
        return int(_user32.GetSystemMetrics(SM_CMONITORS)) > 0
    except Exception:
        return True


def is_pid_elevated(pid: int) -> bool | None:
    """Return whether `pid` runs with an elevated token, or None if indeterminate.

    When the current process is NOT elevated and Windows returns ERROR_ACCESS_DENIED
    while querying a live target process/token, treat the target as elevated because
    Windows UIPI will block cross-privilege input either way.
    """
    if not IS_WINDOWS or pid <= 0:
        return None
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        err = ctypes.get_last_error()
        if err == ERROR_ACCESS_DENIED and not is_admin():
            return True
        return None
    token = ctypes.c_void_p(0)
    try:
        if not _advapi32.OpenProcessToken(handle, TOKEN_QUERY, ctypes.byref(token)):
            err = ctypes.get_last_error()
            if err == ERROR_ACCESS_DENIED and not is_admin():
                return True
            return None
        elevation = ctypes.c_ulong(0)
        ret_len = ctypes.c_ulong(0)
        ok = _advapi32.GetTokenInformation(
            token,
            TOKEN_ELEVATION_CLASS,
            ctypes.byref(elevation),
            ctypes.sizeof(elevation),
            ctypes.byref(ret_len),
        )
        if not ok:
            return None
        return bool(elevation.value)
    except Exception:
        return None
    finally:
        if token and token.value:
            _kernel32.CloseHandle(token)
        _kernel32.CloseHandle(handle)


def is_uipi_blocked(hwnd: int) -> bool:
    """Return True if current process lacks admin rights and target window is elevated."""
    if not IS_WINDOWS or not hwnd or is_admin():
        return False
    pid = get_window_pid(hwnd)
    if pid <= 0:
        return False
    return is_pid_elevated(pid) is True


def select_largest_window(hwnds: list[int], min_w: int = 0, min_h: int = 0) -> int | None:
    """Select the window handle with the largest client area satisfying (min_w, min_h)."""
    best_hwnd: int | None = None
    best_area = -1
    for hwnd in hwnds:
        cw, ch = get_client_size(hwnd)
        if cw < min_w or ch < min_h:
            continue
        area = cw * ch
        if area > best_area:
            best_area = area
            best_hwnd = hwnd
    return best_hwnd


def get_client_size(hwnd: int) -> tuple[int, int]:
    if not IS_WINDOWS or not hwnd:
        return 0, 0
    rect = RECT()
    if not _user32.GetClientRect(hwnd, ctypes.byref(rect)):
        return 0, 0
    return int(rect.right - rect.left), int(rect.bottom - rect.top)


def get_window_pid(hwnd: int) -> int:
    if not IS_WINDOWS or not hwnd:
        return 0
    pid = ctypes.c_ulong(0)
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def is_pid_alive(pid: int) -> bool:
    if not IS_WINDOWS or pid <= 0:
        return False
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ctypes.get_last_error() == ERROR_ACCESS_DENIED
    try:
        code = ctypes.c_ulong(0)
        if _kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return int(code.value) == STILL_ACTIVE
        return False
    finally:
        _kernel32.CloseHandle(handle)


def find_windows(predicate: Callable[[int, str, str], bool]) -> list[int]:
    if not IS_WINDOWS:
        return []
    matched: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _cb(hwnd: int, _lparam: int) -> bool:
        cls_buf = ctypes.create_unicode_buffer(128)
        title_buf = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(hwnd, cls_buf, 128)
        _user32.GetWindowTextW(hwnd, title_buf, 256)
        if predicate(int(hwnd), cls_buf.value, title_buf.value):
            matched.append(int(hwnd))
        return True

    _user32.EnumWindows(_cb, 0)
    return matched


def find_game_windows(require_visible: bool = False) -> list[int]:
    def _match(hwnd: int, cls: str, title: str) -> bool:
        if cls != "UnrealWindow" or not title.strip().startswith("SilverPalace"):
            return False
        if require_visible and not _user32.IsWindowVisible(hwnd):
            return False
        return True

    return find_windows(_match)


_LAUNCHER_TITLE_RE = re.compile(
    r"^(?:(?:白银之城|白銀之城)(?:\s*global)?|silver\s*palace(?:\s*global)?)$",
    re.IGNORECASE,
)


def is_launcher_window_title(title: str) -> bool:
    """Return True if a Qt window title matches the CN or Global Silver Palace launcher."""
    return bool(_LAUNCHER_TITLE_RE.match(title.strip()))


def find_launcher_windows(require_visible: bool = False) -> list[int]:
    def _match(hwnd: int, cls: str, title: str) -> bool:
        if not cls.startswith("Qt") or not is_launcher_window_title(title):
            return False
        if require_visible and not _user32.IsWindowVisible(hwnd):
            return False
        return True

    return find_windows(_match)


def is_iconic(hwnd: int) -> bool:
    if not IS_WINDOWS or not hwnd:
        return False
    return bool(_user32.IsIconic(hwnd))


def restore_window(hwnd: int) -> None:
    if not IS_WINDOWS or not hwnd:
        return
    if _user32.IsIconic(hwnd):
        _user32.ShowWindow(hwnd, SW_RESTORE)
    _user32.SetForegroundWindow(hwnd)


def focus_game_window() -> bool:
    """Bring the visible SilverPalace UnrealWindow to foreground if found."""
    hwnds = find_game_windows(require_visible=True)
    if not hwnds:
        return False
    restore_window(hwnds[0])
    time.sleep(0.15)
    return True


def center_cursor_in_game_window() -> bool:
    """Place the cursor at the center of the visible game window so relative mouse yaw works cleanly."""
    if not IS_WINDOWS:
        return False
    hwnds = find_game_windows(require_visible=True)
    if not hwnds:
        return False
    rect = RECT()
    if not _user32.GetWindowRect(hwnds[0], ctypes.byref(rect)):
        return False
    cx = int((rect.left + rect.right) // 2)
    cy = int((rect.top + rect.bottom) // 2)
    return bool(_user32.SetCursorPos(cx, cy))


def post_close(hwnd: int) -> bool:
    if not IS_WINDOWS or not hwnd:
        return False
    return bool(_user32.PostMessageW(hwnd, WM_CLOSE, 0, 0))


def shell_execute_open(exe: Path) -> None:
    if not IS_WINDOWS:
        raise RuntimeError("shell_execute_open is only supported on Windows")
    ret = _shell32.ShellExecuteW(None, "open", str(exe), None, str(exe.parent), 1)
    if not ret or int(ret) <= 32:
        raise RuntimeError(f"ShellExecuteW failed with code {ret} for {exe}")


def send_mouse_input(dx: int, dy: int, flags: int) -> None:
    if not IS_WINDOWS:
        return
    inp = _INPUT(0, _INPUT_UNION(mi=_MOUSEINPUT(int(dx), int(dy), 0, int(flags), 0, None)))
    _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))


def send_mouse_rel(dx: int, dy: int = 0) -> None:
    send_mouse_input(dx, dy, MOUSEEVENTF_MOVE)


def mouse_click_flag(down_flag: int, up_flag: int, hold_sec: float = 0.05) -> None:
    send_mouse_input(0, 0, down_flag)
    time.sleep(hold_sec)
    send_mouse_input(0, 0, up_flag)


def send_key_input(vk: int, scancode: int, key_up: bool = False) -> None:
    """Send a hardware-scancode keyboard event via Win32 SendInput (reliable for UE5 games)."""
    if not IS_WINDOWS:
        return
    flags = (KEYEVENTF_SCANCODE if scancode else 0) | (KEYEVENTF_KEYUP if key_up else 0)
    inp = _INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=_KEYBDINPUT(int(vk), int(scancode), flags, 0, None)))
    _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))


def send_key_tap(vk: int, scancode: int, hold_sec: float = 0.05) -> None:
    """Press and release a key via SendInput with hardware scancode."""
    send_key_input(vk, scancode, key_up=False)
    time.sleep(hold_sec)
    send_key_input(vk, scancode, key_up=True)


def turn_camera_yaw(dx_total: int, steps: int = 10, step_delay: float = 0.012) -> None:
    if steps <= 0 or dx_total == 0:
        return
    step = int(round(dx_total / steps))
    if step == 0:
        step = 1 if dx_total > 0 else -1
    for _ in range(steps):
        send_mouse_rel(step, 0)
        if step_delay > 0:
            time.sleep(step_delay)


def release_mouse_buttons() -> None:
    for up_flag in (MOUSEEVENTF_LEFTUP, MOUSEEVENTF_RIGHTUP, MOUSEEVENTF_MIDDLEUP):
        try:
            send_mouse_input(0, 0, up_flag)
        except Exception:
            pass


def taskkill_pid(pid: int) -> bool:
    if not IS_WINDOWS or pid <= 0:
        return False
    try:
        res = subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            creationflags=_CREATE_NO_WINDOW,
        )
        return res.returncode == 0
    except Exception:
        return False


def taskkill_image(image_name: str) -> bool:
    if not IS_WINDOWS or not image_name:
        return False
    try:
        res = subprocess.run(
            ["taskkill", "/IM", image_name, "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            creationflags=_CREATE_NO_WINDOW,
        )
        return res.returncode == 0
    except Exception:
        return False
