"""Unit tests for stamina parsing, safety red lines, card matching, and catalog integrity."""

from __future__ import annotations

import cv2
import numpy as np
from stamina.action import build_ordered_dungeon_keys, merge_action_params
from stamina.catalog import (
    AUTO_PRIORITY_ORDER,
    TRAINING_CATEGORIES,
    TRAINING_DUNGEONS,
)
from stamina.combat import compute_beacon_yaw_step
from stamina.flash_detector import FlashReactionState, detect_attack_flash
from stamina.session import (
    find_card_go_button,
    has_forbidden_refill,
    is_unsafe_stamina_click,
    parse_stamina_items,
)


def test_catalog_integrity() -> None:
    assert len(TRAINING_CATEGORIES) == 3
    assert len(TRAINING_DUNGEONS) == 16
    for key, dungeon in TRAINING_DUNGEONS.items():
        assert dungeon.key == key
        assert dungeon.category in TRAINING_CATEGORIES
    for key in AUTO_PRIORITY_ORDER:
        assert key in TRAINING_DUNGEONS
        assert TRAINING_DUNGEONS[key].category == "daily_prep"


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
    # Deadzone near center (1280px wide -> cx=640)
    dx_dead, walk_dead, steps_dead = compute_beacon_yaw_step(660, 1280)
    assert dx_dead == 0 and walk_dead is True and steps_dead == 0

    # Fine zone walks while applying gentle turn
    dx_fine, walk_fine, _ = compute_beacon_yaw_step(740, 1280)
    assert 100 <= dx_fine <= 350 and walk_fine is True

    # Mid zone stops walking and turns much faster than fine zone
    dx_mid, walk_mid, _ = compute_beacon_yaw_step(860, 1280)
    assert dx_mid > dx_fine * 2 and walk_mid is False

    # Far edge turns aggressively; symmetric for left side
    dx_edge_r, walk_r, _ = compute_beacon_yaw_step(1200, 1280)
    dx_edge_l, walk_l, _ = compute_beacon_yaw_step(80, 1280)
    assert dx_edge_r >= 1900 and walk_r is False
    assert dx_edge_l == -dx_edge_r and walk_l is False

    # Clamped HUD ellipse escalation: consecutive same-sign error that barely shrank boosts sweep
    dx_clamped, walk_clamped, _ = compute_beacon_yaw_step(860, 1280, prev_err=215)
    assert dx_clamped >= 2200 and walk_clamped is False

    # Sign-flip overshoot damping halves the turn magnitude
    dx_damped, _, _ = compute_beacon_yaw_step(860, 1280, prev_err=-180)
    assert 0 < dx_damped < dx_mid

    # Behind camera (beacon clamped at bottom of screen) triggers rapid whip-turn
    dx_behind, walk_behind, _ = compute_beacon_yaw_step(620, 1280, beacon_y=540, screen_height=720)
    assert abs(dx_behind) >= 2500 and walk_behind is False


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

    # True red unblockable dodge flash
    red_img = _make_synthetic_starburst(color_bgr=(45, 50, 235), core_bgr=(170, 175, 252))
    det_r = detect_attack_flash(red_img)
    assert det_r is not None and det_r.kind == "dodge"
    assert detect_attack_flash(red_img, detect_dodge=False) is None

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

    # Cooldown throttling
    state = FlashReactionState(parry_cooldown_sec=0.45, dodge_cooldown_sec=0.55)
    assert state.should_trigger("parry", 10.0) is True
    assert state.should_trigger("parry", 10.2) is False
    assert state.should_trigger("parry", 10.5) is True
    assert state.should_trigger("dodge", 10.5) is True
    assert state.should_trigger("dodge", 10.8) is False
    assert state.should_trigger("dodge", 11.1) is True
