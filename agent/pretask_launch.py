"""
MaaSP PreTask: Launch Silver Palace (PC) and enter the Main World before MXU runs daily tasks.

Invoked by MXU (PI v2.7+ pretask protocol):
  CWD = directory containing interface.json (e.g. mxu/)
  Last CLI argument (optional) = compact JSON string of selected option values.

Handles all 4 initial states reliably:
  1. Cold start (neither launcher nor game running)
  2. Launcher already running (visible, minimized, or hidden in system tray)
  3. Game already running on shader compile / hot-update restart / title screen / monthly card
  4. Game already in Main World or ESC menu
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from maa.controller import Win32Controller
from maa.define import MaaWin32InputMethodEnum, MaaWin32ScreencapMethodEnum
from maa.resource import Resource
from maa.tasker import Tasker
from maa.toolkit import Toolkit

_AGENT_DIR = str(Path(__file__).resolve().parent)
if _AGENT_DIR not in sys.path:
    sys.path.insert(0, _AGENT_DIR)

from log_utils import get_logger  # noqa: E402
from win32_utils import (  # noqa: E402
    find_game_windows,
    find_launcher_windows,
    get_client_size,
    get_window_pid,
    has_active_monitor,
    is_admin,
    is_iconic,
    is_pid_alive,
    is_uipi_blocked,
    restore_window,
    select_largest_window,
    shell_execute_open,
)

LAUNCHER_SETTLE_SEC = 4.0
GAME_SETTLE_SEC = 4.0
LAUNCHER_TIMEOUT_SEC = 45
GAME_TIMEOUT_SEC = 120
LAUNCHER_CLICK_MAX_ATTEMPTS = 3
LAUNCHER_CLICK_VERIFY_SEC = 10.0

logger = get_logger("PreTask")


def log(msg: str) -> None:
    logger.info("%s", msg)


def warn_ui(msg: str) -> None:
    """Log a warning and mirror to stderr so MXU surfaces it in the run log."""
    logger.warning("%s", msg)
    print(f"[MaaSP.PreTask WARN] {msg}", file=sys.stderr, flush=True)


def error_ui(msg: str) -> None:
    """Log an error and mirror to stderr so MXU surfaces it in the run log."""
    logger.error("%s", msg)
    print(f"[MaaSP.PreTask ERROR] {msg}", file=sys.stderr, flush=True)


def check_privilege_for_window(hwnd: int, label: str) -> bool:
    """Fail-fast if current process lacks admin privileges while target window is elevated."""
    if not hwnd or not is_uipi_blocked(hwnd):
        return True
    pid = get_window_pid(hwnd)
    error_ui(
        f"权限不足（Windows UIPI 拦截）：当前 MaaSP.exe 未以管理员身份运行，"
        f"但「{label}」(HWND={hex(hwnd)}, PID={pid}) 运行在管理员权限下，"
        "无法发送任何鼠标/键盘操作，任务已终止。请右键 MaaSP.exe →「以管理员身份运行」后重试！"
    )
    return False


def is_frame_blank(img: Any) -> bool:
    """Return True if a screencap image is missing, empty, or all-black / uniform."""
    if img is None:
        return True
    size = getattr(img, "size", None)
    if size is not None:
        if int(size) == 0:
            return True
        try:
            if float(img.max()) <= 2.0:
                return True
            if float(img.std()) < 1.0:
                return True
            return False
        except Exception:
            return False
    return False


def _save_error_frame(img: Any, prefix: str) -> Path | None:
    """Best-effort Unicode-safe save of a diagnostic screenshot to debug/on_error/."""
    if img is None or is_frame_blank(img):
        return None
    out_dir = Path.cwd() / "debug" / "on_error"
    ts = time.strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"{prefix}_{ts}.png"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        try:
            import cv2  # type: ignore[import-not-found]

            ok, buf = cv2.imencode(".png", img)
            if ok:
                out_path.write_bytes(buf.tobytes())
                return out_path
        except Exception:
            pass
        try:
            from PIL import Image  # type: ignore[import-not-found]

            # MaaFramework frames are BGR; convert to RGB for PIL when 3-channel.
            arr = img[:, :, ::-1] if getattr(img, "ndim", 0) == 3 and img.shape[2] >= 3 else img
            Image.fromarray(arr).save(out_path)
            return out_path
        except Exception:
            pass
    except Exception:
        pass
    return None


def parse_options(argv: list[str]) -> dict[str, Any]:
    for arg in reversed(argv[1:]):
        s = arg.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                return json.loads(s)
            except json.JSONDecodeError:
                pass
    return {}


def find_game_window() -> int | None:
    return select_largest_window(find_game_windows(require_visible=True), min_w=300, min_h=200)


def find_launcher_window(require_visible: bool = False) -> int | None:
    visible = select_largest_window(find_launcher_windows(require_visible=True), min_w=400, min_h=300)
    if visible:
        return visible
    if require_visible:
        return None
    candidates = find_launcher_windows(require_visible=False)
    if not candidates:
        return None
    largest = select_largest_window(candidates, min_w=1, min_h=1)
    if largest:
        return largest
    for hwnd in candidates:
        if is_iconic(hwnd):
            return hwnd
    return candidates[0]


def restore_minimized_game_window(exclude_pid: int = 0) -> int | None:
    """Restore a minimized SilverPalace game window if one exists, checking UIPI first."""
    for hwnd in find_game_windows(require_visible=False):
        pid = get_window_pid(hwnd)
        if exclude_pid and pid == exclude_pid:
            continue
        if is_iconic(hwnd) or get_client_size(hwnd) == (0, 0):
            if not check_privilege_for_window(hwnd, "《白银之城》游戏客户端"):
                return -1
            log(f"检测到《白银之城》游戏窗口已最小化 (HWND={hex(hwnd)}, PID={pid})，正在还原...")
            restore_window(hwnd)
            time.sleep(1.0)
            restored = find_game_window()
            if restored and (not exclude_pid or get_window_pid(restored) != exclude_pid):
                return restored
    return None


def spawn_detached(exe: Path) -> None:
    """
    Launch an executable fully detached from our process tree / Windows Job Object
    so the launcher and game survive after pretask_launch.py exits (even under strict Job Objects).
    """
    exe_str = str(exe)
    cwd_str = str(exe.parent)

    # Method 1: WMI Win32_Process.Create (spawns under WmiPrvSE, 100% outside caller's Job Object)
    try:
        ps_exe = exe_str.replace("'", "''")
        ps_cwd = cwd_str.replace("'", "''")
        cmd = (
            f"$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
            f"-Arguments @{{ CommandLine = '\"{ps_exe}\"'; CurrentDirectory = '{ps_cwd}' }}; "
            f"if ($r.ReturnValue -ne 0) {{ exit $r.ReturnValue }}"
        )
        r = subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", cmd],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if r.returncode == 0:
            log(f"已通过 WMI Win32_Process 独立拉起: {exe.name}")
            return
        log(f"WMI 拉起返回非零 ({r.returncode}): {r.stderr.strip()}")
    except Exception as e:
        log(f"WMI 拉起失败 ({e})，尝试回退方案...")

    DETACHED_PROCESS = 0x00000008
    CREATE_NEW_PROCESS_GROUP = 0x00000200
    CREATE_BREAKAWAY_FROM_JOB = 0x01000000

    try:
        subprocess.Popen(
            [exe_str],
            cwd=cwd_str,
            creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_BREAKAWAY_FROM_JOB,
            close_fds=True,
        )
        log(f"已通过独立作业脱离方式拉起: {exe.name}")
        return
    except OSError:
        pass

    shell_execute_open(exe)
    log(f"已通过 ShellExecuteW 拉起: {exe.name}")


def _version_sort_key(path: Path) -> tuple[tuple[int, ...], str]:
    nums = tuple(int(x) for x in re.findall(r"\d+", str(path)))
    return nums, str(path).lower()


def _find_launcher_exes_in_dir(base: Path) -> list[Path]:
    """Find CN or Global Silver Palace launcher executables under `base` (newest numeric version first)."""
    if not base.exists():
        return []
    hits = sorted(base.rglob("SilverPalaceLauncher*.exe"), key=_version_sort_key, reverse=True)
    if hits:
        return hits
    fallback = base / "Launcher.exe"
    return [fallback] if fallback.is_file() else []


def _discover_from_mxu_config(kind: str) -> list[Path]:
    """Read MXU's savedDevice.connectedProgramPath (if previously connected) to locate install dir."""
    found: list[Path] = []
    for cfg_path in (Path.cwd() / "config" / "mxu-MaaSP.json", Path(__file__).resolve().parent.parent / "mxu" / "config" / "mxu-MaaSP.json"):
        if not cfg_path.is_file():
            continue
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        for inst in data.get("instances", []):
            prog = (inst.get("savedDevice") or {}).get("connectedProgramPath", "")
            if not prog:
                continue
            p = Path(prog)
            # Walk up to SilverPalace launcher root (CN or Global)
            for parent in [p.parent, *p.parents]:
                if kind == "client":
                    c = parent / "SilverPalaceClient.exe"
                    if c.is_file():
                        found.append(c)
                else:
                    pname = parent.name.lower()
                    if (
                        pname.startswith("silverpalace")
                        or pname.startswith("silver palace")
                        or (parent / "Silver Palace").exists()
                    ):
                        hits = _find_launcher_exes_in_dir(parent)
                        if hits:
                            found.extend(hits)
                            break
    return found


def _discover_from_registry_and_shortcuts(kind: str) -> list[Path]:
    """Inspect Windows Uninstall registry & Desktop/Start Menu shortcuts for Silver Palace."""
    found: list[Path] = []
    try:
        import winreg

        reg_roots = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        ]
        for hive, sub in reg_roots:
            try:
                with winreg.OpenKey(hive, sub) as key:
                    count = winreg.QueryInfoKey(key)[0]
                    for i in range(count):
                        try:
                            name = winreg.EnumKey(key, i)
                            with winreg.OpenKey(key, name) as sk:
                                vals = {}
                                for vn in ("DisplayName", "InstallLocation", "DisplayIcon"):
                                    try:
                                        vals[vn] = str(winreg.QueryValueEx(sk, vn)[0])
                                    except OSError:
                                        pass
                                blob = " ".join(vals.values()).lower()
                                if (
                                    "silverpalace" in blob
                                    or "silver palace" in blob
                                    or "白银之城" in blob
                                    or "白銀之城" in blob
                                ):
                                    loc = vals.get("InstallLocation") or vals.get("DisplayIcon", "")
                                    raw_loc = loc.split(",")[0].strip().strip('"')
                                    if not raw_loc:
                                        continue
                                    loc_path = Path(raw_loc)
                                    base = loc_path if loc_path.is_dir() else loc_path.parent
                                    if base.exists():
                                        if kind == "launcher":
                                            hits = _find_launcher_exes_in_dir(base)
                                            if not hits and base.parent.exists():
                                                hits = _find_launcher_exes_in_dir(base.parent)
                                            found.extend(hits)
                                        else:
                                            hits = sorted(base.rglob("SilverPalaceClient.exe"), key=_version_sort_key, reverse=True)
                                            if not hits and base.parent.exists():
                                                hits = sorted(
                                                    base.parent.rglob("SilverPalaceClient.exe"),
                                                    key=_version_sort_key,
                                                    reverse=True,
                                                )
                                            found.extend(hits)
                        except OSError:
                            continue
            except OSError:
                continue
    except Exception:
        pass
    return found


def auto_find_exe(kind: str) -> Path | None:
    candidates: list[Path] = []
    candidates.extend(_discover_from_mxu_config(kind))
    candidates.extend(_discover_from_registry_and_shortcuts(kind))

    dir_names = (
        "SilverPalaceLauncherCN",
        "SilverPalaceLauncherGlobal",
        "SilverPalaceLauncher",
        "Silver Palace",
        "Silver Palace Global",
    )
    prefixes = ("", "Games\\", "Game\\", "Program Files\\", "Program Files (x86)\\")
    common_rel_dirs = tuple(f"{prefix}{dname}" for prefix in prefixes for dname in dir_names)
    if kind == "launcher":
        for drive in ("C:", "D:", "E:", "F:", "G:", "H:"):
            for rel in common_rel_dirs:
                base = Path(f"{drive}\\{rel}")
                if base.exists():
                    candidates.extend(_find_launcher_exes_in_dir(base))
    else:
        for drive in ("C:", "D:", "E:", "F:", "G:", "H:"):
            for rel in common_rel_dirs:
                for p in (
                    Path(f"{drive}\\{rel}\\Silver Palace\\SilverPalaceClient.exe"),
                    Path(f"{drive}\\{rel}\\SilverPalaceClient.exe"),
                ):
                    if p.exists():
                        candidates.append(p)

    seen: set[str] = set()
    for c in candidates:
        key = str(c).lower()
        if key in seen:
            continue
        seen.add(key)
        if c.is_file():
            return c
    return None


def build_launcher_flow_override(timeout_ms: int = 30000) -> dict[str, Any]:
    """Build PreTask launcher pipeline override with smart waiting for updates & manual login."""
    return {
        "PreTask_LauncherFlow": {
            "recognition": "DirectHit",
            "action": "DoNothing",
            "timeout": timeout_ms,
            "next": [
                "PreTask_LauncherRunning",
                "PreTask_ClickStart",
                "[JumpBack]PreTask_ClickUpdate",
                "[JumpBack]PreTask_WaitDownloading",
                "[JumpBack]PreTask_WaitLauncherLogin",
                "[JumpBack]PreTask_DismissLauncherError",
                "PreTask_ClickStart_FullWindow",
            ],
        },
        "PreTask_LauncherRunning": {
            "recognition": "OCR",
            "roi": [840, 500, 0, 220],
            "expected": "游戏中|运行中|启动中|遊戲中|啟動中|Running|RUNNING|Launching|LAUNCHING|In Game|IN GAME",
            "action": "DoNothing",
            "post_delay": 1000,
        },
        "PreTask_ClickStart": {
            "recognition": "OCR",
            "roi": [840, 500, 0, 220],
            "expected": "开始游戏|開始遊戲|Start Game|START GAME|^(?:Launch|LAUNCH)$",
            "action": "Click",
            "post_delay": 2500,
        },
        "PreTask_ClickStart_FullWindow": {
            "recognition": "OCR",
            "roi": [0, 0, 0, 0],
            "expected": "开始游戏|開始遊戲|Start Game|START GAME|^(?:Launch|LAUNCH)$",
            "action": "Click",
            "post_delay": 2500,
        },
        "PreTask_ClickUpdate": {
            "recognition": "OCR",
            "roi": [840, 500, 0, 220],
            "expected": "更新游戏|立即更新|获取游戏|更新遊戲|Update|UPDATE",
            "action": "Click",
            "post_delay": 3000,
            "max_hit": 2,
        },
        "PreTask_WaitDownloading": {
            "recognition": "OCR",
            "roi": [200, 480, 750, 220],
            "expected": "下载中|正在下载|解压中|校验中|更新中|下載中|解壓中|Downloading|Updating|Verifying",
            "action": "DoNothing",
            "post_delay": 5000,
            "focus": {
                "Node.Recognition.Succeeded": "检测到启动器正在下载/更新资源，耐心等待完成...",
            },
        },
        "PreTask_WaitLauncherLogin": {
            "recognition": "OCR",
            "roi": [200, 120, 750, 520],
            "expected": "扫码登录|手机号登录|一键登录|验证码|账号登录|掃碼登入|帳號登入|Sign In|Log In",
            "action": "DoNothing",
            "post_delay": 5000,
            "focus": {
                "Node.Recognition.Succeeded": "检测到启动器登录/验证界面，请手动登录后自动继续...",
            },
        },
        "PreTask_DismissLauncherError": {
            "recognition": "OCR",
            "roi": [420, 320, 440, 220],
            "expected": "确认|确定|重试|確認|確定|重試|Confirm|Retry",
            "action": "Click",
            "post_delay": 2000,
            "max_hit": 2,
        },
    }


def connect_launcher_controller(launcher_hwnd: int) -> tuple[Any | None, str, Any]:
    """Connect to the Qt launcher window, falling back from FramePool to PrintWindow/GDI on blank frames."""
    methods = (
        ("FramePool", MaaWin32ScreencapMethodEnum.FramePool),
        ("PrintWindow", MaaWin32ScreencapMethodEnum.PrintWindow),
        ("GDI", MaaWin32ScreencapMethodEnum.GDI),
    )
    fallback_ctrl: Any | None = None
    fallback_name = ""
    fallback_img: Any = None

    for name, sc_method in methods:
        ctrl = Win32Controller(
            hWnd=launcher_hwnd,
            screencap_method=sc_method,
            mouse_method=MaaWin32InputMethodEnum.Seize,
            keyboard_method=MaaWin32InputMethodEnum.Seize,
        )
        if not ctrl.post_connection().wait().succeeded:
            log(f"启动器截图模式 {name} 连接失败，尝试下一模式...")
            continue
        probe_img = None
        try:
            probe_img = ctrl.post_screencap().wait().get()
        except Exception:
            probe_img = None
        if not is_frame_blank(probe_img):
            log(f"已连接启动器窗口（截图模式: {name}）")
            return ctrl, name, probe_img
        log(f"启动器截图模式 {name} 返回黑屏/空帧，尝试回退截图模式...")
        if fallback_ctrl is None:
            fallback_ctrl, fallback_name, fallback_img = ctrl, name, probe_img

    if fallback_ctrl is not None:
        warn_ui(f"启动器所有截图模式探针均为空/黑屏，回退使用 {fallback_name} 继续尝试")
        return fallback_ctrl, fallback_name, fallback_img
    return None, "", None


def verify_launcher_click_triggered(
    launcher_hwnd: int,
    timeout_sec: float = LAUNCHER_CLICK_VERIFY_SEC,
) -> bool:
    """Confirm that clicking '开始游戏' actually launched the game or minimized/hid the launcher."""
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if find_game_window() or find_game_windows(require_visible=False):
            return True
        if launcher_hwnd not in find_launcher_windows(require_visible=True):
            return True
        if is_iconic(launcher_hwnd) or get_client_size(launcher_hwnd) == (0, 0):
            return True
        time.sleep(0.5)
    return False


def click_start_in_launcher(launcher_hwnd: int, resource_dir: Path) -> bool:
    restore_window(launcher_hwnd)
    time.sleep(1.5)

    if not check_privilege_for_window(launcher_hwnd, "官方启动器"):
        return False

    lw, lh = get_client_size(launcher_hwnd)
    log(f"启动器窗口诊断: HWND={hex(launcher_hwnd)}, client={lw}x{lh}, is_admin={is_admin()}")

    ctrl, _sc_name, last_frame = connect_launcher_controller(launcher_hwnd)
    if ctrl is None:
        error_ui("无法连接官方启动器窗口")
        return False

    res = Resource()
    if not res.post_bundle(resource_dir).wait().succeeded:
        error_ui(f"加载资源包失败: {resource_dir}")
        return False

    tasker = Tasker()
    tasker.bind(res, ctrl)
    if not tasker.inited:
        error_ui("Tasker 初始化失败")
        return False

    ever_ocr_clicked = False
    for attempt in range(1, LAUNCHER_CLICK_MAX_ATTEMPTS + 1):
        if attempt > 1:
            restore_window(launcher_hwnd)
            time.sleep(1.0)
        timeout_ms = 30000 if attempt == 1 else 12000
        log(f"正在识别启动器中的「开始游戏」或「更新 / 登录」状态 (attempt {attempt}/{LAUNCHER_CLICK_MAX_ATTEMPTS})...")
        detail = tasker.post_task("PreTask_LauncherFlow", build_launcher_flow_override(timeout_ms=timeout_ms)).wait().get()

        already_running = bool(
            detail and any(n.name == "PreTask_LauncherRunning" and n.completed for n in detail.nodes)
        )
        if already_running:
            log("检测到启动器已处于「启动中 / 游戏中」状态，直接等待游戏窗口就绪...")
            return True

        hit = bool(
            detail
            and any(
                n.name in ("PreTask_ClickStart", "PreTask_ClickStart_FullWindow") and n.completed
                for n in detail.nodes
            )
        )
        if hit:
            ever_ocr_clicked = True
            log("已点击启动器「开始游戏」，校验游戏是否拉起...")
            clicked = True
        else:
            saw_wait_state = bool(
                detail
                and any(
                    n.name in ("PreTask_WaitDownloading", "PreTask_WaitLauncherLogin") and n.completed
                    for n in detail.nodes
                )
            )
            if saw_wait_state:
                warn_ui("启动器仍处于下载更新或等待手动登录状态，跳过盲点回退以防误触")
                return False

            if ever_ocr_clicked:
                log("上一轮已通过 OCR 点击「开始游戏」且按钮已消失，视为启动器正在拉起游戏，转入等待游戏窗口...")
                return True

            cw, ch = get_client_size(launcher_hwnd)
            norm_w = round(720 * cw / ch) if cw > 0 and ch > 0 else 1280
            fb_x = int(norm_w * 0.85)
            log(f"OCR 未匹配到「开始游戏」，尝试回退坐标点击 ({fb_x}, 577)")
            clicked = bool(ctrl.post_click(fb_x, 577).wait().succeeded)

        if clicked and verify_launcher_click_triggered(launcher_hwnd):
            log("启动器已响应「开始游戏」点击")
            return True

        if attempt < LAUNCHER_CLICK_MAX_ATTEMPTS:
            warn_ui(
                f"点击启动器「开始游戏」后未检测到游戏拉起，重新置前窗口并重试 ({attempt}/{LAUNCHER_CLICK_MAX_ATTEMPTS})..."
            )

    try:
        final_img = ctrl.post_screencap().wait().get()
        if not is_frame_blank(final_img):
            last_frame = final_img
    except Exception:
        pass
    saved = _save_error_frame(last_frame, "pretask_launcher_failed")
    extra = f"（现场截图已保存至 {saved}）" if saved else ""
    if not is_admin():
        error_ui(
            f"连续 {LAUNCHER_CLICK_MAX_ATTEMPTS} 次点击启动器「开始游戏」均未生效{extra}；"
            "当前未以管理员身份运行，请右键 MaaSP.exe →「以管理员身份运行」后重试！"
        )
    else:
        error_ui(f"连续 {LAUNCHER_CLICK_MAX_ATTEMPTS} 次点击启动器「开始游戏」均未检测到游戏启动{extra}")
    return False


def wait_for_game_window(timeout_sec: int = GAME_TIMEOUT_SEC, exclude_pid: int = 0) -> int | None:
    log(f"等待《白银之城》游戏窗口启动（最长 {timeout_sec} 秒）...")
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        hwnd = find_game_window()
        if not hwnd:
            restored = restore_minimized_game_window(exclude_pid=exclude_pid)
            if restored == -1:
                return None
            hwnd = restored
        if hwnd:
            pid = get_window_pid(hwnd)
            if exclude_pid and pid == exclude_pid:
                time.sleep(1.5)
                continue
            log(f"检测到游戏主窗口 HWND={hex(hwnd)} (PID={pid})，等待渲染初始化 {GAME_SETTLE_SEC:.0f}s...")
            time.sleep(GAME_SETTLE_SEC)
            return hwnd
        time.sleep(1.5)
    return None


def resolve_exe_path(raw_path: str, kind: str) -> Path | None:
    """Resolve user-configured executable path, falling back to auto-discovery if empty or stale."""
    cleaned = raw_path.strip().strip('"')
    if cleaned:
        configured = Path(cleaned)
        if configured.is_file():
            return configured
        log(f"配置的路径不存在（可能已随启动器更新变更），回退自动发现: {cleaned}")
    return auto_find_exe(kind)


def launch_game_window(opts: dict[str, Any], resource_dir: Path) -> int | None:
    """Launch Silver Palace via Official Launcher or Direct Client and wait for its UnrealWindow."""
    mode = str(opts.get("LaunchMode", "ViaLauncher"))
    if mode == "DirectClient":
        client_opt = opts.get("ClientPath", {})
        raw_path = client_opt.get("client_exe", "") if isinstance(client_opt, dict) else str(client_opt or "")
        exe = resolve_exe_path(raw_path, "client")
        if not exe or not exe.is_file():
            log(f"未找到游戏客户端可执行文件（SilverPalaceClient.exe），已配置路径: {raw_path or '(空)'}")
            return None
        log(f"直接启动游戏客户端: {exe}")
        try:
            spawn_detached(exe)
        except Exception as e:
            error_ui(f"拉起游戏客户端失败（如取消了 UAC 提权请重新运行）: {e}")
            return None
        return wait_for_game_window(GAME_TIMEOUT_SEC)

    launcher_hwnd = find_launcher_window(require_visible=True)
    if not launcher_hwnd:
        minimized_hwnd = find_launcher_window(require_visible=False)
        if minimized_hwnd:
            if not check_privilege_for_window(minimized_hwnd, "官方启动器"):
                return None
            log(f"检测到官方启动器已最小化/隐藏 (HWND={hex(minimized_hwnd)})，尝试还原窗口...")
            restore_window(minimized_hwnd)
            time.sleep(1.5)
            launcher_hwnd = find_launcher_window(require_visible=True)

    if not launcher_hwnd:
        launcher_opt = opts.get("LauncherPath", {})
        raw_path = launcher_opt.get("launcher_exe", "") if isinstance(launcher_opt, dict) else str(launcher_opt or "")
        exe = resolve_exe_path(raw_path, "launcher")
        if not exe or not exe.is_file():
            error_ui(f"未找到官方启动器（SilverPalaceLauncher*.exe），已配置路径: {raw_path or '(空)'}")
            return None
        log(f"正在拉起或唤出官方启动器: {exe}")
        try:
            spawn_detached(exe)
        except Exception as e:
            error_ui(f"拉起官方启动器失败（如取消了 UAC 提权请重新运行）: {e}")
            return None
        deadline = time.time() + LAUNCHER_TIMEOUT_SEC
        while time.time() < deadline:
            launcher_hwnd = find_launcher_window(require_visible=True)
            if launcher_hwnd:
                break
            time.sleep(1.0)
        if not launcher_hwnd:
            error_ui("等待官方启动器可见窗口超时")
            return None
        log(f"官方启动器已出现 (HWND={hex(launcher_hwnd)})，等待界面稳定 {LAUNCHER_SETTLE_SEC:.0f}s...")
        time.sleep(LAUNCHER_SETTLE_SEC)
    else:
        log(f"检测到官方启动器已运行 (HWND={hex(launcher_hwnd)})")

    if not click_start_in_launcher(launcher_hwnd, resource_dir):
        log("点击启动器「开始游戏」失败")
        return None
    existing_game = find_game_window()
    if existing_game:
        log(f"检测到游戏主窗口已就绪 HWND={hex(existing_game)}，等待渲染初始化 {GAME_SETTLE_SEC:.0f}s...")
        time.sleep(GAME_SETTLE_SEC)
        return existing_game
    return wait_for_game_window(GAME_TIMEOUT_SEC)


def build_enter_world_override(auto_monthly_card: bool = True, timeout_ms: int = 240000) -> dict[str, Any]:
    """Build SP_StartGame override handling hot-update restarts, patch downloads, and manual login waits."""
    return {
        "SP_StartGame": {
            "timeout": timeout_ms,
            "next": [
                "SP_InMainWorld_Check",
                "SP_InEscMenu_Check",
                "SP_StartGame_HotUpdateRestart",
                "[JumpBack]SP_StartGame_WaitManualLogin",
                "[JumpBack]SP_StartGame_WaitDownloading",
                "[JumpBack]SP_StartGame_ClickMonthlyCard",
                "[JumpBack]SP_StartGame_DismissOverlay",
                "[JumpBack]SP_StartGame_ClickToStart",
                "[JumpBack]SP_StartGame_TitleIdleWake",
                "[JumpBack]SP_StartGame_WaitLoading",
            ],
        },
        "SP_StartGame_HotUpdateRestart": {
            "recognition": "OCR",
            "roi": [340, 220, 600, 300],
            "expected": "重新启动游戏|更新已完成",
            "action": "DoNothing",
            "next": ["SP_StartGame_HotUpdateConfirm"],
        },
        "SP_StartGame_HotUpdateConfirm": {
            "recognition": "OCR",
            "roi": [460, 400, 360, 150],
            "expected": "确认|确定",
            "action": "Click",
            "post_delay": 2500,
        },
        "SP_StartGame_WaitManualLogin": {
            "recognition": "OCR",
            "roi": [200, 120, 750, 520],
            "expected": "扫码登录|手机号登录|一键登录|验证码|账号登录",
            "action": "DoNothing",
            "post_delay": 5000,
            "focus": {
                "Node.Recognition.Succeeded": "检测到登录/验证界面，等待手动登录完成后自动继续...",
            },
        },
        "SP_StartGame_WaitDownloading": {
            "recognition": "OCR",
            "roi": [200, 480, 750, 220],
            "expected": "正在下载|资源下载|解压中|校验资源|更新资源",
            "action": "DoNothing",
            "post_delay": 5000,
            "focus": {
                "Node.Recognition.Succeeded": "检测到客户端正在下载/解压资源，耐心等待完成...",
            },
        },
        "SP_StartGame_ClickMonthlyCard": {
            "enabled": auto_monthly_card,
        },
    }


def enter_main_world(
    game_hwnd: int,
    resource_dir: Path,
    opts: dict[str, Any],
    auto_monthly_card: bool = True,
) -> bool:
    for attempt in range(3):
        if not check_privilege_for_window(game_hwnd, "《白银之城》游戏客户端"):
            return False
        cw, ch = get_client_size(game_hwnd)
        if cw > 0 and ch > 0:
            ratio = cw / ch
            if abs(ratio - 16.0 / 9.0) > 0.05:
                log(
                    f"检测到游戏窗口分辨率为 {cw}x{ch}（非 16:9，宽高比 {ratio:.2f}）；"
                    "已启用宽容 ROI 适配，如遇到点位偏差建议在游戏设置中切换为 16:9 窗口模式。"
                )
        log(f"正在处理登录标题页 / 着色器编译并进入大世界 (attempt {attempt + 1})...")
        restore_window(game_hwnd)
        time.sleep(0.8)

        # Use Seize (foreground real input) so UE5 modals such as 「更新已完成，请重新启动游戏」
        # never ignore PostMessage clicks.
        ctrl = Win32Controller(
            hWnd=game_hwnd,
            screencap_method=MaaWin32ScreencapMethodEnum.FramePool,
            mouse_method=MaaWin32InputMethodEnum.Seize,
            keyboard_method=MaaWin32InputMethodEnum.Seize,
        )
        if not ctrl.post_connection().wait().succeeded:
            log("连接游戏主窗口失败")
            return False

        res = Resource()
        if not res.post_bundle(resource_dir).wait().succeeded:
            log(f"加载资源包失败: {resource_dir}")
            return False

        tasker = Tasker()
        tasker.bind(res, ctrl)
        if not tasker.inited:
            log("Tasker 初始化失败")
            return False

        override = build_enter_world_override(auto_monthly_card=auto_monthly_card)
        job = tasker.post_task("SP_StartGame", override).wait()
        detail = job.get()
        if detail and any(n.name == "SP_StartGame_HotUpdateConfirm" and n.completed for n in detail.nodes):
            old_pid = get_window_pid(game_hwnd)
            log(f"检测到热更重启提示并已点击「确认」，等待旧进程 (PID={old_pid}) 退出...")

            # Ensure the confirm click actually dismissed the old client (retry foreground click if still alive)
            for retry in range(3):
                exit_deadline = time.time() + 6.0
                while time.time() < exit_deadline:
                    if not is_pid_alive(old_pid):
                        break
                    time.sleep(0.8)
                if not is_pid_alive(old_pid):
                    break
                if retry < 2:
                    gw, gh = get_client_size(game_hwnd)
                    cx = (round(720 * gw / gh) // 2) if gw > 0 and gh > 0 else 640
                    log(f"旧进程 (PID={old_pid}) 尚未退出，前台补点「确认」按钮 ({cx}, 476) (retry {retry + 1})...")
                    restore_window(game_hwnd)
                    time.sleep(0.3)
                    ctrl.post_click(cx, 476).wait()

            # Wait briefly (12s) in case the client auto-restarts on its own
            log("旧客户端已退出，等待 12 秒观察是否自动重启...")
            new_hwnd = wait_for_game_window(12, exclude_pid=old_pid)
            if not new_hwnd:
                log("客户端未自动重启，正在重新拉起游戏...")
                new_hwnd = launch_game_window(opts, resource_dir)
            if not new_hwnd:
                log("热更重启后未能重新拉起游戏窗口")
                return False
            game_hwnd = new_hwnd
            continue

        if job.succeeded:
            log("已成功进入游戏大世界 / 主菜单，交由 MXU 执行日常任务！")
            return True

        if attempt < 2 and get_client_size(game_hwnd) == (0, 0):
            log("检测到游戏窗口句柄已失效或重建，尝试重新等待游戏窗口...")
            refreshed_hwnd = wait_for_game_window(15)
            if refreshed_hwnd:
                game_hwnd = refreshed_hwnd
                continue

        log("等待进入大世界超时（如停留在账号登录或验证码页请手动完成）")
        return False
    return False


def main() -> int:
    cwd = Path.cwd()
    resource_dir = cwd / "resource"
    if not resource_dir.exists():
        resource_dir = cwd / "assets" / "resource"

    Toolkit.init_option(cwd)

    opts = parse_options(sys.argv)
    log(f"收到启动选项: {json.dumps(opts, ensure_ascii=False)}")

    admin = is_admin()
    monitor_ok = has_active_monitor()
    log(f"环境自检: is_admin={admin}, active_monitor={monitor_ok}")
    if not admin:
        warn_ui(
            "当前未以管理员身份运行 MaaSP.exe！若《白银之城》启动器或游戏运行在管理员权限下，"
            "Windows UIPI 会拦截全部鼠标/键盘操作；建议右键 MaaSP.exe →「以管理员身份运行」。"
        )
    if not monitor_ok:
        warn_ui("未检测到活跃显示器（可能处于息屏或无头状态），启动器/游戏画面可能无法正常截取。")

    auto_monthly = str(opts.get("AutoMonthlyCard", "Yes")).lower() in ("yes", "y", "true", "1")
    game_hwnd = find_game_window()
    if not game_hwnd:
        restored = restore_minimized_game_window()
        if restored == -1:
            return 1
        game_hwnd = restored

    if not game_hwnd:
        game_hwnd = launch_game_window(opts, resource_dir)
        if not game_hwnd:
            log("等待游戏窗口启动超时")
            return 1
    else:
        log(f"检测到《白银之城》已在运行 (HWND={hex(game_hwnd)})")
        if not check_privilege_for_window(game_hwnd, "《白银之城》游戏客户端"):
            return 1

    return 0 if enter_main_world(game_hwnd, resource_dir, opts, auto_monthly) else 1


if __name__ == "__main__":
    sys.exit(main())
