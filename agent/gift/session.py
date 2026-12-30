"""Game navigation & 3-phase execution session for MaaSP Gift automation."""

from __future__ import annotations

import re
import time
from typing import Any

import numpy as np
from log_utils import get_logger
from win32_utils import (
    SCAN_A,
    SCAN_D,
    SCAN_S,
    SCAN_W,
    focus_game_window,
    send_key_tap,
)

from gift.config import (
    GIFT_CATALOG,
    SHOP_COL_XS_720P,
    SHOP_ROW_YS_720P,
    CharacterFavorites,
)
from gift.vision import (
    GiftIconMatcher,
    parse_modal_exchange_qty,
    parse_office_quotas,
    parse_shop_coin_balance,
    scan_bag_valuables,
    scan_character_guide_favorites,
    scan_office_gift_bar,
)

logger = get_logger("Gift")

VK_ESC = 27
VK_W = 0x57
VK_A = 0x41
VK_S = 0x53
VK_D = 0x44
VK_E = 0x45
VK_F = 0x46
VK_Q = 0x51

# Forbidden keywords when clicking Confirm in 银河商港 (never spend gacha/real-money currency)
FORBIDDEN_SHOP_KEYWORDS = ("充值", "星辉", "月卡", "兑换码", "补充精力", "购买精力")


def _normalize_char_name(text: str) -> str:
    return re.sub(r"[\s·•:：\-_]+", "", text or "").strip()


class GiftSession:
    """Wraps MaaFramework context for Bag scanning, 银河商港 batch buying, and 事务所 batch gifting."""

    def __init__(self, context: Any, matcher: GiftIconMatcher | None = None) -> None:
        self.context = context
        self.ctrl = context.tasker.controller
        self.matcher = matcher if matcher is not None else GiftIconMatcher()

    @property
    def stopping(self) -> bool:
        return bool(self.context.tasker.stopping)

    def sleep(self, sec: float) -> bool:
        end = time.monotonic() + sec
        while time.monotonic() < end:
            if self.stopping:
                return False
            time.sleep(min(0.15, max(0.0, end - time.monotonic())))
        return True

    def grab(self) -> np.ndarray:
        self.ctrl.post_screencap().wait()
        return self.ctrl.cached_image

    def click(self, x: int, y: int, post_delay: float = 0.6) -> None:
        self.ctrl.post_click(int(x), int(y)).wait()
        if post_delay > 0:
            self.sleep(post_delay)

    def click_box(self, box: list[int], post_delay: float = 0.6) -> None:
        cx = int(box[0] + box[2] // 2)
        cy = int(box[1] + box[3] // 2)
        self.click(cx, cy, post_delay=post_delay)

    def press_key(self, vk: int, post_delay: float = 0.8) -> None:
        self.ctrl.post_click_key(int(vk)).wait()
        if post_delay > 0:
            self.sleep(post_delay)

    def scroll_down(self, steps: int = 1, post_delay: float = 0.4) -> None:
        for _ in range(steps):
            self.ctrl.post_scroll(0, -120).wait()
            self.sleep(0.15)
        if post_delay > 0:
            self.sleep(post_delay)

    def ocr(
        self,
        img: np.ndarray | None = None,
        roi: list[int] | None = None,
    ) -> list[tuple[str, list[int], float]]:
        if img is None:
            img = self.grab()
        node: dict[str, Any] = {"recognition": "OCR", "action": "DoNothing"}
        if roi is not None:
            node["roi"] = roi
        res = self.context.run_recognition("_SP_Gift_OCR", img, {"_SP_Gift_OCR": node})
        if not res or not res.all_results:
            return []
        return [(r.text, list(r.box), float(r.score)) for r in res.all_results]

    def dismiss_overlay_if_any(self, items: list[tuple[str, list[int], float]] | None = None) -> bool:
        if items is None:
            items = self.ocr()
        if any(
            k in t
            for t, _, _ in items
            for k in ("点击空白", "点击任意处", "获得物品", "获得奖励", "已获得")
        ):
            self.click(640, 660, post_delay=1.0)
            return True
        return False

    def is_main_world(self, items: list[tuple[str, list[int], float]] | None = None) -> bool:
        if items is None:
            img = self.grab()
            h, w = img.shape[:2]
            items = self.ocr(img, roi=[max(0, w - 280), max(0, h - 100), 0, 0])
        return any("功能轮盘" in t for t, _, _ in items)

    def is_esc_menu(self, items: list[tuple[str, list[int], float]]) -> bool:
        texts = [t for t, _, _ in items]
        return any("银河商港" in t for t in texts) and any("同谋" in t for t in texts)

    def open_esc_menu(self, max_attempts: int = 8) -> list[tuple[str, list[int], float]] | None:
        """Navigate cleanly from any screen to the ESC menu page 1 (containing 背包/同谋/银河商港)."""
        focus_game_window()
        for _ in range(max_attempts):
            if self.stopping:
                return None
            items = self.ocr()
            if self.is_esc_menu(items):
                return items
            if self.dismiss_overlay_if_any(items):
                continue
            # If on ESC menu page 2, click left arrow or press Esc
            leave_boxes = [b for t, b, _ in items if t.strip() == "离开" and b[0] >= 850]
            if leave_boxes:
                self.click_box(leave_boxes[0], post_delay=1.2)
                continue
            self.press_key(VK_ESC, post_delay=1.4)
        items = self.ocr()
        return items if self.is_esc_menu(items) else None

    def ensure_main_world(self, max_attempts: int = 8) -> bool:
        for _ in range(max_attempts):
            if self.stopping:
                return False
            img = self.grab()
            items = self.ocr(img)
            if self.is_main_world(items):
                return True
            if self.dismiss_overlay_if_any(items):
                continue
            leave_boxes = [b for t, b, _ in items if t.strip() == "离开" and b[0] >= 850]
            if leave_boxes:
                self.click_box(leave_boxes[0], post_delay=1.2)
                continue
            self.press_key(VK_ESC, post_delay=1.2)
        return self.is_main_world()

    # ------------------------------------------------------------------
    # Phase 1A: Scan Bag (背包 → 贵重物) for owned gift inventory
    # ------------------------------------------------------------------

    def scan_bag_gift_inventory(self) -> dict[str, int]:
        """Open ESC → 背包 → 贵重物 and read current stock of all gifts."""
        menu_items = self.open_esc_menu()
        if not menu_items:
            logger.warning("无法打开 ESC 菜单，跳过背包库存扫描。")
            return {}

        bag_boxes = [b for t, b, _ in menu_items if t.strip() == "背包"]
        if bag_boxes:
            cx = bag_boxes[0][0] + bag_boxes[0][2] // 2
            cy = bag_boxes[0][1] - 16
            self.click(cx, cy, post_delay=2.0)
        else:
            self.click(372, 376, post_delay=2.0)

        # Cycle E until top-left header shows 贵重物
        in_valuables = False
        for _ in range(9):
            if self.stopping:
                return {}
            header = self.ocr(roi=[50, 15, 220, 60])
            if any("贵重物" in t for t, _, _ in header):
                in_valuables = True
                break
            self.press_key(VK_E, post_delay=0.75)

        if not in_valuables:
            logger.warning("未在背包中定位到「贵重物」分页。")
            self.press_key(VK_ESC, post_delay=1.2)
            return {}

        img = self.grab()
        h, w = img.shape[:2]
        grid_ocr = self.ocr(img, roi=[20, 75, int(w * 0.72), int(h * 0.78)])
        inventory = scan_bag_valuables(img, grid_ocr, self.matcher)
        logger.info("Phase 1 背包扫描完成: 识别到 %d 种礼物储备 %s", len(inventory), inventory)

        # Exit bag cleanly back to ESC menu
        self.press_key(VK_ESC, post_delay=1.3)
        return inventory

    # ------------------------------------------------------------------
    # Phase 1B / 3 helper: Navigate inside 同谋 & select target character
    # ------------------------------------------------------------------

    def open_accomplice_page(self) -> bool:
        """Open ESC → 同谋 and wait for character profile/record UI to finish loading."""
        menu_items = self.open_esc_menu()
        if not menu_items:
            return False
        boxes = [b for t, b, _ in menu_items if t.strip() == "同谋"]
        if boxes:
            cx = boxes[0][0] + boxes[0][2] // 2
            cy = boxes[0][1] - 16
            self.click(cx, cy, post_delay=1.2)
        else:
            self.click(756, 376, post_delay=1.2)

        for _ in range(18):
            if self.stopping:
                return False
            header = self.ocr(roi=[50, 15, 200, 60])
            if any(k in t for t, _, _ in header for k in ("侧写", "回报", "记录")):
                self.sleep(0.5)
                return True
            self.sleep(0.5)
        return False

    def select_character_in_accomplice(self, target_name: str, max_steps: int = 24) -> bool:
        """Cycle through characters in 同谋 via E until top-left character name matches `target_name`."""
        want = _normalize_char_name(target_name)
        first_seen: str | None = None
        for step in range(max_steps):
            if self.stopping:
                return False
            items = self.ocr(roi=[55, 34, 175, 32])
            cur = _normalize_char_name("".join(t for t, _, _ in items))
            if cur and (cur == want or want in cur or cur in want):
                logger.info("同谋已选中角色: %s (step=%d)", cur, step)
                return True
            if step == 0 and cur:
                first_seen = cur
            elif step >= 4 and first_seen and cur == first_seen:
                logger.warning("遍历同谋一圈未找到角色「%s」(已回到 %s)", target_name, first_seen)
                return False
            self.press_key(VK_E, post_delay=0.85)
        logger.warning("在同谋中超过 %d 步仍未找到角色「%s」", max_steps, target_name)
        return False

    def scan_unknown_character_favorites(self, char_name: str) -> CharacterFavorites | None:
        """Fallback for unlisted/new characters: scan 同谋 → 记录 → 送礼指南 icons dynamically."""
        if not self.open_accomplice_page():
            logger.warning("无法进入同谋页面，跳过角色「%s」动态喜好扫描。", char_name)
            return None
        if not self.select_character_in_accomplice(char_name):
            self.press_key(VK_ESC, post_delay=1.2)
            return None

        # Switch to left-sidebar Tab 3 (记录 → 送礼指南)
        img_cur = self.grab()
        h, w = img_cur.shape[:2]
        scale = min(w / 1280.0, h / 720.0)
        self.click(int(round(69 * scale)), int(round(304 * scale)), post_delay=1.1)

        img = self.grab()
        gold, purple = scan_character_guide_favorites(img, self.matcher)
        logger.info(
            "Phase 1 动态回退扫描「%s」送礼指南完成: gold=%s, purple=%s",
            char_name,
            gold,
            purple,
        )
        # Leave 同谋 cleanly
        self.press_key(VK_ESC, post_delay=1.2)
        if not gold and not purple:
            return None
        return CharacterFavorites(name=char_name, gold=gold, purple=purple)

    # ------------------------------------------------------------------
    # Phase 2: Unified Batch Purchase in 银河商港 → 礼物
    # ------------------------------------------------------------------

    def buy_gifts_in_shop(
        self,
        shopping_list: dict[str, int],
        min_coin_reserve: int = 50000,
    ) -> dict[str, int]:
        """Open ESC → 银河商港 → 礼物 and purchase all items in `shopping_list` respecting coin reserve."""
        purchased: dict[str, int] = {}
        if not shopping_list:
            return purchased

        menu_items = self.open_esc_menu()
        if not menu_items:
            logger.warning("无法打开 ESC 菜单，跳过银河商港采购。")
            return purchased

        shop_boxes = [b for t, b, _ in menu_items if "银河商港" in t]
        if shop_boxes:
            cx = shop_boxes[0][0] + shop_boxes[0][2] // 2
            cy = shop_boxes[0][1] - 16
            self.click(cx, cy, post_delay=2.2)
        else:
            self.click(977, 376, post_delay=2.2)

        # Verify we're in 银河商港 and switch to 礼物 tab
        shop_items = self.ocr()
        if not any("银河商港" in t or "内幕交换" in t for t, _, _ in shop_items):
            logger.warning("未能确认进入银河商港，安全退出采购。")
            self.press_key(VK_ESC, post_delay=1.2)
            return purchased

        gift_tab = [b for t, b, _ in shop_items if t.strip() == "礼物" and b[1] <= 130]
        if not gift_tab:
            logger.warning("未找到银河商港「礼物」分页，安全退出采购。")
            self.press_key(VK_ESC, post_delay=1.2)
            return purchased
        self.click_box(gift_tab[0], post_delay=1.3)

        img_shop = self.grab()
        h, w = img_shop.shape[:2]
        scale = min(w / 1280.0, h / 720.0)
        shop_ocr = self.ocr(img_shop)
        balance = parse_shop_coin_balance(shop_ocr, frame_width=w)
        logger.info(
            "Phase 2 进入银河商港「礼物」分页: 当前银币=%s, 保留下限=%d, 待购=%s",
            balance,
            min_coin_reserve,
            shopping_list,
        )

        for gift_key, want_qty in shopping_list.items():
            if self.stopping or want_qty <= 0:
                break
            item = GIFT_CATALOG.get(gift_key)
            if item is None:
                continue

            qty = int(want_qty)
            if balance is not None:
                spendable = balance - max(0, int(min_coin_reserve))
                max_afford = max(0, spendable // item.price)
                if max_afford <= 0:
                    logger.info(
                        "银币余额 (%d) 触及保留下限 (%d)，跳过购买 %s。",
                        balance,
                        min_coin_reserve,
                        item.name,
                    )
                    continue
                if qty > max_afford:
                    logger.info(
                        "受银币保留下限约束，%s 采购数量由 %d 下调为 %d。",
                        item.name,
                        qty,
                        max_afford,
                    )
                    qty = max_afford

            # Click the gift card (prefer OCR match on gift name, fallback to calibrated 9x2 grid)
            name_boxes = [
                b for t, b, _ in shop_ocr
                if item.name[:4] in t and 260 <= b[1] <= 540
            ]
            if name_boxes:
                cx = name_boxes[0][0] + name_boxes[0][2] // 2
                cy = name_boxes[0][1] - int(round(75 * scale))
                self.click(cx, cy, post_delay=1.2)
            else:
                cx = int(round(SHOP_COL_XS_720P[item.shop_col] * scale))
                cy = int(round(SHOP_ROW_YS_720P[item.shop_row] * scale))
                self.click(cx, cy, post_delay=1.2)

            modal_items = self.ocr()
            modal_texts = [t for t, _, _ in modal_items]
            # Strict safety check: modal MUST show 礼物 and NO forbidden currency keywords!
            has_gift_tag = any(t.strip() == "礼物" for t in modal_texts)
            has_forbidden = any(k in t for t in modal_texts for k in FORBIDDEN_SHOP_KEYWORDS)
            confirm_boxes = [b for t, b, _ in modal_items if t.strip() == "确认" and b[1] >= 460]
            if not has_gift_tag or has_forbidden or not confirm_boxes:
                logger.warning("弹窗安全校验未通过 (gift=%s, forbidden=%s)，取消购买 %s。", has_gift_tag, has_forbidden, item.name)
                self.press_key(VK_ESC, post_delay=0.9)
                continue

            # Adjust quantity from default 1 to `qty` via '+' button at (859, 427) (720p)
            plus_x = int(round(w * 0.5 + (859 - 640) * scale))
            plus_y = int(round(427 * scale))
            for _ in range(max(0, qty - 1)):
                self.click(plus_x, plus_y, post_delay=0.18)

            # Verify displayed quantity matches before clicking 确认
            post_adj = self.ocr(roi=[int(w * 0.35), int(h * 0.48), int(w * 0.30), int(h * 0.14)])
            shown_qty = parse_modal_exchange_qty(post_adj)
            if shown_qty is not None and shown_qty > qty:
                logger.warning(
                    "弹窗数量 (%d) 大于目标 (%d)，为安全起见取消本次购买 %s。",
                    shown_qty,
                    qty,
                    item.name,
                )
                self.press_key(VK_ESC, post_delay=0.9)
                continue
            actual_qty = shown_qty if shown_qty is not None else qty

            logger.info("确认购买礼物: %s x%d (预计花费 %d)", item.name, actual_qty, actual_qty * item.price)
            self.click_box(confirm_boxes[0], post_delay=1.4)
            # Dismiss reward popup if any
            for _ in range(3):
                after = self.ocr()
                if self.dismiss_overlay_if_any(after):
                    continue
                if any("银河商港" in t or "内幕交换" in t for t, _, _ in after):
                    new_bal = parse_shop_coin_balance(after, frame_width=w)
                    if new_bal is not None:
                        balance = new_bal
                    elif balance is not None:
                        balance = max(0, balance - actual_qty * item.price)
                    shop_ocr = after
                    break
                self.sleep(0.5)

            purchased[gift_key] = purchased.get(gift_key, 0) + actual_qty

        # Exit shop cleanly back to ESC menu
        self.press_key(VK_ESC, post_delay=1.4)
        logger.info("Phase 2 统一采购完成: %s (剩余银币≈%s)", purchased, balance)
        return purchased

    # ------------------------------------------------------------------
    # Phase 3: Unified Office Gifting (同谋 → 赠礼 → 事务所 F → 赠送礼物)
    # ------------------------------------------------------------------

    def _has_office_interact_prompt(self, img: np.ndarray | None = None) -> bool:
        """Check whether the center-right 「F 对话 / 互动」 prompt is visible in the office."""
        if img is None:
            img = self.grab()
        h, w = img.shape[:2]
        mid = self.ocr(img, roi=[int(w * 0.42), int(h * 0.34), int(w * 0.36), int(h * 0.34)])
        return any(("对话" in t or "互动" in t) for t, _, _ in mid)

    def _approach_office_character(self, char_name: str = "") -> bool:
        """Walk around the central office sand table when teleport lands across the table from the NPC."""
        if self._has_office_interact_prompt():
            return True
        logger.info(
            "传送落地后未直接检测到「对话/互动」提示（可能与「%s」隔着事务所沙盘桌），尝试自动绕桌接近...",
            char_name or "目标角色",
        )
        focus_game_window()
        # Verified 720p office path: 1 short step W, then detour east aisle (D -> W -> A) around the sand table
        walk_steps = (
            ("W", VK_W, SCAN_W, 0.50),
            ("D", VK_D, SCAN_D, 1.05),
            ("W", VK_W, SCAN_W, 0.95),
            ("W", VK_W, SCAN_W, 0.90),
            ("A", VK_A, SCAN_A, 0.85),
            ("A", VK_A, SCAN_A, 0.85),
            ("A", VK_A, SCAN_A, 0.85),
            ("S", VK_S, SCAN_S, 0.50),
        )
        for idx, (label, vk, scan, dur) in enumerate(walk_steps, start=1):
            if self.stopping:
                return False
            send_key_tap(vk, scan, dur)
            self.sleep(0.30)
            if self._has_office_interact_prompt():
                logger.info("绕桌接近「%s」成功 (step %d: %s)，已出现「对话/互动」提示。", char_name or "目标角色", idx, label)
                return True
        logger.warning("绕桌接近「%s」后仍未检测到「对话/互动」提示。", char_name or "目标角色")
        return False

    def _teleport_to_character_in_office(self, char_name: str) -> bool:
        """From any screen: open 同谋, select `char_name`, click 赠礼 → 确认 to land right in front of them."""
        if not self.open_accomplice_page():
            return False
        if not self.select_character_in_accomplice(char_name):
            self.press_key(VK_ESC, post_delay=1.2)
            return False

        # Find and click 赠礼 button
        items = self.ocr(roi=[460, 120, 180, 110])
        gift_btn = [b for t, b, _ in items if "赠礼" in t]
        if gift_btn:
            self.click(gift_btn[0][0] + gift_btn[0][2] // 2, gift_btn[0][1] + 28, post_delay=1.2)
        else:
            img = self.grab()
            h, w = img.shape[:2]
            scale = min(w / 1280.0, h / 720.0)
            self.click(int(round(548 * scale)), int(round(190 * scale)), post_delay=1.2)

        # Confirm teleport popup: "是否返回事务所，向 XX 赠送礼物?" -> 确认
        img_pop = self.grab()
        hp, wp = img_pop.shape[:2]
        popup = self.ocr(img_pop, roi=[int(wp * 0.28), int(hp * 0.32), int(wp * 0.44), int(hp * 0.36)])
        confirm_boxes = [b for t, b, _ in popup if t.strip() == "确认"]
        if confirm_boxes:
            self.click_box(confirm_boxes[0], post_delay=1.5)
        else:
            # Check top-center toast for quest occupation ("XX已被任务占用，请取消任务追踪后再试")
            toast = self.ocr(img_pop, roi=[int(wp * 0.25), int(hp * 0.08), int(wp * 0.50), int(hp * 0.14)])
            toast_text = " ".join(t for t, _, _ in toast).strip()
            if any(k in toast_text for k in ("任务占用", "已被任务", "取消任务")):
                logger.warning("「%s」当前被游戏任务占用（%s），自动跳过该角色。", char_name, toast_text)
            else:
                logger.warning("点击「赠礼」后未看到返回事务所确认弹窗 (toast=%s)。", toast_text or "无")
            self.press_key(VK_ESC, post_delay=1.0)
            return False

        # Wait up to 14s for office scene to finish loading (prefer 「对话 / 互动」 prompt, else allow 1s settle)
        world_seen_ticks = 0
        for _ in range(28):
            if self.stopping:
                return False
            img = self.grab()
            if self._has_office_interact_prompt(img):
                self.sleep(0.4)
                return True
            if self.is_main_world():
                world_seen_ticks += 1
                if world_seen_ticks >= 3:
                    return True
            self.sleep(0.5)
        return False

    def _open_office_gift_panel(self, char_name: str = "") -> bool:
        """Standing in front of the character in office, reliably open 对话 → 赠送礼物."""
        if not self._has_office_interact_prompt():
            self._approach_office_character(char_name)

        for attempt in range(4):
            if self.stopping:
                return False
            self.press_key(VK_F, post_delay=2.0)
            items = self.ocr()
            texts = [t for t, _, _ in items]

            # Already in 赠送礼物 panel
            if any("赠送礼物" in t and b[1] < 80 for t, b, _ in items):
                return True

            # Landed in dialogue menu -> click 赠送礼物!
            send_boxes = [b for t, b, _ in items if "赠送礼物" in t and b[0] >= 850]
            if send_boxes:
                self.click_box(send_boxes[0], post_delay=1.5)
                chk = self.ocr(roi=[40, 15, 180, 60])
                if any("赠送礼物" in t for t, _, _ in chk):
                    return True
                continue

            # Accidentally opened 互动动作 (F was focused on 互动 instead of 对话)!
            if any("互动动作" in t or "同行" in t for t in texts):
                logger.info("F 焦点在「互动」上 (attempt %d)，Esc 后滚轮切到「对话」重试...", attempt + 1)
                self.press_key(VK_ESC, post_delay=1.0)
                self.scroll_down(1, post_delay=0.45)
                continue

            # Unexpected dialogue without 赠送礼物 -> click 离开 if visible
            leave_boxes = [b for t, b, _ in items if t.strip() == "离开" and b[0] >= 850]
            if leave_boxes:
                self.click_box(leave_boxes[0], post_delay=1.0)
                self.scroll_down(1, post_delay=0.45)
                continue

            # Still in office -> try scrolling down once before next F
            self.scroll_down(1, post_delay=0.45)
        return False

    def gift_character_in_office(
        self,
        char_name: str,
        gold_target: int,
        purple_target: int,
        preferred_gifts: dict[str, int] | None = None,
        known_inventory: dict[str, int] | None = None,
    ) -> tuple[int, int, int | None]:
        """Teleport to `char_name` in office, open 赠送礼物, and batch-send configured ❤️ favorites.

        Returns `(gold_sent, purple_sent, global_remaining_after)`.
        """
        if gold_target <= 0 and purple_target <= 0:
            return 0, 0, None

        if not self._teleport_to_character_in_office(char_name):
            logger.warning("无法传送至事务所向「%s」送礼，跳过该角色。", char_name)
            return 0, 0, None

        if not self._open_office_gift_panel(char_name):
            logger.warning("无法打开「%s」的赠送礼物界面，跳过该角色。", char_name)
            return 0, 0, None

        img = self.grab()
        full_ocr = self.ocr(img)
        char_rem, global_rem = parse_office_quotas(full_ocr)
        logger.info(
            "Phase 3 进入「%s」送礼界面: 今日可接受=%s, 全局今日可赠送=%s (计划 金=%d 紫=%d)",
            char_name,
            char_rem,
            global_rem,
            gold_target,
            purple_target,
        )

        if global_rem is not None and global_rem <= 0:
            self.press_key(VK_ESC, post_delay=1.0)
            return 0, 0, 0
        if char_rem is not None and char_rem <= 0:
            logger.info("「%s」今日可接受次数已满 (0/3)，跳过。", char_name)
            self.press_key(VK_ESC, post_delay=1.0)
            return 0, 0, global_rem

        slots = scan_office_gift_bar(img, full_ocr, self.matcher)
        fav_slots = [s for s in slots if s.is_favorite]
        logger.info(
            "扫描到 %d 个底部礼物槽，其中带 ❤️ 喜好礼物 %d 个: %s",
            len(slots),
            len(fav_slots),
            [(s.gift_key, s.tier, s.owned_count) for s in fav_slots],
        )

        # Compute actual batch selection capped by live remaining quotas
        cap_total = gold_target + purple_target
        if char_rem is not None:
            cap_total = min(cap_total, char_rem)
        if global_rem is not None:
            cap_total = min(cap_total, global_rem)

        want_gold = min(gold_target, cap_total)
        want_purple = min(purple_target, max(0, cap_total - want_gold))

        def _pick_slots(tier: str, need: int) -> list[tuple[int, int, int, str]]:
            picks: list[tuple[int, int, int, str]] = []
            if need <= 0:
                return picks
            cands = [s for s in fav_slots if s.tier == tier]
            # Prefer slots explicitly planned in `preferred_gifts`, then higher owned count
            if preferred_gifts:
                cands.sort(
                    key=lambda s: (
                        -(preferred_gifts.get(s.gift_key or "", 0)),
                        -(s.owned_count or 1),
                        s.slot_index,
                    )
                )
            rem = need
            for s in cands:
                if rem <= 0:
                    break
                if s.owned_count is not None:
                    avail = s.owned_count
                elif known_inventory and s.gift_key in known_inventory:
                    avail = known_inventory[s.gift_key]
                else:
                    avail = rem
                take = min(avail, rem)
                if take > 0:
                    picks.append((s.cx, s.cy, take, s.gift_key or tier))
                    rem -= take
            return picks

        gold_picks = _pick_slots("gold", want_gold)
        purple_picks = _pick_slots("purple", want_purple)
        all_picks = gold_picks + purple_picks
        if not all_picks:
            logger.info("「%s」当前无可用 ❤️ 喜好礼物库存，安全退出。", char_name)
            self.press_key(VK_ESC, post_delay=1.0)
            return 0, 0, global_rem

        # Batch-select gifts by clicking each chosen ❤️ slot `count` times
        for cx, cy, count, key_label in all_picks:
            logger.info("选中喜好礼物 %s x%d (pos=%d,%d)", key_label, count, cx, cy)
            for _ in range(count):
                self.click(cx, cy, post_delay=0.35)

        # Wait for the bottom-right gold「赠送」button animation to settle and OCR focused ROI
        self.sleep(0.55)
        img_sel = self.grab()
        h_s, w_s = img_sel.shape[:2]
        btn_ocr = self.ocr(img_sel, roi=[int(w_s * 0.72), int(h_s * 0.84), 0, 0])
        send_boxes = [
            b for t, b, _ in btn_ocr
            if "赠送" in t and "选择" not in t and "可赠送" not in t and "赠送礼物" not in t
        ]
        if not send_boxes:
            # Retry once with full-frame OCR in case button faded in slowly
            self.sleep(0.6)
            after_sel = self.ocr()
            send_boxes = [
                b for t, b, _ in after_sel
                if t.strip() == "赠送" and b[0] >= int(w_s * 0.72) and b[1] >= int(h_s * 0.80)
            ]
        if not send_boxes:
            logger.warning("未识别到右下角「赠送」按钮 (roi_ocr=%s)，取消本次送礼。", btn_ocr)
            self.press_key(VK_ESC, post_delay=1.0)
            return 0, 0, global_rem

        gold_sent = sum(cnt for _, _, cnt, _ in gold_picks)
        purple_sent = sum(cnt for _, _, cnt, _ in purple_picks)
        self.click_box(send_boxes[0], post_delay=2.5)

        # Wait through character reaction / bond level-up popup and read updated global quota
        updated_global = (
            max(0, global_rem - (gold_sent + purple_sent))
            if global_rem is not None
            else None
        )
        for _ in range(5):
            if self.stopping:
                break
            post = self.ocr()
            if self.dismiss_overlay_if_any(post):
                continue
            c_after, g_after = parse_office_quotas(post)
            if g_after is not None:
                updated_global = g_after
                logger.info(
                    "「%s」送礼完成 (金=%d, 紫=%d) | 剩余 可接受=%s, 今日可赠送=%s",
                    char_name,
                    gold_sent,
                    purple_sent,
                    c_after,
                    g_after,
                )
                break
            self.sleep(0.6)

        # Exit 赠送礼物 panel cleanly
        self.press_key(VK_ESC, post_delay=1.2)
        return gold_sent, purple_sent, updated_global
