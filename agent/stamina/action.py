"""Registered MaaFramework CustomAction orchestrating end-to-end stamina clearing."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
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
_CUSTOM_TARGETS_NODE = "SP_Stamina_CfgCustomTargets"


@dataclass
class _DungeonRunOutcome:
    status: str  # "completed" | "stopped_safely" | "failed"
    spent: int
    runs: int
    cur_stamina: int
    budget_cap: int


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
        custom_node = context.get_node_data(_CUSTOM_TARGETS_NODE)
        if isinstance(custom_node, dict):
            attach = custom_node.get("attach")
            if isinstance(attach, dict):
                params["custom_targets"] = [k for k, v in attach.items() if bool(v) and k in TRAINING_DUNGEONS]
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


def _canonical_category_keys(category: str) -> list[str]:
    if category == "daily_prep":
        return list(AUTO_PRIORITY_ORDER)
    return [k for k, d in TRAINING_DUNGEONS.items() if d.category == category]


def rotate_targets_by_day(targets: list[str], day_ordinal: int | None = None) -> list[str]:
    """Deterministically rotate targets by calendar day so uneven remainders balance across days."""
    if len(targets) <= 1:
        return list(targets)
    ordinal = date.today().toordinal() if day_ordinal is None else day_ordinal
    shift = ordinal % len(targets)
    return targets[shift:] + targets[:shift]


def allocate_stamina_evenly(
    budget: int,
    targets: list[str],
    unit: int = 30,
) -> list[tuple[str, int]]:
    """Distribute `budget` (in `unit`-stamina blocks) evenly across `targets`.

    When `budget // unit` is not divisible by `len(targets)`, the earliest targets
    in the list receive one extra unit. Targets with 0 quota are omitted.
    """
    if unit <= 0 or budget < unit or not targets:
        return []
    total_units = budget // unit
    count = len(targets)
    base, rem = divmod(total_units, count)
    plan: list[tuple[str, int]] = []
    for idx, key in enumerate(targets):
        quota = (base + (1 if idx < rem else 0)) * unit
        if quota > 0:
            plan.append((key, quota))
    return plan


def resolve_dungeon_plan(
    category: str,
    target: str,
    mode: str | None = None,
    fallback_unlocked: bool = False,
    custom_targets: list[str] | None = None,
    *,
    rotate_daily: bool = True,
    day_ordinal: int | None = None,
) -> tuple[str, list[str], str]:
    """Resolve effective category, ordered dungeon keys, and allocation mode ('even' | 'single')."""
    if target in TRAINING_DUNGEONS:
        eff_cat = TRAINING_DUNGEONS[target].category
    else:
        eff_cat = category if category in TRAINING_CATEGORIES else "daily_prep"

    cat_keys = _canonical_category_keys(eff_cat)

    if target in TRAINING_DUNGEONS:
        eff_mode = "single"
        ordered = [target]
        if fallback_unlocked:
            ordered.extend(k for k in cat_keys if k != target)
        return eff_cat, ordered, eff_mode

    if mode in ("even", "single"):
        eff_mode = mode
    elif target in ("even_all", "even_custom"):
        eff_mode = "even"
    else:
        eff_mode = "single"

    if target == "even_custom":
        selected_set = set(custom_targets or [])
        ordered = [k for k in cat_keys if k in selected_set]
        if not ordered:
            ordered = list(cat_keys)
    else:
        ordered = list(cat_keys)

    if eff_mode == "even" and rotate_daily:
        ordered = rotate_targets_by_day(ordered, day_ordinal=day_ordinal)

    return eff_cat, ordered, eff_mode


def build_ordered_dungeon_keys(
    category: str,
    target: str,
    fallback_unlocked: bool,
) -> tuple[str, list[str]]:
    """Backward-compatible wrapper returning (effective_category, ordered_dungeon_keys)."""
    eff_cat, ordered, _ = resolve_dungeon_plan(
        category,
        target,
        mode="single",
        fallback_unlocked=fallback_unlocked,
        rotate_daily=False,
    )
    return eff_cat, ordered


def _farm_dungeon_quota(
    session: GameSession,
    dungeon: TrainingDungeon,
    quota: int,
    cur_stamina: int,
    budget_cap: int,
    spent_total: int,
    runs_done: int,
    max_runs: int,
    *,
    prefer_double: bool,
    auto_combat: bool,
    auto_parry: bool,
    auto_dodge: bool,
) -> _DungeonRunOutcome:
    """Approach hourglass, enter dungeon, and farm up to `quota` stamina for one dungeon."""
    logger.info("Landed at %s (quota=%d)! Approaching hourglass...", dungeon.name, quota)
    approach_state = approach_and_open_hourglass(session, dungeon.name)
    resume_claim_first = False
    if approach_state == "unclaimed_reward":
        resume_claim_first = True
    elif approach_state == "opened":
        entered, verified_stamina = select_highest_unlocked_difficulty_and_enter(session, dungeon.name)
        if verified_stamina is not None:
            cur_stamina = verified_stamina
            budget_cap = min(budget_cap, spent_total + cur_stamina)
        if not entered:
            status = "stopped_safely" if cur_stamina < 30 else "failed"
            return _DungeonRunOutcome(status, 0, 0, cur_stamina, budget_cap)
    else:
        return _DungeonRunOutcome("failed", 0, 0, cur_stamina, budget_cap)

    local_spent = 0
    local_runs = 0
    while (runs_done + local_runs) < max_runs and not session.stopping:
        dungeon_remaining = quota - local_spent
        global_remaining = min(budget_cap - (spent_total + local_spent), cur_stamina)
        remaining = min(dungeon_remaining, global_remaining)
        if remaining < 30:
            break

        logger.info(
            "=== Run #%d (%s) | dungeon=%d/%d, spent_total=%d, cur_stamina≈%d, run_budget=%d ===",
            runs_done + local_runs + 1,
            dungeon.name,
            local_spent,
            quota,
            spent_total + local_spent,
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
            return _DungeonRunOutcome("failed", local_spent, local_runs, cur_stamina, budget_cap)

        if not track_and_open_reward_beacon(session):
            logger.warning(
                "Beacon tracking timed out; attempting 1 teleport-reset recovery to re-approach unclaimed reward..."
            )
            open_training_category(session, dungeon.category)
            if try_teleport_to_dungeon(session, dungeon) == "teleported":
                if not track_and_open_reward_beacon(session, max_steps=35):
                    logger.error("Failed to open reward beacon even after teleport recovery.")
                    return _DungeonRunOutcome("failed", local_spent, local_runs, cur_stamina, budget_cap)
            else:
                logger.error("Failed to re-teleport for reward beacon recovery.")
                return _DungeonRunOutcome("failed", local_spent, local_runs, cur_stamina, budget_cap)

        claimed, cost, est_after = claim_reward_modal(
            session,
            remaining_budget=remaining,
            prefer_double=prefer_double,
        )
        if not claimed:
            logger.info("Reward claim stopped safely; returning to Main World.")
            return _DungeonRunOutcome("stopped_safely", local_spent, local_runs, cur_stamina, budget_cap)

        local_spent += cost
        local_runs += 1
        cur_stamina = est_after if est_after is not None else max(0, cur_stamina - cost)

        next_dungeon_remaining = quota - local_spent
        next_global_remaining = min(budget_cap - (spent_total + local_spent), cur_stamina)
        want_again = (min(next_dungeon_remaining, next_global_remaining) >= 30) and (
            (runs_done + local_runs) < max_runs
        )
        outcome = handle_settlement_continue_or_exit(session, want_again=want_again)
        if outcome != "again":
            break

        if any("进入历练" in t for t, _, _ in session.ocr()):
            entered2, vs2 = select_highest_unlocked_difficulty_and_enter(session, dungeon.name)
            if vs2 is not None:
                cur_stamina = vs2
                budget_cap = min(budget_cap, spent_total + local_spent + cur_stamina)
            if not entered2:
                break

    return _DungeonRunOutcome("completed", local_spent, local_runs, cur_stamina, budget_cap)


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
        target = str(params.get("target", "even_all")).strip()
        raw_cat = str(params.get("category", "daily_prep")).strip()
        raw_mode = params.get("mode")
        mode_arg = str(raw_mode).strip() if raw_mode is not None else None
        raw_custom = params.get("custom_targets")
        custom_targets = [str(k).strip() for k in raw_custom] if isinstance(raw_custom, list) else None
        max_stamina = int(params.get("max_stamina", 240))
        prefer_double = bool(params.get("prefer_double", True))
        auto_combat = bool(params.get("auto_combat", True))
        auto_parry = bool(params.get("auto_parry", True))
        auto_dodge = bool(params.get("auto_dodge", True))
        fallback_unlocked = bool(params.get("fallback_unlocked", target in ("auto", "even_all", "even_custom")))
        max_runs = int(params.get("max_runs", 12))

        category, ordered_keys, eff_mode = resolve_dungeon_plan(
            raw_cat,
            target,
            mode=mode_arg,
            fallback_unlocked=fallback_unlocked,
            custom_targets=custom_targets,
        )
        logger.info(
            "Start SP_StaminaDailyPrep: category=%s, target=%s, mode=%s, queue=%s, max_stamina=%d, "
            "prefer_double=%s, auto_combat=%s, auto_parry=%s, auto_dodge=%s, fallback=%s",
            category,
            target,
            eff_mode,
            ordered_keys,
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

            spent_total = 0
            runs_done = 0
            per_dungeon_spent: dict[str, int] = {}

            if eff_mode == "even":
                remaining_targets = list(ordered_keys)
                unlocked_targets: list[str] = []
                redistributed = False
                on_training_page = True
                any_teleported = False

                while runs_done < max_runs and not session.stopping:
                    remaining_budget = min(budget - spent_total, cur_stamina)
                    if remaining_budget < 30:
                        break

                    if not remaining_targets:
                        if not redistributed and unlocked_targets:
                            logger.info(
                                "Even-split redistributing remaining %d stamina across unlocked targets: %s",
                                remaining_budget,
                                [TRAINING_DUNGEONS[k].name for k in unlocked_targets],
                            )
                            remaining_targets = list(unlocked_targets)
                            redistributed = True
                        else:
                            break

                    if not on_training_page:
                        refreshed = open_training_category(session, category)
                        if session.stopping:
                            return CustomAction.RunResult(success=False)
                        if refreshed is None:
                            logger.warning("Could not reopen 历练 page for next even-split target; stopping cleanly.")
                            break
                        cur_stamina = refreshed[0]
                        budget = min(budget, spent_total + cur_stamina)
                        remaining_budget = min(budget - spent_total, cur_stamina)
                        if remaining_budget < 30:
                            break
                        on_training_page = True

                    plan = allocate_stamina_evenly(remaining_budget, remaining_targets, unit=30)
                    if not plan:
                        break

                    key, quota = plan[0]
                    remaining_targets.pop(0)
                    dungeon = TRAINING_DUNGEONS[key]

                    logger.info(
                        "Even-split schedule: next=%s quota=%d (plan=%s)",
                        dungeon.name,
                        quota,
                        [(TRAINING_DUNGEONS[k].name, q) for k, q in plan],
                    )
                    status = try_teleport_to_dungeon(session, dungeon)
                    if status == "aborted":
                        session.ensure_main_world()
                        return CustomAction.RunResult(success=True)
                    if status != "teleported":
                        logger.info(
                            "Even-split skipping %s (status=%s); reallocating its share to remaining targets.",
                            dungeon.name,
                            status,
                        )
                        if status == "not_found" or dungeon.needs_scroll:
                            on_training_page = False
                        continue

                    any_teleported = True
                    on_training_page = False
                    res = _farm_dungeon_quota(
                        session,
                        dungeon,
                        quota=quota,
                        cur_stamina=cur_stamina,
                        budget_cap=budget,
                        spent_total=spent_total,
                        runs_done=runs_done,
                        max_runs=max_runs,
                        prefer_double=prefer_double,
                        auto_combat=auto_combat,
                        auto_parry=auto_parry,
                        auto_dodge=auto_dodge,
                    )
                    spent_total += res.spent
                    runs_done += res.runs
                    cur_stamina = res.cur_stamina
                    budget = res.budget_cap
                    if res.spent > 0:
                        per_dungeon_spent[dungeon.name] = per_dungeon_spent.get(dungeon.name, 0) + res.spent
                        if key not in unlocked_targets:
                            unlocked_targets.append(key)
                    if res.status == "failed":
                        session.ensure_main_world()
                        return CustomAction.RunResult(success=False)
                    if res.status == "stopped_safely":
                        break

                if not any_teleported:
                    logger.info(
                        "No requested dungeon in %s has an unlocked waypoint (快速移动). Skipping safely.",
                        category,
                    )
            else:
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
                    logger.info(
                        "No requested dungeon in %s has an unlocked waypoint (快速移动). Skipping safely.",
                        category,
                    )
                    session.ensure_main_world()
                    return CustomAction.RunResult(success=True)

                res = _farm_dungeon_quota(
                    session,
                    teleported_dungeon,
                    quota=budget,
                    cur_stamina=cur_stamina,
                    budget_cap=budget,
                    spent_total=0,
                    runs_done=0,
                    max_runs=max_runs,
                    prefer_double=prefer_double,
                    auto_combat=auto_combat,
                    auto_parry=auto_parry,
                    auto_dodge=auto_dodge,
                )
                spent_total = res.spent
                runs_done = res.runs
                cur_stamina = res.cur_stamina
                if res.spent > 0:
                    per_dungeon_spent[teleported_dungeon.name] = res.spent
                if res.status == "failed":
                    session.ensure_main_world()
                    return CustomAction.RunResult(success=False)

            logger.info(
                "Finished SP_StaminaDailyPrep: mode=%s, runs=%d, spent_total=%d, breakdown=%s, est_left=%d",
                eff_mode,
                runs_done,
                spent_total,
                per_dungeon_spent,
                cur_stamina,
            )
            session.ensure_main_world()
            return CustomAction.RunResult(success=True)
        finally:
            session.release_all_inputs()
