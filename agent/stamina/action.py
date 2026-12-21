"""Registered MaaFramework CustomAction orchestrating end-to-end stamina clearing."""

from __future__ import annotations

import json
from typing import Any

from log_utils import emit_ui_notice, get_logger
from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction
from win32_utils import find_game_windows, is_uipi_blocked

from stamina.catalog import (
    AUTO_PRIORITY_ORDER,
    TRAINING_CATEGORIES,
    TRAINING_DUNGEONS,
    TrainingDungeon,
)
from stamina.combat import (
    claim_reward_modal,
    handle_settlement_continue_or_exit,
    run_combat_until_finished,
    track_and_open_reward_beacon,
)
from stamina.navigation import (
    approach_and_open_hourglass,
    open_training_category,
    select_highest_unlocked_difficulty_and_enter,
    try_teleport_to_dungeon,
)
from stamina.session import GameSession

logger = get_logger("Stamina")

_CONFIG_NODES: tuple[str, ...] = (
    "SP_Stamina_CfgCategory",
    "SP_Stamina_CfgTarget",
    "SP_Stamina_CfgBudget",
    "SP_Stamina_CfgDouble",
    "SP_Stamina_CfgAutoCombat",
    "SP_Stamina_CfgFlashDefense",
)


def merge_action_params(context: Context, raw_custom_action_param: str | None) -> dict[str, Any]:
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
        direct_params = json.loads(raw_custom_action_param) if raw_custom_action_param else {}
        if isinstance(direct_params, dict):
            # Explicit custom_action_param overrides config node defaults (e.g. dev_runner)
            params.update(direct_params)
    except Exception:
        pass
    return params


def build_ordered_dungeon_keys(
    category: str,
    target: str,
    fallback_unlocked: bool,
) -> tuple[str, list[str]]:
    """Resolve effective category and ordered dungeon keys to attempt."""
    if target in TRAINING_DUNGEONS:
        eff_cat = TRAINING_DUNGEONS[target].category
    else:
        eff_cat = category if category in TRAINING_CATEGORIES else "daily_prep"

    cat_keys = [k for k, d in TRAINING_DUNGEONS.items() if d.category == eff_cat]
    if target in TRAINING_DUNGEONS:
        ordered = [target]
        if fallback_unlocked:
            ordered.extend(k for k in cat_keys if k != target)
    elif eff_cat == "daily_prep":
        ordered = list(AUTO_PRIORITY_ORDER)
    else:
        ordered = list(cat_keys)
    return eff_cat, ordered


@AgentServer.custom_action("SP_StaminaDailyPrep")
class SPStaminaDailyPrep(CustomAction):
    """End-to-end 30-stamina Training clearing action for MaaSP."""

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

        params = merge_action_params(context, argv.custom_action_param)
        target = str(params.get("target", "auto")).strip()
        raw_cat = str(params.get("category", "daily_prep")).strip()
        max_stamina = int(params.get("max_stamina", 240))
        prefer_double = bool(params.get("prefer_double", True))
        auto_combat = bool(params.get("auto_combat", True))
        auto_parry = bool(params.get("auto_parry", True))
        auto_dodge = bool(params.get("auto_dodge", True))
        fallback_unlocked = bool(params.get("fallback_unlocked", target == "auto"))
        max_runs = int(params.get("max_runs", 10))

        category, ordered_keys = build_ordered_dungeon_keys(raw_cat, target, fallback_unlocked)
        logger.info(
            "Start SP_StaminaDailyPrep: category=%s, target=%s, max_stamina=%d, "
            "prefer_double=%s, auto_combat=%s, auto_parry=%s, auto_dodge=%s, fallback=%s",
            category,
            target,
            max_stamina,
            prefer_double,
            auto_combat,
            auto_parry,
            auto_dodge,
            fallback_unlocked,
        )

        session = GameSession(context)
        try:
            stamina_info = open_training_category(session, category)
            if session.stopping:
                return CustomAction.RunResult(success=False)

            if stamina_info is None:
                logger.warning("Could not parse stamina on 历练 page; exiting cleanly to Main World.")
                session.ensure_main_world()
                return CustomAction.RunResult(success=True)

            cur_stamina, cap_stamina = stamina_info
            logger.info("Natural stamina detected: %d/%d", cur_stamina, cap_stamina)

            if cur_stamina < 30:
                logger.info("Stamina (%d) < 30; skipping stamina clearing safely.", cur_stamina)
                session.ensure_main_world()
                return CustomAction.RunResult(success=True)

            budget = min(cur_stamina, max_stamina)
            if budget < 30:
                logger.info("Configured stamina budget (%d) < 30; skipping safely.", budget)
                session.ensure_main_world()
                return CustomAction.RunResult(success=True)

            teleported_dungeon: TrainingDungeon | None = None
            for key in ordered_keys:
                if session.stopping:
                    return CustomAction.RunResult(success=False)
                dungeon = TRAINING_DUNGEONS[key]
                status = try_teleport_to_dungeon(session, dungeon)
                if status == "teleported":
                    teleported_dungeon = dungeon
                    break
                if status == "aborted":
                    session.ensure_main_world()
                    return CustomAction.RunResult(success=True)

            if teleported_dungeon is None:
                logger.info("No requested dungeon in %s has an unlocked waypoint (快速移动). Skipping safely.", category)
                session.ensure_main_world()
                return CustomAction.RunResult(success=True)

            logger.info("Landed at %s! Approaching hourglass...", teleported_dungeon.name)
            approach_state = approach_and_open_hourglass(session, teleported_dungeon.name)
            resume_claim_first = False
            if approach_state == "unclaimed_reward":
                resume_claim_first = True
            elif approach_state == "opened":
                entered, verified_stamina = select_highest_unlocked_difficulty_and_enter(
                    session, teleported_dungeon.name
                )
                if verified_stamina is not None:
                    cur_stamina = verified_stamina
                    budget = min(budget, cur_stamina)
                if not entered:
                    session.ensure_main_world()
                    return CustomAction.RunResult(success=(cur_stamina < 30))
            else:
                session.ensure_main_world()
                return CustomAction.RunResult(success=False)

            spent_total = 0
            runs_done = 0
            while runs_done < max_runs and not session.stopping:
                remaining = min(budget - spent_total, cur_stamina)
                if remaining < 30:
                    break

                logger.info(
                    "=== Run #%d (%s) | spent=%d, cur_stamina≈%d, remaining_budget=%d ===",
                    runs_done + 1,
                    teleported_dungeon.name,
                    spent_total,
                    cur_stamina,
                    remaining,
                )

                if resume_claim_first:
                    logger.info("Resuming directly at unclaimed reward beacon...")
                    resume_claim_first = False
                elif not run_combat_until_finished(
                    session,
                    auto_combat=auto_combat,
                    auto_parry=auto_parry,
                    auto_dodge=auto_dodge,
                ):
                    logger.warning("Combat did not finish cleanly; returning to Main World.")
                    session.ensure_main_world()
                    return CustomAction.RunResult(success=False)

                if not track_and_open_reward_beacon(session):
                    logger.warning(
                        "Beacon tracking timed out; attempting 1 teleport-reset recovery to re-approach unclaimed reward..."
                    )
                    open_training_category(session, teleported_dungeon.category)
                    if try_teleport_to_dungeon(session, teleported_dungeon) == "teleported":
                        if not track_and_open_reward_beacon(session, max_steps=35):
                            logger.error("Failed to open reward beacon even after teleport recovery.")
                            session.ensure_main_world()
                            return CustomAction.RunResult(success=False)
                    else:
                        logger.error("Failed to re-teleport for reward beacon recovery.")
                        session.ensure_main_world()
                        return CustomAction.RunResult(success=False)

                claimed, cost, est_after = claim_reward_modal(
                    session,
                    remaining_budget=remaining,
                    prefer_double=prefer_double,
                )
                if not claimed:
                    logger.info("Reward claim stopped safely; returning to Main World.")
                    session.ensure_main_world()
                    return CustomAction.RunResult(success=True)

                spent_total += cost
                runs_done += 1
                cur_stamina = est_after if est_after is not None else max(0, cur_stamina - cost)

                next_remaining = min(budget - spent_total, cur_stamina)
                want_again = (next_remaining >= 30) and (runs_done < max_runs)
                outcome = handle_settlement_continue_or_exit(session, want_again=want_again)
                if outcome != "again":
                    break

                if any("进入历练" in t for t, _, _ in session.ocr()):
                    entered2, vs2 = select_highest_unlocked_difficulty_and_enter(session, teleported_dungeon.name)
                    if vs2 is not None:
                        cur_stamina = vs2
                    if not entered2:
                        break

            logger.info(
                "Finished SP_StaminaDailyPrep: runs=%d, spent_total=%d, est_left=%d",
                runs_done,
                spent_total,
                cur_stamina,
            )
            session.ensure_main_world()
            return CustomAction.RunResult(success=True)
        finally:
            session.release_all_inputs()
