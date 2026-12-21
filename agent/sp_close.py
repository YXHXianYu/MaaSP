"""MaaSP Graceful Game Close Agent (MaaEnd-style Win32 WM_CLOSE + exit verification).

Closes the Silver Palace PC client reliably instead of only logging out to the title screen.
Supports an optional `close_launcher` flag (configured via interface.json CloseGameCloseLauncher).
"""

from __future__ import annotations

import json
import time
from typing import Any

from log_utils import emit_ui_notice, get_logger
from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction
from win32_utils import (
    find_game_windows,
    find_launcher_windows,
    get_window_pid,
    is_pid_alive,
    is_uipi_blocked,
    post_close,
    taskkill_image,
    taskkill_pid,
)

logger = get_logger("Close")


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
        logger.info("Start SP_CloseGamePC (close_launcher=%s)", close_launcher)

        game_hwnds = find_game_windows()
        if any(is_uipi_blocked(h) for h in game_hwnds):
            msg = (
                "⚠️ 权限不足（Windows UIPI 拦截）：当前 MaaSP.exe 未以管理员身份运行，"
                "无法关闭高权限《白银之城》游戏进程，已终止任务。请右键 MaaSP.exe →「以管理员身份运行」后重试！"
            )
            logger.error(msg)
            emit_ui_notice(context, msg)
            return CustomAction.RunResult(success=False)
        if not game_hwnds:
            logger.info("未检测到运行中的《白银之城》游戏窗口。")
        else:
            pids = sorted({pid for pid in (get_window_pid(h) for h in game_hwnds) if pid > 0})
            for hwnd in game_hwnds:
                logger.info("发送 WM_CLOSE 请求游戏窗口优雅退出 (HWND=%s)...", hex(hwnd))
                post_close(hwnd)

            deadline = time.monotonic() + 10.0
            clicked_confirm = False
            while time.monotonic() < deadline:
                if context.tasker.stopping:
                    return CustomAction.RunResult(success=False)
                if not any(is_pid_alive(p) for p in pids):
                    logger.info("《白银之城》客户端进程已优雅退出。")
                    break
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
                                logger.info("检测到退出确认弹窗「%s」，点击 (%d, %d)...", det.best_result.text, cx, cy)
                                context.tasker.controller.post_click(cx, cy).wait()
                                clicked_confirm = True
                    except Exception:
                        pass
                time.sleep(0.6)

            still_alive = [p for p in pids if is_pid_alive(p)]
            if still_alive:
                logger.warning("游戏进程 %s 未在 10 秒内退出，执行强制清理...", still_alive)
                for p in still_alive:
                    taskkill_pid(p)
                time.sleep(1.0)
                logger.info("游戏客户端进程已关闭。")

        if close_launcher:
            launcher_hwnds = find_launcher_windows()
            if any(is_uipi_blocked(h) for h in launcher_hwnds):
                msg = (
                    "⚠️ 权限不足（Windows UIPI 拦截）：当前 MaaSP.exe 未以管理员身份运行，"
                    "无法关闭高权限官方启动器，已终止任务。请右键 MaaSP.exe →「以管理员身份运行」后重试！"
                )
                logger.error(msg)
                emit_ui_notice(context, msg)
                return CustomAction.RunResult(success=False)
            launcher_pids = sorted({pid for pid in (get_window_pid(h) for h in launcher_hwnds) if pid > 0})
            for hwnd in launcher_hwnds:
                logger.info("发送 WM_CLOSE 关闭官方启动器窗口 (HWND=%s)...", hex(hwnd))
                post_close(hwnd)
            time.sleep(1.5)
            for pid in launcher_pids:
                if is_pid_alive(pid):
                    taskkill_pid(pid)
            for image_name in (
                "SilverPalaceLauncherCN.exe",
                "SilverPalaceLauncherGlobal.exe",
                "SilverPalaceLauncher.exe",
            ):
                taskkill_image(image_name)
            logger.info("已关闭官方启动器。")

        return CustomAction.RunResult(success=True)
