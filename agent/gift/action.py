"""SP_GiftDailySend CustomAction: 3-phase (Scan -> Batch Buy -> Batch Gift) orchestrator."""

from __future__ import annotations

import json
from typing import Any

from log_utils import emit_ui_notice, get_logger
from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction

from gift.config import (
    CHARACTER_FAVORITES_CACHE,
    MAX_GIFTS_PER_CHAR,
    MAX_GIFTS_PER_DAY,
    MAX_PRIORITY_SLOTS,
    CharacterFavorites,
    CharacterGiftPlan,
    GiftTaskConfig,
    build_gift_execution_plan,
)
from gift.session import GiftSession
from gift.vision import GiftIconMatcher

logger = get_logger("Gift")

# Valid gold/purple ratio presets (always sum <= MAX_GIFTS_PER_CHAR)
RATIO_PRESETS: dict[str, tuple[int, int]] = {
    "P3G0": (0, 3),
    "G1P2": (1, 2),
    "G2P1": (2, 1),
    "G3P0": (3, 0),
    "P2G0": (0, 2),
    "P1G0": (0, 1),
    "G1P0": (1, 0),
    "G2P0": (2, 0),
    "G1P1": (1, 1),
}


def parse_ratio_preset(
    ratio_key: str | None,
    *,
    default_gold: int = 0,
    default_purple: int = MAX_GIFTS_PER_CHAR,
) -> tuple[int, int]:
    """Decode a ratio preset key (e.g. 'P3G0', 'G1P2') into `(gold_count, purple_count)`."""
    if not ratio_key:
        return default_gold, default_purple
    if ratio_key in RATIO_PRESETS:
        return RATIO_PRESETS[ratio_key]
    return default_gold, default_purple


def _read_attach(context: Any, node_name: str) -> dict[str, Any]:
    if context is None:
        return {}
    try:
        data = context.get_node_data(node_name)
    except Exception:
        return {}
    if isinstance(data, dict) and isinstance(data.get("attach"), dict):
        return dict(data["attach"])
    return {}


def merge_gift_config(context: Any, custom_action_param: str | None = None) -> GiftTaskConfig:
    """Read global defaults + 1..10 priority slots from SP_Gift_Cfg* nodes and JSON param overrides."""
    global_cfg = _read_attach(context, "SP_Gift_CfgGlobal")
    override: dict[str, Any] = {}
    if custom_action_param:
        try:
            parsed = json.loads(custom_action_param)
            if isinstance(parsed, dict):
                override = parsed
        except Exception:
            pass

    def _g(key: str, default: Any) -> Any:
        if key in override:
            return override[key]
        if key in global_cfg:
            return global_cfg[key]
        return default

    default_gold, default_purple = parse_ratio_preset(
        str(_g("default_ratio", "P3G0")),
        default_gold=int(_g("default_gold", 0)),
        default_purple=int(_g("default_purple", MAX_GIFTS_PER_CHAR)),
    )
    if "default_gold" in override:
        default_gold = int(override["default_gold"])
    if "default_purple" in override:
        default_purple = int(override["default_purple"])

    default_buy_gold = bool(_g("default_auto_buy_gold", False))
    default_buy_purple = bool(_g("default_auto_buy_purple", True))
    min_coin_reserve = max(0, int(_g("min_coin_reserve", 50000)))
    force_dynamic_scan = bool(_g("force_dynamic_scan", False))

    entries: list[CharacterGiftPlan] = []
    if isinstance(override.get("entries"), list):
        for raw in override["entries"]:
            if not isinstance(raw, dict):
                continue
            cname = str(raw.get("character", "")).strip()
            if not cname:
                continue
            g = int(raw.get("gold_count", default_gold))
            p = int(raw.get("purple_count", default_purple))
            bg = bool(raw.get("auto_buy_gold", default_buy_gold))
            bp = bool(raw.get("auto_buy_purple", default_buy_purple))
            entries.append(CharacterGiftPlan(cname, g, p, bg, bp).normalized())
    else:
        for slot_i in range(1, MAX_PRIORITY_SLOTS + 1):
            slot_data = _read_attach(context, f"SP_Gift_CfgSlot{slot_i}")
            if not slot_data:
                continue
            char_sel = str(slot_data.get("character", "")).strip()
            if not char_sel or char_sel.lower() == "none":
                continue
            if char_sel == "__custom__":
                char_sel = str(slot_data.get("custom_name", "")).strip()
                if not char_sel:
                    continue

            mode = str(slot_data.get("mode", "default")).strip().lower()
            if mode == "custom":
                g, p = parse_ratio_preset(
                    str(slot_data.get("ratio", "")),
                    default_gold=default_gold,
                    default_purple=default_purple,
                )
                bg = bool(slot_data.get("auto_buy_gold", default_buy_gold))
                bp = bool(slot_data.get("auto_buy_purple", default_buy_purple))
            else:
                g, p, bg, bp = default_gold, default_purple, default_buy_gold, default_buy_purple

            entries.append(CharacterGiftPlan(char_sel, g, p, bg, bp).normalized())

    return GiftTaskConfig(
        entries=entries,
        min_coin_reserve=min_coin_reserve,
        default_gold=default_gold,
        default_purple=default_purple,
        default_auto_buy_gold=default_buy_gold,
        default_auto_buy_purple=default_buy_purple,
        force_dynamic_scan=force_dynamic_scan,
    )


def resolve_favorites_for_entries(
    entries: list[CharacterGiftPlan],
    session: GiftSession,
    *,
    cache: dict[str, CharacterFavorites] | None = None,
    force_dynamic_scan: bool = False,
) -> dict[str, CharacterFavorites]:
    """Resolve favorite gifts for all target characters (fast built-in cache + dynamic fallback)."""
    fav_cache = CHARACTER_FAVORITES_CACHE if cache is None else cache
    resolved: dict[str, CharacterFavorites] = {}
    for entry in entries:
        cname = entry.character
        if not cname or cname in resolved:
            continue
        if not force_dynamic_scan and cname in fav_cache:
            resolved[cname] = fav_cache[cname]
            continue
        logger.info("角色「%s」未命中内置喜好缓存（或强制动态扫描），进入同谋「送礼指南」动态识别...", cname)
        scanned = session.scan_unknown_character_favorites(cname)
        if scanned is not None:
            resolved[cname] = scanned
        else:
            logger.warning("角色「%s」动态识别喜好失败，将跳过该角色。", cname)
    return resolved


@AgentServer.custom_action("SP_GiftDailySend")
class SPGiftDailySend(CustomAction):
    """Unified 3-phase gift buyer & character gifter (Scan -> Batch Buy -> Batch Gift)."""

    def run(
        self,
        context: Any,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:
        cfg = merge_gift_config(context, getattr(argv, "custom_action_param", None))
        if not cfg.entries:
            logger.info("自动送礼未配置任何目标角色，安全跳过。")
            emit_ui_notice(context, "🎁 自动送礼：未选择任何目标角色，已跳过")
            return CustomAction.RunResult(success=True)

        logger.info(
            "Start SP_GiftDailySend: entries=%s, min_coin_reserve=%d, force_dynamic_scan=%s",
            [(e.character, e.gold_count, e.purple_count, e.auto_buy_gold, e.auto_buy_purple) for e in cfg.entries],
            cfg.min_coin_reserve,
            cfg.force_dynamic_scan,
        )
        emit_ui_notice(context, f"🎁 自动送礼开始：共 {len(cfg.entries)} 位目标角色，开始扫描储备...")

        matcher = GiftIconMatcher()
        session = GiftSession(context, matcher=matcher)

        # ---- Phase 1: Resolve favorites (cached + dynamic fallback) & scan Bag inventory ----
        favorites_map = resolve_favorites_for_entries(
            cfg.entries,
            session,
            force_dynamic_scan=cfg.force_dynamic_scan,
        )
        if session.stopping:
            return CustomAction.RunResult(success=True)

        inventory = session.scan_bag_gift_inventory()
        if session.stopping:
            return CustomAction.RunResult(success=True)

        plan = build_gift_execution_plan(
            cfg.entries,
            favorites_map,
            inventory,
            max_per_char=MAX_GIFTS_PER_CHAR,
            max_per_day=MAX_GIFTS_PER_DAY,
        )
        logger.info(
            "Phase 1 规划完成: 目标送礼总计=%d, 需采购=%s (预计花费 %d 银币)",
            plan.total_gifts,
            plan.shopping_list,
            plan.estimated_cost,
        )

        if not plan.char_plans:
            emit_ui_notice(context, "🎁 自动送礼：当前无可用库存且未开启自动补买，已安全跳过")
            session.ensure_main_world()
            return CustomAction.RunResult(success=True)

        # ---- Phase 2: Unified Batch Purchase in 银河商港 → 礼物 ----
        bought: dict[str, int] = {}
        if plan.shopping_list:
            emit_ui_notice(
                context,
                f"🛒 前往银河商港统一补买 {sum(plan.shopping_list.values())} 份礼物（预计 {plan.estimated_cost} 银币）...",
            )
            bought = session.buy_gifts_in_shop(
                plan.shopping_list,
                min_coin_reserve=cfg.min_coin_reserve,
            )
            if session.stopping:
                return CustomAction.RunResult(success=True)

        # ---- Phase 3: Unified Office Gifting ----
        live_inventory = dict(inventory)
        for k, v in bought.items():
            live_inventory[k] = live_inventory.get(k, 0) + v

        total_gold_sent = 0
        total_purple_sent = 0
        gifted_chars: list[str] = []

        for cplan in plan.char_plans:
            if session.stopping:
                break
            g_sent, p_sent, global_rem = session.gift_character_in_office(
                cplan.character,
                cplan.gold_target,
                cplan.purple_target,
                preferred_gifts=cplan.planned_gifts,
                known_inventory=live_inventory,
            )
            for k, v in cplan.planned_gifts.items():
                if k in live_inventory:
                    live_inventory[k] = max(0, live_inventory[k] - v)
            total_gold_sent += g_sent
            total_purple_sent += p_sent
            if g_sent + p_sent > 0:
                gifted_chars.append(f"{cplan.character}(金{g_sent}紫{p_sent})")
            if global_rem is not None and global_rem <= 0:
                logger.info("全局今日可赠送次数已耗尽 (0)，结束自动送礼。")
                break

        session.ensure_main_world()
        summary = (
            f"🎁 自动送礼完成：共送出 金{total_gold_sent} + 紫{total_purple_sent} 份"
            + (f"（{', '.join(gifted_chars)}）" if gifted_chars else "")
            + (f"，补买 {sum(bought.values())} 份" if bought else "")
        )
        logger.info("%s", summary)
        emit_ui_notice(context, summary)
        return CustomAction.RunResult(success=True)
