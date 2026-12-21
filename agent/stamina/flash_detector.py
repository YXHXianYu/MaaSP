"""Real-time visual detector for enemy yellow parry flashes and red unblockable flashes.

Designed from first principles for high-FPS combat loops (~25-30 FPS, ~3-5 ms/frame):
  - Uses 2x2 max-pooling via OpenCV C++ dilation so thin 1-2 px crosshair light rays
    survive downsampling without blurring into dark backgrounds.
  - Locates crosshair starburst intersections via 1D horizontal & vertical projections.
  - Verifies 4-arm ray extents (left, right, up, down) and gold-vs-orange purity so
    scene streetlights, damage numbers, and orange fire explosions are cleanly rejected.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import cv2
import numpy as np

FlashKind = Literal["parry", "dodge"]

_MAXPOOL_KERNEL = np.ones((2, 2), dtype=np.uint8)


@dataclass(frozen=True)
class FlashDetection:
    """Detected enemy attack flash in 720p-normalized frame coordinates."""

    kind: FlashKind
    cx: int
    cy: int
    h_span: int
    v_span: int


class FlashReactionState:
    """Per-kind cooldown tracker preventing duplicate inputs for a single flash burst."""

    def __init__(
        self,
        parry_cooldown_sec: float = 0.45,
        dodge_cooldown_sec: float = 0.55,
    ) -> None:
        self.parry_cooldown_sec = parry_cooldown_sec
        self.dodge_cooldown_sec = dodge_cooldown_sec
        self._last_parry_t: float = -1e9
        self._last_dodge_t: float = -1e9

    def should_trigger(self, kind: FlashKind, now: float) -> bool:
        if kind == "parry":
            if (now - self._last_parry_t) < self.parry_cooldown_sec:
                return False
            self._last_parry_t = now
            return True
        if (now - self._last_dodge_t) < self.dodge_cooldown_sec:
            return False
        self._last_dodge_t = now
        return True


def _arm_extent(line_bool: np.ndarray, center: int, step: int, max_gap: int = 8) -> int:
    """Measure contiguous ray reach from `center`, tolerating small gaps from HUD/particles."""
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


def _eval_crosshair(
    ray_mask: np.ndarray,
    color_mask: np.ndarray,
    core_mask: np.ndarray,
    orange_mask: np.ndarray | None = None,
    min_color_ratio: float = 3.0,
) -> tuple[bool, int, int, int, int]:
    """Verify whether `ray_mask` contains a true 4-arm crosshair starburst."""
    h, w = ray_mask.shape
    if int(color_mask.sum()) < 50:
        return False, 0, 0, 0, 0

    row_proj = cv2.blur(ray_mask.sum(axis=1, dtype=np.float32).reshape(-1, 1), (1, 5)).ravel()
    col_proj = cv2.blur(ray_mask.sum(axis=0, dtype=np.float32).reshape(1, -1), (5, 1)).ravel()

    cy = int(np.argmax(row_proj))
    cx = int(np.argmax(col_proj))

    band = 5
    h_line = ray_mask[max(0, cy - band) : min(h, cy + band + 1), :].any(axis=0)
    v_line = ray_mask[:, max(0, cx - band) : min(w, cx + band + 1)].any(axis=1)

    left = _arm_extent(h_line, cx, -1, max_gap=8)
    right = _arm_extent(h_line, cx, 1, max_gap=8)
    up = _arm_extent(v_line, cy, -1, max_gap=8)
    down = _arm_extent(v_line, cy, 1, max_gap=8)

    h_span = left + right
    v_span = up + down

    if (
        h_span < int(w * 0.12)
        or v_span < int(h * 0.24)
        or min(left, right) < int(w * 0.04)
        or min(up, down) < int(h * 0.05)
    ):
        return False, cx * 2, cy * 2, h_span * 2, v_span * 2

    # Evaluate halo color vs orange fire over a wider box (110px at 720p) so huge white cores
    # still include their surrounding gold/red halo.
    r_win = 55
    y0, y1 = max(0, cy - r_win), min(h, cy + r_win)
    x0, x1 = max(0, cx - r_win), min(w, cx + r_win)
    local_color = int(color_mask[y0:y1, x0:x1].sum())
    local_core = int(core_mask[max(0, cy - 22) : min(h, cy + 22), max(0, cx - 22) : min(w, cx + 22)].sum())
    if local_core < 8 or (local_color + local_core) < 120 or local_color < 40:
        return False, cx * 2, cy * 2, h_span * 2, v_span * 2

    if orange_mask is not None:
        local_orange = int(orange_mask[y0:y1, x0:x1].sum())
        color_ratio = local_color / (local_orange + 30.0)
        if color_ratio < min_color_ratio:
            return False, cx * 2, cy * 2, h_span * 2, v_span * 2

    return True, cx * 2, cy * 2, h_span * 2, v_span * 2


def detect_attack_flash(
    bgr: np.ndarray,
    *,
    detect_parry: bool = True,
    detect_dodge: bool = True,
) -> FlashDetection | None:
    """Detect yellow parry flash ('parry') or red unblockable flash ('dodge') in a BGR frame."""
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

    # Orange fire explosion signature (high R, medium G, very low B) used to reject false triggers.
    orange_fire = valid & (r >= 180) & ((r - g) >= 65) & (g >= 70) & ((r - b) >= 100)

    if detect_parry:
        white_core = valid & (r >= 235) & (g >= 225) & (b >= 175)
        gold_glow = valid & (r >= 175) & (g >= 145) & ((r - b) >= 35) & ((r - g) <= 55) & ((g - b) >= 18)
        gold_ray = white_core | gold_glow
        ok, cx, cy, h_span, v_span = _eval_crosshair(
            gold_ray,
            gold_glow,
            white_core,
            orange_mask=orange_fire,
            min_color_ratio=3.0,
        )
        if ok:
            return FlashDetection(kind="parry", cx=cx, cy=cy, h_span=h_span, v_span=v_span)

    if detect_dodge:
        red_core = valid & (r >= 235) & (g >= 130) & (b >= 120) & ((r - g) >= 25) & ((r - b) >= 25)
        red_glow = valid & (r >= 190) & ((r - g) >= 95) & ((r - b) >= 90) & (g <= 115) & (b <= 125)
        red_ray = red_core | red_glow
        ok, cx, cy, h_span, v_span = _eval_crosshair(
            red_ray,
            red_glow,
            red_core,
            orange_mask=orange_fire,
            min_color_ratio=2.0,
        )
        if ok:
            return FlashDetection(kind="dodge", cx=cx, cy=cy, h_span=h_span, v_span=v_span)

    return None
