"""Unit tests for stamina parsing, safety red lines, card matching, and catalog integrity."""

from __future__ import annotations

import cv2
import numpy as np
from stamina.action import (
    SPStaminaDailyPrep,
    allocate_stamina_evenly,
    build_ordered_dungeon_keys,
    merge_action_params,
    resolve_dungeon_plan,
    rotate_targets_by_day,
)
from stamina.catalog import (
    AUTO_PRIORITY_ORDER,
    TRAINING_CATEGORIES,
    TRAINING_DUNGEONS,
)
from stamina.combat import compute_beacon_yaw_step
from stamina.flash_detector import FlashReactionState, detect_attack_flash
from stamina.hp_monitor import CombatHpMonitor, detect_hp_bar
from stamina.session import (
    find_card_go_button,
    has_forbidden_refill,
    is_unsafe_stamina_click,
    parse_stamina_items,
)


def test_catalog_integrity() -> None:
    assert len(TRAINING_CATEGORIES) == 4
    assert len(TRAINING_DUNGEONS) == 24
    for key, dungeon in TRAINING_DUNGEONS.items():
        assert dungeon.key == key
        assert dungeon.category in TRAINING_CATEGORIES
    for key in AUTO_PRIORITY_ORDER:
        assert key in TRAINING_DUNGEONS
        assert TRAINING_DUNGEONS[key].category == "daily_prep"
    gear_keys = [k for k, d in TRAINING_DUNGEONS.items() if d.category == "gear_mat"]
    assert len(gear_keys) == 8


def test_parse_stamina_16_9_and_16_10() -> None:
    assert parse_stamina_items([("180/240", [1050, 22, 80, 24], 0.99)]) == (180, 240)
    # 16:10 top-right position
    assert parse_stamina_items([("64 / 240", [870, 30, 75, 22], 0.95)]) == (64, 240)
    # Ignore unrelated numbers outside top-right stamina area
    assert parse_stamina_items([("10/10", [120, 220, 60, 22], 0.99)]) is None
    assert parse_stamina_items([("12/15", [900, 300, 60, 22], 0.99)]) is None


def test_safety_red_line_stamina_plus_guard() -> None:
    # 16:9 (1280px wide): x >= 1000 and y <= 65 blocked
    assert is_unsafe_stamina_click(1130, 35, frame_width=1280) is True
    assert is_unsafe_stamina_click(1000, 65, frame_width=1280) is True
    assert is_unsafe_stamina_click(999, 35, frame_width=1280) is False
    assert is_unsafe_stamina_click(1130, 66, frame_width=1280) is False

    # 16:10 (1152px wide): safe_x_limit = 1152 - 280 = 872
    assert is_unsafe_stamina_click(900, 35, frame_width=1152) is True
    assert is_unsafe_stamina_click(870, 35, frame_width=1152) is False


def test_forbidden_refill_popup_detection() -> None:
    assert has_forbidden_refill([("补充精力", [500, 200, 120, 30], 0.99)]) is True
    assert has_forbidden_refill([("是否购买精力", [500, 200, 120, 30], 0.99)]) is True
    assert has_forbidden_refill([("确认", [500, 400, 80, 30], 0.99), ("购买", [400, 200, 40, 25], 0.99), ("体力不足", [450, 200, 80, 25], 0.99)]) is True
    assert has_forbidden_refill([("可消耗精力", [500, 200, 120, 30], 0.99), ("领取奖励", [700, 500, 90, 30], 0.99)]) is False


def test_find_card_go_button_matches_correct_card() -> None:
    items = [
        ("实战锻炼", [480, 220, 90, 26], 0.99),
        ("前往", [540, 300, 50, 24], 0.98),
        ("动机分析", [740, 220, 90, 26], 0.99),
        ("前往", [800, 300, 50, 24], 0.98),
    ]
    found, box = find_card_go_button(TRAINING_DUNGEONS["weapon_exp"], items)
    assert found is True
    assert box == [800, 300, 50, 24]

    found_missing, box_missing = find_card_go_button(TRAINING_DUNGEONS["money"], items)
    assert found_missing is False
    assert box_missing is None

    # Tall horizontal portrait cards in 行装整顿 (title y=205, 前往 y=547, including leftmost x=430)
    gear_items = [
        ("狼王的狩猎", [369, 205, 77, 18], 1.0),
        ("前往", [430, 547, 34, 20], 1.0),
        ("滚石的炮火", [936, 205, 77, 18], 1.0),
        ("前往", [997, 547, 33, 20], 1.0),
    ]
    found_wolf, box_wolf = find_card_go_button(TRAINING_DUNGEONS["gear_wolf"], gear_items)
    assert found_wolf is True and box_wolf == [430, 547, 34, 20]
    found_boulder, box_boulder = find_card_go_button(TRAINING_DUNGEONS["gear_boulder"], gear_items)
    assert found_boulder is True and box_boulder == [997, 547, 33, 20]
    found_knight, box_knight = find_card_go_button(TRAINING_DUNGEONS["gear_knight"], gear_items)
    assert found_knight is False and box_knight is None


def test_build_ordered_dungeon_keys_and_direct_override() -> None:
    cat, keys = build_ordered_dungeon_keys("daily_prep", "skill_hero", fallback_unlocked=False)
    assert cat == "skill_mat"
    assert keys == ["skill_hero"]

    cat2, keys2 = build_ordered_dungeon_keys("daily_prep", "auto", fallback_unlocked=True)
    assert cat2 == "daily_prep"
    assert keys2 == AUTO_PRIORITY_ORDER

    class _FakeContext:
        def get_node_data(self, name: str):
            return {"attach": {"target": "combat_exp", "max_stamina": 240}} if name == "SP_Stamina_CfgTarget" else None

    merged = merge_action_params(_FakeContext(), '{"target": "money", "max_stamina": 60}')
    assert merged["target"] == "money"
    assert merged["max_stamina"] == 60


def test_compute_beacon_yaw_step_scales_with_offset_and_damps_overshoot() -> None:
    # Deadzone near center (1280px wide -> cx=640, ±29px)
    dx_dead, walk_dead, steps_dead = compute_beacon_yaw_step(665, 1280)
    assert dx_dead == 0 and walk_dead is True and steps_dead == 0

    # Narrow walk corridor (0.045 < |u| <= 0.10 -> ±29..±64px): walks while gently correcting
    dx_fine, walk_fine, _ = compute_beacon_yaw_step(690, 1280)
    assert 45 <= dx_fine <= 110 and walk_fine is True

    # Outside narrow corridor (|err| > 64px, e.g. +90px): strictly turns in place (should_walk=False)
    dx_outside, walk_outside, _ = compute_beacon_yaw_step(730, 1280)
    assert dx_outside >= 200 and walk_outside is False

    # Mid zone turns much faster than narrow corridor, and does NOT falsely trigger HUD-clamp boost
    dx_mid, walk_mid, _ = compute_beacon_yaw_step(750, 1280, prev_err=56)
    assert 250 <= dx_mid <= 450 and walk_mid is False

    # Far edge turns aggressively; symmetric for left side
    dx_edge_r, walk_r, _ = compute_beacon_yaw_step(1200, 1280)
    dx_edge_l, walk_l, _ = compute_beacon_yaw_step(80, 1280)
    assert dx_edge_r >= 1800 and walk_r is False
    assert dx_edge_l == -dx_edge_r and walk_l is False

    # Clamped HUD ellipse escalation (only at |u| >= 0.34 when error barely shrank)
    dx_clamped, walk_clamped, _ = compute_beacon_yaw_step(860, 1280, prev_err=215)
    assert dx_clamped >= 2200 and walk_clamped is False

    # Sign-flip overshoot damping halves the turn magnitude
    dx_mid_base, _, _ = compute_beacon_yaw_step(830, 1280)
    dx_damped, _, _ = compute_beacon_yaw_step(830, 1280, prev_err=-180)
    assert 0 < dx_damped < dx_mid_base

    # Behind camera (beacon clamped at bottom of screen) triggers rapid whip-turn
    dx_behind, walk_behind, _ = compute_beacon_yaw_step(620, 1280, beacon_y=540, screen_height=720)
    assert abs(dx_behind) >= 2500 and walk_behind is False


def test_track_beacon_never_walks_outside_narrow_corridor_and_refocuses_on_stall(monkeypatch) -> None:
    import stamina.combat as combat_mod

    w_calls: list[float] = []
    yaw_calls: list[int] = []
    refocus_calls: list[int] = []

    # Simulate stalled camera (same frame & bx=860 for 3 steps), then sudden centering (bx=645), then modal open
    static_frame = np.full((720, 1280, 3), 40, dtype=np.uint8)
    book_seq = iter([
        (860, 140, 0.85),
        (860, 140, 0.85),
        (860, 140, 0.85),
        (645, 140, 0.85),
        (645, 140, 0.85),
    ])
    ocr_step = {"n": 0}

    class _FakeSession:
        stopping = False
        book_tpl = np.zeros((10, 10, 3), dtype=np.uint8)

        def grab(self):
            return static_frame

        def detect_reward_book(self, img):
            return next(book_seq)

        def ocr(self, img=None, roi=None):
            ocr_step["n"] += 1
            if ocr_step["n"] >= 3:
                return [("可消耗精力", [400, 200, 100, 30], 0.99)]
            return []

        def hold_key(self, vk, sec):
            w_calls.append(sec)

        def press_key(self, vk, post_delay=0.0):
            pass

        def sleep(self, sec):
            return True

        def release_all_inputs(self):
            pass

    monkeypatch.setattr(combat_mod, "focus_game_window", lambda: refocus_calls.append(1) or True)
    monkeypatch.setattr(combat_mod, "center_cursor_in_game_window", lambda: True)
    monkeypatch.setattr(combat_mod, "turn_camera_yaw", lambda dx, steps=10, step_delay=0.012: yaw_calls.append(dx))

    ok = combat_mod.track_and_open_reward_beacon(_FakeSession(), max_steps=10)
    assert ok is True
    # 3 large turns while bx=860, ZERO walks until bx entered ±64px corridor, and refocus triggered on stall!
    assert len(yaw_calls) == 3
    assert all(dx >= 850 for dx in yaw_calls)
    assert len(w_calls) == 1 and w_calls[0] == 0.30
    assert len(refocus_calls) >= 2


def _make_synthetic_starburst(color_bgr: tuple[int, int, int], core_bgr: tuple[int, int, int]) -> np.ndarray:
    img = np.full((720, 1280, 3), (35, 35, 45), dtype=np.uint8)
    cx, cy = 680, 310
    # Horizontal & vertical cross rays + halo + bright core
    cv2.line(img, (cx - 260, cy), (cx + 260, cy), color_bgr, 5)
    cv2.line(img, (cx, cy - 210), (cx, cy + 210), color_bgr, 5)
    cv2.circle(img, (cx, cy), 42, color_bgr, -1)
    cv2.circle(img, (cx, cy), 18, core_bgr, -1)
    return img


def test_detect_attack_flash_distinguishes_gold_red_and_rejects_fire_and_lamps() -> None:
    # True yellow parry flash
    gold_img = _make_synthetic_starburst(color_bgr=(70, 215, 248), core_bgr=(220, 248, 255))
    det_g = detect_attack_flash(gold_img)
    assert det_g is not None and det_g.kind == "parry"
    assert abs(det_g.cx - 680) <= 20 and abs(det_g.cy - 310) <= 20
    assert detect_attack_flash(gold_img, detect_parry=False) is None

    # True red unblockable dodge flash (both deep crimson AND real Silver Palace pink-magenta halo!)
    red_crimson = _make_synthetic_starburst(color_bgr=(45, 40, 235), core_bgr=(175, 170, 252))
    det_r1 = detect_attack_flash(red_crimson)
    assert det_r1 is not None and det_r1.kind == "dodge"
    assert detect_attack_flash(red_crimson, detect_dodge=False) is None

    red_magenta = _make_synthetic_starburst(color_bgr=(145, 55, 245), core_bgr=(215, 190, 255))
    det_r2 = detect_attack_flash(red_magenta)
    assert det_r2 is not None and det_r2.kind == "dodge"
    assert abs(det_r2.cx - 680) <= 20 and abs(det_r2.cy - 310) <= 20

    # False positive check 1: large orange fire explosion blob (no thin cross rays)
    fire_img = np.full((720, 1280, 3), (30, 30, 38), dtype=np.uint8)
    cv2.circle(fire_img, (700, 360), 95, (30, 125, 240), -1)
    cv2.circle(fire_img, (700, 360), 40, (50, 155, 250), -1)
    assert detect_attack_flash(fire_img) is None

    # False positive check 2: small bright golden streetlamp
    lamp_img = np.full((720, 1280, 3), (25, 28, 35), dtype=np.uint8)
    cv2.circle(lamp_img, (1160, 220), 22, (80, 215, 248), -1)
    cv2.circle(lamp_img, (1160, 220), 9, (220, 248, 255), -1)
    assert detect_attack_flash(lamp_img) is None

    # False positive check 3: uniform full-screen bright golden wash
    wash_img = np.full((720, 1280, 3), (120, 225, 250), dtype=np.uint8)
    assert detect_attack_flash(wash_img) is None

    # Cooldown throttling
    state = FlashReactionState(parry_cooldown_sec=0.65, dodge_cooldown_sec=0.75, dodge_delay_sec=0.18)
    assert state.should_trigger("parry", 10.0) is True
    assert state.should_trigger("parry", 10.3) is False
    assert state.should_trigger("parry", 10.7) is True
    assert state.should_trigger("dodge", 10.7) is True
    assert state.should_trigger("dodge", 11.1) is False
    assert state.should_trigger("dodge", 11.5) is True

    # Edge-triggered latching + non-blocking 180ms delayed red dodge
    sm = FlashReactionState(parry_cooldown_sec=0.65, dodge_cooldown_sec=0.75, dodge_delay_sec=0.18, release_gap_sec=0.16)
    act1, _ = sm.observe(det_g, 20.00)
    assert act1 == "parry"
    # Continuous burst frames stay latched even after cooldown if flash never disappeared
    assert sm.observe(det_g, 20.10)[0] is None
    assert sm.observe(det_g, 20.80)[0] is None
    # Disappears for >= 0.16s -> latch releases, next flash fires cleanly
    assert sm.observe(None, 20.85)[0] is None
    assert sm.observe(None, 21.02)[0] is None
    assert sm.observe(det_g, 21.60)[0] == "parry"

    # Red flash arms non-blocking pending dodge and fires at t + 0.18s
    assert sm.observe(det_r2, 30.00)[0] is None
    assert sm.has_pending_dodge is True
    assert sm.observe(det_r2, 30.10)[0] is None
    act_d, det_d = sm.observe(None, 30.19)
    assert act_d == "dodge" and det_d == det_r2
    assert sm.has_pending_dodge is False


def test_rotate_targets_by_day_and_allocate_stamina_evenly() -> None:
    base = ["money", "combat_exp", "weapon_exp"]
    assert rotate_targets_by_day(base, day_ordinal=0) == ["money", "combat_exp", "weapon_exp"]
    assert rotate_targets_by_day(base, day_ordinal=1) == ["combat_exp", "weapon_exp", "money"]
    assert rotate_targets_by_day(base, day_ordinal=2) == ["weapon_exp", "money", "combat_exp"]
    assert rotate_targets_by_day(["money"], day_ordinal=5) == ["money"]

    # 240 / 3 -> 90, 90, 60; across 3 consecutive days every dungeon gets 90+90+60 = 240 total!
    assert allocate_stamina_evenly(240, base) == [("money", 90), ("combat_exp", 90), ("weapon_exp", 60)]
    totals = {k: 0 for k in base}
    for d in range(3):
        for k, q in allocate_stamina_evenly(240, rotate_targets_by_day(base, day_ordinal=d)):
            totals[k] += q
    assert totals == {"money": 240, "combat_exp": 240, "weapon_exp": 240}

    assert allocate_stamina_evenly(240, ["combat_exp", "weapon_exp"]) == [("combat_exp", 120), ("weapon_exp", 120)]
    assert allocate_stamina_evenly(120, base) == [("money", 60), ("combat_exp", 30), ("weapon_exp", 30)]
    assert allocate_stamina_evenly(60, base) == [("money", 30), ("combat_exp", 30)]
    assert allocate_stamina_evenly(29, base) == []
    skill_keys = [k for k, d in TRAINING_DUNGEONS.items() if d.category == "skill_mat"]
    assert allocate_stamina_evenly(180, skill_keys) == [(k, 30) for k in skill_keys]


def test_resolve_dungeon_plan_and_custom_checkbox_merge() -> None:
    cat, keys, mode = resolve_dungeon_plan("daily_prep", "even_all", mode="even", day_ordinal=0)
    assert cat == "daily_prep" and mode == "even" and keys == ["money", "combat_exp", "weapon_exp"]

    # Custom subset preserves canonical order then rotates by day
    cat_c, keys_c, mode_c = resolve_dungeon_plan(
        "skill_mat",
        "even_custom",
        mode="even",
        custom_targets=["skill_witness", "skill_hero", "money"],  # ignores cross-category 'money'
        day_ordinal=0,
    )
    assert cat_c == "skill_mat" and mode_c == "even" and keys_c == ["skill_hero", "skill_witness"]

    # Empty custom checkbox gracefully falls back to all category dungeons
    cat_empty, keys_empty, mode_empty = resolve_dungeon_plan(
        "daily_prep", "even_custom", mode="even", custom_targets=[], day_ordinal=0
    )
    assert cat_empty == "daily_prep" and mode_empty == "even" and keys_empty == AUTO_PRIORITY_ORDER

    # Explicit single dungeon always forces single mode
    cat_s, keys_s, mode_s = resolve_dungeon_plan("daily_prep", "money", mode="even", fallback_unlocked=False)
    assert cat_s == "daily_prep" and mode_s == "single" and keys_s == ["money"]

    # merge_action_params extracts truthy dungeon flags from SP_Stamina_CfgCustomTargets
    class _CheckboxContext:
        def get_node_data(self, name: str):
            if name == "SP_Stamina_CfgTarget":
                return {"attach": {"target": "even_custom", "mode": "even"}}
            if name == "SP_Stamina_CfgCustomTargets":
                return {"attach": {"combat_exp": True, "weapon_exp": True, "money": False, "bogus": True}}
            return None

    merged = merge_action_params(_CheckboxContext(), None)
    assert merged["mode"] == "even"
    assert merged["custom_targets"] == ["combat_exp", "weapon_exp"]


def test_even_split_end_to_end_reallocation_first_and_last_locked(monkeypatch) -> None:
    import stamina.action as action_mod

    def _run_scenario(locked_keys: set[str], target_cfg: dict, custom_cfg: dict | None, start_stamina: int):
        state = {"stamina": start_stamina, "current_dungeon": None}
        spend_log: list[tuple[str, int, int]] = []  # (dungeon_key, remaining_budget_passed, spent)
        settlement_calls: list[bool] = []

        class _FakeSession:
            stopping = False

            def __init__(self, _ctx):
                pass

            def ensure_main_world(self):
                return True

            def ocr(self):
                return []

            def release_all_inputs(self):
                pass

        class _FakeContext:
            def get_node_data(self, name: str):
                if name == "SP_Stamina_CfgCategory":
                    return {"attach": {"category": "daily_prep"}}
                if name == "SP_Stamina_CfgTarget":
                    return {"attach": target_cfg}
                if name == "SP_Stamina_CfgCustomTargets" and custom_cfg is not None:
                    return {"attach": custom_cfg}
                if name == "SP_Stamina_CfgBudget":
                    return {"attach": {"max_stamina": 240}}
                if name == "SP_Stamina_CfgDouble":
                    return {"attach": {"prefer_double": True}}
                return None

        class _FakeArgv:
            custom_action_param = ""

        monkeypatch.setattr(action_mod, "find_game_windows", lambda require_visible=True: [])
        monkeypatch.setattr(action_mod, "GameSession", _FakeSession)
        monkeypatch.setattr(
            action_mod, "rotate_targets_by_day", lambda targets, day_ordinal=None: list(targets)
        )
        monkeypatch.setattr(action_mod, "open_training_category", lambda _s, _c: (state["stamina"], 240))

        def _fake_teleport(_s, dungeon):
            if dungeon.key in locked_keys:
                return "locked"
            state["current_dungeon"] = dungeon.key
            return "teleported"

        monkeypatch.setattr(action_mod, "try_teleport_to_dungeon", _fake_teleport)
        monkeypatch.setattr(action_mod, "approach_and_open_hourglass", lambda _s, _n: "opened")
        monkeypatch.setattr(
            action_mod, "select_highest_unlocked_difficulty_and_enter", lambda _s, _n: (True, state["stamina"])
        )
        monkeypatch.setattr(action_mod, "run_combat_until_finished", lambda *_a, **_kw: True)
        monkeypatch.setattr(action_mod, "track_and_open_reward_beacon", lambda *_a, **_kw: True)

        def _fake_claim(_s, remaining_budget: int, prefer_double: bool):
            cost = 60 if (prefer_double and remaining_budget >= 60 and state["stamina"] >= 60) else 30
            state["stamina"] -= cost
            spend_log.append((state["current_dungeon"], remaining_budget, cost))
            return True, cost, state["stamina"]

        def _fake_settlement(_s, want_again: bool):
            settlement_calls.append(want_again)
            return "again" if want_again else "exited"

        monkeypatch.setattr(action_mod, "claim_reward_modal", _fake_claim)
        monkeypatch.setattr(action_mod, "handle_settlement_continue_or_exit", _fake_settlement)

        res = SPStaminaDailyPrep().run(_FakeContext(), _FakeArgv())
        assert res.success is True
        totals: dict[str, int] = {}
        for k, _, c in spend_log:
            totals[k] = totals.get(k, 0) + c
        return totals, spend_log, settlement_calls, state["stamina"]

    # Case A: 1st dungeon ('money') is locked -> remaining 2 split 240 evenly as 120 + 120
    totals_a, log_a, settle_a, left_a = _run_scenario(
        locked_keys={"money"},
        target_cfg={"target": "even_all", "mode": "even", "fallback_unlocked": True},
        custom_cfg=None,
        start_stamina=240,
    )
    assert totals_a == {"combat_exp": 120, "weapon_exp": 120}
    assert left_a == 0
    assert settle_a == [True, False, True, False]  # 2x60 then exit, 2x60 then exit

    # Case B: LAST dungeon ('weapon_exp') is locked -> Pass 1 spends 90+90, Pass 2 redistributes 60 as 30+30 -> 120+120!
    totals_b, log_b, _, left_b = _run_scenario(
        locked_keys={"weapon_exp"},
        target_cfg={"target": "even_all", "mode": "even", "fallback_unlocked": True},
        custom_cfg=None,
        start_stamina=240,
    )
    assert totals_b == {"money": 120, "combat_exp": 120}
    assert left_b == 0
    # Verify per-dungeon quota cap prevented x2 overspend on 30-stamina remainder steps
    assert [c for _, _, c in log_b] == [60, 30, 60, 30, 30, 30]

    # Case C: Custom checkbox multi-select (combat_exp + weapon_exp) with 90 stamina -> 60 + 30
    totals_c, log_c, settle_c, left_c = _run_scenario(
        locked_keys=set(),
        target_cfg={"target": "even_custom", "mode": "even", "fallback_unlocked": True},
        custom_cfg={"combat_exp": True, "weapon_exp": True},
        start_stamina=90,
    )
    assert totals_c == {"combat_exp": 60, "weapon_exp": 30}
    assert left_c == 0
    assert log_c == [("combat_exp", 60, 60), ("weapon_exp", 30, 30)]
    assert settle_c == [False, False]


def _make_synthetic_hp_frame(
    hp_ratio: float,
    *,
    width: int = 1280,
    height: int = 720,
    red_trail_ratio: float = 0.0,
    dy: int = 0,
    draw_text: bool = True,
) -> np.ndarray:
    """Render a synthetic Silver Palace bottom-center HP bar at arbitrary resolution/shift."""
    img = np.full((height, width, 3), (58, 56, 54), dtype=np.uint8)
    scale = min(width / 1280.0, height / 720.0)
    bar_w = int(round(232.0 * scale))
    x0 = int(round(width * 0.5 - bar_w * 0.5))
    x1 = x0 + bar_w
    y_top = height - int(round(54.0 * scale)) + dy
    y_bot = height - int(round(45.0 * scale)) + dy
    y0 = height - int(round(52.0 * scale)) + dy
    y1 = height - int(round(46.0 * scale)) + dy

    img[y_top, x0:x1] = (170, 170, 170)
    img[y_bot, x0:x1] = (175, 175, 175)
    img[y0:y1, x0:x1] = (30, 28, 28)

    fill_end = x0 + int(round(max(0.0, min(1.0, hp_ratio)) * bar_w))
    img[y0:y1, x0:fill_end] = (226, 226, 226)
    if red_trail_ratio > 0.0:
        red_end = min(x1, fill_end + int(round(red_trail_ratio * bar_w)))
        img[y0:y1, fill_end:red_end] = (65, 85, 225)

    if draw_text:
        txt = f"{int(round(hp_ratio * 4706))}/4706"
        tx = x0 + int(round(bar_w * 0.35))
        ty = y1
        cv2.putText(img, txt, (tx, ty), cv2.FONT_HERSHEY_SIMPLEX, 0.42 * scale, (20, 20, 20), 2, cv2.LINE_AA)
        cv2.putText(img, txt, (tx, ty), cv2.FONT_HERSHEY_SIMPLEX, 0.42 * scale, (245, 245, 245), 1, cv2.LINE_AA)
    return img


def test_detect_hp_bar_accuracy_shake_red_trail_and_non_combat_rejection() -> None:
    # Full 0%..100% sweep with centered white+outlined text overlay (within ±2.5% even under digit strokes)
    for target in (0.0, 0.05, 0.15, 0.30, 0.45, 0.50, 0.55, 0.75, 0.90, 1.0):
        reading = detect_hp_bar(_make_synthetic_hp_frame(target))
        assert reading is not None, f"missed HP bar at {target:.2f}"
        assert abs(reading.ratio - target) <= 0.025, f"target={target:.2f}, got={reading.ratio:.3f}"

    # Red damage trail is excluded from HP fill and reported in red_ratio
    red_frame = _make_synthetic_hp_frame(0.76, red_trail_ratio=0.06)
    red_reading = detect_hp_bar(red_frame)
    assert red_reading is not None
    assert abs(red_reading.ratio - 0.76) <= 0.015
    assert red_reading.red_ratio >= 0.04

    # Hit-shake vertical shift (±2px) still locks onto the shaken HP bar
    for shift in (-2, 2):
        shaken = detect_hp_bar(_make_synthetic_hp_frame(0.82, dy=shift))
        assert shaken is not None
        assert abs(shaken.ratio - 0.82) <= 0.015
        assert shaken.dy == shift

    # 16:10 resolution (1280x800) bottom-anchored scaling
    r_16_10 = detect_hp_bar(_make_synthetic_hp_frame(0.64, width=1280, height=800))
    assert r_16_10 is not None and abs(r_16_10.ratio - 0.64) <= 0.025

    # Non-combat frames cleanly rejected
    assert detect_hp_bar(np.zeros((720, 1280, 3), dtype=np.uint8)) is None
    assert detect_hp_bar(np.full((720, 1280, 3), 240, dtype=np.uint8)) is None
    assert detect_hp_bar(np.full((720, 1280, 3), (30, 120, 220), dtype=np.uint8)) is None


def test_combat_hp_monitor_half_second_sampling_and_defense_checks() -> None:
    mon = CombatHpMonitor(start_t=10.0, sample_interval_sec=0.5, defense_check_delay_sec=0.55)
    f100 = _make_synthetic_hp_frame(1.0)
    f84 = _make_synthetic_hp_frame(0.84, red_trail_ratio=0.05)
    f72 = _make_synthetic_hp_frame(0.72, red_trail_ratio=0.04)
    f_hidden = np.zeros((720, 1280, 3), dtype=np.uint8)

    # First tick logs immediately; sub-0.5s ticks are skipped
    assert mon.update(f100, 10.0) == ["[HP] 0.0s 100%"]
    assert mon.update(f100, 10.2) == []
    assert mon.update(f100, 10.5) == ["[HP] 0.5s 100%"]

    # Parry #1: successful no-damage parry
    mon.record_defense("parry", 1, 10.6, f100)
    assert mon.update(f100, 11.0) == ["[HP] 1.0s 100%"]
    lines_p1 = mon.update(f100, 11.2)
    assert lines_p1 == ["[Def] parry#1 100%->100% 无伤"]

    # Parry #2: took damage (-16%)
    mon.record_defense("parry", 2, 11.4, f100)
    lines_p2 = mon.update(f84, 12.0)
    assert "[HP] 2.0s 84% (-16%)" in lines_p2
    assert "[Def] parry#2 100%->84% 受击(-16%)" in lines_p2

    # Red dodge armed at 84%, player hit slightly BEFORE Shift fires (already 72% at dodge time)
    mon.snapshot_armed_dodge(12.2, f84)
    mon.record_defense("dodge", 1, 12.38, f72)
    lines_d1 = mon.update(f72, 12.95)
    assert any(line.startswith("[Def] dodge#1 84%->72% 受击(") for line in lines_d1)

    # Temporarily hidden HP bar logs `--` at most twice consecutively
    assert mon.update(f_hidden, 13.5) == ["[HP] 3.5s --"]
    assert mon.update(f_hidden, 14.0) == ["[HP] 4.0s --"]
    assert mon.update(f_hidden, 14.5) == []

    assert mon.summary() == "hp=100%->72% min=72% parry_ok=1/2 dodge_ok=0/1"


def test_backend_file_logger_writes_file_only_without_stdout(tmp_path, capsys) -> None:
    from log_utils import get_backend_file_logger

    # Use a unique component name so handler setup targets tmp_path cleanly
    backend_log = get_backend_file_logger("CombatUnitTest", "combat-test.log", log_dir=tmp_path)
    backend_log.info("%s", "[HP] 1.0s 96% (-4%)")
    for handler in list(backend_log.handlers):
        handler.flush()
        handler.close()
        backend_log.removeHandler(handler)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    text = (tmp_path / "combat-test.log").read_text(encoding="utf-8")
    assert "[HP] 1.0s 96% (-4%)" in text


def test_open_training_category_does_not_mistake_cultivation_goal_page(monkeypatch) -> None:
    import stamina.navigation as nav_mod

    monkeypatch.setattr(nav_mod, "focus_game_window", lambda: True)

    class _FakeSession:
        stopping = False

        def __init__(self) -> None:
            self.clicked_boxes: list[list[int]] = []
            self.on_asc_tab = False

        def ensure_main_world(self) -> bool:
            return True

        def press_key(self, _vk: int, post_delay: float = 0.0) -> None:
            pass

        def click_box(self, box: list[int], post_delay: float = 0.0) -> None:
            self.clicked_boxes.append(box)
            if box == [200, 337, 64, 20]:
                self.on_asc_tab = True

        def click(self, _x: int, _y: int, post_delay: float = 0.0) -> None:
            pass

        def parse_stamina(self, _items) -> tuple[int, int]:
            return (158, 240)

        def ocr(self, _img=None, roi=None):
            if not self.on_asc_tab:
                # Default 「培养目标」 page lists 「重力实验」 & 「实战锻炼」 on the right pane!
                return [
                    ("待办事项", [70, 25, 51, 14], 0.99),
                    ("历练", [70, 41, 36, 21], 0.99),
                    ("潜质探索", [200, 337, 64, 20], 0.99),
                    ("培养还需获取资源", [365, 199, 133, 22], 0.99),
                    ("重力实验", [400, 383, 74, 23], 0.99),
                    ("更换培养目标", [932, 543, 100, 23], 0.99),
                ]
            return [
                ("待办事项", [70, 25, 51, 14], 0.99),
                ("历练", [70, 41, 36, 21], 0.99),
                ("潜质探索", [200, 337, 64, 20], 0.99),
                ("燃烧实验", [380, 200, 74, 23], 0.99),
            ]

    sess = _FakeSession()
    st = nav_mod.open_training_category(sess, "ascension_mat")  # type: ignore[arg-type]
    assert st == (158, 240)
    # Must explicitly click the left sidebar 「潜质探索」 button instead of returning on 「培养目标」!
    assert [200, 337, 64, 20] in sess.clicked_boxes
    assert sess.on_asc_tab is True


def test_detect_reward_book_masked_bright_sky_and_no_false_obstacle_vault(monkeypatch) -> None:
    import stamina.combat as combat_mod
    from stamina.session import GameSession

    class _DummyCtrl:
        pass

    class _DummyTasker:
        controller = _DummyCtrl()
        stopping = False

    class _DummyCtx:
        tasker = _DummyTasker()

    sess = GameSession(_DummyCtx())  # type: ignore[arg-type]
    assert sess.book_tpl is not None and sess._book_gray is not None and sess._book_mask is not None

    # 1. Paste ONLY the foreground icon pixels onto a bright white-blue sky (like 辐射实验 balcony!)
    sky = np.full((720, 1280, 3), (235, 225, 215), dtype=np.uint8)
    # Empty bright sky must score well below acquisition threshold 0.62
    empty_det = sess.detect_reward_book(sky)
    assert empty_det is not None and empty_det[2] < 0.55

    # Foreground-masked template detects the white icon cleanly even against bright sky!
    crop = sess.book_tpl[3:19, 0:19]
    fg = sess._book_mask > 0
    patch = sky[150:166, 630:649]
    patch[fg] = crop[fg]
    hit = sess.detect_reward_book(sky)
    assert hit is not None
    assert abs(hit[0] - 639) <= 2 and abs(hit[1] - 158) <= 2 and hit[2] >= 0.85

    # 2. Walking smoothly toward chest (by: 136 -> 124 -> 112 -> 100) must NOT falsely trigger W+Space vault!
    monkeypatch.setattr(combat_mod, "focus_game_window", lambda: True)
    monkeypatch.setattr(combat_mod, "center_cursor_in_game_window", lambda: True)
    yaws: list[int] = []
    monkeypatch.setattr(combat_mod, "turn_camera_yaw", lambda dx, **_kw: yaws.append(dx))

    class _WalkSession:
        stopping = False
        book_tpl = object()

        def __init__(self) -> None:
            self.step = 0
            self.jumps = 0
            self.holds: list[int] = []

        def sleep(self, _s: float) -> bool:
            return True

        def grab(self) -> np.ndarray:
            # Slightly changing scene brightness each step so frame diff > 4.5
            return np.full((720, 1280, 3), (30 + self.step * 15) % 240, dtype=np.uint8)

        def detect_reward_book(self, _img):
            # Step 0..3: steady straight approach; Step 4: single-frame dip (0.50); Step 5: reached prompt!
            seq = [
                (668, 136, 0.85),
                (668, 124, 0.84),
                (668, 112, 0.83),
                (668, 100, 0.82),
                (668, 95, 0.50),  # single-frame dip: must NOT blind-whip +2600!
                (668, 90, 0.80),
            ]
            idx = min(self.step, len(seq) - 1)
            self.step += 1
            return seq[idx]

        def ocr(self, _img=None, roi=None):
            if self.step >= 6:
                return [("领取奖励", [600, 340, 80, 24], 0.99), ("可消耗精力", [500, 300, 90, 20], 0.99)]
            return []

        def hold_key(self, vk: int, _sec: float) -> None:
            self.holds.append(vk)

        def jump_forward(self, _sec: float = 0.55) -> None:
            self.jumps += 1

        def press_key(self, _vk: int, post_delay: float = 0.0) -> None:
            pass

        def release_all_inputs(self) -> None:
            pass

    ws = _WalkSession()
    assert combat_mod.track_and_open_reward_beacon(ws, max_steps=10) is True  # type: ignore[arg-type]
    assert ws.jumps == 0
    assert not any(abs(dx) >= 1500 for dx in yaws)
