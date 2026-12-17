"""MaaSP Stamina Clearing Agent (Clean-room MaaFramework CustomAction).

Covers F2 -> 待办事项 -> 历练 -> 日常筹备 (3 basic resource dungeons, 30 stamina/run):
  - 资金筹集 (money / 盎司)
  - 实战锻炼 (combat_exp / 角色阅历)
  - 动机分析 (weapon_exp / 装备动机)

Safety red lines (strictly enforced):
  1. Natural stamina ONLY. Never click the stamina '+' button (x >= 1110, y <= 65),
     never purchase stamina, never consume stamina potions/items, never touch paid/gacha UI.
  2. When natural stamina < 30, skip cleanly and return to Main World with success=True
     so subsequent daily tasks continue unaffected.
  3. Locked waypoints (map shows only '追踪' without '快速移动') are detected immediately
     and either fall back to the next unlocked Daily Prep dungeon (in auto mode) or skip
     cleanly without infinite loops.
  4. All movement/combat keys & mouse buttons are guaranteed released in finally blocks.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np
from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction


# ---------------------------------------------------------------------------
# Win32 low-level helpers (foreground focus, relative camera turn, combat input)
# ---------------------------------------------------------------------------

_user32 = ctypes.windll.user32

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040

VK_ESC = 0x1B
VK_SHIFT = 0x10
VK_SPACE = 0x20
VK_W = 0x57
VK_A = 0x41
VK_S = 0x53
VK_D = 0x44
VK_E = 0x45
VK_F = 0x46
VK_Q = 0x51
VK_F2 = 0x71


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("union", _INPUT_UNION)]


def _send_mouse_rel(dx: int, dy: int = 0) -> None:
    inp = _INPUT(0, _INPUT_UNION(mi=_MOUSEINPUT(int(dx), int(dy), 0, MOUSEEVENTF_MOVE, 0, None)))
    _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))


def _turn_camera_yaw(dx_total: int, steps: int = 10) -> None:
    if steps <= 0 or dx_total == 0:
        return
    step = int(round(dx_total / steps))
    if step == 0:
        step = 1 if dx_total > 0 else -1
    for _ in range(steps):
        _send_mouse_rel(step, 0)
        time.sleep(0.012)


def _mouse_click_flag(down_flag: int, up_flag: int, hold_sec: float = 0.05) -> None:
    _user32.mouse_event(down_flag, 0, 0, 0, 0)
    time.sleep(hold_sec)
    _user32.mouse_event(up_flag, 0, 0, 0, 0)


def _focus_game_window() -> bool:
    """Bring the SilverPalace UnrealWindow to foreground if found."""
    found_hwnd: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _cb(hwnd: int, _lparam: int) -> bool:
        if not _user32.IsWindowVisible(hwnd):
            return True
        cls_buf = ctypes.create_unicode_buffer(128)
        title_buf = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(hwnd, cls_buf, 128)
        _user32.GetWindowTextW(hwnd, title_buf, 256)
        if cls_buf.value == "UnrealWindow" and title_buf.value.strip() == "SilverPalace":
            found_hwnd.append(hwnd)
            return False
        return True

    _user32.EnumWindows(_cb, 0)
    if not found_hwnd:
        return False
    hwnd = found_hwnd[0]
    if _user32.IsIconic(hwnd):
        _user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    _user32.SetForegroundWindow(hwnd)
    time.sleep(0.15)
    return True


# ---------------------------------------------------------------------------
# Domain definitions & template loader
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DailyPrepDungeon:
    key: str
    name: str
    card_regex: str
    fallback_go_pos: tuple[int, int]  # 1280x720 fallback for the card's 「前往」 button


DAILY_PREP_DUNGEONS: dict[str, DailyPrepDungeon] = {
    "combat_exp": DailyPrepDungeon("combat_exp", "实战锻炼", r"实战锻炼", (575, 305)),
    "weapon_exp": DailyPrepDungeon("weapon_exp", "动机分析", r"动机分析", (830, 305)),
    "money": DailyPrepDungeon("money", "资金筹集", r"资金筹集", (1080, 305)),
}

# Default priority order when target == "auto" (balanced across the 3 basic resources)
AUTO_PRIORITY_ORDER: list[str] = ["money", "combat_exp", "weapon_exp"]

FORBIDDEN_REFILL_KEYWORDS = (
    "补充精力",
    "恢复精力",
    "精力恢复",
    "购买精力",
    "消耗道具",
    "使用恢复",
    "充值",
)


def _find_template(filename: str) -> Optional[np.ndarray]:
    """Locate a template PNG whether AgentServer runs from MaaSP/ or MaaSP/mxu/."""
    here = Path(__file__).resolve().parent
    candidates = [
        here.parent / "resource" / "image" / "stamina" / filename,
        here.parent / "assets" / "resource" / "image" / "stamina" / filename,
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


def _log(msg: str) -> None:
    ts = time.strftime("%H:%M:%S")
    print(f"[MaaSP.Stamina {ts}] {msg}", flush=True)


# ---------------------------------------------------------------------------
# Vision & Input Helper wrapped around MaaFramework Context
# ---------------------------------------------------------------------------

class _GameSession:
    def __init__(self, context: Context) -> None:
        self.ctx = context
        self.ctrl = context.tasker.controller
        self.book_tpl = _find_template("reward_book_marker.png")
        self.lock_tpl = _find_template("difficulty_lock.png")
        self._held_vks: set[int] = set()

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
        img = self.ctrl.post_screencap().wait().get()
        if img is None:
            raise RuntimeError("post_screencap returned None")
        if img.shape[1] != 1280 or img.shape[0] != 720:
            img = cv2.resize(img, (1280, 720), interpolation=cv2.INTER_AREA)
        return img

    def ocr(self, img: Optional[np.ndarray] = None, roi: Optional[list[int]] = None) -> list[tuple[str, list[int], float]]:
        if img is None:
            img = self.grab()
        node: dict[str, Any] = {"recognition": "OCR"}
        if roi is not None:
            node["roi"] = roi
        det = self.ctx.run_recognition("_sp_stamina_ocr", img, {"_sp_stamina_ocr": node})
        if not det or not det.all_results:
            return []
        return [(r.text, list(r.box), float(getattr(r, "score", 1.0))) for r in det.all_results]

    def click(self, x: int, y: int, post_delay: float = 0.0) -> None:
        # Hard safety guard: never allow clicks on the top-right stamina '+' icon
        if x >= 1110 and y <= 65:
            _log(f"SAFETY GUARD: blocked unsafe click near stamina '+' at ({x}, {y})")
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
        for up_flag in (MOUSEEVENTF_LEFTUP, MOUSEEVENTF_RIGHTUP, MOUSEEVENTF_MIDDLEUP):
            try:
                _user32.mouse_event(up_flag, 0, 0, 0, 0)
            except Exception:
                pass

    # --- State helpers ---

    def has_forbidden_refill_popup(self, items: list[tuple[str, list[int], float]]) -> bool:
        joined = " ".join(t for t, _, _ in items)
        for kw in FORBIDDEN_REFILL_KEYWORDS:
            if kw in joined:
                return True
        if "购买" in joined and ("精力" in joined or "体力" in joined):
            return True
        return False

    def dismiss_safe_if_refill(self, items: list[tuple[str, list[int], float]]) -> bool:
        if not self.has_forbidden_refill_popup(items):
            return False
        _log("SAFETY GUARD: detected stamina refill/purchase popup! Cancelling immediately.")
        for t, box, _ in items:
            if t.strip() in ("取消", "放弃", "关闭"):
                self.click_box(box, post_delay=0.8)
                return True
        self.press_key(VK_ESC, post_delay=0.8)
        return True

    def parse_stamina(self, items: list[tuple[str, list[int], float]]) -> Optional[tuple[int, int]]:
        """Parse 'NNN/240' (or 'NNN/NNN') from top-right stamina area."""
        # Prefer boxes in top-right (x >= 950, y <= 90)
        top_right = [t for t, box, _ in items if box[0] >= 950 and box[1] <= 90]
        for text in top_right:
            m = re.search(r"(\d{1,3})\s*/\s*(\d{2,3})", text)
            if m:
                cur, cap = int(m.group(1)), int(m.group(2))
                if 0 <= cur <= 999 and 60 <= cap <= 999:
                    return cur, cap
        return None

    def is_main_world(self, items: list[tuple[str, list[int], float]]) -> bool:
        return any("功能轮盘" in t for t, _, _ in items)

    def ensure_main_world(self, max_esc: int = 6) -> bool:
        for _ in range(max_esc):
            if self.stopping:
                return False
            items = self.ocr()
            if self.is_main_world(items):
                return True
            # Dismiss reward/continue overlays safely
            if any(("点击空白" in t or "获得物品" in t) for t, _, _ in items):
                self.click(640, 680, post_delay=0.8)
                continue
            # If on settlement screen, click 退出历练 explicitly
            ex = [b for t, b, _ in items if "退出历练" in t]
            if ex:
                self.click_box(ex[0], post_delay=1.6)
                continue
            # If on reward claim modal, click 放弃奖励? No, press ESC to close modal cleanly
            self.press_key(VK_ESC, post_delay=1.1)
        items = self.ocr()
        return self.is_main_world(items)

    def open_daily_prep(self) -> Optional[tuple[int, int]]:
        """Navigate to F2 -> 待办事项 -> 历练 -> 日常筹备 and return (cur, cap) stamina."""
        if not self.ensure_main_world():
            _log("Unable to confirm Main World before opening F2.")
            return None

        _focus_game_window()
        for attempt in range(4):
            if self.stopping:
                return None
            self.press_key(VK_F2, post_delay=1.6)
            items = self.ocr()
            if any("待办事项" in t for t, _, _ in items):
                break
            if attempt == 3:
                _log("F2 did not open 待办事项.")
                return None

        # Switch to 「历练」 tab if not active (top-left subtitle under 待办事项)
        for _ in range(3):
            if self.stopping:
                return None
            items = self.ocr()
            sub = [t for t, b, _ in items if b[0] < 200 and b[1] < 80]
            if any("历练" in t for t in sub):
                break
            tab = [b for t, b, _ in items if t.strip() == "历练" and 320 <= b[0] <= 550 and 120 <= b[1] <= 190]
            if tab:
                self.click_box(tab[0], post_delay=1.2)
            else:
                self.click(440, 155, post_delay=1.2)

        # Read stamina from top-right of 历练 page
        items = self.ocr()
        stamina = self.parse_stamina(items)

        # Click left sidebar 「日常筹备」 and verify card 「动机分析」 is visible
        for _ in range(3):
            if self.stopping:
                return stamina
            items = self.ocr()
            if stamina is None:
                stamina = self.parse_stamina(items)
            if any("动机分析" in t for t, _, _ in items):
                return stamina
            prep_btn = [b for t, b, _ in items if "日常筹备" in t and b[0] < 360]
            if prep_btn:
                self.click_box(prep_btn[0], post_delay=1.0)
            else:
                self.click(240, 285, post_delay=1.0)

        items = self.ocr()
        if stamina is None:
            stamina = self.parse_stamina(items)
        return stamina

    def try_teleport_to_dungeon(self, dungeon: DailyPrepDungeon) -> str:
        """Click '前往' on a Daily Prep card and attempt '快速移动'.

        Returns:
          'teleported' - clicked 快速移动 and landed in open world
          'locked'     - waypoint not unlocked (shows 追踪, no 快速移动); backed out to 日常筹备
          'not_found'  - card not found on screen
          'aborted'    - stopping or safety guard triggered
        """
        items = self.ocr()
        if self.dismiss_safe_if_refill(items):
            return "aborted"

        # Find card title and match its corresponding '前往' button on the same card
        title_boxes = [b for t, b, _ in items if re.search(dungeon.card_regex, t) and b[0] >= 350 and b[1] >= 180]
        go_boxes = [b for t, b, _ in items if t.strip() == "前往" and b[0] >= 450 and 240 <= b[1] <= 360]

        target_box: Optional[list[int]] = None
        if title_boxes and go_boxes:
            tx = title_boxes[0][0]
            # Card's 前往 sits slightly to the right of its title (+100..+240px)
            candidates = [gb for gb in go_boxes if 40 <= (gb[0] - tx) <= 260]
            if candidates:
                candidates.sort(key=lambda gb: abs((gb[0] - tx) - 160))
                target_box = candidates[0]

        if target_box is not None:
            _log(f"Clicking 「前往」 for {dungeon.name} at box {target_box}")
            self.click_box(target_box, post_delay=1.6)
        elif title_boxes:
            _log(f"Clicking fallback 「前往」 for {dungeon.name} at {dungeon.fallback_go_pos}")
            self.click(*dungeon.fallback_go_pos, post_delay=1.6)
        else:
            _log(f"Card {dungeon.name} not found on 日常筹备 screen.")
            return "not_found"

        # Inspect map detail panel
        for _ in range(4):
            if self.stopping:
                return "aborted"
            m_items = self.ocr()
            if self.dismiss_safe_if_refill(m_items):
                return "aborted"
            tp_boxes = [b for t, b, _ in m_items if "快速移动" in t and b[0] >= 850 and b[1] >= 580]
            if tp_boxes:
                _log(f"{dungeon.name}: waypoint UNLOCKED -> clicking 「快速移动」")
                self.click_box(tp_boxes[0], post_delay=1.5)
                # Wait for loading screen to finish and Main World HUD to appear
                for _w in range(25):
                    if self.stopping:
                        return "aborted"
                    w_items = self.ocr()
                    if self.is_main_world(w_items):
                        self.sleep(0.8)
                        return "teleported"
                    self.sleep(0.8)
                return "teleported"
            track_boxes = [b for t, b, _ in m_items if "追踪" in t and b[0] >= 850 and b[1] >= 580]
            if track_boxes:
                _log(f"{dungeon.name}: waypoint LOCKED (only 「追踪」, no 「快速移动」) -> backing out safely")
                # Press ESC to return from map back to 日常筹备
                self.press_key(VK_ESC, post_delay=1.4)
                # Verify we returned to 日常筹备 (or press ESC once more if needed)
                check = self.ocr()
                if not any("日常筹备" in t for t, _, _ in check) and not any("动机分析" in t for t, _, _ in check):
                    self.press_key(VK_ESC, post_delay=1.2)
                return "locked"
            self.sleep(0.6)

        _log(f"{dungeon.name}: map panel did not show 快速移动/追踪, backing out.")
        self.press_key(VK_ESC, post_delay=1.2)
        return "locked"

    def detect_reward_book(self, img: np.ndarray) -> Optional[tuple[int, int, float]]:
        if self.book_tpl is None:
            return None
        res_m = cv2.matchTemplate(img, self.book_tpl, cv2.TM_CCOEFF_NORMED)
        res_m[:220, :220] = -1.0
        _, max_val, _, max_loc = cv2.minMaxLoc(res_m)
        bx = max_loc[0] + self.book_tpl.shape[1] // 2
        by = max_loc[1] + self.book_tpl.shape[0] // 2
        return bx, by, float(max_val)

    def approach_and_open_hourglass(self, dungeon_name: str = "") -> str:
        """Approach the dungeon hourglass after teleporting and press F on 「开启历练」.

        Returns:
          'opened'           - opened entry dialog (「进入历练」 visible)
          'unclaimed_reward' - detected an existing unclaimed reward vortex (「F 领取奖励」 or book marker)
          'failed'           - could not reach hourglass
        """
        _focus_game_window()
        for step in range(16):
            if self.stopping:
                return "failed"
            img = self.grab()
            inter = self.ocr(img, roi=[570, 300, 340, 150])
            if any(("领取奖励" in t or ("领取" in t and "奖励" in t)) for t, _, _ in inter):
                _log(f"Detected existing 「F 领取奖励」 on landing (step {step}) -> resuming reward claim!")
                return "unclaimed_reward"
            if any(("开启历练" in t or ("历练" in t and "退出" not in t)) for t, _, _ in inter):
                _log(f"Found 「F 开启历练」 at step {step}, pressing F...")
                self.press_key(VK_F, post_delay=1.8)
                dlg = self.ocr()
                if any("进入历练" in t for t, _, _ in dlg):
                    return "opened"
                self.press_key(VK_F, post_delay=1.8)
                dlg = self.ocr()
                if any("进入历练" in t for t, _, _ in dlg):
                    return "opened"

            # Check if an unclaimed white reward book marker is present in the plaza
            book = self.detect_reward_book(img)
            if book is not None and book[2] >= 0.75:
                _log(f"Detected unclaimed reward book marker at ({book[0]},{book[1]}) score={book[2]:.2f} -> resuming claim!")
                return "unclaimed_reward"

            # Look for floating hourglass title (e.g. 日常筹备 / 实战锻炼) to steer camera cleanly
            top_items = self.ocr(img, roi=[240, 60, 800, 360])
            hg_boxes = [
                b for t, b, _ in top_items
                if ("日常筹备" in t or (dungeon_name and dungeon_name in t))
            ]
            if hg_boxes:
                cx = hg_boxes[0][0] + hg_boxes[0][2] // 2
                err = cx - 640
                if abs(err) > 100:
                    _turn_camera_yaw(max(-700, min(700, int(err * 1.8))), steps=8)
                    self.sleep(0.08)
                    continue

            # Gentle forward step (and slight sideways/jump recovery if many steps fail)
            if step < 7:
                self.hold_key(VK_W, 0.32)
            elif step < 11:
                self.hold_key(VK_D, 0.25)
                self.hold_key(VK_W, 0.25)
            else:
                self.hold_key(VK_A, 0.25)
                self.hold_key(VK_W, 0.25)
            self.sleep(0.16)
        _log("Could not reach 「F 开启历练」 within 16 steps.")
        return "failed"

    def select_highest_unlocked_difficulty_and_enter(self) -> tuple[bool, Optional[int]]:
        """On entry dialog, pick highest unlocked tier, read stamina, and click 「进入历练」."""
        img = self.grab()
        items = self.ocr(img)
        if self.dismiss_safe_if_refill(items):
            return False, None

        stamina_info = self.parse_stamina(items)
        cur_stamina = stamina_info[0] if stamina_info else None
        if cur_stamina is not None:
            _log(f"Entry dialog stamina check: {cur_stamina}/{stamina_info[1]}")
            if cur_stamina < 30:
                _log("Stamina < 30 on entry dialog, aborting entry safely.")
                self.press_key(VK_ESC, post_delay=1.0)
                return False, cur_stamina

        # Scan left difficulty tiers (一阶..六阶) and pick lowest-on-screen unlocked row
        tier_rows = [
            (t, b) for t, b, _ in items
            if re.search(r"[一二三四五六]阶", t) and b[0] < 240 and 60 <= b[1] <= 420
        ]
        tier_rows.sort(key=lambda pair: pair[1][1], reverse=True)  # highest tier (largest y) first

        chosen_tier: Optional[tuple[str, list[int]]] = None
        for text, box in tier_rows:
            cy = box[1] + box[3] // 2
            is_locked = False
            if self.lock_tpl is not None and 16 <= cy <= 700:
                patch = img[max(0, cy - 18):min(720, cy + 18), 200:238]
                if patch.shape[0] >= self.lock_tpl.shape[0] and patch.shape[1] >= self.lock_tpl.shape[1]:
                    score = float(cv2.matchTemplate(patch, self.lock_tpl, cv2.TM_CCOEFF_NORMED).max())
                    if score >= 0.72:
                        is_locked = True
            if not is_locked:
                chosen_tier = (text, box)
                break

        if chosen_tier is not None:
            _log(f"Selecting highest unlocked difficulty: {chosen_tier[0]}")
            self.click_box(chosen_tier[1], post_delay=0.6)

        # Click 「进入历练」 and verify the modal closes
        for attempt in range(4):
            if self.stopping:
                return False, cur_stamina
            check = self.ocr()
            if self.dismiss_safe_if_refill(check):
                return False, cur_stamina
            enter_boxes = [b for t, b, _ in check if "进入历练" in t and b[0] >= 900 and b[1] >= 580]
            if not enter_boxes:
                return True, cur_stamina
            _log(f"Clicking 「进入历练」 (attempt {attempt + 1})")
            self.click_box(enter_boxes[0], post_delay=2.0)

        return not any("进入历练" in t for t, _, _ in self.ocr()), cur_stamina

    def run_combat_until_finished(self, auto_combat: bool = True, max_sec: float = 150.0) -> bool:
        """Execute combat (or wait if auto_combat=False) until combat finishes and world HUD returns."""
        _focus_game_window()
        t0 = time.monotonic()
        saw_combat = False
        last_progress_log = ""
        last_log_t = 0.0

        try:
            while time.monotonic() - t0 < max_sec:
                if self.stopping:
                    return False

                img = self.grab()
                items = self.ocr(img)
                texts = [t for t, _, _ in items]

                if self.dismiss_safe_if_refill(items):
                    return False

                # Check if combat HUD is active
                defeat_texts = [t for t in texts if "击败" in t]
                has_timer = any(re.search(r"\d{2}:\d{2}\.\d{2}", t) for t in texts)
                has_world = self.is_main_world(items)
                has_victory = any(("历练完成" in t or "历练成功" in t or "挑战成功" in t) for t in texts)

                if defeat_texts or has_timer:
                    saw_combat = True
                    cur_prog = defeat_texts[0] if defeat_texts else "战斗中"
                    if cur_prog != last_progress_log or (time.monotonic() - last_log_t > 8.0):
                        _log(f"Combat [{time.monotonic() - t0:.1f}s]: {cur_prog}")
                        last_progress_log = cur_prog
                        last_log_t = time.monotonic()

                if has_victory:
                    _log(f"Victory banner detected in {time.monotonic() - t0:.1f}s!")
                    self.sleep(1.0)
                    return True

                if saw_combat and has_world:
                    _log(f"Combat completed & returned to arena world in {time.monotonic() - t0:.1f}s!")
                    self.sleep(0.8)
                    return True

                # If we never entered combat after 18s and we're still in world, abort
                if not saw_combat and has_world and (time.monotonic() - t0 > 18.0):
                    # Check if reward prompt is already visible (edge case)
                    if any("领取奖励" in t for t in texts):
                        return True
                    _log("Timed out waiting for combat HUD to appear.")
                    return False

                if not auto_combat:
                    self.sleep(0.6)
                    continue

                # Active foreground combat burst (smooth & responsive)
                # 1. Middle-click lock-on
                _mouse_click_flag(MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP, 0.03)

                # 2. Check central parry/dodge prompt (ignore right-side static legend at x >= 1000)
                central_parry = any("化解" in t and b[0] < 950 for t, b, _ in items)
                central_dodge = any("闪避" in t and b[0] < 950 for t, b, _ in items)
                if central_parry:
                    _mouse_click_flag(MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, 0.05)
                elif central_dodge:
                    self.press_key(VK_SHIFT, post_delay=0.05)

                # 3. Left-click combo burst (~1.3s)
                for _ in range(10):
                    if self.stopping:
                        return False
                    _mouse_click_flag(MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, 0.07)
                    time.sleep(0.055)

                # 4. Trigger skill E and ultimate Q
                self.press_key(VK_E, post_delay=0.10)
                self.press_key(VK_Q, post_delay=0.10)

            _log(f"Combat exceeded safety timeout ({max_sec}s).")
            return False
        finally:
            self.release_all_inputs()

    def track_and_open_reward_beacon(self, max_steps: int = 65) -> bool:
        """Rotate camera to center the white floating book icon and walk to 「F 领取奖励」.

        Includes obstacle unstuck (jump-vault & strafe bypass) in case combat ended behind
        a balcony railing, bench, or flowerbed.
        """
        _focus_game_window()
        if self.book_tpl is None:
            _log("WARNING: reward_book_marker.png template missing, falling back to straight W approach.")

        stuck_turns = 0
        forward_stuck = 0
        unstuck_count = 0
        last_w_pos: Optional[tuple[int, int]] = None
        try:
            for step in range(max_steps):
                if self.stopping:
                    return False

                img = self.grab()
                # Check if reward modal is ALREADY open
                full_check = self.ocr(img, roi=[280, 150, 620, 420])
                if any("可消耗精力" in t for t, _, _ in full_check):
                    _log("Reward claim modal already open.")
                    return True

                # Check interact prompt around center-right [570, 300, 340, 150]
                inter = self.ocr(img, roi=[570, 300, 340, 150])
                if any(("领取奖励" in t or ("领取" in t and "奖励" in t)) for t, _, _ in inter):
                    _log(f"Reached 「F 领取奖励」 at step {step}! Pressing F...")
                    self.press_key(VK_F, post_delay=1.8)
                    modal = self.ocr()
                    if any("可消耗精力" in t or "获取奖励" in t for t, _, _ in modal):
                        return True
                    # Retry F once
                    self.press_key(VK_F, post_delay=1.8)
                    modal = self.ocr()
                    if any("可消耗精力" in t or "获取奖励" in t for t, _, _ in modal):
                        return True

                if self.book_tpl is None:
                    self.hold_key(VK_W, 0.35)
                    self.sleep(0.12)
                    continue

                # Match white book icon, masking out top-left minimap (x<220, y<220)
                res_m = cv2.matchTemplate(img, self.book_tpl, cv2.TM_CCOEFF_NORMED)
                res_m[:220, :220] = -1.0
                _, max_val, _, max_loc = cv2.minMaxLoc(res_m)
                bx = max_loc[0] + self.book_tpl.shape[1] // 2
                by = max_loc[1] + self.book_tpl.shape[0] // 2

                if max_val < 0.65:
                    # Not visible in front — rotate camera ~90 deg right to scan
                    stuck_turns += 1
                    forward_stuck = 0
                    last_w_pos = None
                    if stuck_turns % 4 == 0:
                        self.hold_key(VK_S, 0.40)
                        self.press_key(VK_SPACE, post_delay=0.15)
                    _turn_camera_yaw(550, steps=12)
                    self.sleep(0.12)
                    continue

                stuck_turns = 0
                err = bx - 640
                if abs(err) > 85:
                    # Proportional yaw rotation to center the book icon
                    dx = max(-900, min(900, int(err * 2.2)))
                    _turn_camera_yaw(dx, steps=10)
                    self.sleep(0.08)
                    last_w_pos = None
                    forward_stuck = 0
                else:
                    # Detect if previous W steps made zero visual progress (blocked by railing/planter)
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
                            _log(f"Obstacle detected at step {step} -> vaulting forward (W + Space)")
                            self.jump_forward(0.60)
                        elif phase == 2:
                            _log(f"Obstacle detected at step {step} -> back + strafe right + jump")
                            self.hold_key(VK_S, 0.35)
                            self.hold_key(VK_D, 0.65)
                            self.jump_forward(0.55)
                        else:
                            _log(f"Obstacle detected at step {step} -> back + strafe left + jump")
                            self.hold_key(VK_S, 0.35)
                            self.hold_key(VK_A, 0.65)
                            self.jump_forward(0.55)
                        self.sleep(0.12)
                    else:
                        # Centered! Walk straight forward toward the glowing vortex
                        self.hold_key(VK_W, 0.35)
                        self.sleep(0.10)

            _log(f"Could not reach 「F 领取奖励」 within {max_steps} steps.")
            return False
        finally:
            self.release_all_inputs()

    def claim_reward_modal(self, remaining_budget: int, prefer_double: bool) -> tuple[bool, int, Optional[int]]:
        """Select x2 (60) or x1 (30) on the reward modal and click 「领取奖励」.

        Returns: (claimed_ok, cost_spent, observed_stamina_after_est)
        """
        items = self.ocr()
        if self.dismiss_safe_if_refill(items):
            return False, 0, None

        stamina_info = self.parse_stamina(items)
        cur_stamina = stamina_info[0] if stamina_info else None
        if cur_stamina is not None:
            _log(f"Reward modal stamina: {cur_stamina}/{stamina_info[1]} (remaining budget={remaining_budget})")

        effective_avail = min(cur_stamina, remaining_budget) if cur_stamina is not None else remaining_budget
        if effective_avail < 30:
            _log(f"Available stamina/budget ({effective_avail}) < 30; closing reward modal safely.")
            self.press_key(VK_ESC, post_delay=1.0)
            return False, 0, cur_stamina

        # Decide x2 (60) vs x1 (30)
        want_double = prefer_double and effective_avail >= 60
        x2_boxes = [b for t, b, _ in items if ("60" in t and "2倍" in t) or "x60" in t.lower()]
        x1_boxes = [b for t, b, _ in items if ("30" in t and "获取奖励" in t) or "x30" in t.lower()]

        cost = 30
        if want_double and x2_boxes:
            _log("Selecting x2 (消耗 60 获取 2 倍奖励)")
            self.click_box(x2_boxes[0], post_delay=0.5)
            cost = 60
        elif x1_boxes:
            _log("Selecting x1 (消耗 30 获取奖励)")
            self.click_box(x1_boxes[0], post_delay=0.5)
            cost = 30
        else:
            _log("Defaulting to x1 (30 stamina)")
            self.click(600, 318, post_delay=0.5)
            cost = 30

        # Click bottom-right 「领取奖励」 button (y >= 460, x >= 620)
        items2 = self.ocr()
        if self.dismiss_safe_if_refill(items2):
            return False, 0, cur_stamina

        confirm_boxes = [b for t, b, _ in items2 if "领取奖励" in t and b[1] >= 460 and b[0] >= 620]
        if confirm_boxes:
            self.click_box(confirm_boxes[0], post_delay=2.2)
        else:
            self.click(755, 508, post_delay=2.2)

        # Verify settlement screen (「历练成功」 / 「退出历练」 / 「再来一次」)
        for _ in range(6):
            if self.stopping:
                return True, cost, (cur_stamina - cost) if cur_stamina is not None else None
            post = self.ocr()
            if self.dismiss_safe_if_refill(post):
                return False, 0, cur_stamina
            if any(("历练成功" in t or "退出历练" in t or "再来一次" in t) for t, _, _ in post):
                after = (cur_stamina - cost) if cur_stamina is not None else None
                _log(f"Reward claimed successfully! Cost={cost}, est_remaining={after}")
                return True, cost, after
            self.sleep(0.6)

        after = (cur_stamina - cost) if cur_stamina is not None else None
        _log(f"Post-claim settlement banner not explicit, continuing safely (cost={cost}).")
        return True, cost, after

    def handle_settlement_continue_or_exit(self, want_again: bool) -> str:
        """On 「历练成功」 page, click 「再来一次」 or 「退出历练」.

        Returns: 'again' | 'exited' | 'unknown'
        """
        items = self.ocr()
        if self.dismiss_safe_if_refill(items):
            return "exited"

        if want_again:
            again_boxes = [b for t, b, _ in items if "再来一次" in t and b[1] >= 580]
            if again_boxes:
                _log("Clicking 「再来一次」 for next run...")
                self.click_box(again_boxes[0], post_delay=2.2)
                return "again"

        exit_boxes = [b for t, b, _ in items if "退出历练" in t and b[1] >= 580]
        if exit_boxes:
            _log("Clicking 「退出历练」 to return to Main World...")
            self.click_box(exit_boxes[0], post_delay=2.0)
            return "exited"

        self.ensure_main_world()
        return "exited"


# ---------------------------------------------------------------------------
# Registered MaaFramework CustomAction
# ---------------------------------------------------------------------------

@AgentServer.custom_action("SP_StaminaDailyPrep")
class SPStaminaDailyPrep(CustomAction):
    """End-to-end Daily Prep stamina clearing action for MaaSP."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> CustomAction.RunResult:
        params: dict[str, Any] = {}
        # Read composable config nodes first (set via interface.json options without overwriting each other)
        for cfg_node in (
            "SP_Stamina_CfgTarget",
            "SP_Stamina_CfgBudget",
            "SP_Stamina_CfgDouble",
            "SP_Stamina_CfgAutoCombat",
        ):
            try:
                node_data = context.get_node_data(cfg_node)
                if isinstance(node_data, dict):
                    attach = node_data.get("attach")
                    if isinstance(attach, dict):
                        params.update(attach)
            except Exception:
                pass
        # Allow explicit custom_action_param overrides (e.g. from dev_runner)
        try:
            direct_params = json.loads(argv.custom_action_param) if argv.custom_action_param else {}
            if isinstance(direct_params, dict):
                for k, v in direct_params.items():
                    params.setdefault(k, v)
        except Exception:
            pass

        target: str = str(params.get("target", "auto")).strip()
        max_stamina: int = int(params.get("max_stamina", 240))
        prefer_double: bool = bool(params.get("prefer_double", True))
        auto_combat: bool = bool(params.get("auto_combat", True))
        fallback_unlocked: bool = bool(params.get("fallback_unlocked", target == "auto"))
        max_runs: int = int(params.get("max_runs", 10))

        _log(
            f"Start SP_StaminaDailyPrep: target={target}, max_stamina={max_stamina}, "
            f"prefer_double={prefer_double}, auto_combat={auto_combat}, fallback={fallback_unlocked}"
        )

        session = _GameSession(context)
        try:
            # 1. Open F2 -> 历练 -> 日常筹备 & read natural stamina
            stamina_info = session.open_daily_prep()
            if session.stopping:
                return CustomAction.RunResult(success=False)

            if stamina_info is None:
                _log("WARNING: Could not parse stamina on 历练 page; exiting cleanly to Main World.")
                session.ensure_main_world()
                return CustomAction.RunResult(success=True)

            cur_stamina, cap_stamina = stamina_info
            _log(f"Natural stamina detected: {cur_stamina}/{cap_stamina}")

            if cur_stamina < 30:
                _log(f"Stamina ({cur_stamina}) < 30; skipping stamina clearing safely.")
                session.ensure_main_world()
                return CustomAction.RunResult(success=True)

            budget = min(cur_stamina, max_stamina)
            if budget < 30:
                _log(f"Configured stamina budget ({budget}) < 30; skipping safely.")
                session.ensure_main_world()
                return CustomAction.RunResult(success=True)

            # 2. Build ordered list of Daily Prep dungeons to attempt
            if target in DAILY_PREP_DUNGEONS:
                ordered_keys = [target]
                if fallback_unlocked:
                    ordered_keys.extend(k for k in AUTO_PRIORITY_ORDER if k != target)
            else:
                ordered_keys = list(AUTO_PRIORITY_ORDER)

            # 3. Try teleporting to an unlocked dungeon
            teleported_dungeon: Optional[DailyPrepDungeon] = None
            for key in ordered_keys:
                if session.stopping:
                    return CustomAction.RunResult(success=False)
                dungeon = DAILY_PREP_DUNGEONS[key]
                status = session.try_teleport_to_dungeon(dungeon)
                if status == "teleported":
                    teleported_dungeon = dungeon
                    break
                if status == "aborted":
                    session.ensure_main_world()
                    return CustomAction.RunResult(success=True)

            if teleported_dungeon is None:
                _log("No requested Daily Prep dungeon has an unlocked waypoint (快速移动). Skipping safely.")
                session.ensure_main_world()
                return CustomAction.RunResult(success=True)

            _log(f"Landed at {teleported_dungeon.name}! Approaching hourglass...")

            # 4. Approach hourglass & enter dungeon (or resume unclaimed reward vortex if present)
            approach_state = session.approach_and_open_hourglass(teleported_dungeon.name)
            resume_claim_first = False
            if approach_state == "unclaimed_reward":
                resume_claim_first = True
            elif approach_state == "opened":
                entered, verified_stamina = session.select_highest_unlocked_difficulty_and_enter()
                if verified_stamina is not None:
                    cur_stamina = verified_stamina
                    budget = min(budget, cur_stamina)
                if not entered:
                    session.ensure_main_world()
                    return CustomAction.RunResult(success=(cur_stamina < 30))
            else:
                session.ensure_main_world()
                return CustomAction.RunResult(success=False)

            # 5. Main dungeon combat -> reward beacon -> claim -> repeat loop
            spent_total = 0
            runs_done = 0
            while runs_done < max_runs and not session.stopping:
                remaining = min(budget - spent_total, cur_stamina)
                if remaining < 30:
                    break

                _log(
                    f"=== Run #{runs_done + 1} ({teleported_dungeon.name}) | "
                    f"spent={spent_total}, cur_stamina≈{cur_stamina}, remaining_budget={remaining} ==="
                )

                # Wait/fight until combat finishes (skip if resuming directly at unclaimed reward vortex)
                if resume_claim_first:
                    _log("Resuming directly at unclaimed reward beacon...")
                    resume_claim_first = False
                else:
                    if not session.run_combat_until_finished(auto_combat=auto_combat):
                        _log("Combat did not finish cleanly; returning to Main World.")
                        session.ensure_main_world()
                        return CustomAction.RunResult(success=False)

                # Track white book marker & open 「F 领取奖励」
                if not session.track_and_open_reward_beacon():
                    _log("Failed to open reward beacon after combat; returning to Main World.")
                    session.ensure_main_world()
                    return CustomAction.RunResult(success=False)

                # Claim x2 (60) or x1 (30)
                claimed, cost, est_after = session.claim_reward_modal(
                    remaining_budget=remaining,
                    prefer_double=prefer_double,
                )
                if not claimed:
                    _log("Reward claim stopped safely; returning to Main World.")
                    session.ensure_main_world()
                    return CustomAction.RunResult(success=True)

                spent_total += cost
                runs_done += 1
                if est_after is not None:
                    cur_stamina = est_after
                else:
                    cur_stamina = max(0, cur_stamina - cost)

                next_remaining = min(budget - spent_total, cur_stamina)
                want_again = (next_remaining >= 30) and (runs_done < max_runs)
                outcome = session.handle_settlement_continue_or_exit(want_again=want_again)
                if outcome != "again":
                    break

                # After clicking 「再来一次」, either combat starts directly OR entry dialog reappears
                self_check = session.ocr()
                if any("进入历练" in t for t, _, _ in self_check):
                    entered2, vs2 = session.select_highest_unlocked_difficulty_and_enter()
                    if vs2 is not None:
                        cur_stamina = vs2
                    if not entered2:
                        break

            _log(f"Finished SP_StaminaDailyPrep: runs={runs_done}, spent_total={spent_total}, est_left={cur_stamina}")
            session.ensure_main_world()
            return CustomAction.RunResult(success=True)
        finally:
            session.release_all_inputs()
