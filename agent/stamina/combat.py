"""Combat loop, critically-damped reward beacon tracking, and settlement claiming."""

from __future__ import annotations

import re
import time

import cv2
from log_utils import get_logger
from win32_utils import (
    MOUSEEVENTF_LEFTDOWN,
    MOUSEEVENTF_LEFTUP,
    MOUSEEVENTF_MIDDLEDOWN,
    MOUSEEVENTF_MIDDLEUP,
    MOUSEEVENTF_RIGHTDOWN,
    MOUSEEVENTF_RIGHTUP,
    center_cursor_in_game_window,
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
from stamina.flash_detector import FlashReactionState, detect_attack_flash
from stamina.session import GameSession

logger = get_logger("Stamina")


def compute_beacon_yaw_step(
    beacon_x: int,
    screen_width: int,
    prev_err: int | None = None,
    *,
    beacon_y: int | None = None,
    screen_height: int = 720,
    deadzone_ratio: float = 0.045,
    walk_turn_ratio: float = 0.10,
) -> tuple[int, bool, int]:
    """Compute physically calibrated camera yaw step `(dx, should_walk, steps)` from beacon x-offset.

    Live UE5 Silver Palace calibration (step_delay=15ms):
      - Near center / close range: ~2.2-4.4 mouse counts per 720p pixel; using under-damped
        proportional gain prevents overshooting out of the narrow forward corridor.
      - Off-axis beacons clamp onto an inner HUD ellipse around |u| >= 0.34 (or bottom
        y >= 65% H when 180 deg behind the camera).
    Strict turn-first corridor:
      - Behind camera (beacon_y >= 65% screen height): immediate fast whip-turn (±2600 counts).
      - Deadzone (|u| <= 0.045, ±29px at 1280): dx=0, walk straight W.
      - Narrow forward corridor (0.045 < |u| <= 0.10, ±29..±64px): gentle correction
        (45..110 counts) while walking W so small offsets converge without overshooting.
      - Mid turn-in-place zone (0.10 < |u| < 0.34, ±64..±218px): strictly turn in place
        (should_walk=False, 200..760 counts) so 1 turn lands inside the narrow corridor.
      - Edge / HUD-clamp zone (|u| >= 0.34): rapid superlinear sweep (850..2200 counts);
        only when STILL at |u| >= 0.34 with same-sign error barely shrinking (HUD clamp),
        escalate to 2200 counts.
    Applies 0.50x damping whenever error flips sign across consecutive frames (overshoot guard).
    """
    cx = max(1, int(screen_width) // 2)
    err = int(beacon_x) - cx
    sign = 1 if err >= 0 else -1

    if beacon_y is not None and screen_height > 0 and int(beacon_y) >= int(screen_height * 0.65):
        return sign * 2600, False, 16

    u = min(1.0, abs(err) / float(cx))
    if u <= deadzone_ratio or err == 0:
        return 0, True, 0

    if u <= walk_turn_ratio:
        t = (u - deadzone_ratio) / max(1e-6, walk_turn_ratio - deadzone_ratio)
        mag = int(round(45 + t * 65))
        should_walk = True
        steps = 3
    elif u < 0.34:
        t = (u - walk_turn_ratio) / max(1e-6, 0.34 - walk_turn_ratio)
        mag = int(round(200 + (t**1.15) * 560))
        should_walk = False
        steps = max(4, min(10, int(round(mag / 85.0))))
    else:
        t = (u - 0.34) / 0.66
        mag = int(round(850 + (t**1.20) * 1350))
        should_walk = False
        steps = max(10, min(16, int(round(mag / 135.0))))

    if prev_err is not None and prev_err != 0:
        if err * prev_err < 0:
            mag = max(35, int(round(mag * 0.50)))
            steps = max(3, steps // 2)
        elif u >= 0.34 and abs(err) >= int(abs(prev_err) * 0.88):
            mag = min(2400, max(mag, 2200))
            steps = 16

    return sign * mag, should_walk, steps


def run_combat_until_finished(
    session: GameSession,
    auto_combat: bool = True,
    max_sec: float = 150.0,
    *,
    auto_parry: bool = True,
    auto_dodge: bool = True,
) -> bool:
    """Execute high-FPS preemptible combat (yellow-flash parry + red-flash dodge) until finished."""
    focus_game_window()
    t0 = time.monotonic()
    saw_combat = False
    last_progress_log = ""
    last_log_t = 0.0
    last_ocr_t = -10.0
    last_attack_t = 0.0
    last_skill_t = 0.0
    last_lock_t = -10.0
    pause_attack_until = 0.0
    flash_state = FlashReactionState()
    parry_count = 0
    dodge_count = 0

    try:
        while time.monotonic() - t0 < max_sec:
            if session.stopping:
                return False

            loop_t0 = time.monotonic()
            img = session.grab()
            now = time.monotonic()

            # 1. High-FPS visual enemy flash detection (~25-30 FPS, ~3ms/frame, preempts offense!)
            if auto_combat and (auto_parry or auto_dodge):
                flash = detect_attack_flash(img, detect_parry=auto_parry, detect_dodge=auto_dodge)
                if flash is not None and flash_state.should_trigger(flash.kind, now):
                    if flash.kind == "parry":
                        mouse_click_flag(MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, 0.05)
                        parry_count += 1
                        pause_attack_until = now + 0.22
                        logger.info(
                            "⚡ 检测到敌方黄光 (%d,%d, %dx%d) → 右键化解 (#%d)",
                            flash.cx,
                            flash.cy,
                            flash.h_span,
                            flash.v_span,
                            parry_count,
                        )
                    else:
                        session.press_key(VK_SHIFT, post_delay=0.04)
                        dodge_count += 1
                        pause_attack_until = now + 0.24
                        logger.info(
                            "⚡ 检测到敌方红光 (%d,%d, %dx%d) → Shift 闪避 (#%d)",
                            flash.cx,
                            flash.cy,
                            flash.h_span,
                            flash.v_span,
                            dodge_count,
                        )
                    continue

            # 2. Periodic OCR status check (~1.0s interval) without blocking fast flash reactions
            ocr_interval = 0.65 if not auto_combat else 1.05
            if now - last_ocr_t >= ocr_interval:
                last_ocr_t = now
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
                    if cur_prog != last_progress_log or (now - last_log_t > 8.0):
                        logger.info(
                            "Combat [%.1fs]: %s (parry=%d, dodge=%d)",
                            now - t0,
                            cur_prog,
                            parry_count,
                            dodge_count,
                        )
                        last_progress_log = cur_prog
                        last_log_t = now

                if has_victory:
                    logger.info(
                        "Victory banner detected in %.1fs! (parry=%d, dodge=%d)",
                        now - t0,
                        parry_count,
                        dodge_count,
                    )
                    session.sleep(1.0)
                    return True

                if saw_combat and has_world:
                    logger.info(
                        "Combat completed & returned to arena world in %.1fs! (parry=%d, dodge=%d)",
                        now - t0,
                        parry_count,
                        dodge_count,
                    )
                    session.sleep(0.8)
                    return True

                if not saw_combat and has_world and (now - t0 > 18.0):
                    if any("领取奖励" in t for t in texts):
                        return True
                    logger.warning("Timed out waiting for combat HUD to appear.")
                    return False

                # Central text-prompt fallback (in case simplified-mode prompt is active)
                if auto_combat and (auto_parry or auto_dodge):
                    right_cut = int(img.shape[1] * 0.74)
                    central_parry = auto_parry and any("化解" in t and b[0] < right_cut for t, b, _ in items)
                    central_dodge = auto_dodge and any("闪避" in t and b[0] < right_cut for t, b, _ in items)
                    if central_parry and flash_state.should_trigger("parry", now):
                        mouse_click_flag(MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, 0.05)
                        parry_count += 1
                        pause_attack_until = now + 0.20
                    elif central_dodge and flash_state.should_trigger("dodge", now):
                        session.press_key(VK_SHIFT, post_delay=0.04)
                        dodge_count += 1
                        pause_attack_until = now + 0.22

            if not auto_combat:
                session.sleep(0.25)
                continue

            # 3. Non-blocking offensive actions interleaved between high-FPS visual checks
            if now - last_lock_t >= 2.2:
                mouse_click_flag(MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP, 0.025)
                last_lock_t = now

            if now >= pause_attack_until:
                if now - last_skill_t >= 1.8:
                    session.press_key(VK_E, post_delay=0.04)
                    session.press_key(VK_Q, post_delay=0.04)
                    last_skill_t = now
                elif now - last_attack_t >= 0.11:
                    mouse_click_flag(MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, 0.045)
                    last_attack_t = now

            # Maintain ~25-30 FPS pacing without hogging CPU
            elapsed = time.monotonic() - loop_t0
            if elapsed < 0.032:
                time.sleep(0.032 - elapsed)

        logger.warning("Combat exceeded safety timeout (%.1fs).", max_sec)
        return False
    finally:
        session.release_all_inputs()


def track_and_open_reward_beacon(session: GameSession, max_steps: int = 45) -> bool:
    """Strict turn-first dynamic yaw steering toward reward book marker until 「F 领取奖励」."""
    focus_game_window()
    center_cursor_in_game_window()
    session.sleep(0.15)
    if session.book_tpl is None:
        logger.warning("reward_book_marker.png template missing, falling back to straight W approach.")

    stuck_turns = 0
    turn_streak = 0
    yaw_stall_streak = 0
    forward_stuck = 0
    unstuck_count = 0
    last_w_pos: tuple[int, int] | None = None
    prev_err: int | None = None
    prev_turn_bx: int | None = None
    prev_turn_img = None

    try:
        for step in range(max_steps):
            if session.stopping:
                return False

            img = session.grab()
            h, w = img.shape[:2]
            cx_screen = w // 2

            # Run fast template detection first so large-angle in-place turns skip heavy OCR.
            book = session.detect_reward_book(img)
            if book is not None and book[2] >= 0.60:
                bx, by, _ = book
                err = bx - cx_screen
                dx, should_walk, yaw_steps = compute_beacon_yaw_step(
                    bx, w, prev_err=prev_err, beacon_y=by, screen_height=h
                )
                if not should_walk:
                    stuck_turns = 0
                    if prev_turn_bx is not None and abs(bx - prev_turn_bx) < 6:
                        yaw_stall_streak += 1
                    else:
                        yaw_stall_streak = 0

                    if yaw_stall_streak >= 2:
                        img_diff = (
                            float(cv2.absdiff(prev_turn_img, img).mean())
                            if prev_turn_img is not None and prev_turn_img.shape == img.shape
                            else 0.0
                        )
                        if img_diff < 3.0:
                            logger.warning(
                                "Beacon step %d: 连续 %d 步大角度转向后视角未响应 (bx=%d, |Δbx|=%d, diff=%.1f)，尝试恢复窗口聚焦...",
                                step,
                                yaw_stall_streak,
                                bx,
                                abs(bx - prev_turn_bx) if prev_turn_bx is not None else 0,
                                img_diff,
                            )
                            focus_game_window()
                            center_cursor_in_game_window()
                            session.sleep(0.20)
                        else:
                            logger.info(
                                "Beacon step %d: 图标贴在 HUD 椭圆边缘 (bx=%d, |Δbx|=%d, 画面已转动 diff=%.1f)，继续大幅扫角",
                                step,
                                bx,
                                abs(bx - prev_turn_bx) if prev_turn_bx is not None else 0,
                                img_diff,
                            )
                        yaw_stall_streak = 0

                    if turn_streak >= 8:
                        logger.warning(
                            "Beacon step %d: 连续原地转向 %d 步仍未收敛 (bx=%d, err=%+d)，重新聚焦并轻退脱困...",
                            step,
                            turn_streak,
                            bx,
                            err,
                        )
                        focus_game_window()
                        center_cursor_in_game_window()
                        session.hold_key(VK_S, 0.25)
                        turn_streak = 0
                        prev_err = None
                        prev_turn_bx = None
                        prev_turn_img = None
                        session.sleep(0.15)
                        continue

                    logger.info(
                        "Beacon step %d: pos=(%d,%d) err=%+d -> dx=%+d should_walk=False steps=%d",
                        step,
                        bx,
                        by,
                        err,
                        dx,
                        yaw_steps,
                    )
                    prev_turn_bx = bx
                    prev_turn_img = img
                    turn_camera_yaw(dx, steps=yaw_steps, step_delay=0.015)
                    turn_streak += 1
                    prev_err = err
                    session.sleep(0.12)
                    last_w_pos = None
                    forward_stuck = 0
                    continue

            # Check if reward modal is open or 「F 领取奖励」 prompt is reachable.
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

            if book is None:
                session.hold_key(VK_W, 0.30)
                session.sleep(0.10)
                continue

            bx, by, max_val = book
            if max_val < 0.60:
                stuck_turns += 1
                turn_streak = 0
                yaw_stall_streak = 0
                forward_stuck = 0
                last_w_pos = None
                prev_err = None
                prev_turn_bx = None
                prev_turn_img = None
                if stuck_turns % 4 == 0:
                    session.hold_key(VK_S, 0.35)
                    session.press_key(VK_SPACE, post_delay=0.15)
                logger.info("Beacon step %d: 视野未发现宝箱标 (val=%.2f) -> 盲搜右转 +2600", step, max_val)
                turn_camera_yaw(2600, steps=16, step_delay=0.015)
                session.sleep(0.12)
                continue

            stuck_turns = 0
            err = bx - cx_screen
            dx, _should_walk, yaw_steps = compute_beacon_yaw_step(
                bx, w, prev_err=prev_err, beacon_y=by, screen_height=h
            )
            prev_err = err
            turn_streak = 0
            yaw_stall_streak = 0
            prev_turn_bx = None
            prev_turn_img = None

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
                prev_err = None
                phase = unstuck_count % 3
                if phase == 1:
                    logger.info("Obstacle detected at step %d -> vaulting forward (W + Space)", step)
                    session.jump_forward(0.55)
                elif phase == 2:
                    logger.info("Obstacle detected at step %d -> back + strafe right + jump", step)
                    session.hold_key(VK_S, 0.35)
                    session.hold_key(VK_D, 0.65)
                    session.jump_forward(0.50)
                else:
                    logger.info("Obstacle detected at step %d -> back + strafe left + jump", step)
                    session.hold_key(VK_S, 0.35)
                    session.hold_key(VK_A, 0.65)
                    session.jump_forward(0.50)
                session.sleep(0.10)
            else:
                logger.info(
                    "Beacon step %d: pos=(%d,%d) err=%+d -> dx=%+d should_walk=True (W 0.30s)",
                    step,
                    bx,
                    by,
                    err,
                    dx,
                )
                if dx != 0:
                    turn_camera_yaw(dx, steps=max(3, yaw_steps), step_delay=0.015)
                session.hold_key(VK_W, 0.30)
                session.sleep(0.08)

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
