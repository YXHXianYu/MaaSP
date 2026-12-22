"""Registered MaaFramework CustomAction orchestrating Coffee Workshop idle-schedule overflow clearing."""

from __future__ import annotations

import json
from typing import Any

from log_utils import emit_ui_notice, get_logger
from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction
from stamina.session import GameSession
from win32_utils import find_game_windows, is_uipi_blocked

from coffee.config import PEAK_UNIT_COST
from coffee.engine import CoffeeVisionEngine, run_coffee_round
from coffee.navigation import (
    close_coffee_menu,
    enter_coffee_workshop_from_trends,
    open_city_trends_and_read_idle,
    select_coffee_mode_and_start,
)
from coffee.settlement import (
    handle_coffee_settlement,
    parse_idle_balance,
    should_start_another_round,
)

logger = get_logger("Coffee")

_CONFIG_NODES: tuple[str, ...] = (
    "SP_Coffee_CfgMode",
    "SP_Coffee_CfgTargetRemain",
)


def merge_coffee_params(context: Context, raw_custom_action_param: str | None) -> dict[str, Any]:
    """Merge composable attach config nodes with explicit custom_action_param overrides."""
    params: dict[str, Any] = {}
    for cfg_node in _CONFIG_NODES:
        try:
            node_data = context.get_node_data(cfg_node)
            if isinstance(node_data, dict):
                attach = node_data.get("attach")
                if isinstance(attach, dict):
                    params.update(attach)
        except Exception:
            pass

    try:
        direct = json.loads(raw_custom_action_param) if raw_custom_action_param else {}
        if isinstance(direct, dict):
            params.update(direct)
    except Exception:
        pass
    return params


@AgentServer.custom_action("SP_CoffeeIdleClear")
class SPCoffeeIdleClear(CustomAction):
    """Clear overflowing idle schedule (空闲行程) via Coffee Workshop until remaining <= target_remain."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> CustomAction.RunResult:
        for game_hwnd in find_game_windows(require_visible=True):
            if is_uipi_blocked(game_hwnd):
                msg = (
                    "⚠️ 权限不足（Windows UIPI 拦截）：当前 MaaSP.exe 未以管理员身份运行，"
                    "无法向高权限《白银之城》游戏窗口发送任何操作，已自动终止任务。"
                    "请右键 MaaSP.exe →「以管理员身份运行」后重试！"
                )
                logger.error(msg)
                emit_ui_notice(context, msg)
                return CustomAction.RunResult(success=False)

        params = merge_coffee_params(context, argv.custom_action_param)
        mode = str(params.get("mode", "auto_peak")).strip()
        target_remain = max(0, min(298, int(params.get("target_remain", 240))))
        max_runs = max(1, int(params.get("max_runs", 12)))
        allow_claim = bool(params.get("allow_claim", True))
        logger.info(
            "Start SP_CoffeeIdleClear: mode=%s, target_remain=%d, max_runs=%d, allow_claim=%s",
            mode,
            target_remain,
            max_runs,
            allow_claim,
        )

        session = GameSession(context)
        engine = CoffeeVisionEngine()
        try:
            idle_info = open_city_trends_and_read_idle(session)
            if session.stopping:
                return CustomAction.RunResult(success=False)

            if idle_info is None:
                logger.warning("Could not read idle schedule on 城中动向; exiting cleanly to Main World.")
                session.ensure_main_world()
                return CustomAction.RunResult(success=True)

            cur_idle, cap_idle = idle_info
            logger.info("Idle schedule detected on 城中动向: %d/%d (target_remain <= %d)", cur_idle, cap_idle, target_remain)

            if not should_start_another_round(cur_idle, target_remain, PEAK_UNIT_COST):
                logger.info(
                    "Idle schedule (%d/%d) already <= target_remain (%d) or below min cost -> fast skip!",
                    cur_idle,
                    cap_idle,
                    target_remain,
                )
                session.ensure_main_world()
                return CustomAction.RunResult(success=True)

            if not enter_coffee_workshop_from_trends(session):
                logger.error("Failed to navigate to Coffee Workshop menu.")
                session.ensure_main_world()
                return CustomAction.RunResult(success=False)

            runs_done = 0
            spent_total = 0
            consecutive_failures = 0

            while runs_done < max_runs and not session.stopping:
                # Re-read live idle balance on Coffee Workshop menu
                menu_items = session.ocr()
                bal_info = parse_idle_balance(menu_items)
                if bal_info is not None:
                    cur_idle = bal_info[0]

                if not should_start_another_round(cur_idle, target_remain, PEAK_UNIT_COST):
                    logger.info(
                        "Idle schedule (%d/300) <= target_remain (%d); Coffee Workshop overflow cleared!",
                        cur_idle,
                        target_remain,
                    )
                    break

                start_status, unit_cost, menu_idle = select_coffee_mode_and_start(session, engine, mode=mode)
                if menu_idle is not None:
                    cur_idle = menu_idle
                if start_status == "locked":
                    logger.info("Selected Coffee Workshop mode is locked; skipping safely.")
                    break
                if start_status == "failed":
                    logger.error("Failed to start Coffee Workshop round from menu.")
                    session.ensure_main_world()
                    return CustomAction.RunResult(success=False)

                # If Daily stage cost > cur_idle, we cannot claim it even if we clear it
                if cur_idle < unit_cost and allow_claim:
                    logger.info("Idle schedule (%d) < stage cost (%d); exiting safely.", cur_idle, unit_cost)
                    break

                logger.info(
                    "=== Coffee Run #%d (%s) | cur_idle=%d/300, target<=%d, unit_cost=%d ===",
                    runs_done + 1,
                    start_status,
                    cur_idle,
                    target_remain,
                    unit_cost,
                )
                round_result = run_coffee_round(session, engine)
                if round_result == "aborted":
                    session.ensure_main_world()
                    return CustomAction.RunResult(success=False)

                settle_status, spent, new_idle = handle_coffee_settlement(
                    session,
                    target_remain=target_remain,
                    cur_idle_est=cur_idle,
                    allow_claim=(allow_claim and round_result == "completed"),
                )
                cur_idle = new_idle
                spent_total += spent
                runs_done += 1

                if settle_status == "aborted":
                    session.ensure_main_world()
                    return CustomAction.RunResult(success=False)
                if settle_status == "failed" or round_result == "failed":
                    consecutive_failures += 1
                    if consecutive_failures >= 2:
                        logger.error("Two consecutive Coffee Workshop failures; stopping cleanly.")
                        session.ensure_main_world()
                        return CustomAction.RunResult(success=False)
                    continue

                consecutive_failures = 0
                if spent == 0 and allow_claim and start_status == "started_peak":
                    # Avoid infinite loop if Peak Business couldn't claim despite completing
                    logger.warning("Peak Business round spent 0 idle schedule; stopping to prevent loop.")
                    break

            logger.info(
                "Finished SP_CoffeeIdleClear: runs=%d, spent_total=%d, final_idle=%d/300 (target<=%d)",
                runs_done,
                spent_total,
                cur_idle,
                target_remain,
            )
            close_coffee_menu(session)
            session.ensure_main_world()
            return CustomAction.RunResult(success=True)
        finally:
            session.release_all_inputs()
