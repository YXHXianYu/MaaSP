"""Unit tests for MaaSP Coffee Workshop idle-schedule overflow clearing logic."""

from __future__ import annotations

import numpy as np
import pytest
from coffee.config import STEP2_CANDIDATES
from coffee.engine import CoffeeVisionEngine, _SlotFeature, compute_viewport_transform
from coffee.settlement import (
    ClaimBill,
    compute_coffee_claim_plan,
    has_forbidden_idle_refill,
    parse_claim_bill,
    parse_idle_balance,
    should_start_another_round,
)


def test_parse_idle_balance() -> None:
    items = [
        ("城中动向", [29, 27, 112, 32], 0.99),
        ("266/300+", [1082, 26, 86, 26], 0.94),
        ("120/240", [1100, 26, 70, 20], 0.99),  # stamina cap 240 must NOT match idle cap 300
    ]
    assert parse_idle_balance(items) == (266, 300)
    assert parse_idle_balance([("120/240", [1100, 26, 70, 20], 0.99)]) is None
    assert parse_idle_balance([("266/300", [100, 30, 80, 20], 0.99)]) is None  # wrong ROI (left side)


def test_parse_claim_bill() -> None:
    daily_items = [
        ("1/1", [620, 386, 37, 26], 1.0),
        ("消耗：20", [770, 612, 78, 23], 0.98),
        ("266/300", [1160, 29, 85, 22], 1.0),
    ]
    assert parse_claim_bill(daily_items) == ClaimBill(shares=1, max_shares=1, cost=20, unit_cost=20, balance=266)

    peak_items = [
        ("10/10", [610, 380, 52, 24], 1.0),
        ("消耗: 20", [765, 610, 80, 22], 0.97),
        ("255/300", [1155, 28, 86, 22], 1.0),
    ]
    assert parse_claim_bill(peak_items) == ClaimBill(shares=10, max_shares=10, cost=20, unit_cost=2, balance=255)

    # Real Peak Business live OCR where the ticket icon splits '消耗:' and '72' into two boxes
    peak_split_items = [
        ("36/36", [608, 387, 61, 24], 1.0),
        ("消耗:", [824, 614, 44, 22], 0.91),
        ("72", [866, 615, 40, 20], 1.0),
        ("263/300", [1160, 29, 85, 22], 1.0),
    ]
    assert parse_claim_bill(peak_split_items) == ClaimBill(shares=36, max_shares=36, cost=72, unit_cost=2, balance=263)


@pytest.mark.parametrize(
    ("cur", "target", "unit", "max_shares", "expected"),
    [
        (266, 240, 2, 20, 13),  # exact: 266 - 26 = 240 <= 240
        (255, 240, 2, 20, 8),   # ceil(15/2)=8 -> 255 - 16 = 239 <= 240
        (255, 240, 2, 5, 5),    # capped by round max_shares -> spend 10, next run spends 6
        (240, 240, 2, 10, 0),   # already <= target_remain -> skip
        (220, 240, 2, 10, 0),   # below target_remain -> skip
        (250, 240, 20, 1, 1),   # daily stage: 250 - 20 = 230 <= 240
        (18, 0, 20, 1, 0),      # insufficient for 20-pt daily stage
        (19, 0, 2, 20, 9),      # clear all: spend 18 -> 1 left (< 2)
        (1, 0, 2, 20, 0),       # below unit cost
    ],
)
def test_compute_coffee_claim_plan(
    cur: int, target: int, unit: int, max_shares: int, expected: int
) -> None:
    assert compute_coffee_claim_plan(cur, target, unit, max_shares) == expected


def test_should_start_another_round() -> None:
    assert should_start_another_round(266, 240, 2) is True
    assert should_start_another_round(241, 240, 2) is True
    assert should_start_another_round(240, 240, 2) is False
    assert should_start_another_round(200, 240, 2) is False
    assert should_start_another_round(1, 0, 2) is False


def test_forbidden_idle_refill_safety() -> None:
    assert has_forbidden_idle_refill([("补充空闲行程", [500, 200, 100, 20], 0.99)]) is True
    assert has_forbidden_idle_refill([("购买空闲行程", [500, 200, 100, 20], 0.99)]) is True
    assert has_forbidden_idle_refill([("确认消耗道具恢复", [500, 200, 100, 20], 0.99)]) is True
    assert has_forbidden_idle_refill([("营业完成", [594, 117, 90, 28], 1.0)]) is False


def test_viewport_transform_16_9_and_letterboxed_16_10() -> None:
    f16_9 = np.full((720, 1280, 3), 80, dtype=np.uint8)
    assert compute_viewport_transform(f16_9) == (1.0, 1.0, 0, 0)

    # Simulated 1152x720 with 36px black bars top & bottom (active 1152x648)
    f16_10_lb = np.full((720, 1152, 3), 80, dtype=np.uint8)
    f16_10_lb[:36, :] = 0
    f16_10_lb[-36:, :] = 0
    sx, sy, ox, oy = compute_viewport_transform(f16_10_lb)
    assert pytest.approx(sx, rel=1e-3) == 1152 / 1280
    assert pytest.approx(sy, rel=1e-3) == 648 / 720
    assert ox == 0 and oy == 36


def test_step2_base_multi_select_allows_milk_and_ice_together(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = CoffeeVisionEngine()
    fake_slots = [_SlotFeature(np.array([i]), None) for i in range(2)]
    fake_cands = [_SlotFeature(np.array([10 + i]), None) for i in range(len(STEP2_CANDIDATES))]

    # Slot 0 strongly matches 牛奶 (idx 0), Slot 1 strongly matches 冰块 (idx 1)
    def fake_score(a: _SlotFeature, b: _SlotFeature) -> tuple[int, float]:
        s_idx = int(a.descriptors[0])
        c_idx = int(b.descriptors[0]) - 10
        if s_idx == 0 and c_idx == 0:
            return 45, 55.0
        if s_idx == 1 and c_idx == 1:
            return 50, 60.0
        return 3, 4.0

    monkeypatch.setattr(engine, "hybrid_score", fake_score)
    matched = engine.match_candidates(fake_slots, STEP2_CANDIDATES, fake_cands)
    assert [m.candidate.name for m in matched] == ["牛奶", "冰块"]


def test_coffee_action_fast_skip_when_below_target(monkeypatch: pytest.MonkeyPatch) -> None:
    import coffee.action as action_mod

    class FakeContext:
        def get_node_data(self, name: str):
            if name == "SP_Coffee_CfgMode":
                return {"attach": {"mode": "auto_peak"}}
            if name == "SP_Coffee_CfgTargetRemain":
                return {"attach": {"target_remain": 240}}
            return None

    class FakeSession:
        def __init__(self, ctx):
            self.stopping = False
            self.ensured = False
            self.released = False

        def ensure_main_world(self):
            self.ensured = True
            return True

        def release_all_inputs(self):
            self.released = True

    entered_cafe = {"called": False}

    monkeypatch.setattr(action_mod, "find_game_windows", lambda **kw: [])
    monkeypatch.setattr(action_mod, "GameSession", FakeSession)
    monkeypatch.setattr(action_mod, "CoffeeVisionEngine", lambda: object())
    monkeypatch.setattr(action_mod, "open_city_trends_and_read_idle", lambda s: (230, 300))
    monkeypatch.setattr(
        action_mod,
        "enter_coffee_workshop_from_trends",
        lambda s: entered_cafe.__setitem__("called", True) or True,
    )

    class Argv:
        custom_action_param = "{}"

    res = action_mod.SPCoffeeIdleClear().run(FakeContext(), Argv())
    assert res.success is True
    assert entered_cafe["called"] is False
