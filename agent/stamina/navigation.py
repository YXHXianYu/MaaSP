"""Navigation helpers: F2 -> 历练 category, teleportation, hourglass approach, difficulty selection."""

from __future__ import annotations

import re

import cv2
from log_utils import get_logger
from win32_utils import focus_game_window, turn_camera_yaw

from stamina.catalog import (
    FIXED_DIFFICULTY_TIERS,
    TRAINING_CATEGORIES,
    TRAINING_DUNGEONS,
    VK_A,
    VK_D,
    VK_ESC,
    VK_F,
    VK_F2,
    VK_W,
    TrainingDungeon,
)
from stamina.session import GameSession, find_card_go_button

logger = get_logger("Stamina")


def open_training_category(session: GameSession, category_key: str) -> tuple[int, int] | None:
    """Navigate to F2 -> 待办事项 -> 历练 -> <category> and return (cur, cap) stamina."""
    cat = TRAINING_CATEGORIES.get(category_key, TRAINING_CATEGORIES["daily_prep"])
    if not session.ensure_main_world():
        logger.warning("Unable to confirm Main World before opening F2.")
        return None

    focus_game_window()
    for attempt in range(4):
        if session.stopping:
            return None
        session.press_key(VK_F2, post_delay=1.6)
        items = session.ocr()
        if any("待办事项" in t for t, _, _ in items):
            break
        if attempt == 3:
            logger.warning("F2 did not open 待办事项.")
            return None

    # Switch to 「历练」 tab if not active
    for _ in range(3):
        if session.stopping:
            return None
        items = session.ocr()
        sub = [t for t, b, _ in items if b[0] < 200 and b[1] < 80]
        if any("历练" in t for t in sub):
            break
        tab = [b for t, b, _ in items if t.strip() == "历练" and 320 <= b[0] <= 550 and 120 <= b[1] <= 190]
        if tab:
            session.click_box(tab[0], post_delay=1.2)
        else:
            session.click(440, 155, post_delay=1.2)

    items = session.ocr()
    stamina = session.parse_stamina(items)

    # Click left sidebar category (日常筹备 / 潜质探索 / 行装整顿 / 手法积累) & verify any category card is visible
    cat_dungeons = [d for d in TRAINING_DUNGEONS.values() if d.category == cat.key]
    for _ in range(4):
        if session.stopping:
            return stamina
        items = session.ocr()
        if stamina is None:
            stamina = session.parse_stamina(items)
        # Never mistake the default 「培养目标」 recommendation page (which lists dungeons like 实战锻炼/重力实验)
        # for an actual category page!
        on_cultivation_goal = any(("培养还需获取资源" in t or "更换培养目标" in t) for t, _, _ in items)
        if not on_cultivation_goal and (
            any(cat.anchor_keyword in t for t, _, _ in items)
            or any(re.search(d.card_regex, t) for d in cat_dungeons for t, _, _ in items)
        ):
            return stamina
        cat_btn = [b for t, b, _ in items if cat.sidebar_label in t and b[0] < 360]
        if cat_btn:
            session.click_box(cat_btn[0], post_delay=1.1)
        else:
            session.click(*cat.fallback_pos, post_delay=1.1)

    items = session.ocr()
    if stamina is None:
        stamina = session.parse_stamina(items)
    return stamina


def try_teleport_to_dungeon(session: GameSession, dungeon: TrainingDungeon) -> str:
    """Click '前往' on a Training card (auto-scrolling if on Row 3) and attempt '快速移动'.

    Returns: 'teleported' | 'locked' | 'not_found' | 'aborted'
    """
    cat = TRAINING_CATEGORIES.get(dungeon.category, TRAINING_CATEGORIES["daily_prep"])
    items = session.ocr()
    if session.dismiss_safe_if_refill(items):
        return "aborted"

    found_title, target_box = find_card_go_button(dungeon, items)
    if target_box is None and cat.card_layout == "tall_horizontal":
        # 4-column horizontal carousel (行装整顿): swipe right-to-left for cards 5-8, left-to-right for cards 1-4
        swipe_seq = (
            [(1020, 380, 380, 380), (1020, 380, 380, 380)]
            if dungeon.needs_scroll
            else [(380, 380, 1020, 380), (380, 380, 1020, 380)]
        )
        for sx0, sy0, sx1, sy1 in swipe_seq:
            logger.info("Scrolling horizontal strip (%d->%d) to expose 「前往」 for %s...", sx0, sx1, dungeon.name)
            session.ctrl.post_swipe(sx0, sy0, sx1, sy1, 450).wait()
            session.sleep(0.8)
            items = session.ocr()
            found_title, target_box = find_card_go_button(dungeon, items)
            if target_box is not None:
                break
    elif target_box is None and (dungeon.needs_scroll or not found_title):
        logger.info("Scrolling card grid vertically to expose 「前往」 for %s...", dungeon.name)
        session.ctrl.post_swipe(760, 560, 760, 220, 400).wait()
        session.sleep(0.9)
        items = session.ocr()
        found_title, target_box = find_card_go_button(dungeon, items)

    if target_box is not None:
        logger.info("Clicking 「前往」 for %s at box %s", dungeon.name, target_box)
        session.click_box(target_box, post_delay=1.8)
    elif found_title:
        logger.info("Clicking fallback 「前往」 for %s at %s", dungeon.name, dungeon.fallback_go_pos)
        session.click(*dungeon.fallback_go_pos, post_delay=1.8)
    else:
        logger.warning("Card %s not found on %s screen.", dungeon.name, cat.sidebar_label)
        return "not_found"

    # Inspect map detail panel (click centered map pin if detail panel didn't auto-expand)
    clicked_center_pin = False
    for poll in range(6):
        if session.stopping:
            return "aborted"
        m_items = session.ocr()
        if session.dismiss_safe_if_refill(m_items):
            return "aborted"
        tp_boxes = [b for t, b, _ in m_items if "快速移动" in t and b[0] >= 720 and b[1] >= 560]
        if tp_boxes:
            logger.info("%s: waypoint UNLOCKED -> clicking 「快速移动」", dungeon.name)
            session.click_box(tp_boxes[0], post_delay=1.5)
            for _ in range(25):
                if session.stopping:
                    return "aborted"
                if session.is_main_world(session.ocr()):
                    session.sleep(0.8)
                    return "teleported"
                session.sleep(0.8)
            return "teleported"
        track_boxes = [b for t, b, _ in m_items if "追踪" in t and b[0] >= 720 and b[1] >= 560]
        if track_boxes:
            logger.info("%s: waypoint LOCKED (only 「追踪」, no 「快速移动」) -> backing out safely", dungeon.name)
            session.press_key(VK_ESC, post_delay=1.4)
            check = session.ocr()
            if not any(cat.sidebar_label in t for t, _, _ in check) and not any(
                cat.anchor_keyword in t for t, _, _ in check
            ):
                session.press_key(VK_ESC, post_delay=1.2)
            return "locked"
        if poll == 2 and not clicked_center_pin and any("探索度" in t for t, _, _ in m_items):
            img_w = session.grab().shape[1]
            logger.info("Map detail panel not expanded yet; clicking centered map pin (%d, 360)...", img_w // 2)
            session.click(img_w // 2, 360, post_delay=1.0)
            clicked_center_pin = True
            continue
        session.sleep(0.6)

    logger.warning("%s: map panel did not show 快速移动/追踪, backing out.", dungeon.name)
    session.press_key(VK_ESC, post_delay=1.2)
    return "locked"


def approach_and_open_hourglass(session: GameSession, dungeon_name: str = "") -> str:
    """Approach the dungeon hourglass after teleporting and press F on 「开启历练」.

    Returns: 'opened' | 'unclaimed_reward' | 'failed'
    """
    focus_game_window()
    for step in range(16):
        if session.stopping:
            return "failed"
        img = session.grab()
        inter = session.ocr(img, roi=[570, 300, 340, 150])
        if any(("领取奖励" in t or ("领取" in t and "奖励" in t)) for t, _, _ in inter):
            logger.info("Detected existing 「F 领取奖励」 on landing (step %d) -> resuming reward claim!", step)
            return "unclaimed_reward"
        if any(("开启历练" in t or ("历练" in t and "退出" not in t)) for t, _, _ in inter):
            logger.info("Found 「F 开启历练」 at step %d, pressing F...", step)
            for _ in range(2):
                session.press_key(VK_F, post_delay=1.8)
                if any("进入历练" in t for t, _, _ in session.ocr()):
                    return "opened"

        book = session.detect_reward_book(img)
        if book is not None and book[2] >= 0.75:
            logger.info("Detected unclaimed reward book marker on landing (score=%.2f)!", book[2])
            return "unclaimed_reward"

        top_items = session.ocr(img, roi=[240, 60, 800, 360])
        hg_boxes = [
            b
            for t, b, _ in top_items
            if (
                "日常筹备" in t
                or "手法积累" in t
                or "潜质探索" in t
                or "行装整顿" in t
                or (dungeon_name and dungeon_name in t)
            )
        ]
        if hg_boxes:
            cx = hg_boxes[0][0] + hg_boxes[0][2] // 2
            cx_screen = img.shape[1] // 2
            err = cx - cx_screen
            if abs(err) > 100:
                turn_camera_yaw(max(-700, min(700, int(err * 1.8))), steps=8)
                session.sleep(0.08)
                continue

        if step < 7:
            session.hold_key(VK_W, 0.32)
        elif step < 11:
            session.hold_key(VK_D, 0.25)
            session.hold_key(VK_W, 0.25)
        else:
            session.hold_key(VK_A, 0.25)
            session.hold_key(VK_W, 0.25)
        session.sleep(0.16)

    logger.warning("Could not reach 「F 开启历练」 within 16 steps.")
    return "failed"


def select_highest_unlocked_difficulty_and_enter(
    session: GameSession,
    dungeon_name: str = "",
) -> tuple[bool, int | None]:
    """On entry dialog, pick highest unlocked tier via 6-row padlock scan, read stamina, and click 「进入历练」."""
    img = session.grab()
    items = session.ocr(img)
    if session.dismiss_safe_if_refill(items):
        return False, None

    stamina_info = session.parse_stamina(items)
    cur_stamina = stamina_info[0] if stamina_info else None
    if cur_stamina is not None:
        logger.info("Entry dialog stamina check: %d/%d", cur_stamina, stamina_info[1])
        if cur_stamina < 30:
            logger.info("Stamina < 30 on entry dialog, aborting entry safely.")
            session.press_key(VK_ESC, post_delay=1.0)
            return False, cur_stamina

    chosen_pos: tuple[str, int, int] | None = None
    if session.lock_tpl is not None:
        for tier_num, cy in FIXED_DIFFICULTY_TIERS:
            patch = img[max(0, cy - 18) : min(720, cy + 18), 198:240]
            if patch.shape[0] >= session.lock_tpl.shape[0] and patch.shape[1] >= session.lock_tpl.shape[1]:
                score = float(cv2.matchTemplate(patch, session.lock_tpl, cv2.TM_CCOEFF_NORMED).max())
                if score < 0.72:
                    chosen_pos = (f"{dungeon_name or '历练'}·{tier_num}阶", 115, cy)
                    break
    else:
        tier_rows = [
            (t, b)
            for t, b, _ in items
            if (re.search(r"[一二三四五六]阶", t) or (dungeon_name and dungeon_name in t))
            and b[0] < 240
            and 65 <= b[1] <= 420
        ]
        tier_rows.sort(key=lambda pair: pair[1][1], reverse=True)
        if tier_rows:
            t, b = tier_rows[0]
            chosen_pos = (t, b[0] + b[2] // 2, b[1] + b[3] // 2)

    if chosen_pos is not None:
        logger.info("Selecting highest unlocked difficulty: %s", chosen_pos[0])
        session.click(chosen_pos[1], chosen_pos[2], post_delay=0.6)

    for attempt in range(4):
        if session.stopping:
            return False, cur_stamina
        check = session.ocr()
        if session.dismiss_safe_if_refill(check):
            return False, cur_stamina
        enter_boxes = [b for t, b, _ in check if "进入历练" in t and b[0] >= 750 and b[1] >= 560]
        if not enter_boxes:
            return True, cur_stamina
        logger.info("Clicking 「进入历练」 (attempt %d)", attempt + 1)
        session.click_box(enter_boxes[0], post_delay=2.0)

    return not any("进入历练" in t for t, _, _ in session.ocr()), cur_stamina
