"""Real-time visual detector for enemy yellow parry flashes and red unblockable flashes.

Designed from first principles for high-FPS combat loops (~30 FPS, ~2-4 ms/frame):
  - Uses 2x2 max-pooling via OpenCV C++ dilation so thin 1-2 px crosshair light rays
    survive half-resolution downsampling without blurring into dark backgrounds.
  - Uses local 1D horizontal x vertical box-filter cross-products to locate true
    intersecting crosshair starbursts (rejecting broad daylight glare, solid blobs,
    streetlamps, and damage numbers).
  - Detects red unblockable flashes FIRST using Silver Palace's real red-pink/magenta
    halo + bright white-pink core without conflicting with orange fire filtering.
  - Provides edge-triggered latching plus a non-blocking delayed-dodge scheduler so
    red unblockable dodges fire at attack impact (~180 ms after flash onset) rather than
    too early during enemy wind-up.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import cv2
import numpy as np

FlashKind = Literal["parry", "dodge"]

_MAXPOOL_KERNEL = np.ones((2, 2), dtype=np.uint8)
_DILATE_H_GOLD = np.ones((5, 1), dtype=np.uint8)
_DILATE_V_GOLD = np.ones((1, 5), dtype=np.uint8)
_DILATE_H_RED = np.ones((7, 1), dtype=np.uint8)
_DILATE_V_RED = np.ones((1, 7), dtype=np.uint8)


@dataclass(frozen=True)
class FlashDetection:
    """Detected enemy attack flash in 720p-normalized frame coordinates."""

    kind: FlashKind
    cx: int
    cy: int
    h_span: int
    v_span: int


class FlashReactionState:
    """Edge-triggered reaction state with refractory cooldown and non-blocking dodge delay.

    - Yellow parry ('parry'): fires immediately on rising edge, then latches until the
      flash disappears for `release_gap_sec` and respects `parry_cooldown_sec`.
    - Red dodge ('dodge'): arms a non-blocking pending timer (`dodge_delay_sec`, ~0.18s)
      on rising edge so Shift fires right as the unblockable hit arrives.
    """

    def __init__(
        self,
        parry_cooldown_sec: float = 0.65,
        dodge_cooldown_sec: float = 0.75,
        dodge_delay_sec: float = 0.18,
        release_gap_sec: float = 0.16,
    ) -> None:
        self.parry_cooldown_sec = parry_cooldown_sec
        self.dodge_cooldown_sec = dodge_cooldown_sec
        self.dodge_delay_sec = dodge_delay_sec
        self.release_gap_sec = release_gap_sec
        self._last_parry_t: float = -1e9
        self._last_dodge_t: float = -1e9
        self._latched_kind: FlashKind | None = None
        self._last_seen_t: float = -1e9
        self._pending_dodge_due: float | None = None
        self._pending_dodge_det: FlashDetection | None = None

    @property
    def has_pending_dodge(self) -> bool:
        return self._pending_dodge_due is not None

    def should_trigger(self, kind: FlashKind, now: float) -> bool:
        """Simple cooldown check (kept for direct prompt triggers and unit tests)."""
        if kind == "parry":
            if (now - self._last_parry_t) < self.parry_cooldown_sec:
                return False
            self._last_parry_t = now
            return True
        if (now - self._last_dodge_t) < self.dodge_cooldown_sec:
            return False
        self._last_dodge_t = now
        return True

    def observe(
        self,
        detection: FlashDetection | None,
        now: float,
    ) -> tuple[FlashKind | None, FlashDetection | None]:
        """Advance state machine on one frame and return `(action_to_fire, detection)`.

        Never blocks/sleeps; if a red flash was detected earlier, fires `'dodge'` on the
        first frame where `now >= _pending_dodge_due`.
        """
        # 1. Check if a scheduled red dodge is now due
        if self._pending_dodge_due is not None:
            if now >= self._pending_dodge_due:
                det = self._pending_dodge_det
                self._pending_dodge_due = None
                self._pending_dodge_det = None
                self._last_dodge_t = now
                return "dodge", det
            # While waiting for red dodge, still update latch timestamp if red persists
            if detection is not None and detection.kind == "dodge":
                self._last_seen_t = now
            return None, None

        # 2. Release latch once no flash has been seen for release_gap_sec
        if detection is None:
            if self._latched_kind is not None and (now - self._last_seen_t) >= self.release_gap_sec:
                self._latched_kind = None
            return None, None

        self._last_seen_t = now

        # Suppress continuous frames of the same flash burst
        if detection.kind == self._latched_kind:
            return None, None

        if detection.kind == "parry":
            if (now - self._last_parry_t) < self.parry_cooldown_sec:
                return None, None
            self._latched_kind = "parry"
            self._last_parry_t = now
            return "parry", detection

        # Red unblockable flash -> arm non-blocking delayed dodge (or fire immediately if delay <= 0)
        if (now - self._last_dodge_t) < self.dodge_cooldown_sec:
            return None, None
        self._latched_kind = "dodge"
        if self.dodge_delay_sec <= 0.0:
            self._last_dodge_t = now
            return "dodge", detection
        self._pending_dodge_due = now + self.dodge_delay_sec
        self._pending_dodge_det = detection
        return None, None


def _arm_extent(line_bool: np.ndarray, center: int, step: int, max_gap: int = 6) -> int:
    """Measure contiguous ray reach from `center`, tolerating tiny gaps from HUD/particles."""
    n = len(line_bool)
    pos = center
    last_hit = center
    gap = 0
    while 0 <= pos < n:
        if line_bool[pos]:
            last_hit = pos
            gap = 0
        else:
            gap += 1
            if gap > max_gap:
                break
        pos += step
    return abs(last_hit - center)


def _detect_red_flash(
    small: np.ndarray,
    valid: np.ndarray,
    r: np.ndarray,
    g: np.ndarray,
    b: np.ndarray,
) -> FlashDetection | None:
    """Detect Silver Palace red/magenta unblockable crosshair starburst at half-res (640x360).

    Real red unblockable flashes exhibit a vivid crimson-to-pink/magenta halo
    (R >= 205, G <= 185, B in [25, 230], R - G >= 64) around a bright white-pink core.
    Orange fire explosions have much lower B relative to G (G >= 95, B <= 55, R - B >= 150)
    and lack a crisp 4-arm thin crosshair.
    """
    h, w = small.shape[:2]
    # Real Silver Palace red unblockable flash has a vivid pink/magenta-crimson halo
    # (B >= 56, G <= 185, R >= 210, R - G >= 64) OR pure deep crimson (G <= 55, R >= 210),
    # while orange fire explosions have warm orange pixels (G >= 65 and G > B + 25).
    is_orange_flame = (g >= 60) & ((g - b) >= 25)
    red_halo = valid & (~is_orange_flame) & (r >= 208) & (g <= 185) & (b <= 232) & ((r - g) >= 64)
    if int(red_halo.sum()) < 80:
        return None

    # Local 1D cross-product: horizontal ray (~160px @ half-res) x vertical ray (~145px @ half-res)
    mask_f = red_halo.astype(np.float32)
    hx = max(31, int(w * 0.25) | 1)
    vy = max(31, int(h * 0.40) | 1)
    horiz = cv2.boxFilter(mask_f, -1, (hx, 1), borderType=cv2.BORDER_CONSTANT)
    vert = cv2.boxFilter(mask_f, -1, (1, vy), borderType=cv2.BORDER_CONSTANT)
    score_map = cv2.dilate(horiz, _DILATE_H_RED) * cv2.dilate(vert, _DILATE_V_RED)

    _, peak_score, _, (cx, cy) = cv2.minMaxLoc(score_map)
    if peak_score < 0.025:
        return None

    # Verify 4-arm reach on red_halo | bright red-white core (strictly away from solid blobs)
    red_core = valid & (r >= 235) & (g >= 130) & (b >= 135) & ((r - g) >= 10)
    ray_mask = red_halo | red_core
    band = 5
    h_line = ray_mask[max(0, cy - band) : min(h, cy + band + 1), :].any(axis=0)
    v_line = ray_mask[:, max(0, cx - band) : min(w, cx + band + 1)].any(axis=1)

    left = _arm_extent(h_line, cx, -1, max_gap=6)
    right = _arm_extent(h_line, cx, 1, max_gap=6)
    up = _arm_extent(v_line, cy, -1, max_gap=6)
    down = _arm_extent(v_line, cy, 1, max_gap=6)

    h_span = left + right
    v_span = up + down
    if (
        h_span < int(w * 0.14)
        or v_span < int(h * 0.22)
        or min(left, right) < int(w * 0.045)
        or min(up, down) < int(h * 0.055)
    ):
        return None

    # Verify concentrated red/pink halo AND bright glint near intersection (rejects red damage text)
    r_win = 48
    y0, y1 = max(0, cy - r_win), min(h, cy + r_win)
    x0, x1 = max(0, cx - r_win), min(w, cx + r_win)
    local_halo = int(red_halo[y0:y1, x0:x1].sum())
    local_core = int(red_core[max(0, cy - 26) : min(h, cy + 26), max(0, cx - 26) : min(w, cx + 26)].sum())
    # Also ensure it's not mostly warm gold (avoid stealing true yellow parry flashes)
    gold_nearby = valid & (r >= 225) & (g >= 195) & ((r - g) <= 45) & ((g - b) >= 30)
    local_gold = int(gold_nearby[y0:y1, x0:x1].sum())
    if local_halo < 55 or local_core < 10 or local_gold > local_halo * 1.4:
        return None

    return FlashDetection(kind="dodge", cx=cx * 2, cy=cy * 2, h_span=h_span * 2, v_span=v_span * 2)


def _detect_gold_flash(
    small: np.ndarray,
    valid: np.ndarray,
    r: np.ndarray,
    g: np.ndarray,
    b: np.ndarray,
) -> FlashDetection | None:
    """Detect Silver Palace yellow parry crosshair starburst at half-res (640x360)."""
    h, w = small.shape[:2]

    # Sharp bright core + golden ray pixels (excludes dim warm floors/walls/streetlights)
    bright_ray = valid & (r >= 225) & (g >= 200) & (b >= 55)
    if int(bright_ray.sum()) < 70:
        return None

    # Local 1D horizontal x vertical cross-product (~155px x 139px @ half-res)
    mask_f = bright_ray.astype(np.float32)
    hx = max(31, int(w * 0.24) | 1)
    vy = max(31, int(h * 0.38) | 1)
    horiz = cv2.boxFilter(mask_f, -1, (hx, 1), borderType=cv2.BORDER_CONSTANT)
    vert = cv2.boxFilter(mask_f, -1, (1, vy), borderType=cv2.BORDER_CONSTANT)
    score_map = cv2.dilate(horiz, _DILATE_H_GOLD) * cv2.dilate(vert, _DILATE_V_GOLD)

    _, peak_score, _, (cx, cy) = cv2.minMaxLoc(score_map)
    if peak_score < 0.022:
        return None

    # Check both horizontal and vertical line densities right at the peak
    row_density = float(horiz[max(0, cy - 3) : min(h, cy + 4), cx].max())
    col_density = float(vert[cy, max(0, cx - 3) : min(w, cx + 4)].max())
    if row_density < 0.16 or col_density < 0.16:
        return None

    # Reject giant solid-bright washes (e.g. full-screen white/gold skill flash without cross geometry):
    # measure off-axis brightness in the 4 diagonal quadrants around (cx, cy).
    white_core = valid & (r >= 235) & (g >= 225) & (b >= 175)
    gold_glow = valid & (r >= 195) & (g >= 160) & ((r - b) >= 34) & ((r - g) <= 54) & ((g - b) >= 18)
    orange_fire = valid & (r >= 190) & ((r - g) >= 62) & (g >= 70) & ((r - b) >= 100)

    ray_mask = white_core | gold_glow
    band = 4
    h_line = ray_mask[max(0, cy - band) : min(h, cy + band + 1), :].any(axis=0)
    v_line = ray_mask[:, max(0, cx - band) : min(w, cx + band + 1)].any(axis=1)

    left = _arm_extent(h_line, cx, -1, max_gap=6)
    right = _arm_extent(h_line, cx, 1, max_gap=6)
    up = _arm_extent(v_line, cy, -1, max_gap=6)
    down = _arm_extent(v_line, cy, 1, max_gap=6)

    h_span = left + right
    v_span = up + down
    if (
        h_span < int(w * 0.12)
        or v_span < int(h * 0.22)
        or min(left, right) < int(w * 0.04)
        or min(up, down) < int(h * 0.05)
    ):
        return None

    # Local halo purity (rejects orange fire explosions, purple skills, and pure white UI glare)
    r_win = 55
    y0, y1 = max(0, cy - r_win), min(h, cy + r_win)
    x0, x1 = max(0, cx - r_win), min(w, cx + r_win)
    local_gold = int(gold_glow[y0:y1, x0:x1].sum())
    local_core = int(white_core[max(0, cy - 24) : min(h, cy + 24), max(0, cx - 24) : min(w, cx + 24)].sum())
    local_orange = int(orange_fire[y0:y1, x0:x1].sum())
    if local_core < 10 or local_gold < 45 or (local_gold + local_core) < 130:
        return None
    if (local_gold / (local_orange + 30.0)) < 2.8:
        return None

    # Reject uniform full-screen bright washes (e.g. white/gold screen transition or wide sky):
    # even a close-up starburst has darker space outside its core across the full playfield.
    if float(bright_ray[valid].mean()) > 0.45:
        return None

    return FlashDetection(kind="parry", cx=cx * 2, cy=cy * 2, h_span=h_span * 2, v_span=v_span * 2)


def detect_attack_flash(
    bgr: np.ndarray,
    *,
    detect_parry: bool = True,
    detect_dodge: bool = True,
) -> FlashDetection | None:
    """Detect red unblockable flash ('dodge') or yellow parry flash ('parry') in a BGR frame."""
    if bgr is None or bgr.ndim != 3 or bgr.shape[0] < 64 or bgr.shape[1] < 64:
        return None
    if not detect_parry and not detect_dodge:
        return None

    # Fast C++ 2x2 max-pool preserves 1px bright starburst rays while shrinking compute 4x.
    dilated = cv2.dilate(bgr, _MAXPOOL_KERNEL)
    small = dilated[::2, ::2]
    h, w = small.shape[:2]

    # Mask static HUD zones: top-left minimap, bottom-left character wheel, bottom HP/skills, right legend.
    valid = np.ones((h, w), dtype=bool)
    valid[: int(h * 0.26), : int(w * 0.19)] = False
    valid[int(h * 0.65) :, : int(w * 0.22)] = False
    valid[int(h * 0.87) :, :] = False
    valid[int(h * 0.45) : int(h * 0.65), int(w * 0.90) :] = False

    b = small[:, :, 0].astype(np.int16)
    g = small[:, :, 1].astype(np.int16)
    r = small[:, :, 2].astype(np.int16)

    # Check RED unblockable flash FIRST so red-white cores are never misclassified as gold parry
    if detect_dodge:
        det_r = _detect_red_flash(small, valid, r, g, b)
        if det_r is not None:
            return det_r

    if detect_parry:
        det_g = _detect_gold_flash(small, valid, r, g, b)
        if det_g is not None:
            return det_g

    return None
