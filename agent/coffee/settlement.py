"""Idle-schedule parsing, threshold-based claim planning, and safe settlement handling."""

from __future__ import annotations

import re
from dataclasses import dataclass

from log_utils import get_logger
from stamina.catalog import VK_ESC
from stamina.session import GameSession, OcrItem

from coffee.config import FORBIDDEN_IDLE_REFILL_KEYWORDS, IDLE_CAP

logger = get_logger("Coffee")


@dataclass(frozen=True)
class ClaimBill:
    shares: int
    max_shares: int
    cost: int
    unit_cost: int
    balance: int | None


def has_forbidden_idle_refill(items: list[OcrItem]) -> bool:
    """Detect any refill/purchase modal so automation NEVER buys or consumes items for idle schedule."""
    joined = " ".join(t for t, _, _ in items)
    for kw in FORBIDDEN_IDLE_REFILL_KEYWORDS:
        if kw in joined:
            return True
    return "购买" in joined and ("空闲" in joined or "行程" in joined or "精力" in joined)


def parse_idle_balance(items: list[OcrItem]) -> tuple[int, int] | None:
    """Parse 'NNN/300' idle-schedule balance from top-right HUD (16:9 & 16:10 compatible)."""
    top_right = [t for t, box, _ in items if box[0] >= 840 and box[1] <= 90]
    for text in top_right:
        m = re.search(r"(\d{1,3})\s*/\s*(\d{2,3})", text)
        if m:
            cur, cap = int(m.group(1)), int(m.group(2))
            if 0 <= cur <= 999 and cap == IDLE_CAP:
                return cur, cap
    return None


def parse_claim_bill(items: list[OcrItem]) -> ClaimBill | None:
    """Parse share count ('N/M'), stamina cost ('消耗：X'), and top-right balance on Claim screen."""
    balance_info = parse_idle_balance(items)
    balance = balance_info[0] if balance_info else None

    shares: int | None = None
    max_shares: int | None = None
    cost: int | None = None
    cost_label_boxes: list[list[int]] = []

    for text, box, _ in items:
        # Center share counter e.g. '1/1' or '36/36' around x=420..840, y=280..480
        if 420 <= box[0] <= 840 and 280 <= box[1] <= 480:
            m_sh = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})", text)
            if m_sh:
                s, ms = int(m_sh.group(1)), int(m_sh.group(2))
                if 1 <= s <= ms <= 99:
                    shares, max_shares = s, ms

        # Cost label near claim button (y=550..665): either single box '消耗：20' or split '消耗:' + '72'
        if 640 <= box[0] <= 1020 and 550 <= box[1] <= 665:
            m_cost = re.search(r"消耗[：:\s]*(\d{1,3})", text)
            if m_cost:
                cost = int(m_cost.group(1))
            elif "消耗" in text:
                cost_label_boxes.append(box)

    if cost is None and cost_label_boxes:
        lx, ly, lw, lh = cost_label_boxes[0]
        lcy = ly + lh // 2
        for text, box, _ in items:
            m_num = re.fullmatch(r"\d{1,3}", text.strip())
            if m_num and box[0] >= lx + lw - 6 and box[0] <= lx + lw + 120:
                bcy = box[1] + box[3] // 2
                if abs(bcy - lcy) <= 18:
                    cost = int(m_num.group(0))
                    break

    if cost is None or cost <= 0:
        return None
    if shares is None or max_shares is None:
        shares, max_shares = 1, 1
    if cost % shares != 0:
        return None
    unit_cost = cost // shares
    return ClaimBill(
        shares=shares,
        max_shares=max_shares,
        cost=cost,
        unit_cost=unit_cost,
        balance=balance,
    )


def compute_coffee_claim_plan(
    cur_idle: int,
    target_remain: int,
    unit_cost: int,
    max_shares: int,
) -> int:
    """Compute how many shares to claim in this round to ensure remaining idle <= target_remain.

    Examples:
        - cur=266, target=240, unit=2, max_shares=20 -> need=26 -> 13 shares (26 pts -> 240 left)
        - cur=255, target=240, unit=2, max_shares=20 -> need=15 -> 8 shares (16 pts -> 239 left)
        - cur=255, target=240, unit=2, max_shares=5  -> need=15 -> 5 shares (10 pts -> 245 left; next run spends 6)
        - cur=240, target=240, unit=2, max_shares=10 -> need=0  -> 0 shares (skip)
        - cur=250, target=240, unit=20, max_shares=1 -> need=10 -> 1 share (20 pts -> 230 left)
    """
    if unit_cost <= 0 or max_shares <= 0 or cur_idle < unit_cost:
        return 0
    need = cur_idle - max(0, target_remain)
    if need <= 0:
        return 0
    want_shares = (need + unit_cost - 1) // unit_cost
    affordable = cur_idle // unit_cost
    return min(want_shares, max_shares, affordable)


def should_start_another_round(
    cur_idle: int,
    target_remain: int,
    min_unit_cost: int,
) -> bool:
    """Return True iff idle schedule still exceeds `target_remain` and can afford at least one unit."""
    return cur_idle > max(0, target_remain) and cur_idle >= max(1, min_unit_cost)


def _dismiss_safe_if_idle_refill(session: GameSession, items: list[OcrItem]) -> bool:
    if not has_forbidden_idle_refill(items):
        return False
    logger.warning("SAFETY GUARD: idle-schedule refill/purchase modal detected! Canceling immediately.")
    cancel_btns = [b for t, b, _ in items if ("取消" in t or "关闭" in t) and b[1] >= 400]
    if cancel_btns:
        session.click_box(cancel_btns[0], post_delay=0.8)
    else:
        session.press_key(VK_ESC, post_delay=0.8)
    return True


def _find_minus_button(items: list[OcrItem], frame_w: int) -> tuple[int, int]:
    """Locate the '-' share-decrease button left of the share counter on Peak Business claim modal."""
    for text, box, _ in items:
        if text.strip() in ("-", "－", "—") and 440 <= box[0] <= 610 and 310 <= box[1] <= 460:
            return box[0] + box[2] // 2, box[1] + box[3] // 2
    # Verified 720p fallback left of share counter (scales proportionally if 16:10)
    return round(530 * frame_w / 1280.0), 350


def handle_coffee_settlement(
    session: GameSession,
    *,
    target_remain: int,
    cur_idle_est: int,
    allow_claim: bool = True,
) -> tuple[str, int, int]:
    """Handle Coffee Workshop settlement (score -> claim/skip -> receipt -> exit to menu).

    Returns: (status, spent_this_round, updated_idle_balance)
      status in ('claimed', 'skipped', 'failed', 'aborted')
    """
    # Wait up to 8s for settlement UI to finish animating in
    items: list[OcrItem] = []
    for _ in range(16):
        if session.stopping:
            return "aborted", 0, cur_idle_est
        items = session.ocr()
        if _dismiss_safe_if_idle_refill(session, items):
            return "aborted", 0, cur_idle_est
        joined = " ".join(t for t, _, _ in items)
        if "营业失败" in joined and "退出" in joined:
            logger.warning("Coffee round failed; clicking 「退出」 back to menu.")
            ex = [b for t, b, _ in items if t == "退出" and b[1] >= 560]
            if ex:
                session.click_box(ex[0], post_delay=1.8)
            return "failed", 0, cur_idle_est
        if "领取奖励" in joined or "跳过" in joined:
            # Wait briefly for fade-in animation to settle so bottom buttons are clickable
            session.sleep(0.8)
            items = session.ocr()
            break
        if "点击空白处继续" in joined or ("经营评分" in joined and "完成订单" in joined):
            w = session.grab().shape[1]
            session.click(w // 2, 540, post_delay=1.2)
            continue
        session.sleep(0.5)

    # Refresh balance on Claim screen
    bal_info = parse_idle_balance(items)
    cur_idle = bal_info[0] if bal_info else cur_idle_est
    bill = parse_claim_bill(items)

    want_shares = 0
    if allow_claim and bill is not None:
        effective_bal = bill.balance if bill.balance is not None else cur_idle
        want_shares = compute_coffee_claim_plan(
            cur_idle=effective_bal,
            target_remain=target_remain,
            unit_cost=bill.unit_cost,
            max_shares=bill.max_shares,
        )
        logger.info(
            "Coffee claim bill: %d/%d shares (unit=%d, cost=%d, bal=%d) | target_remain=%d -> want_shares=%d",
            bill.shares,
            bill.max_shares,
            bill.unit_cost,
            bill.cost,
            effective_bal,
            target_remain,
            want_shares,
        )

    spent = 0
    status = "skipped"

    if want_shares > 0 and bill is not None:
        # Adjust Peak Business shares downward via '-' button if default shares > want_shares
        if bill.shares > want_shares:
            frame_w = session.grab().shape[1]
            minus_x, minus_y = _find_minus_button(items, frame_w)
            logger.info("Decreasing shares from %d -> %d via '-' at (%d, %d)...", bill.shares, want_shares, minus_x, minus_y)
            max_rounds = (bill.shares - want_shares) + 6
            for _ in range(max_rounds):
                if session.stopping:
                    return "aborted", 0, cur_idle
                if bill is None or bill.shares <= want_shares:
                    break
                diff = bill.shares - want_shares
                # Batch clicks when far from target, single-step near target for precision
                batch = min(4, diff - 2) if diff > 4 else 1
                for _ in range(batch):
                    session.click(minus_x, minus_y, post_delay=0.09)
                session.sleep(0.14)
                items = session.ocr()
                new_bill = parse_claim_bill(items)
                if new_bill is not None:
                    bill = new_bill

        # Safety verification before clicking 领取奖励 (click ONCE, never blind-retry debit!)
        items = session.ocr()
        if _dismiss_safe_if_idle_refill(session, items):
            return "aborted", 0, cur_idle
        final_bill = parse_claim_bill(items)
        if final_bill is None:
            logger.warning("Unable to re-verify claim bill before clicking 领取奖励; skipping claim safely.")
        elif final_bill.balance is not None and final_bill.cost > final_bill.balance:
            logger.warning("Claim cost (%d) exceeds balance (%d); skipping claim safely.", final_bill.cost, final_bill.balance)
        elif final_bill.shares > want_shares and final_bill.max_shares > 1:
            logger.warning(
                "Could not adjust shares down to %d (still %d); skipping claim safely to avoid overspend.",
                want_shares,
                final_bill.shares,
            )
        else:
            claim_btns = [b for t, b, _ in items if "领取奖励" in t and b[1] >= 560]
            if claim_btns:
                logger.info(
                    "Clicking 「领取奖励」 ONCE (shares=%d, cost=%d)...",
                    final_bill.shares,
                    final_bill.cost,
                )
                session.click_box(claim_btns[0], post_delay=1.8)
                # Verify receipt screen or updated balance (do NOT retry click!)
                for _ in range(12):
                    if session.stopping:
                        return "aborted", final_bill.cost, max(0, cur_idle - final_bill.cost)
                    r_items = session.ocr()
                    if _dismiss_safe_if_idle_refill(session, r_items):
                        return "aborted", 0, cur_idle
                    r_text = " ".join(t for t, _, _ in r_items)
                    r_bal = parse_idle_balance(r_items)
                    if "退出" in r_text and ("重新挑战" in r_text or "获得道具" in r_text) and "领取奖励" not in r_text:
                        spent = final_bill.cost
                        cur_idle = r_bal[0] if r_bal else max(0, cur_idle - spent)
                        status = "claimed"
                        items = r_items
                        logger.info("Claim verified on receipt! spent=%d, new_idle=%d/300", spent, cur_idle)
                        break
                    if r_bal is not None and final_bill.balance is not None and r_bal[0] == final_bill.balance - final_bill.cost:
                        spent = final_bill.cost
                        cur_idle = r_bal[0]
                        status = "claimed"
                        items = r_items
                        logger.info("Claim verified via balance delta! spent=%d, new_idle=%d/300", spent, cur_idle)
                        break
                    if "点击空白" in r_text:
                        w = session.grab().shape[1]
                        session.click(w // 2, 540, post_delay=0.8)
                        continue
                    session.sleep(0.5)
    else:
        # Explicitly skip claiming stamina reward (retry once if fade-in swallowed first click)
        for _ in range(2):
            skip_btns = [b for t, b, _ in items if "跳过" in t and b[1] >= 560]
            if not skip_btns:
                break
            logger.info("Clicking 「跳过」 (no idle-schedule spend needed).")
            session.click_box(skip_btns[0], post_delay=1.2)
            items = session.ocr()
            confirm_btns = [b for t, b, _ in items if ("确定" in t or "确认" in t) and b[1] >= 380]
            if confirm_btns:
                session.click_box(confirm_btns[0], post_delay=1.4)
                items = session.ocr()
            if not any("跳过" in t and b[1] >= 560 for t, b, _ in items):
                break

    # Exit back to Coffee Workshop menu cleanly (works for both receipt and post-skip screens)
    for _ in range(4):
        if session.stopping:
            break
        joined = " ".join(t for t, _, _ in items)
        if "日常营业" in joined and "峰值营业" in joined:
            break
        ex_btns = [b for t, b, _ in items if t == "退出" and b[1] >= 560]
        if ex_btns:
            session.click_box(ex_btns[0], post_delay=1.8)
            items = session.ocr()
            continue
        if "点击空白" in joined:
            w = session.grab().shape[1]
            session.click(w // 2, 540, post_delay=1.0)
            items = session.ocr()
            continue
        session.sleep(0.5)
        items = session.ocr()

    return status, spent, cur_idle
