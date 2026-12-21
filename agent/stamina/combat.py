"""Combat loop, critically-damped reward beacon tracking, and settlement claiming."""

from __future__ import annotations

import re
import time

from log_utils import get_logger
from win32_utils import (
    MOUSEEVENTF_LEFTDOWN,
    MOUSEEVENTF_LEFTUP,
    MOUSEEVENTF_MIDDLEDOWN,
    MOUSEEVENTF_MIDDLEUP,
    MOUSEEVENTF_RIGHTDOWN,
    MOUSEEVENTF_RIGHTUP,
    focus_game_window,
    mouse_click_flag,
    turn_camera_yaw,
)

from stamina.catalog import (
    VK_A,
    VK_D,
    VK_E,
    VK_ESC,
    VK_F,
    VK_Q,
    VK_S,
    VK_SHIFT,
    VK_SPACE,
    VK_W,
)
from stamina.session import GameSession

logger = get_logger("Stamina")


def run_combat_until_finished(
    session: GameSession,
    auto_combat: bool = True,
    max_sec: float = 150.0,
) -> bool:
    """Execute combat (or wait if auto_combat=False) until combat finishes and world HUD returns."""
    focus_game_window()
    t0 = time.monotonic()
    saw_combat = False
    last_progress_log = ""
    last_log_t = 0.0

    try:
        while time.monotonic() - t0 < max_sec:
            if session.stopping:
                return False

            img = session.grab()
            items = session.ocr(img)
            texts = [t for t, _, _ in items]

            if session.dismiss_safe_if_refill(items):
                return False

            defeat_texts = [t for t in texts if "击败" in t]
            has_timer = any(re.search(r"\d{2}:\d{2}\.\d{2}", t) for t in texts)
            has_world = session.is_main_world(items)
            has_victory = any(("历练完成" in t or "历练成功" in t or "挑战成功" in t) for t in texts)

            if defeat_texts or has_timer:
                saw_combat = True
                cur_prog = defeat_texts[0] if defeat_texts else "战斗中"
                if cur_prog != last_progress_log or (time.monotonic() - last_log_t > 8.0):
                    logger.info("Combat [%.1fs]: %s", time.monotonic() - t0, cur_prog)
                    last_progress_log = cur_prog
                    last_log_t = time.monotonic()

            if has_victory:
                logger.info("Victory banner detected in %.1fs!", time.monotonic() - t0)
                session.sleep(1.0)
                return True

            if saw_combat and has_world:
                logger.info("Combat completed & returned to arena world in %.1fs!", time.monotonic() - t0)
                session.sleep(0.8)
                return True

            if not saw_combat and has_world and (time.monotonic() - t0 > 18.0):
                if any("领取奖励" in t for t in texts):
                    return True
                logger.warning("Timed out waiting for combat HUD to appear.")
                return False

            if not auto_combat:
                session.sleep(0.6)
                continue

            # 1. Middle-click lock-on
            mouse_click_flag(MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP, 0.03)

            # 2. Central parry/dodge prompt (ignore right-side static legend on 16:9 & 16:10)
            right_cut = int(img.shape[1] * 0.74)
            central_parry = any("化解" in t and b[0] < right_cut for t, b, _ in items)
            central_dodge = any("闪避" in t and b[0] < right_cut for t, b, _ in items)
            if central_parry:
                mouse_click_flag(MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, 0.05)
            elif central_dodge:
                session.press_key(VK_SHIFT, post_delay=0.05)

            # 3. Left-click combo burst (~1.3s)
            for _ in range(10):
                if session.stopping:
                    return False
                mouse_click_flag(MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, 0.07)
                time.sleep(0.055)

            # 4. Trigger skill E and ultimate Q
            session.press_key(VK_E, post_delay=0.10)
            session.press_key(VK_Q, post_delay=0.10)

        logger.warning("Combat exceeded safety timeout (%.1fs).", max_sec)
        return False
    finally:
        session.release_all_inputs()


def track_and_open_reward_beacon(session: GameSession, max_steps: int = 45) -> bool:
    """Critically-damped yaw steering toward white book marker + obstacle unstuck until 「F 领取奖励」."""
    focus_game_window()
    if session.book_tpl is None:
        logger.warning("reward_book_marker.png template missing, falling back to straight W approach.")

    stuck_turns = 0
    turn_streak = 0
    forward_stuck = 0
    unstuck_count = 0
    last_w_pos: tuple[int, int] | None = None

    try:
        for step in range(max_steps):
            if session.stopping:
                return False

            img = session.grab()
            _, w = img.shape[:2]
            cx_screen = w // 2

            full_check = session.ocr(img, roi=[int(w * 0.20), 150, int(w * 0.55), 420])
            if any("可消耗精力" in t for t, _, _ in full_check):
                logger.info("Reward claim modal already open.")
                return True

            inter = session.ocr(img, roi=[int(w * 0.40), 250, int(w * 0.42), 230])
            if any(("领取奖励" in t or ("领取" in t and "奖励" in t)) for t, _, _ in inter):
                logger.info("Reached 「F 领取奖励」 at step %d! Pressing F...", step)
                for _ in range(2):
                    session.press_key(VK_F, post_delay=1.8)
                    modal = session.ocr()
                    if any("可消耗精力" in t or "获取奖励" in t for t, _, _ in modal):
                        return True

            book = session.detect_reward_book(img)
            if book is None:
                session.hold_key(VK_W, 0.35)
                session.sleep(0.12)
                continue

            bx, by, max_val = book
            if max_val < 0.60:
                stuck_turns += 1
                turn_streak = 0
                forward_stuck = 0
                last_w_pos = None
                if stuck_turns % 4 == 0:
                    session.hold_key(VK_S, 0.40)
                    session.press_key(VK_SPACE, post_delay=0.15)
                turn_camera_yaw(420, steps=10)
                session.sleep(0.12)
                continue

            stuck_turns = 0
            err = bx - cx_screen
            if abs(err) > 125 and not (turn_streak >= 2 and abs(err) <= 220):
                dx = max(-420, min(420, int(err * 0.72)))
                turn_camera_yaw(dx, steps=8)
                turn_streak += 1
                session.sleep(0.08)
                last_w_pos = None
                forward_stuck = 0
            else:
                turn_streak = 0
                if last_w_pos is not None:
                    if abs(bx - last_w_pos[0]) < 24 and abs(by - last_w_pos[1]) < 18:
                        forward_stuck += 1
                    else:
                        forward_stuck = 0
                last_w_pos = (bx, by)

                if forward_stuck >= 3:
                    unstuck_count += 1
                    forward_stuck = 0
                    last_w_pos = None
                    phase = unstuck_count % 3
                    if phase == 1:
                        logger.info("Obstacle detected at step %d -> vaulting forward (W + Space)", step)
                        session.jump_forward(0.60)
                    elif phase == 2:
                        logger.info("Obstacle detected at step %d -> back + strafe right + jump", step)
                        session.hold_key(VK_S, 0.35)
                        session.hold_key(VK_D, 0.65)
                        session.jump_forward(0.55)
                    else:
                        logger.info("Obstacle detected at step %d -> back + strafe left + jump", step)
                        session.hold_key(VK_S, 0.35)
                        session.hold_key(VK_A, 0.65)
                        session.jump_forward(0.55)
                    session.sleep(0.12)
                else:
                    if abs(err) > 55:
                        turn_camera_yaw(max(-160, min(160, int(err * 0.45))), steps=4)
                    session.hold_key(VK_W, 0.38)
                    session.sleep(0.10)

        logger.warning("Could not reach 「F 领取奖励」 within %d steps.", max_steps)
        return False
    finally:
        session.release_all_inputs()


def claim_reward_modal(
    session: GameSession,
    remaining_budget: int,
    prefer_double: bool,
) -> tuple[bool, int, int | None]:
    """Select x2 (60) or x1 (30) on the reward modal and click 「领取奖励」."""
    items = session.ocr()
    if session.dismiss_safe_if_refill(items):
        return False, 0, None

    stamina_info = session.parse_stamina(items)
    cur_stamina = stamina_info[0] if stamina_info else None
    if cur_stamina is not None:
        logger.info("Reward modal stamina: %d/%d (remaining budget=%d)", cur_stamina, stamina_info[1], remaining_budget)

    effective_avail = min(cur_stamina, remaining_budget) if cur_stamina is not None else remaining_budget
    if effective_avail < 30:
        logger.info("Available stamina/budget (%d) < 30; closing reward modal safely.", effective_avail)
        session.press_key(VK_ESC, post_delay=1.0)
        return False, 0, cur_stamina

    want_double = prefer_double and effective_avail >= 60
    x2_boxes = [b for t, b, _ in items if ("60" in t and "2倍" in t) or "x60" in t.lower()]
    x1_boxes = [b for t, b, _ in items if ("30" in t and "获取奖励" in t) or "x30" in t.lower()]

    if want_double and x2_boxes:
        logger.info("Selecting x2 (消耗 60 获取 2 倍奖励)")
        session.click_box(x2_boxes[0], post_delay=0.5)
        cost = 60
    elif x1_boxes:
        logger.info("Selecting x1 (消耗 30 获取奖励)")
        session.click_box(x1_boxes[0], post_delay=0.5)
        cost = 30
    else:
        logger.info("Defaulting to x1 (30 stamina)")
        session.click(600, 318, post_delay=0.5)
        cost = 30

    items2 = session.ocr()
    if session.dismiss_safe_if_refill(items2):
        return False, 0, cur_stamina

    confirm_boxes = [b for t, b, _ in items2 if "领取奖励" in t and b[1] >= 460 and b[0] >= 620]
    if confirm_boxes:
        session.click_box(confirm_boxes[0], post_delay=2.2)
    else:
        session.click(755, 508, post_delay=2.2)

    for _ in range(6):
        if session.stopping:
            return True, cost, (cur_stamina - cost) if cur_stamina is not None else None
        post = session.ocr()
        if session.dismiss_safe_if_refill(post):
            return False, 0, cur_stamina
        if any(("历练成功" in t or "退出历练" in t or "再来一次" in t) for t, _, _ in post):
            after = (cur_stamina - cost) if cur_stamina is not None else None
            logger.info("Reward claimed successfully! Cost=%d, est_remaining=%s", cost, after)
            return True, cost, after
        session.sleep(0.6)

    after = (cur_stamina - cost) if cur_stamina is not None else None
    logger.info("Post-claim settlement banner not explicit, continuing safely (cost=%d).", cost)
    return True, cost, after


def handle_settlement_continue_or_exit(session: GameSession, want_again: bool) -> str:
    """On 「历练成功」 page, click 「再来一次」 or 「退出历练」."""
    items = session.ocr()
    if session.dismiss_safe_if_refill(items):
        return "exited"

    if want_again:
        again_boxes = [b for t, b, _ in items if "再来一次" in t and b[1] >= 580]
        if again_boxes:
            logger.info("Clicking 「再来一次」 for next run...")
            session.click_box(again_boxes[0], post_delay=2.2)
            return "again"

    exit_boxes = [b for t, b, _ in items if "退出历练" in t and b[1] >= 580]
    if exit_boxes:
        logger.info("Clicking 「退出历练」 to return to Main World...")
        session.click_box(exit_boxes[0], post_delay=2.0)
        return "exited"

    session.ensure_main_world()
    return "exited"
