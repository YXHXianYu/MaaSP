"""Clean-room 18-gift icon matcher, Bag inventory scanner, Guide scanner, and Office gift bar parser."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from gift.config import GIFT_CATALOG, GIFT_ITEMS


@dataclass(frozen=True)
class OfficeGiftSlot:
    """Single slot detected along the bottom gift bar in the office 赠送礼物 panel."""

    slot_index: int
    cx: int
    cy: int
    gift_key: str | None
    tier: str | None  # "gold" | "purple" | None
    is_favorite: bool  # True if bright pink heart ❤️ is in top-left corner
    owned_count: int | None
    match_score: float


def _load_bgr_unicode(path: Path) -> np.ndarray | None:
    if not path.is_file():
        return None
    buf = np.fromfile(str(path), dtype=np.uint8)
    if buf.size == 0:
        return None
    return cv2.imdecode(buf, cv2.IMREAD_COLOR)


def detect_slot_tier(patch_bgr: np.ndarray) -> str | None:
    """Detect whether a dark-background icon card has a gold or purple rarity glow strip at bottom."""
    if patch_bgr is None or patch_bgr.size == 0:
        return None
    h, w = patch_bgr.shape[:2]
    if h < 20 or w < 20:
        return None
    strip = patch_bgr[int(h * 0.84) :, 4 : max(5, w - 4)].astype(np.float32)
    b = float(strip[:, :, 0].mean())
    g = float(strip[:, :, 1].mean())
    r = float(strip[:, :, 2].mean())
    if r > 120.0 and g > 95.0 and (r - b) > 35.0:
        return "gold"
    if b > 105.0 and r > 80.0 and (b - g) > 15.0:
        return "purple"
    return None


def detect_favorite_heart(patch_bgr: np.ndarray) -> bool:
    """Detect the bright pink-red favorite heart ❤️ badge in the top-left corner of an office gift slot."""
    if patch_bgr is None or patch_bgr.size == 0:
        return False
    h, w = patch_bgr.shape[:2]
    tl = patch_bgr[1 : max(2, int(h * 0.32)), 1 : max(2, int(w * 0.32))].astype(np.int16)
    if tl.size == 0:
        return False
    # Real pink heart pixels: high R (>= 185), low-mid G (<= 135), elevated B (>= 100)
    heart_px = int(((tl[:, :, 2] >= 185) & (tl[:, :, 1] <= 135) & (tl[:, :, 0] >= 100)).sum())
    return heart_px >= 12


class GiftIconMatcher:
    """Matches dark-background gift icons (Bag / 送礼指南 / Office bar) against 18 clean-room templates."""

    def __init__(self, template_dir: Path | str | None = None) -> None:
        if template_dir is None:
            # Resolve relative to agent/ -> assets/resource/image/gift or resource/image/gift (release zip)
            root = Path(__file__).resolve().parents[2]
            cand1 = root / "assets" / "resource" / "image" / "gift"
            cand2 = root / "resource" / "image" / "gift"
            template_dir = cand1 if cand1.is_dir() else cand2
        self.template_dir = Path(template_dir)
        self._templates: dict[str, tuple[np.ndarray, np.ndarray, str]] = {}
        self._load_templates()

    def _load_templates(self) -> None:
        for item in GIFT_ITEMS:
            tpl_path = self.template_dir / f"{item.key}.png"
            img = _load_bgr_unicode(tpl_path)
            if img is None:
                continue
            t52 = cv2.resize(img, (52, 52), interpolation=cv2.INTER_AREA)
            inner = t52[4:48, 4:48]
            hsv = cv2.cvtColor(inner, cv2.COLOR_BGR2HSV)
            hist = cv2.calcHist([hsv], [0, 1], None, [18, 8], [0, 180, 0, 256])
            cv2.normalize(hist, hist)
            self._templates[item.key] = (inner, hist, item.tier)

    @property
    def loaded_count(self) -> int:
        return len(self._templates)

    def match(
        self,
        patch_bgr: np.ndarray,
        *,
        min_combined: float = 0.80,
        min_cc: float = 0.78,
        tier_filter: str | None = None,
    ) -> tuple[str, float, float] | None:
        """Return `(gift_key, combined_score, cc_score)` or None if below threshold."""
        if patch_bgr is None or patch_bgr.size == 0 or not self._templates:
            return None
        c52 = cv2.resize(patch_bgr, (52, 52), interpolation=cv2.INTER_AREA)
        c_hsv = cv2.cvtColor(c52[4:48, 4:48], cv2.COLOR_BGR2HSV)
        c_hist = cv2.calcHist([c_hsv], [0, 1], None, [18, 8], [0, 180, 0, 256])
        cv2.normalize(c_hist, c_hist)

        best_key: str | None = None
        best_comb = -1.0
        best_cc = -1.0

        for key, (t_inner, t_hist, tier) in self._templates.items():
            if tier_filter and tier != tier_filter:
                continue
            cc = float(cv2.matchTemplate(c52, t_inner, cv2.TM_CCOEFF_NORMED).max())
            hc = float(cv2.compareHist(c_hist, t_hist, cv2.HISTCMP_CORREL))
            comb = 0.72 * max(0.0, cc) + 0.28 * max(0.0, hc)
            if comb > best_comb:
                best_comb = comb
                best_cc = cc
                best_key = key

        if best_key is None or best_comb < min_combined or best_cc < min_cc:
            return None
        return best_key, best_comb, best_cc


def scan_character_guide_favorites(
    img: np.ndarray,
    matcher: GiftIconMatcher,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Dynamically scan the 3 送礼指南 icons in 同谋 → 记录 and split into `(gold_keys, purple_keys)`."""
    if img is None or img.size == 0:
        return (), ()
    h, w = img.shape[:2]
    scale = min(w / 1280.0, h / 720.0)
    # 送礼指南 3 icon slots anchored on left panel: x = 163, 223, 283, y = 214..266 at 720p
    slot_xs = (163, 223, 283)
    y0 = int(round(214 * scale))
    size = max(20, int(round(52 * scale)))

    gold: list[str] = []
    purple: list[str] = []
    for base_x in slot_xs:
        x0 = int(round(base_x * scale))
        patch = img[y0 : y0 + size, x0 : x0 + size]
        if patch.size == 0 or float(patch.std()) < 15.0:
            continue
        tier_hint = detect_slot_tier(patch)
        hit = matcher.match(patch, min_combined=0.60, min_cc=0.55, tier_filter=tier_hint)
        if hit is None:
            hit = matcher.match(patch, min_combined=0.60, min_cc=0.55, tier_filter=None)
        if hit is None:
            continue
        key = hit[0]
        tier = GIFT_CATALOG[key].tier
        if tier == "gold" and key not in gold:
            gold.append(key)
        elif tier == "purple" and key not in purple:
            purple.append(key)
    return tuple(gold), tuple(purple)


def scan_bag_valuables(
    img: np.ndarray,
    ocr_items: list[tuple[str, list[int], float]],
    matcher: GiftIconMatcher,
    *,
    rows: int = 5,
    cols: int = 9,
) -> dict[str, int]:
    """Scan the 背包 → 贵重物 grid and return `{gift_key: owned_count}` for all visible gifts."""
    if img is None or img.size == 0:
        return {}
    h, w = img.shape[:2]
    scale = min(w / 1280.0, h / 720.0)

    # Pre-parse integer OCR labels on the grid region
    num_boxes: list[tuple[int, float, float]] = []
    for text, box, _score in ocr_items:
        m = re.fullmatch(r"\s*x?\s*(\d{1,5})\s*", text.strip(), re.IGNORECASE)
        if not m:
            continue
        val = int(m.group(1))
        cx = box[0] + box[2] * 0.5
        cy = box[1] + box[3] * 0.5
        num_boxes.append((val, cx, cy))

    found: dict[str, int] = {}
    for r in range(rows):
        y0 = int(round((84 + r * 111) * scale))
        cell_h = int(round(84 * scale))
        if y0 + cell_h >= h:
            break
        for c in range(cols):
            x0 = int(round((31 + c * 96) * scale))
            cell_w = int(round(88 * scale))
            if x0 + cell_w >= w:
                break
            cell = img[y0 : y0 + cell_h, x0 : x0 + cell_w]
            if cell.size == 0 or float(cell.std()) < 15.0:
                continue
            hit = matcher.match(cell, min_combined=0.80, min_cc=0.78)
            if hit is None:
                continue
            gift_key = hit[0]
            # Find the quantity label directly under this cell: x in [x0, x0+cell_w], y in [y0+74, y0+108]
            fy0 = y0 + int(round(74 * scale))
            fy1 = y0 + int(round(108 * scale))
            qty = 0
            best_dist = 1e9
            cell_cx = x0 + cell_w * 0.5
            for val, nx, ny in num_boxes:
                if x0 - 4 <= nx <= x0 + cell_w + 4 and fy0 <= ny <= fy1:
                    dist = abs(nx - cell_cx)
                    if dist < best_dist:
                        best_dist = dist
                        qty = val
            if qty > 0:
                found[gift_key] = max(found.get(gift_key, 0), qty)
            elif gift_key not in found:
                # Matched icon without OCR number (rare single-digit OCR miss) -> record at least 1
                found[gift_key] = 1
    return found


def scan_office_gift_bar(
    img: np.ndarray,
    ocr_items: list[tuple[str, list[int], float]],
    matcher: GiftIconMatcher,
    *,
    max_slots: int = 12,
) -> list[OfficeGiftSlot]:
    """Scan bottom gift bar in office 赠送礼物 panel, returning slot coords, heart flag, key, & count."""
    if img is None or img.size == 0:
        return []
    h, w = img.shape[:2]
    scale = min(w / 1280.0, h / 720.0)
    # Bottom-anchored bar: at 720p, slots at x0 = 46 + i*63, y0 = 569 (h - 151), size 52x52
    y0 = h - int(round(151 * scale))
    size = max(20, int(round(52 * scale)))

    # Parse count labels (either "19" or "1/19") inside the bar
    count_boxes: list[tuple[int, float, float]] = []
    for text, box, _score in ocr_items:
        s = text.strip()
        m = re.search(r"(?:\d+/)?(\d+)", s)
        if not m:
            continue
        cx = box[0] + box[2] * 0.5
        cy = box[1] + box[3] * 0.5
        count_boxes.append((int(m.group(1)), cx, cy))

    slots: list[OfficeGiftSlot] = []
    for i in range(max_slots):
        x0 = int(round((46 + i * 63) * scale))
        if x0 + size >= int(w * 0.72):
            break
        patch = img[y0 : y0 + size, x0 : x0 + size]
        if patch.size == 0 or float(patch.std()) < 14.0:
            break
        # Stop if slot looks like empty dark bar background
        if float(patch.mean()) < 22.0 and float(patch.std()) < 18.0:
            break
        is_fav = detect_favorite_heart(patch)
        tier_hint = detect_slot_tier(patch)
        hit = matcher.match(patch, min_combined=0.58, min_cc=0.52, tier_filter=tier_hint)
        if hit is None:
            hit = matcher.match(patch, min_combined=0.58, min_cc=0.52, tier_filter=None)
        gift_key = hit[0] if hit else None
        score = hit[1] if hit else 0.0
        tier = GIFT_CATALOG[gift_key].tier if gift_key else tier_hint

        owned: int | None = None
        for val, nx, ny in count_boxes:
            if x0 <= nx <= x0 + size + 8 and y0 + int(size * 0.45) <= ny <= y0 + size + 12:
                owned = val
                break

        slots.append(
            OfficeGiftSlot(
                slot_index=i,
                cx=x0 + size // 2,
                cy=y0 + size // 2,
                gift_key=gift_key,
                tier=tier,
                is_favorite=is_fav,
                owned_count=owned,
                match_score=score,
            )
        )
    return slots


def parse_office_quotas(
    ocr_items: list[tuple[str, list[int], float]],
) -> tuple[int | None, int | None]:
    """Parse `(char_remaining, global_remaining)` from office 赠送礼物 right-side OCR."""
    char_rem: int | None = None
    global_rem: int | None = None

    for text, box, _score in ocr_items:
        s = re.sub(r"\s+", "", text)
        if box[0] < 900:
            continue
        m_char = re.search(r"(\d+)/(\d+)", s)
        if m_char and box[1] >= 460 and box[1] <= 535:
            char_rem = int(m_char.group(1))
        m_glob = re.search(r"今日可赠送[：:]*(\d+)", s)
        if m_glob:
            global_rem = int(m_glob.group(1))
    return char_rem, global_rem


def parse_shop_coin_balance(
    ocr_items: list[tuple[str, list[int], float]],
    frame_width: int = 1280,
) -> int | None:
    """Parse silver coin balance in top-right of 银河商港 (`x >= frame_width - 320, y <= 65`)."""
    min_x = max(600, frame_width - 320)
    best: int | None = None
    for text, box, _score in ocr_items:
        if box[0] < min_x or box[1] > 65:
            continue
        cleaned = text.replace(",", "").replace(" ", "")
        m = re.fullmatch(r"(\d{1,9})", cleaned)
        if m:
            val = int(m.group(1))
            if best is None or val > best:
                best = val
    return best


def parse_modal_exchange_qty(ocr_items: list[tuple[str, list[int], float]]) -> int | None:
    """Parse current quantity from 银河商港 道具详情 modal (`兑换数量：N`)."""
    for text, _box, _score in ocr_items:
        m = re.search(r"兑换数量[：:\s]*(\d+)", text)
        if m:
            return int(m.group(1))
    return None


OcrCallable = Callable[..., list[tuple[str, list[int], float]]]
