"""Coffee Workshop (咖啡工坊) idle-schedule overflow clearing automation for MaaSP.

The in-game visual matching (SIFT order-to-candidate matching, Step 3 fire-bar
hold control, and Step 4 milk-frothing timing control) adapts the MIT-licensed
algorithms from Qian0318/sp-auto-coffee (see SP_AUTO_COFFEE_LICENSE), enhanced
with HSV color histograms for 720p syrup/bean disambiguation and integrated
natively with MaaFramework's Win32 Controller and OCR pipeline.
"""

from __future__ import annotations

from coffee.settlement import (
    ClaimBill,
    compute_coffee_claim_plan,
    parse_claim_bill,
    parse_idle_balance,
    should_start_another_round,
)

__all__ = [
    "ClaimBill",
    "compute_coffee_claim_plan",
    "parse_claim_bill",
    "parse_idle_balance",
    "should_start_another_round",
]
