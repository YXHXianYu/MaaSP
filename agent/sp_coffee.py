"""Compatibility facade re-exporting MaaSP's modular `coffee` package."""

from __future__ import annotations

from coffee.action import SPCoffeeIdleClear, merge_coffee_params
from coffee.settlement import (
    ClaimBill,
    compute_coffee_claim_plan,
    parse_claim_bill,
    parse_idle_balance,
    should_start_another_round,
)

__all__ = [
    "ClaimBill",
    "SPCoffeeIdleClear",
    "compute_coffee_claim_plan",
    "merge_coffee_params",
    "parse_claim_bill",
    "parse_idle_balance",
    "should_start_another_round",
]
