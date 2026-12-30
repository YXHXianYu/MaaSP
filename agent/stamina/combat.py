"""Combat loop, critically-damped reward beacon tracking, and settlement claiming."""

from __future__ import annotations

import time

import cv2
from log_utils import get_backend_file_logger, get_logger
from win32_utils import (
    MOUSEEVENTF_LEFTDOWN,
    MOUSEEVENTF_LEFTUP,
    MOUSEEVENTF_MIDDLEDOWN,
    MOUSEEVENTF_MIDDLEUP,
    MOUSEEVENTF_RIGHTDOWN,
    MOUSEEVENTF_RIGHTUP,
    SCAN_1,
    SCAN_2,
    SCAN_3,
    SCAN_4,
    SCAN_E,
    SCAN_LSHIFT,
    SCAN_Q,
    SCAN_W,
    VK_1,
    VK_2,
    VK_3,
    VK_4,
    VK_LSHIFT,
    center_cursor_in_game_window,
    focus_game_window,
    mouse_click_flag,
    send_key_tap,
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
    VK_SPACE,
    VK_W,
)
from stamina.flash_detector import FlashReactionState, detect_attack_flash
from stamina.hp_monitor import CombatHpMonitor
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


def _execute_parry(now: float) -> float:
    """Trigger Right-Click parry via SendInput and return new offense-pause deadline."""
    mouse_click_flag(MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, 0.075)
    return now + 0.35


def _execute_dodge(now: float) -> float:
    """Trigger Left-Shift dodge via SendInput hardware scancode and return offense-pause deadline."""
    send_key_tap(VK_LSHIFT, SCAN_LSHIFT, 0.075)
    return now + 0.28


_PARTY_SLOT_KEYS = (
    (VK_1, SCAN_1),
    (VK_2, SCAN_2),
    (VK_3, SCAN_3),
    (VK_4, SCAN_4),
)


def run_combat_until_finished(
    session: GameSession,
    auto_combat: bool = True,
    max_sec: float = 200.0,
    *,
    auto_parry: bool = True,
    auto_dodge: bool = True,
) -> bool:
    """Execute high-FPS preemptible combat (yellow-flash parry + red-flash dodge) until finished."""
    focus_game_window()
    center_cursor_in_game_window()
    t0 = time.monotonic()
    saw_combat = False
    locked_on = False
    last_progress_log = ""
    last_log_t = 0.0
    last_ocr_t = -10.0
    ocr_slot = 0
    last_prompt_ocr_t = -10.0
    last_attack_t = 0.0
    last_e_t = 0.0
    last_q_t = 0.0
    last_step_w_t = t0
    last_swap_t = t0
    swap_idx = 0
    pause_attack_until = 0.0
    flash_state = FlashReactionState()
    hp_monitor = CombatHpMonitor(start_t=t0, sample_interval_sec=0.5)
    parry_count = 0
    dodge_count = 0
    combat_debug_logger = get_backend_file_logger("Combat", "maasp-combat.log")
    combat_debug_logger.info(
        "=== Combat start (auto=%s, parry=%s, dodge=%s) ===",
        auto_combat,
        auto_parry,
        auto_dodge,
    )

    try:
        while time.monotonic() - t0 < max_sec:
            if session.stopping:
                return False

            loop_t0 = time.monotonic()
            img = session.grab()
            now = time.monotonic()

            # 1. High-FPS visual enemy flash detection (~30 FPS, ~4ms/frame, preempts offense!)
            if auto_combat and (auto_parry or auto_dodge):
                flash = detect_attack_flash(img, detect_parry=auto_parry, detect_dodge=auto_dodge)
                had_pending = flash_state.has_pending_dodge
                action, det = flash_state.observe(flash, now)

                # The moment a red flash arms a delayed dodge, pause offensive spam immediately
                # so the character is not stuck mid-attack when Shift fires ~180ms later.
                if not had_pending and flash_state.has_pending_dodge:
                    pause_attack_until = max(pause_attack_until, now + flash_state.dodge_delay_sec + 0.12)
                    hp_monitor.snapshot_armed_dodge(now, img)
                    if flash is not None:
                        logger.info(
                            "⚡ 检测到敌方红光 (%d,%d, %dx%d) → 准备 %.0fms 后 Shift 闪避",
                            flash.cx,
                            flash.cy,
                            flash.h_span,
                            flash.v_span,
                            flash_state.dodge_delay_sec * 1000,
                        )

                if action == "parry":
                    pause_attack_until = _execute_parry(now)
                    parry_count += 1
                    hp_monitor.record_defense("parry", parry_count, now, img)
                    cx, cy = (det.cx, det.cy) if det else (0, 0)
                    hs, vs = (det.h_span, det.v_span) if det else (0, 0)
                    combat_debug_logger.info(
                        "[Act] %.1fs parry#%d flash=(%d,%d %dx%d)",
                        now - t0,
                        parry_count,
                        cx,
                        cy,
                        hs,
                        vs,
                    )
                    logger.info(
                        "⚡ 检测到敌方黄光 (%d,%d, %dx%d) → 右键化解 (#%d)",
                        cx,
                        cy,
                        hs,
                        vs,
                        parry_count,
                    )
                    continue
                if action == "dodge":
                    pause_attack_until = _execute_dodge(now)
                    dodge_count += 1
                    hp_monitor.record_defense("dodge", dodge_count, now, img)
                    cx, cy = (det.cx, det.cy) if det else (0, 0)
                    hs, vs = (det.h_span, det.v_span) if det else (0, 0)
                    combat_debug_logger.info(
                        "[Act] %.1fs dodge#%d flash=(%d,%d %dx%d)",
                        now - t0,
                        dodge_count,
                        cx,
                        cy,
                        hs,
                        vs,
                    )
                    logger.info(
                        "⚡ 触发敌方红光闪避 (%d,%d, %dx%d) → Left-Shift 闪避 (#%d)",
                        cx,
                        cy,
                        hs,
                        vs,
                        dodge_count,
                    )
                    continue

                # Fast below-character prompt check (only when not waiting on pending dodge)
                if not flash_state.has_pending_dodge and (now - last_prompt_ocr_t) >= 0.22:
                    h_img, w_img = img.shape[:2]
                    px0 = max(0, w_img // 2 - 75)
                    py0 = int(h_img * 0.61)
                    pw, ph = 150, 82
                    patch = img[py0 : min(h_img, py0 + ph), px0 : min(w_img, px0 + pw)]
                    # Cheap pixel pre-filter (~0.1ms): only OCR tiny ROI if bright text pixels exist
                    if patch.size > 0 and int((patch.max(axis=2) >= 220).sum()) >= 75:
                        last_prompt_ocr_t = now
                        p_items = session.ocr(img, roi=[px0, py0, pw, ph])
                        p_text = " ".join(t for t, _, _ in p_items)
                        if auto_parry and "化解" in p_text and flash_state.should_trigger("parry", now):
                            pause_attack_until = _execute_parry(now)
                            parry_count += 1
                            hp_monitor.record_defense("parry", parry_count, now, img)
                            combat_debug_logger.info("[Act] %.1fs parry#%d prompt", now - t0, parry_count)
                            logger.info("⚡ 检测到中央提示「化解」 → 右键化解 (#%d)", parry_count)
                            continue
                        if auto_dodge and "闪避" in p_text and flash_state.should_trigger("dodge", now):
                            pause_attack_until = _execute_dodge(now)
                            dodge_count += 1
                            hp_monitor.record_defense("dodge", dodge_count, now, img)
                            combat_debug_logger.info("[Act] %.1fs dodge#%d prompt", now - t0, dodge_count)
                            logger.info("⚡ 检测到中央提示「闪避」 → Left-Shift 闪避 (#%d)", dodge_count)
                            continue

            # 1b. Backend-file-only 0.5s HP telemetry & defense check (<0.1ms; never spams MXU UI)
            for hp_line in hp_monitor.update(img, now):
                combat_debug_logger.info("%s", hp_line)

            # 2. Staggered micro-ROI OCR status checks (~15ms each instead of ~250ms full-screen!)
            # Skip OCR completely while a red dodge timer is pending so reaction latency stays <35ms.
            ocr_interval = 0.55 if not auto_combat else 0.48
            if not flash_state.has_pending_dodge and (now - last_ocr_t >= ocr_interval):
                last_ocr_t = now
                h_img, w_img = img.shape[:2]
                slot = ocr_slot % 3
                ocr_slot += 1

                if slot == 0:
                    # Top-left objective ('击败所有敌人')
                    items = session.ocr(img, roi=[0, 120, min(360, w_img), 140])
                    texts = [t for t, _, _ in items]
                    defeat_texts = [t for t in texts if "击败" in t]
                    if defeat_texts:
                        saw_combat = True
                        cur_prog = defeat_texts[0]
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
                elif slot == 1:
                    # Center banner ('历练完成' / '历练成功' / '挑战成功' / '战斗失败') + safety refill modal check
                    cx0 = max(0, w_img // 2 - 260)
                    items = session.ocr(img, roi=[cx0, 140, min(520, w_img - cx0), 260])
                    if session.dismiss_safe_if_refill(items):
                        return False
                    if any(("历练完成" in t or "历练成功" in t or "挑战成功" in t) for t, _, _ in items):
                        hp_summary = hp_monitor.summary()
                        combat_debug_logger.info(
                            "=== Combat end (banner, %.1fs, parry=%d, dodge=%d, %s) ===",
                            now - t0,
                            parry_count,
                            dodge_count,
                            hp_summary,
                        )
                        logger.info(
                            "Victory banner detected in %.1fs! (parry=%d, dodge=%d, %s)",
                            now - t0,
                            parry_count,
                            dodge_count,
                            hp_summary,
                        )
                        session.sleep(1.0)
                        return True
                    if any(("战斗失败" in t or "挑战失败" in t) for t, _, _ in items):
                        hp_summary = hp_monitor.summary()
                        combat_debug_logger.info(
                            "=== Combat end (defeat, %.1fs, parry=%d, dodge=%d, %s) ===",
                            now - t0,
                            parry_count,
                            dodge_count,
                            hp_summary,
                        )
                        logger.warning(
                            "Combat defeat detected in %.1fs! Clicking 「复苏」... (parry=%d, dodge=%d, %s)",
                            now - t0,
                            parry_count,
                            dodge_count,
                            hp_summary,
                        )
                        rev_x0 = max(0, w_img // 2 - 180)
                        rev_items = session.ocr(img, roi=[rev_x0, max(0, h_img - 105), min(360, w_img - rev_x0), 90])
                        rev_box = next((b for t, b, _ in rev_items if "复苏" in t), None)
                        if rev_box is not None:
                            session.click_box(rev_box)
                        else:
                            session.click(w_img // 2, int(h_img * 0.915))
                        session.sleep(2.5)
                        return False
                else:
                    # Bottom-right Main World HUD ('功能轮盘') — 16:10 safe (w=0)
                    rx0 = max(0, w_img - 260)
                    items = session.ocr(img, roi=[rx0, max(0, h_img - 100), 0, 0])
                    has_world = session.is_main_world(items)
                    if saw_combat and has_world:
                        hp_summary = hp_monitor.summary()
                        combat_debug_logger.info(
                            "=== Combat end (arena, %.1fs, parry=%d, dodge=%d, %s) ===",
                            now - t0,
                            parry_count,
                            dodge_count,
                            hp_summary,
                        )
                        logger.info(
                            "Combat completed & returned to arena world in %.1fs! (parry=%d, dodge=%d, %s)",
                            now - t0,
                            parry_count,
                            dodge_count,
                            hp_summary,
                        )
                        session.sleep(0.8)
                        return True
                    if not saw_combat and has_world and (now - t0 > 18.0):
                        full_items = session.ocr(img)
                        if any("领取奖励" in t for t, _, _ in full_items):
                            return True
                        logger.warning("Timed out waiting for combat HUD to appear.")
                        return False

            if not auto_combat:
                session.sleep(0.20)
                continue

            # 3. Non-blocking offensive actions interleaved between high-FPS visual checks
            if not flash_state.has_pending_dodge:
                # Middle-click toggles lock-on; click ONCE after combat begins (do not toggle off every 2.5s!)
                if not locked_on and (saw_combat or (now - t0 >= 1.5)):
                    mouse_click_flag(MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP, 0.03)
                    locked_on = True

                if now >= pause_attack_until:
                    if now - last_swap_t >= 8.5:
                        swap_idx = (swap_idx + 1) % len(_PARTY_SLOT_KEYS)
                        vk_slot, scan_slot = _PARTY_SLOT_KEYS[swap_idx]
                        send_key_tap(vk_slot, scan_slot, 0.035)
                        last_swap_t = now
                        # Immediately allow incoming teammate to fire Ultimate (Q) and Skill (E)
                        last_q_t = 0.0
                        last_e_t = 0.0
                    elif now - last_q_t >= 4.0:
                        send_key_tap(VK_Q, SCAN_Q, 0.035)
                        last_q_t = now
                    elif now - last_e_t >= 2.4:
                        send_key_tap(VK_E, SCAN_E, 0.035)
                        last_e_t = now
                    elif now - last_step_w_t >= 3.0:
                        # Brief forward gap-close so melee characters stay in attack range after dodges/leaps
                        send_key_tap(VK_W, SCAN_W, 0.16)
                        last_step_w_t = now
                    elif now - last_attack_t >= 0.12:
                        mouse_click_flag(MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, 0.04)
                        last_attack_t = now

            # Maintain ~30 FPS pacing without hogging CPU
            elapsed = time.monotonic() - loop_t0
            if elapsed < 0.028:
                time.sleep(0.028 - elapsed)

        hp_summary = hp_monitor.summary()
        combat_debug_logger.info("=== Combat timeout (%.1fs, %s) ===", max_sec, hp_summary)
        logger.warning("Combat exceeded safety timeout (%.1fs, %s).", max_sec, hp_summary)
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
    miss_streak = 0
    last_turn_sign = 1
    turn_streak = 0
    yaw_stall_streak = 0
    forward_stuck = 0
    unstuck_count = 0
    last_w_pos: tuple[int, int] | None = None
    prev_w_img = None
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
            # Hysteresis: 0.62 to acquire fresh, 0.56 to continue tracking an already-locked beacon.
            book = session.detect_reward_book(img)
            detect_thresh = 0.56 if prev_err is not None else 0.62
            if book is not None and book[2] >= detect_thresh:
                bx, by, _ = book
                err = bx - cx_screen
                dx, should_walk, yaw_steps = compute_beacon_yaw_step(
                    bx, w, prev_err=prev_err, beacon_y=by, screen_height=h
                )
                if not should_walk:
                    stuck_turns = 0
                    miss_streak = 0
                    if dx != 0:
                        last_turn_sign = 1 if dx > 0 else -1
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
                    prev_w_img = None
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
            if max_val < detect_thresh:
                miss_streak += 1
                if miss_streak == 1 and prev_err is not None:
                    # Single-frame score dip: never violently whip camera! If nearly centered, step gently
                    # forward (icon often rises off top edge right before 「F 领取奖励」 appears).
                    if abs(prev_err) <= 180:
                        logger.info(
                            "Beacon step %d: 单帧丢失宝箱标 (val=%.2f, prev_err=%+d) -> 轻步前探 W 0.22s",
                            step,
                            max_val,
                            prev_err,
                        )
                        session.hold_key(VK_W, 0.22)
                    else:
                        logger.info(
                            "Beacon step %d: 单帧丢失宝箱标 (val=%.2f, prev_err=%+d) -> 暂停复采",
                            step,
                            max_val,
                            prev_err,
                        )
                    session.sleep(0.12)
                    continue

                stuck_turns += 1
                turn_streak = 0
                yaw_stall_streak = 0
                forward_stuck = 0
                last_w_pos = None
                prev_w_img = None
                prev_err = None
                prev_turn_bx = None
                prev_turn_img = None
                if stuck_turns % 4 == 0:
                    session.hold_key(VK_S, 0.35)
                    session.press_key(VK_SPACE, post_delay=0.15)
                sweep_dx = last_turn_sign * 1800
                logger.info("Beacon step %d: 视野未发现宝箱标 (val=%.2f) -> 盲搜扫角 %+d", step, max_val, sweep_dx)
                turn_camera_yaw(sweep_dx, steps=12, step_delay=0.015)
                session.sleep(0.12)
                continue

            stuck_turns = 0
            miss_streak = 0
            err = bx - cx_screen
            dx, _should_walk, yaw_steps = compute_beacon_yaw_step(
                bx, w, prev_err=prev_err, beacon_y=by, screen_height=h
            )
            if dx != 0:
                last_turn_sign = 1 if dx > 0 else -1
            prev_err = err
            turn_streak = 0
            yaw_stall_streak = 0
            prev_turn_bx = None
            prev_turn_img = None

            if last_w_pos is not None:
                # Only count as obstacle-stuck when BOTH icon position barely moved (|Δx|<10, |Δy|<6)
                # AND the 3D scene itself froze (mean frame diff < 4.5); normal straight walking moves
                # `by` steadily by ~6..14px per 0.30s W step and must NEVER trigger obstacle vaulting!
                w_img_diff = (
                    float(cv2.absdiff(prev_w_img, img).mean())
                    if prev_w_img is not None and prev_w_img.shape == img.shape
                    else 0.0
                )
                if abs(bx - last_w_pos[0]) < 10 and abs(by - last_w_pos[1]) < 6 and w_img_diff < 4.5:
                    forward_stuck += 1
                else:
                    forward_stuck = 0
            last_w_pos = (bx, by)
            prev_w_img = img

            if forward_stuck >= 3:
                unstuck_count += 1
                forward_stuck = 0
                last_w_pos = None
                prev_w_img = None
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
