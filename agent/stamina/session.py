"""Vision, OCR, input, and safety-guard session wrapper for stamina automation."""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from log_utils import get_logger
from maa.context import Context
from win32_utils import release_mouse_buttons

from stamina.catalog import (
    FORBIDDEN_REFILL_KEYWORDS,
    TRAINING_CATEGORIES,
    VK_ESC,
    VK_SPACE,
    VK_W,
    TrainingDungeon,
)

logger = get_logger("Stamina")

OcrItem = tuple[str, list[int], float]


def find_template(filename: str) -> np.ndarray | None:
    """Locate a template PNG whether AgentServer runs from MaaSP/ or MaaSP/mxu/."""
    agent_root = Path(__file__).resolve().parent.parent
    candidates = [
        agent_root.parent / "resource" / "image" / "stamina" / filename,
        agent_root.parent / "assets" / "resource" / "image" / "stamina" / filename,
        Path.cwd() / "resource" / "image" / "stamina" / filename,
        Path.cwd() / "assets" / "resource" / "image" / "stamina" / filename,
    ]
    for path in candidates:
        if path.is_file():
            data = np.fromfile(str(path), dtype=np.uint8)
            img = cv2.imdecode(data, cv2.IMREAD_COLOR)
            if img is not None:
                return img
    return None


def is_unsafe_stamina_click(x: int, y: int, frame_width: int = 1280) -> bool:
    """Return True if (x, y) falls inside the top-right stamina '+' danger zone."""
    safe_x_limit = max(850, int(frame_width) - 280)
    return x >= safe_x_limit and y <= 65


def has_forbidden_refill(items: list[OcrItem]) -> bool:
    """Detect stamina refill/purchase modals so automation never buys stamina or uses potions."""
    joined = " ".join(t for t, _, _ in items)
    for kw in FORBIDDEN_REFILL_KEYWORDS:
        if kw in joined:
            return True
    return "购买" in joined and ("精力" in joined or "体力" in joined)


def parse_stamina_items(items: list[OcrItem]) -> tuple[int, int] | None:
    """Parse 'NNN/240' (or 'NNN/NNN') from top-right stamina area (16:9 & 16:10 compatible)."""
    top_right = [t for t, box, _ in items if box[0] >= 840 and box[1] <= 90]
    for text in top_right:
        m = re.search(r"(\d{1,3})\s*/\s*(\d{2,3})", text)
        if m:
            cur, cap = int(m.group(1)), int(m.group(2))
            if 0 <= cur <= 999 and 60 <= cap <= 999:
                return cur, cap
    return None


def find_card_go_button(
    dungeon: TrainingDungeon,
    items: list[OcrItem],
) -> tuple[bool, list[int] | None]:
    """Locate the dungeon card title and its matching 「前往」 button beneath it (grid or tall-card strip)."""
    cat = TRAINING_CATEGORIES.get(dungeon.category)
    is_tall = cat is not None and cat.card_layout == "tall_horizontal"

    min_title_x = 330 if is_tall else 350
    max_title_y = 260 if is_tall else 560
    title_boxes = [
        b
        for t, b, _ in items
        if re.search(dungeon.card_regex, t) and b[0] >= min_title_x and 170 <= b[1] <= max_title_y
    ]
    if not title_boxes:
        return False, None

    tx, ty = title_boxes[0][0], title_boxes[0][1]
    if is_tall:
        go_boxes = [
            b
            for t, b, _ in items
            if t.strip() == "前往" and b[0] >= 360 and 500 <= b[1] <= 610
        ]
        candidates = [
            gb
            for gb in go_boxes
            if (-15 <= (gb[0] - tx) <= 135) and (260 <= (gb[1] - ty) <= 400)
        ]
        if candidates:
            candidates.sort(key=lambda gb: abs((gb[0] - tx) - 61) + abs((gb[1] - ty) - 342))
            return True, candidates[0]
        return True, None

    go_boxes = [
        b
        for t, b, _ in items
        if t.strip() == "前往" and b[0] >= 450 and 200 <= b[1] <= 580
    ]
    candidates = [
        gb
        for gb in go_boxes
        if (-45 <= (gb[0] - tx) <= 170) and (45 <= (gb[1] - ty) <= 135)
    ]
    if candidates:
        candidates.sort(key=lambda gb: abs((gb[0] - tx) - 40) + abs((gb[1] - ty) - 90))
        return True, candidates[0]
    return True, None


class GameSession:
    """Wraps MaaFramework Context/Controller with 720p-scaled vision, safety guards, and input cleanup."""

    def __init__(self, context: Context) -> None:
        self.ctx = context
        self.ctrl = context.tasker.controller
        self.book_tpl = find_template("reward_book_marker.png")
        self._book_gray: np.ndarray | None = None
        self._book_mask: np.ndarray | None = None
        if self.book_tpl is not None:
            # Strip flat purple background margin (right cols 19..27 & top 3 rows on canonical 19x28 template)
            # and match only white icon body + dark outline so bright sky/courtyard backgrounds never hurt score.
            crop = self.book_tpl[3:19, 0:19] if self.book_tpl.shape[:2] == (19, 28) else self.book_tpl
            gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
            mask = ((gray >= 165) | (gray <= 82)).astype(np.uint8) * 255
            if int((mask > 0).sum()) >= 60:
                self._book_gray = gray
                self._book_mask = mask
        self.lock_tpl = find_template("difficulty_lock.png")
        self._held_vks: set[int] = set()
        self._last_w: int = 1280

    @property
    def stopping(self) -> bool:
        return bool(self.ctx.tasker.stopping)

    def sleep(self, sec: float) -> bool:
        """Interruptible sleep; returns False if task is stopping."""
        end = time.monotonic() + sec
        while time.monotonic() < end:
            if self.stopping:
                return False
            time.sleep(min(0.05, max(0.0, end - time.monotonic())))
        return not self.stopping

    def grab(self) -> np.ndarray:
        """Capture frame at native MaaFramework scaled resolution (short side 720, e.g. 1280x720 or 1152x720)."""
        img = self.ctrl.post_screencap().wait().get()
        if img is None:
            raise RuntimeError("post_screencap returned None")
        h, w = img.shape[:2]
        if h != 720 and h > 0:
            new_w = max(1, int(round(w * (720.0 / h))))
            img = cv2.resize(img, (new_w, 720), interpolation=cv2.INTER_AREA)
        self._last_w = int(img.shape[1])
        return img

    def ocr(self, img: np.ndarray | None = None, roi: list[int] | None = None) -> list[OcrItem]:
        if img is None:
            img = self.grab()
        node: dict[str, Any] = {"recognition": "OCR"}
        if roi is not None:
            h, w = img.shape[:2]
            rx, ry, rw, rh = roi
            rx = max(0, min(rx, w - 1))
            ry = max(0, min(ry, h - 1))
            if rw > 0:
                rw = min(rw, w - rx)
            if rh > 0:
                rh = min(rh, h - ry)
            node["roi"] = [rx, ry, rw, rh]
        det = self.ctx.run_recognition("_sp_stamina_ocr", img, {"_sp_stamina_ocr": node})
        if not det or not det.all_results:
            return []
        return [(r.text, list(r.box), float(getattr(r, "score", 1.0))) for r in det.all_results]

    def click(self, x: int, y: int, post_delay: float = 0.0) -> None:
        if is_unsafe_stamina_click(x, y, self._last_w):
            logger.warning("SAFETY GUARD: blocked unsafe click near stamina '+' at (%d, %d)", x, y)
            return
        self.ctrl.post_click(int(x), int(y)).wait()
        if post_delay > 0:
            self.sleep(post_delay)

    def click_box(self, box: list[int], post_delay: float = 0.0) -> None:
        cx = box[0] + box[2] // 2
        cy = box[1] + box[3] // 2
        self.click(cx, cy, post_delay=post_delay)

    def press_key(self, vk: int, post_delay: float = 0.0) -> None:
        self.ctrl.post_click_key(int(vk)).wait()
        if post_delay > 0:
            self.sleep(post_delay)

    def hold_key(self, vk: int, sec: float) -> None:
        self._held_vks.add(vk)
        self.ctrl.post_key_down(int(vk)).wait()
        try:
            self.sleep(sec)
        finally:
            self.ctrl.post_key_up(int(vk)).wait()
            self._held_vks.discard(vk)

    def jump_forward(self, sec: float = 0.55) -> None:
        """Hold W and press Space mid-stride to vault over low railings or flowerbeds."""
        self._held_vks.add(VK_W)
        self.ctrl.post_key_down(VK_W).wait()
        try:
            self.sleep(0.10)
            self.press_key(VK_SPACE, post_delay=0.05)
            self.sleep(max(0.10, sec - 0.15))
        finally:
            self.ctrl.post_key_up(VK_W).wait()
            self._held_vks.discard(VK_W)

    def release_all_inputs(self) -> None:
        for vk in list(self._held_vks):
            try:
                self.ctrl.post_key_up(int(vk)).wait()
            except Exception:
                pass
        self._held_vks.clear()
        release_mouse_buttons()

    def detect_reward_book(self, img: np.ndarray) -> tuple[int, int, float] | None:
        """Match floating white reward book icon (background-invariant foreground mask)."""
        if self.book_tpl is None:
            return None
        if self._book_gray is not None and self._book_mask is not None:
            im_gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
            res_m = cv2.matchTemplate(im_gray, self._book_gray, cv2.TM_CCOEFF_NORMED, mask=self._book_mask)
            res_m = np.nan_to_num(res_m, nan=-1.0, posinf=-1.0, neginf=-1.0)
            th, tw = self._book_gray.shape[:2]
        else:
            res_m = cv2.matchTemplate(img, self.book_tpl, cv2.TM_CCOEFF_NORMED)
            th, tw = self.book_tpl.shape[:2]
        # Mask out top-left minimap & bottom-left party wheel
        res_m[:220, :220] = -1.0
        if res_m.shape[0] > 500:
            res_m[500:, :260] = -1.0
        _, max_val, _, max_loc = cv2.minMaxLoc(res_m)
        bx = max_loc[0] + tw // 2
        by = max_loc[1] + th // 2
        return bx, by, float(max_val)

    def dismiss_safe_if_refill(self, items: list[OcrItem]) -> bool:
        if not has_forbidden_refill(items):
            return False
        logger.warning("SAFETY GUARD: detected stamina refill/purchase popup! Cancelling immediately.")
        for t, box, _ in items:
            if t.strip() in ("取消", "放弃", "关闭"):
                self.click_box(box, post_delay=0.8)
                return True
        self.press_key(VK_ESC, post_delay=0.8)
        return True

    @staticmethod
    def parse_stamina(items: list[OcrItem]) -> tuple[int, int] | None:
        return parse_stamina_items(items)

    @staticmethod
    def is_main_world(items: list[OcrItem]) -> bool:
        return any("功能轮盘" in t for t, _, _ in items)

    def ensure_main_world(self, max_esc: int = 6) -> bool:
        for _ in range(max_esc):
            if self.stopping:
                return False
            items = self.ocr()
            if self.is_main_world(items):
                return True
            if any(("点击空白" in t or "获得物品" in t) for t, _, _ in items):
                self.click(self._last_w // 2, 680, post_delay=0.8)
                continue
            ex = [b for t, b, _ in items if "退出历练" in t]
            if ex:
                self.click_box(ex[0], post_delay=1.6)
                continue
            self.press_key(VK_ESC, post_delay=1.1)
        return self.is_main_world(self.ocr())
