"""Unit tests for MaaSP Gift catalog, 3-phase planner, vision matcher, and cache/fallback paths."""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
from gift.action import (
    SPGiftDailySend,
    merge_gift_config,
    parse_ratio_preset,
    resolve_favorites_for_entries,
)
from gift.config import (
    ALL_CHARACTER_NAMES,
    CHARACTER_FAVORITES_CACHE,
    GIFT_CATALOG,
    GIFT_ITEMS,
    GOLD_GIFT_PRICE,
    MAX_GIFTS_PER_CHAR,
    MAX_GIFTS_PER_DAY,
    PURPLE_GIFT_PRICE,
    CharacterFavorites,
    CharacterGiftPlan,
    build_gift_execution_plan,
)
from gift.vision import (
    GiftIconMatcher,
    detect_favorite_heart,
    parse_modal_exchange_qty,
    parse_office_quotas,
    parse_shop_coin_balance,
    scan_character_guide_favorites,
)

ROOT = Path(__file__).resolve().parent.parent
GIFT_TPL_DIR = ROOT / "assets" / "resource" / "image" / "gift"


def test_gift_catalog_templates_and_character_cache_integrity() -> None:
    assert MAX_GIFTS_PER_CHAR == 3
    assert MAX_GIFTS_PER_DAY == 12
    assert len(GIFT_ITEMS) == 18
    assert sum(1 for g in GIFT_ITEMS if g.tier == "gold" and g.price == GOLD_GIFT_PRICE) == 9
    assert sum(1 for g in GIFT_ITEMS if g.tier == "purple" and g.price == PURPLE_GIFT_PRICE) == 9
    assert len(ALL_CHARACTER_NAMES) == 14

    # All 18 clean-room templates must exist on disk and self-match cleanly
    matcher = GiftIconMatcher(GIFT_TPL_DIR)
    assert matcher.loaded_count == 18
    for item in GIFT_ITEMS:
        tpl_path = GIFT_TPL_DIR / f"{item.key}.png"
        assert tpl_path.is_file(), f"Missing template {tpl_path}"
        img = cv2.imdecode(np.fromfile(str(tpl_path), dtype=np.uint8), cv2.IMREAD_COLOR)
        hit = matcher.match(img, min_combined=0.85, min_cc=0.85)
        assert hit is not None and hit[0] == item.key, f"Self-match failed for {item.key}: {hit}"

    # Every cached character's favorite keys must exist in GIFT_CATALOG with matching tier
    for cname, fav in CHARACTER_FAVORITES_CACHE.items():
        assert fav.name == cname
        assert len(fav.gold) >= 1 and len(fav.purple) >= 1
        for k in fav.gold:
            assert k in GIFT_CATALOG and GIFT_CATALOG[k].tier == "gold"
        for k in fav.purple:
            assert k in GIFT_CATALOG and GIFT_CATALOG[k].tier == "purple"


def test_character_gift_plan_normalization_and_daily_cap_allocation() -> None:
    # Normalization enforces gold + purple <= MAX_GIFTS_PER_CHAR
    norm = CharacterGiftPlan("阿芙", gold_count=2, purple_count=3).normalized()
    assert norm.gold_count == 2 and norm.purple_count == 1
    norm_custom_cap = CharacterGiftPlan("阿芙", gold_count=2, purple_count=3).normalized(max_per_char=4)
    assert norm_custom_cap.gold_count == 2 and norm_custom_cap.purple_count == 2

    # Shared inventory contention + priority + auto-buy concentration + global 12-gift cap
    entries = [
        # Slot 1: 阿芙 wants G1 P2, buy gold=False, buy purple=True (owns 1 silver_creature + 1 rabbit_candy)
        CharacterGiftPlan("阿芙", gold_count=1, purple_count=2, auto_buy_gold=False, auto_buy_purple=True),
        # Duplicate 阿芙 in lower slot must be ignored
        CharacterGiftPlan("阿芙", gold_count=0, purple_count=3, auto_buy_gold=False, auto_buy_purple=True),
        # Slot 2: 馨西亚二世 shares rabbit_candy & robot_cat_plush (stock already consumed by 阿芙 -> must buy 3)
        CharacterGiftPlan("馨西亚二世", gold_count=0, purple_count=3, auto_buy_gold=False, auto_buy_purple=True),
        # Slot 3: 格林 wants G1 (owns 0, buy_gold=False -> skipped!) + P2 (owns 5 magic_cards -> uses stock)
        CharacterGiftPlan("格林", gold_count=1, purple_count=2, auto_buy_gold=False, auto_buy_purple=False),
        # Slot 4: 边沁 wants P3 (buys 3)
        CharacterGiftPlan("边沁", gold_count=0, purple_count=3, auto_buy_gold=False, auto_buy_purple=True),
        # Slot 5: 劳伦 wants P3, but only 12 - (3 + 3 + 2 + 3) = 1 slot left globally!
        CharacterGiftPlan("劳伦", gold_count=0, purple_count=3, auto_buy_gold=False, auto_buy_purple=True),
        # Slot 6: 菲斯 should get 0 because daily cap 12 is already exhausted
        CharacterGiftPlan("菲斯", gold_count=0, purple_count=3, auto_buy_gold=False, auto_buy_purple=True),
    ]
    inventory = {
        "silver_creature": 1,
        "rabbit_candy": 1,
        "magic_cards": 5,
    }
    plan = build_gift_execution_plan(entries, CHARACTER_FAVORITES_CACHE, inventory)
    assert plan.total_gifts == 12
    assert [c.character for c in plan.char_plans] == ["阿芙", "馨西亚二世", "格林", "边沁", "劳伦"]

    # Verify per-character allocations
    by_name = {c.character: c for c in plan.char_plans}
    assert by_name["阿芙"].gold_target == 1 and by_name["阿芙"].purple_target == 2
    assert by_name["阿芙"].buy_gifts == {"rabbit_candy": 1}  # concentrated on 1 purple gift!
    assert by_name["馨西亚二世"].buy_gifts == {"rabbit_candy": 3}
    assert by_name["格林"].gold_target == 0 and by_name["格林"].purple_target == 2
    assert by_name["格林"].buy_gifts == {}
    assert by_name["劳伦"].purple_target == 1
    assert by_name["劳伦"].buy_gifts == {"robot_cat_plush": 1}

    # Unified shopping list aggregates rabbit_candy (1 + 3 = 4), vintage_record (3), robot_cat_plush (1)
    assert plan.shopping_list == {"rabbit_candy": 4, "vintage_record": 3, "robot_cat_plush": 1}
    assert plan.estimated_cost == 8 * PURPLE_GIFT_PRICE


def test_merge_gift_config_global_slots_custom_mode_and_custom_character() -> None:
    assert parse_ratio_preset("G1P2") == (1, 2)
    assert parse_ratio_preset("P3G0") == (0, 3)

    class _FakeContext:
        def get_node_data(self, name: str):
            mapping = {
                "SP_Gift_CfgGlobal": {
                    "attach": {
                        "default_ratio": "P3G0",
                        "default_auto_buy_gold": False,
                        "default_auto_buy_purple": True,
                        "min_coin_reserve": 100000,
                    }
                },
                "SP_Gift_CfgSlot1": {"attach": {"character": "阿芙", "mode": "default"}},
                "SP_Gift_CfgSlot2": {
                    "attach": {
                        "character": "格林",
                        "mode": "custom",
                        "ratio": "G1P2",
                        "auto_buy_gold": True,
                        "auto_buy_purple": False,
                    }
                },
                "SP_Gift_CfgSlot3": {"attach": {"character": "none", "mode": "default"}},
                "SP_Gift_CfgSlot4": {
                    "attach": {
                        "character": "__custom__",
                        "custom_name": "未来新角色",
                        "mode": "default",
                    }
                },
            }
            return mapping.get(name)

    cfg = merge_gift_config(_FakeContext())
    assert cfg.min_coin_reserve == 100000
    assert len(cfg.entries) == 3
    assert cfg.entries[0] == CharacterGiftPlan("阿芙", 0, 3, False, True)
    assert cfg.entries[1] == CharacterGiftPlan("格林", 1, 2, True, False)
    assert cfg.entries[2] == CharacterGiftPlan("未来新角色", 0, 3, False, True)


def test_both_favorite_resolution_paths_cache_and_dynamic_fallback() -> None:
    scan_calls: list[str] = []

    class _FakeSession:
        def scan_unknown_character_favorites(self, char_name: str) -> CharacterFavorites | None:
            scan_calls.append(char_name)
            return CharacterFavorites(char_name, ("eternal_bouquet",), ("lucky_charm",))

    # Path 1 (Cache hit): 阿芙 resolves from built-in cache with ZERO UI scans;
    # Path 2 (Dynamic fallback): unlisted 未来新角色 triggers live guide scan!
    entries = [
        CharacterGiftPlan("阿芙", 0, 3),
        CharacterGiftPlan("未来新角色", 1, 2),
    ]
    resolved = resolve_favorites_for_entries(entries, _FakeSession())
    assert scan_calls == ["未来新角色"]
    assert resolved["阿芙"] == CHARACTER_FAVORITES_CACHE["阿芙"]
    assert resolved["未来新角色"].gold == ("eternal_bouquet",)
    assert resolved["未来新角色"].purple == ("lucky_charm",)

    # Force dynamic scan bypasses cache even for known characters (for testing fallback path live)
    scan_calls.clear()
    resolved_forced = resolve_favorites_for_entries(
        [CharacterGiftPlan("阿芙", 0, 3)],
        _FakeSession(),
        force_dynamic_scan=True,
    )
    assert scan_calls == ["阿芙"]
    assert resolved_forced["阿芙"].gold == ("eternal_bouquet",)


def test_vision_parsers_heart_detection_and_synthetic_guide_scan() -> None:
    # Office quota parser
    ocr_office = [
        ("阿芙今日可接受", [1133, 467, 116, 25], 1.0),
        ("3/3 (+0)", [1154, 489, 96, 33], 0.99),
        ("今日可赠送：12", [1141, 529, 103, 16], 0.98),
    ]
    assert parse_office_quotas(ocr_office) == (3, 12)
    assert parse_office_quotas([("0/3(+0)", [1154, 489, 96, 33], 0.99), ("今日可赠送：0", [1141, 529, 103, 16], 0.99)]) == (0, 0)

    # Shop coin & modal qty parsers
    assert parse_shop_coin_balance([("235,932", [1078, 30, 56, 18], 1.0)], frame_width=1280) == 235932
    assert parse_modal_exchange_qty([("兑换数量：4", [568, 385, 78, 18], 0.98)]) == 4

    # Pink heart ❤️ badge detector
    no_heart = np.full((52, 52, 3), (40, 40, 45), dtype=np.uint8)
    assert detect_favorite_heart(no_heart) is False
    with_heart = no_heart.copy()
    with_heart[4:12, 4:12] = (140, 80, 235)  # vivid pink-red BGR
    assert detect_favorite_heart(with_heart) is True

    # Synthetic 送礼指南 screen verification using real clean-room templates
    matcher = GiftIconMatcher(GIFT_TPL_DIR)
    canvas = np.full((720, 1280, 3), (25, 25, 32), dtype=np.uint8)
    for idx, key in enumerate(("silver_creature", "rabbit_candy", "robot_cat_plush")):
        tpl = cv2.imdecode(np.fromfile(str(GIFT_TPL_DIR / f"{key}.png"), dtype=np.uint8), cv2.IMREAD_COLOR)
        x0 = (163, 223, 283)[idx]
        canvas[214:266, x0 : x0 + 52] = tpl
    gold, purple = scan_character_guide_favorites(canvas, matcher)
    assert gold == ("silver_creature",)
    assert purple == ("rabbit_candy", "robot_cat_plush")


def test_sp_gift_daily_send_three_phase_orchestration(monkeypatch) -> None:
    import gift.action as action_mod

    call_order: list[str] = []

    class _MockSession:
        stopping = False

        def __init__(self, _ctx, matcher=None):
            pass

        def scan_unknown_character_favorites(self, char_name: str):
            call_order.append(f"scan_fav:{char_name}")
            return CharacterFavorites(char_name, ("eternal_bouquet",), ("enamel_watch",))

        def scan_bag_gift_inventory(self):
            call_order.append("phase1_bag")
            return {"rabbit_candy": 1}

        def buy_gifts_in_shop(self, shopping_list, min_coin_reserve=50000):
            call_order.append(f"phase2_buy:{sorted(shopping_list.items())}:reserve={min_coin_reserve}")
            return dict(shopping_list)

        def gift_character_in_office(
            self, char_name, gold_target, purple_target, preferred_gifts=None, known_inventory=None
        ):
            call_order.append(f"phase3_gift:{char_name}:g{gold_target}p{purple_target}")
            return gold_target, purple_target, 6

        def ensure_main_world(self):
            call_order.append("return_world")
            return True

    class _FakeCtx:
        def get_node_data(self, _name):
            return None

        def run_action(self, *_a, **_kw):
            pass

    class _FakeArgv:
        custom_action_param = json.dumps(
            {
                "min_coin_reserve": 50000,
                "entries": [
                    {"character": "阿芙", "gold_count": 0, "purple_count": 3, "auto_buy_gold": False, "auto_buy_purple": True},
                    {"character": "新角色Y", "gold_count": 0, "purple_count": 3, "auto_buy_gold": False, "auto_buy_purple": True},
                ],
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr(action_mod, "GiftSession", _MockSession)
    res = SPGiftDailySend().run(_FakeCtx(), _FakeArgv())
    assert res.success is True
    assert call_order == [
        "scan_fav:新角色Y",
        "phase1_bag",
        "phase2_buy:[('enamel_watch', 3), ('rabbit_candy', 2)]:reserve=50000",
        "phase3_gift:阿芙:g0p3",
        "phase3_gift:新角色Y:g0p3",
        "return_world",
    ]


def test_office_table_bypass_and_quest_occupied_toast(monkeypatch, caplog) -> None:
    import gift.session as session_mod
    from gift.session import VK_ESC, GiftSession

    class _DummyCtrl:
        cached_image = np.zeros((720, 1280, 3), dtype=np.uint8)

    class _DummyTasker:
        controller = _DummyCtrl()
        stopping = False

    class _DummyCtx:
        tasker = _DummyTasker()

    # 1. Table-bypass approach stops immediately once 「对话 / 互动」 prompt appears
    sess = GiftSession(_DummyCtx(), matcher=object())  # type: ignore[arg-type]
    taps: list[tuple[int, int, float]] = []
    prompt_checks = {"n": 0}

    def _fake_prompt(_img=None) -> bool:
        prompt_checks["n"] += 1
        # Initial check + first 3 walk steps see no prompt; 4th walk step lands beside NPC
        return prompt_checks["n"] >= 5

    monkeypatch.setattr(session_mod, "focus_game_window", lambda: True)
    monkeypatch.setattr(session_mod, "send_key_tap", lambda vk, sc, dur: taps.append((vk, sc, dur)))
    monkeypatch.setattr(sess, "_has_office_interact_prompt", _fake_prompt)
    monkeypatch.setattr(sess, "sleep", lambda _sec: True)

    assert sess._approach_office_character("厄什栗") is True
    assert len(taps) == 4

    # 2. Quest-occupied toast logs clear warning and cleanly presses ESC to close 同谋
    keys_pressed: list[int] = []
    clicks: list[tuple[int, int]] = []
    ocr_calls = {"n": 0}

    def _fake_ocr(_img=None, roi=None):
        ocr_calls["n"] += 1
        if ocr_calls["n"] == 1:
            return [("赠礼", [541, 152, 36, 20], 0.99)]
        if ocr_calls["n"] == 2:
            # Popup ROI has no 确认 button
            return []
        # Top-center toast ROI shows quest-occupied notice
        return [("法索已被任务占用，请取消任务追踪后再试", [504, 95, 278, 18], 0.99)]

    monkeypatch.setattr(sess, "open_accomplice_page", lambda: True)
    monkeypatch.setattr(sess, "select_character_in_accomplice", lambda _name: True)
    monkeypatch.setattr(sess, "click", lambda x, y, post_delay=0.6: clicks.append((x, y)))
    monkeypatch.setattr(sess, "grab", lambda: np.zeros((720, 1280, 3), dtype=np.uint8))
    monkeypatch.setattr(sess, "ocr", _fake_ocr)
    monkeypatch.setattr(sess, "press_key", lambda vk, post_delay=0.8: keys_pressed.append(vk))

    with caplog.at_level("WARNING"):
        assert sess._teleport_to_character_in_office("法索") is False
    assert VK_ESC in keys_pressed
    assert any("法索已被任务占用" in rec.message for rec in caplog.records)
