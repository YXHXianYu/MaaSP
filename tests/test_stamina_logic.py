"""Unit tests for stamina parsing, safety red lines, card matching, and catalog integrity."""

from __future__ import annotations

from stamina.action import build_ordered_dungeon_keys, merge_action_params
from stamina.catalog import (
    AUTO_PRIORITY_ORDER,
    TRAINING_CATEGORIES,
    TRAINING_DUNGEONS,
)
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
