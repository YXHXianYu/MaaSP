"""Navigation helpers: Esc -> 城中动向 -> 万能事务 -> 咖啡工坊 -> counter -> menu mode selection."""

from __future__ import annotations

import re

import cv2
from log_utils import get_logger
from stamina.catalog import VK_A, VK_D, VK_ESC, VK_F, VK_W
from stamina.session import GameSession
from win32_utils import focus_game_window, turn_camera_yaw

from coffee.config import DAILY_FINAL_UNIT_COST, DAILY_STAGE_ROWS, PEAK_UNIT_COST
from coffee.engine import CoffeeVisionEngine, compute_viewport_transform
from coffee.settlement import parse_idle_balance

logger = get_logger("Coffee")


def open_city_trends_and_read_idle(session: GameSession) -> tuple[int, int] | None:
    """Open Esc -> 城中动向 and read (cur, 300) idle schedule balance."""
    if not session.ensure_main_world():
        logger.warning("Unable to confirm Main World before opening 城中动向.")
        return None

    focus_game_window()
    # 1. Open Esc main menu
    opened_menu = False
    for _ in range(4):
        if session.stopping:
            return None
        session.press_key(VK_ESC, post_delay=1.4)
        items = session.ocr()
        if any("城中动向" in t for t, _, _ in items):
            opened_menu = True
            break
    if not opened_menu:
        logger.warning("Esc menu did not show 「城中动向」.")
        return None

    # 2. Click 「城中动向」
    items = session.ocr()
    trends_btns = [b for t, b, _ in items if "城中动向" in t]
    if not trends_btns:
        return None
    session.click_box(trends_btns[0], post_delay=1.5)

    # 3. Wait for 「城中动向」 page animation to finish (can take 2-4s!)
    for _ in range(10):
        if session.stopping:
            return None
        items = session.ocr()
        bal = parse_idle_balance(items)
        if any("万能事务" in t for t, _, _ in items) or bal is not None:
            if bal is None:
                session.sleep(0.8)
                bal = parse_idle_balance(session.ocr())
            return bal
        session.sleep(0.7)

    logger.warning("Timed out waiting for 「城中动向」 page to load.")
    return None


def enter_coffee_workshop_from_trends(session: GameSession) -> bool:
    """From 城中动向, navigate 万能事务 -> 咖啡工坊 -> 快速移动 -> walk to counter -> F -> dismiss tutorials."""
    # 1. Click 「万能事务」
    for attempt in range(4):
        if session.stopping:
            return False
        items = session.ocr()
        if any("咖啡工坊" in t for t, _, _ in items) and any("红藤秘弈" in t for t, _, _ in items):
            break
        aff = [b for t, b, _ in items if "万能事务" in t]
        if aff:
            session.click_box(aff[0], post_delay=1.8)
        elif attempt == 3:
            logger.warning("Could not open 「万能事务」.")
            return False
        else:
            session.sleep(0.8)

    # 2. Click 「咖啡工坊」 card
    clicked_cafe = False
    for _ in range(4):
        if session.stopping:
            return False
        items = session.ocr()
        if any("快速移动" in t for t, _, _ in items):
            clicked_cafe = True
            break
        cafe = [b for t, b, _ in items if "咖啡工坊" in t and b[1] >= 250]
        if cafe:
            session.click_box(cafe[0], post_delay=1.8)
            clicked_cafe = True
            break
        session.sleep(0.7)
    if not clicked_cafe:
        logger.warning("Could not find 「咖啡工坊」 card in 万能事务.")
        return False

    # 3. Click 「快速移动」 on map detail panel and wait for arrival in Main World
    teleported = False
    for _ in range(8):
        if session.stopping:
            return False
        items = session.ocr()
        tp = [b for t, b, _ in items if "快速移动" in t and b[0] >= 720 and b[1] >= 550]
        if tp:
            logger.info("Clicking 「快速移动」 to Coffee Workshop...")
            session.click_box(tp[0], post_delay=2.0)
            teleported = True
            break
        session.sleep(0.6)
    if not teleported:
        logger.warning("Could not find 「快速移动」 on Coffee Workshop map panel.")
        return False

    for _ in range(25):
        if session.stopping:
            return False
        items = session.ocr()
        if session.is_main_world(items) or any("咖啡工坊" in t and b[1] < 400 for t, b, _ in items):
            session.sleep(0.8)
            break
        session.sleep(0.8)

    # 4. Walk toward overhead 「咖啡工坊」 sign until interaction 「F 咖啡工坊」 appears
    focus_game_window()
    for step in range(14):
        if session.stopping:
            return False
        img = session.grab()
        items = session.ocr(img)
        if any("日常营业" in t for t, _, _ in items) and any("峰值营业" in t for t, _, _ in items):
            return True

        # Dismiss any tutorial modal if already opened
        if _dismiss_tutorial_modals(session, items):
            items = session.ocr()
            if any("日常营业" in t for t, _, _ in items):
                return True

        # Interaction prompt near center-right (around x=580..860, y=300..460)
        inter = [
            b
            for t, b, _ in items
            if "咖啡工坊" in t and 580 <= b[0] <= 860 and 300 <= b[1] <= 460
        ]
        if inter:
            logger.info("Found 「F 咖啡工坊」 counter prompt at step %d, pressing F...", step)
            for _ in range(2):
                session.press_key(VK_F, post_delay=1.8)
                cur_items = session.ocr()
                _dismiss_tutorial_modals(session, cur_items)
                cur_items = session.ocr()
                if any("日常营业" in t for t, _, _ in cur_items) or any("峰值营业" in t for t, _, _ in cur_items):
                    return True

        # Steer toward overhead 咖啡工坊 sign
        signs = [b for t, b, _ in items if "咖啡工坊" in t and b[1] < 320]
        if signs:
            cx = signs[0][0] + signs[0][2] // 2
            err = cx - img.shape[1] // 2
            if abs(err) > 80:
                turn_camera_yaw(max(-600, min(600, int(err * 1.4))), steps=6)
                session.sleep(0.08)
                continue

        if step < 7:
            session.hold_key(VK_W, 0.30)
        elif step < 10:
            session.hold_key(VK_D, 0.22)
            session.hold_key(VK_W, 0.26)
        else:
            session.hold_key(VK_A, 0.22)
            session.hold_key(VK_W, 0.26)
        session.sleep(0.16)

    logger.warning("Could not reach Coffee Workshop counter within 14 steps.")
    return False


def _dismiss_tutorial_modals(session: GameSession, items: list) -> bool:
    dismissed = False
    cur = items
    for _ in range(5):
        ok_btns = [b for t, b, _ in cur if t == "确定" and b[1] >= 540]
        if not ok_btns:
            break
        joined = " ".join(t for t, _, _ in cur)
        if any(k in joined for k in ("小游戏", "日常营业", "通过左侧", "操作步骤", "配料", "营收")):
            logger.info("Dismissing Coffee Workshop tutorial popup...")
            session.click_box(ok_btns[0], post_delay=1.0)
            dismissed = True
            cur = session.ocr()
        else:
            break
    return dismissed


def _parse_daily_stage_cost(items: list) -> int | None:
    """Parse the stage idle-schedule cost badge right of the stage title (y=140..195, x=440..720)."""
    for text, box, _ in items:
        if 440 <= box[0] <= 740 and 140 <= box[1] <= 195:
            m = re.fullmatch(r"\d{1,2}", text.strip())
            if m:
                val = int(m.group(0))
                if 2 <= val <= 40:
                    return val
    return None


def _select_highest_unlocked_daily_stage(
    session: GameSession,
    engine: CoffeeVisionEngine,
) -> tuple[str, int]:
    """Scan Daily Business rows 7 -> 1 for the highest unlocked stage and click it."""
    img = session.grab()
    sx, sy, ox, oy = compute_viewport_transform(img)
    chosen: tuple[int, str, int] | None = None

    if engine.daily_lock_tpl is not None:
        tpl = engine.daily_lock_tpl
        if abs(sx - 1.0) > 0.02 or abs(sy - 1.0) > 0.02:
            tpl = cv2.resize(tpl, (max(6, round(tpl.shape[1] * sx)), max(6, round(tpl.shape[0] * sy))))
        for stage_idx, stage_name, cy720 in DAILY_STAGE_ROWS:
            cy = oy + round(cy720 * sy)
            x0 = ox + round(258 * sx)
            x1 = ox + round(306 * sx)
            y0 = max(0, cy - round(22 * sy))
            y1 = min(img.shape[0], cy + round(22 * sy))
            patch = img[y0:y1, x0:x1]
            if patch.shape[0] >= tpl.shape[0] and patch.shape[1] >= tpl.shape[1]:
                score = float(cv2.matchTemplate(patch, tpl, cv2.TM_CCOEFF_NORMED).max())
                if score < 0.70:
                    chosen = (stage_idx, stage_name, cy)
                    break

    if chosen is not None:
        stage_idx, stage_name, cy = chosen
        click_x = ox + round(150 * sx)
        logger.info("Selecting highest unlocked Daily stage: #%d 「%s」", stage_idx, stage_name)
        session.click(click_x, cy, post_delay=0.7)
        items = session.ocr()
        cost = _parse_daily_stage_cost(items) or (DAILY_FINAL_UNIT_COST if stage_idx == 7 else 6)
        return stage_name, cost

    items = session.ocr()
    return "日常营业", _parse_daily_stage_cost(items) or DAILY_FINAL_UNIT_COST


def close_coffee_menu(session: GameSession) -> None:
    """Close the Coffee Workshop menu via its top-right X button and confirm 「是否退出咖啡工坊？」."""
    for _ in range(4):
        if session.stopping:
            return
        img = session.grab()
        items = session.ocr(img)
        if session.is_main_world(items):
            return
        joined = " ".join(t for t, _, _ in items)
        if "是否退出咖啡工坊" in joined or "结束经营" in joined:
            ex_btns = [b for t, b, _ in items if t == "退出" and b[0] >= 620 and 360 <= b[1] <= 480]
            if ex_btns:
                logger.info("Confirming 「是否退出咖啡工坊？」 -> clicking 「退出」...")
                session.click_box(ex_btns[0], post_delay=2.6)
                continue
        if "日常营业" in joined and "峰值营业" in joined:
            # Top-right X button at (1228, 41) in 1280x720 (distinct from '+' at x=1160)
            close_x = round(1228 * img.shape[1] / 1280.0)
            close_y = 41
            logger.info("Closing Coffee Workshop menu via top-right X (%d, %d)...", close_x, close_y)
            session.ctrl.post_click(close_x, close_y).wait()
            session.sleep(1.2)
            continue
        break


def select_coffee_mode_and_start(
    session: GameSession,
    engine: CoffeeVisionEngine,
    mode: str = "auto_peak",
) -> tuple[str, int, int | None]:
    """Select requested mode on Coffee Workshop menu, check balance, and click 「开始制作」.

    Returns: (status, unit_cost, cur_idle)
      status in ('started_peak', 'started_daily', 'locked', 'failed')
    """
    items = session.ocr()
    _dismiss_tutorial_modals(session, items)
    items = session.ocr()
    bal_info = parse_idle_balance(items)
    cur_idle = bal_info[0] if bal_info else None

    want_peak = mode in ("auto_peak", "peak")
    if want_peak:
        peak_tab = [b for t, b, _ in items if "峰值营业" in t and b[1] < 120]
        if peak_tab:
            session.click_box(peak_tab[0], post_delay=1.0)
            items = session.ocr()
            bal_info = parse_idle_balance(items)
            if bal_info:
                cur_idle = bal_info[0]

        joined = " ".join(t for t, _, _ in items)
        start_btns = [b for t, b, _ in items if "开始制作" in t and b[0] >= 850 and b[1] >= 550]
        if start_btns and "需要通关经典模式" not in joined:
            logger.info("Peak Business (峰值营业) is UNLOCKED -> clicking 「开始制作」...")
            session.click_box(start_btns[0], post_delay=2.5)
            return "started_peak", PEAK_UNIT_COST, cur_idle

        if mode == "peak":
            logger.info("Peak Business is locked (需要通关经典模式) and mode='peak' -> skipping safely.")
            return "locked", PEAK_UNIT_COST, cur_idle

        logger.info("Peak Business is not unlocked yet; falling back to highest unlocked Daily stage.")

    # Switch to 「日常营业」
    daily_tab = [b for t, b, _ in items if "日常营业" in t and b[1] < 120]
    if daily_tab:
        session.click_box(daily_tab[0], post_delay=1.0)

    stage_name, stage_cost = _select_highest_unlocked_daily_stage(session, engine)
    items = session.ocr()
    bal_info = parse_idle_balance(items)
    if bal_info:
        cur_idle = bal_info[0]

    start_btns = [b for t, b, _ in items if "开始制作" in t and b[0] >= 850 and b[1] >= 550]
    if not start_btns:
        logger.warning("「开始制作」 button not found for Daily stage 「%s」.", stage_name)
        return "failed", stage_cost, cur_idle

    logger.info("Starting Daily stage 「%s」 (cost=%d)...", stage_name, stage_cost)
    session.click_box(start_btns[0], post_delay=2.5)
    return "started_daily", stage_cost, cur_idle
