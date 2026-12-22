"""Pure-OpenCV vision engine and mini-game loop for Silver Palace Coffee Workshop.

Core order-to-candidate SIFT matching, selection-marker confirmation, Step 3
fire-bar hold control, and Step 4 milk-frothing timing control are adapted from
Qian0318/sp-auto-coffee (MIT License; see SP_AUTO_COFFEE_LICENSE), extended with
HSV color histograms for reliable 720p syrup/bean differentiation.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from log_utils import get_logger
from stamina.catalog import VK_SPACE
from stamina.session import GameSession

from coffee.config import (
    ARROW_ROI,
    BAR_RECT,
    FIRE_FILL_THRESHOLD,
    FIRE_MAX_HOLD_SEC,
    FIRE_RELEASE_LEAD_PX,
    FIRE_TARGET_LINE_THRESHOLD,
    MARKER_H,
    MARKER_MIN_P90,
    MARKER_RIGHT_INSET,
    MARKER_TOP_OFFSET,
    MARKER_W,
    STEP1_CANDIDATES,
    STEP1_NEXT_ROW_SLOTS,
    STEP1_SLOTS,
    STEP2_CANDIDATES,
    STEP2_SLOTS,
    STEP4_ARROW_MATCH_THRESHOLD,
    STEP4_BLOCK_BRIGHTNESS,
    STEP4_HIT_MARGIN_PX,
    STEP4_MAX_SEC,
    STEP4_MIN_PRESS_INTERVAL,
    STEP4_TARGET_CHANGE_PX,
    STEP_ICON_ROI,
    CandidateDef,
    Rect,
)

logger = get_logger("Coffee")


def find_coffee_template(filename: str) -> np.ndarray | None:
    """Locate a self-captured coffee template PNG in resource/ or assets/resource/."""
    agent_root = Path(__file__).resolve().parent.parent
    candidates = [
        agent_root.parent / "resource" / "image" / "coffee" / filename,
        agent_root.parent / "assets" / "resource" / "image" / "coffee" / filename,
        Path.cwd() / "resource" / "image" / "coffee" / filename,
        Path.cwd() / "assets" / "resource" / "image" / "coffee" / filename,
    ]
    for path in candidates:
        if path.is_file():
            data = np.fromfile(str(path), dtype=np.uint8)
            img = cv2.imdecode(data, cv2.IMREAD_COLOR)
            if img is not None:
                return img
    return None


@dataclass(frozen=True)
class _SlotFeature:
    descriptors: np.ndarray | None
    color_hist: np.ndarray | None


@dataclass(frozen=True)
class MatchedCandidate:
    slot_index: int
    candidate_index: int
    candidate: CandidateDef
    sift_matches: int
    combined_score: float


def compute_viewport_transform(frame: np.ndarray) -> tuple[float, float, int, int]:
    """Return (sx, sy, ox, oy) mapping 1280x720 baseline coords into `frame`.

    Handles native 16:9 (1280x720) as identity, and strips symmetric top/bottom
    black letterbox bars on 16:10 (1152x720 -> active 1152x648) if present.
    """
    h, w = frame.shape[:2]
    if w == 1280 and h == 720:
        return 1.0, 1.0, 0, 0
    expected_h = round(w * 9.0 / 16.0)
    if h > expected_h + 4:
        pad = (h - expected_h) // 2
        top_strip = frame[: max(1, pad - 2), :]
        bot_strip = frame[h - max(1, pad - 2) :, :]
        if float(top_strip.mean()) < 10.0 and float(bot_strip.mean()) < 10.0:
            return w / 1280.0, expected_h / 720.0, 0, pad
    return w / 1280.0, h / 720.0, 0, 0


def map_point(pt: tuple[int, int], transform: tuple[float, float, int, int]) -> tuple[int, int]:
    sx, sy, ox, oy = transform
    return (ox + round(pt[0] * sx), oy + round(pt[1] * sy))


class CoffeeVisionEngine:
    """Stateless-friendly OpenCV SIFT + HSV color matcher and real-time Step 3/4 detector."""

    def __init__(self) -> None:
        self._sift = cv2.SIFT_create(nfeatures=1000, contrastThreshold=0.02, edgeThreshold=10.0)
        self._bf = cv2.BFMatcher(cv2.NORM_L2)
        self.daily_lock_tpl = find_coffee_template("daily_lock.png")
        self.step3_icon_tpl = find_coffee_template("step3_icon.png")
        self.step4_icon_tpl = find_coffee_template("step4_icon.png")
        self._arrow_tpl_gray, self._arrow_tpl_mask = self._load_arrow_template()

        self._candidate_cache: dict[str, list[_SlotFeature]] = {}
        self._recorded_order_slots: list[_SlotFeature] | None = None

    @staticmethod
    def _load_arrow_template() -> tuple[np.ndarray | None, np.ndarray | None]:
        tpl = find_coffee_template("step4_arrow.png")
        if tpl is None:
            return None, None
        hsv = cv2.cvtColor(tpl, cv2.COLOR_BGR2HSV)
        mask = ((hsv[:, :, 2] > 165) & (hsv[:, :, 1] < 95)).astype(np.uint8) * 255
        if not mask.any():
            return None, None
        return cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY), mask

    def reset_round_cache(self) -> None:
        self._candidate_cache.clear()
        self._recorded_order_slots = None

    def clear_recorded_order(self) -> None:
        self._recorded_order_slots = None

    def _crop(self, img: np.ndarray, rect: Rect, transform: tuple[float, float, int, int]) -> np.ndarray:
        r = rect.scaled(*transform)
        h, w = img.shape[:2]
        x0, y0 = max(0, r.x), max(0, r.y)
        x1, y1 = min(w, r.x + r.w), min(h, r.y + r.h)
        return img[y0:y1, x0:x1]

    def extract_feature(
        self,
        bgr: np.ndarray,
        gray: np.ndarray,
        rect: Rect,
        transform: tuple[float, float, int, int],
        upscale: float = 4.0,
    ) -> _SlotFeature:
        crop_bgr = self._crop(bgr, rect, transform)
        crop_gray = self._crop(gray, rect, transform)
        if crop_gray.size == 0:
            return _SlotFeature(None, None)

        up_w = max(8, round(crop_gray.shape[1] * upscale))
        up_h = max(8, round(crop_gray.shape[0] * upscale))
        up = cv2.resize(crop_gray, (up_w, up_h), interpolation=cv2.INTER_CUBIC)
        _, desc = self._sift.detectAndCompute(up, None)

        hsv = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2HSV)
        color_mask = ((hsv[:, :, 1] > 45) & (hsv[:, :, 2] > 45)).astype(np.uint8) * 255
        if int(color_mask.sum()) > 255 * 12:
            hist = cv2.calcHist([hsv], [0, 1], color_mask, [24, 8], [0, 180, 0, 256])
            cv2.normalize(hist, hist, 0, 1, cv2.NORM_MINMAX)
        else:
            hist = None
        return _SlotFeature(desc, hist)

    def hybrid_score(self, a: _SlotFeature, b: _SlotFeature) -> tuple[int, float]:
        if a.descriptors is None or b.descriptors is None:
            return 0, 0.0
        if len(a.descriptors) < 2 or len(b.descriptors) < 2:
            return 0, 0.0
        sift_good = sum(
            1 for m, n in self._bf.knnMatch(a.descriptors, b.descriptors, k=2) if m.distance < 0.75 * n.distance
        )
        color_bonus = 0.0
        if a.color_hist is not None and b.color_hist is not None:
            corr = float(cv2.compareHist(a.color_hist, b.color_hist, cv2.HISTCMP_CORREL))
            color_bonus = 25.0 * max(0.0, corr)
        return sift_good, sift_good + color_bonus

    def match_candidates(
        self,
        slot_features: list[_SlotFeature],
        candidate_defs: tuple[CandidateDef, ...],
        candidate_features: list[_SlotFeature],
        *,
        min_sift: int = 18,
        min_combined: float = 26.0,
        min_margin: float = 7.0,
    ) -> list[MatchedCandidate]:
        """Match order slot features to right-panel candidates.

        Single-select categories (bean, cup, syrup, topping) keep only the highest-scoring
        candidate per category; multi-select categories (Step 2 base ingredients: milk/ice/water)
        deduplicate by candidate_index so orders requiring both milk and ice both match!
        """
        single_best: dict[str, MatchedCandidate] = {}
        multi_best: dict[int, MatchedCandidate] = {}

        for slot_idx, sf in enumerate(slot_features):
            scored = [self.hybrid_score(sf, cf) for cf in candidate_features]
            if not scored:
                continue
            combined = [sc for _, sc in scored]
            best_i = int(np.argmax(combined))
            best_sg, best_sc = scored[best_i]
            runner = sorted(combined, reverse=True)[1] if len(combined) > 1 else 0.0
            if best_sg < min_sift or best_sc < min_combined or (best_sc - runner) < min_margin:
                continue
            cand = candidate_defs[best_i]
            mc = MatchedCandidate(slot_idx, best_i, cand, best_sg, best_sc)
            if cand.multi_select:
                prev = multi_best.get(best_i)
                if prev is None or mc.combined_score > prev.combined_score:
                    multi_best[best_i] = mc
            else:
                prev = single_best.get(cand.category)
                if prev is None or mc.combined_score > prev.combined_score:
                    single_best[cand.category] = mc

        results = list(single_best.values()) + list(multi_best.values())
        results.sort(key=lambda m: m.slot_index)
        return results

    def _get_candidate_features(
        self,
        step_name: str,
        candidate_defs: tuple[CandidateDef, ...],
        bgr: np.ndarray,
        gray: np.ndarray,
        transform: tuple[float, float, int, int],
    ) -> list[_SlotFeature]:
        cached = self._candidate_cache.get(step_name)
        if cached is not None:
            return cached
        return [self.extract_feature(bgr, gray, c.rect, transform) for c in candidate_defs]

    def _remember_candidate_features(
        self,
        step_name: str,
        feats: list[_SlotFeature],
        matches: list[MatchedCandidate],
    ) -> None:
        """Only cache right-panel candidate features once a high-confidence match proves fade-in finished."""
        if step_name in self._candidate_cache:
            return
        if matches and max(m.combined_score for m in matches) >= 45.0 and all(f.descriptors is not None for f in feats):
            self._candidate_cache[step_name] = feats

    def match_step1(
        self,
        bgr: np.ndarray,
        gray: np.ndarray,
        transform: tuple[float, float, int, int],
        *,
        try_next_row: bool = True,
    ) -> list[MatchedCandidate]:
        cfeats = self._get_candidate_features("step1", STEP1_CANDIDATES, bgr, gray, transform)
        slots_r1 = [self.extract_feature(bgr, gray, r, transform) for r in STEP1_SLOTS]
        matches = self.match_candidates(slots_r1, STEP1_CANDIDATES, cfeats)
        if any(m.candidate.category == "bean" for m in matches):
            self._remember_candidate_features("step1", cfeats, matches)
            self._recorded_order_slots = slots_r1
            return matches
        if try_next_row:
            slots_r2 = [self.extract_feature(bgr, gray, r, transform) for r in STEP1_NEXT_ROW_SLOTS]
            matches2 = self.match_candidates(slots_r2, STEP1_CANDIDATES, cfeats)
            if any(m.candidate.category == "bean" for m in matches2):
                self._remember_candidate_features("step1", cfeats, matches2)
                self._recorded_order_slots = slots_r2
                return matches2
        return []

    def match_step2(
        self,
        bgr: np.ndarray,
        gray: np.ndarray,
        transform: tuple[float, float, int, int],
    ) -> list[MatchedCandidate]:
        cfeats = self._get_candidate_features("step2", STEP2_CANDIDATES, bgr, gray, transform)
        if self._recorded_order_slots is not None and len(self._recorded_order_slots) > 1:
            sfeats = self._recorded_order_slots[1:]
        else:
            sfeats = [self.extract_feature(bgr, gray, r, transform) for r in STEP2_SLOTS]
        matches = self.match_candidates(sfeats, STEP2_CANDIDATES, cfeats)
        self._remember_candidate_features("step2", cfeats, matches)
        return matches

    def is_marker_lit(
        self,
        gray: np.ndarray,
        candidate: CandidateDef,
        transform: tuple[float, float, int, int],
    ) -> bool:
        mrect = Rect(
            candidate.rect.x + candidate.rect.w - MARKER_RIGHT_INSET,
            candidate.rect.y + MARKER_TOP_OFFSET,
            MARKER_W,
            MARKER_H,
        )
        crop = self._crop(gray, mrect, transform)
        return crop.size > 0 and float(np.percentile(crop, 90)) >= MARKER_MIN_P90

    def match_step_icon(
        self,
        bgr: np.ndarray,
        template: np.ndarray | None,
        transform: tuple[float, float, int, int],
    ) -> float:
        if template is None:
            return 0.0
        roi = self._crop(bgr, STEP_ICON_ROI, transform)
        sx, sy, _, _ = transform
        tpl = template
        if abs(sx - 1.0) > 0.02 or abs(sy - 1.0) > 0.02:
            tw = max(8, round(tpl.shape[1] * sx))
            th = max(8, round(tpl.shape[0] * sy))
            tpl = cv2.resize(tpl, (tw, th), interpolation=cv2.INTER_AREA)
        if roi.shape[0] < tpl.shape[0] or roi.shape[1] < tpl.shape[1]:
            return 0.0
        return float(cv2.matchTemplate(roi, tpl, cv2.TM_CCOEFF_NORMED).max())

    def detect_step3_or_step4(
        self,
        bgr: np.ndarray,
        transform: tuple[float, float, int, int],
    ) -> str | None:
        s3 = self.match_step_icon(bgr, self.step3_icon_tpl, transform)
        s4 = self.match_step_icon(bgr, self.step4_icon_tpl, transform)
        if s3 >= 0.75 and s3 > s4 + 0.08:
            return "step3"
        if s4 >= 0.75 and s4 > s3 + 0.08:
            return "step4"
        return None

    def detect_fire_target_y(
        self,
        bgr: np.ndarray,
        transform: tuple[float, float, int, int],
    ) -> int | None:
        """Detect the bright horizontal target line y-coordinate inside the Step 3 bar."""
        bar = BAR_RECT.scaled(*transform)
        crop = bgr[bar.y : bar.y + bar.h, bar.x : bar.x + bar.w]
        if crop.size == 0:
            return None
        rows = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).mean(axis=1)
        above = rows >= FIRE_TARGET_LINE_THRESHOLD
        best_peak = -1.0
        best_y: int | None = None
        i = 0
        while i < len(above):
            if not above[i]:
                i += 1
                continue
            j = i
            while j < len(above) and above[j]:
                j += 1
            peak_idx = i + int(np.argmax(rows[i:j]))
            peak = float(rows[peak_idx])
            if peak > best_peak:
                best_peak = peak
                best_y = bar.y + peak_idx
            i = j
        return best_y

    def detect_fire_fill_top(
        self,
        bgr: np.ndarray,
        transform: tuple[float, float, int, int],
    ) -> int | None:
        """Detect the top y-coordinate of the rising fill inside the Step 3 bar."""
        bar = BAR_RECT.scaled(*transform)
        crop = bgr[bar.y : bar.y + bar.h, bar.x : bar.x + bar.w]
        if crop.size == 0:
            return None
        rows = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).mean(axis=1)
        if rows.size == 0 or rows[-1] < FIRE_FILL_THRESHOLD:
            return None
        idx = rows.size - 1
        while idx >= 0 and rows[idx] >= FIRE_FILL_THRESHOLD:
            idx -= 1
        return bar.y + idx + 1

    def detect_step4_block(
        self,
        bgr: np.ndarray,
        transform: tuple[float, float, int, int],
    ) -> tuple[int, int] | None:
        """Detect the bright target block (y_start, y_end) inside the Step 4 bar."""
        bar = BAR_RECT.scaled(*transform)
        crop = bgr[bar.y : bar.y + bar.h, bar.x : bar.x + bar.w]
        if crop.size == 0:
            return None
        rows = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).mean(axis=1)
        above = rows >= STEP4_BLOCK_BRIGHTNESS
        groups: list[tuple[int, int]] = []
        start: int | None = None
        for idx, val in enumerate(above):
            if val and start is None:
                start = idx
            elif not val and start is not None:
                groups.append((start, idx - 1))
                start = None
        if start is not None:
            groups.append((start, len(above) - 1))
        if not groups:
            return None
        s, e = max(groups, key=lambda g: g[1] - g[0])
        return bar.y + s, bar.y + e

    def detect_step4_arrow_y(
        self,
        bgr: np.ndarray,
        transform: tuple[float, float, int, int],
    ) -> int | None:
        """Detect the vertical center y of the moving white star-arrow in Step 4."""
        aroi = ARROW_ROI.scaled(*transform)
        crop = bgr[aroi.y : aroi.y + aroi.h, aroi.x : aroi.x + aroi.w]
        if crop.size == 0:
            return None

        # Primary: masked template matching using self-captured step4_arrow.png
        if self._arrow_tpl_gray is not None and self._arrow_tpl_mask is not None:
            sx, sy, _, _ = transform
            tpl_g = self._arrow_tpl_gray
            tpl_m = self._arrow_tpl_mask
            if abs(sx - 1.0) > 0.02 or abs(sy - 1.0) > 0.02:
                tw = max(4, round(tpl_g.shape[1] * sx))
                th = max(4, round(tpl_g.shape[0] * sy))
                tpl_g = cv2.resize(tpl_g, (tw, th), interpolation=cv2.INTER_AREA)
                tpl_m = cv2.resize(tpl_m, (tw, th), interpolation=cv2.INTER_NEAREST)
            if crop.shape[0] >= tpl_g.shape[0] and crop.shape[1] >= tpl_g.shape[1]:
                gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
                try:
                    res = cv2.matchTemplate(gray, tpl_g, cv2.TM_CCORR_NORMED, mask=tpl_m)
                    _, score, _, loc = cv2.minMaxLoc(res)
                    if score >= STEP4_ARROW_MATCH_THRESHOLD:
                        return aroi.y + loc[1] + tpl_g.shape[0] // 2
                except cv2.error:
                    pass

        # Fallback: bright low-saturation compact blob
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        mask = ((hsv[:, :, 2] > 180) & (hsv[:, :, 1] < 75)).astype(np.uint8) * 255
        num, _, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
        best_area = 0
        best_cy: int | None = None
        for i in range(1, num):
            area = int(stats[i, cv2.CC_STAT_AREA])
            bw = int(stats[i, cv2.CC_STAT_WIDTH])
            bh = int(stats[i, cv2.CC_STAT_HEIGHT])
            if 15 <= area <= 850 and 4 <= bw <= 45 and 4 <= bh <= 45:
                if area > best_area:
                    best_area = area
                    best_cy = int(round(centroids[i][1]))
        return (aroi.y + best_cy) if best_cy is not None else None


def _confirm_markers(
    session: GameSession,
    engine: CoffeeVisionEngine,
    matches: list[MatchedCandidate],
    transform: tuple[float, float, int, int],
    timeout: float = 0.75,
) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if session.stopping:
            return False
        img = session.grab()
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        if all(engine.is_marker_lit(gray, m.candidate, transform) for m in matches):
            return True
        session.sleep(0.04)
    return False


def _run_step3_hold(
    session: GameSession,
    engine: CoffeeVisionEngine,
    frame: np.ndarray,
    transform: tuple[float, float, int, int],
) -> bool:
    target_y = engine.detect_fire_target_y(frame, transform)
    if target_y is None:
        return False

    lead_px = max(3, round(FIRE_RELEASE_LEAD_PX * transform[1]))
    logger.info("Step 3 (火候控制): target_y=%d, holding Space (lead=%dpx)...", target_y, lead_px)
    session.ctrl.post_key_down(VK_SPACE).wait()
    fill_top: int | None = None
    try:
        deadline = time.monotonic() + FIRE_MAX_HOLD_SEC
        while time.monotonic() < deadline and not session.stopping:
            cur = session.grab()
            fill_top = engine.detect_fire_fill_top(cur, transform)
            if fill_top is not None and fill_top <= target_y + lead_px:
                break
    finally:
        session.ctrl.post_key_up(VK_SPACE).wait()

    logger.info("Step 3 released Space at fill_top=%s (target_y=%d).", fill_top, target_y)
    return True


def _run_step4_timing(
    session: GameSession,
    engine: CoffeeVisionEngine,
    transform: tuple[float, float, int, int],
) -> bool:
    logger.info("Step 4 (牛奶打发): entering timed Space-press loop...")
    armed = True
    last_press = float("-inf")
    last_target_center: int | None = None
    icon_misses = 0
    bar_misses = 0
    started = time.monotonic()
    hit_margin = max(2, round(STEP4_HIT_MARGIN_PX * transform[1]))
    change_px = max(4, round(STEP4_TARGET_CHANGE_PX * transform[1]))

    while time.monotonic() - started < STEP4_MAX_SEC and not session.stopping:
        cur = session.grab()
        if engine.step4_icon_tpl is not None:
            sc = engine.match_step_icon(cur, engine.step4_icon_tpl, transform)
            if sc < 0.70:
                icon_misses += 1
                if icon_misses >= 2:
                    logger.info("Step 4 finished (step4 icon gone).")
                    return True
                continue
            icon_misses = 0

        block = engine.detect_step4_block(cur, transform)
        arrow_y = engine.detect_step4_arrow_y(cur, transform)
        if block is None or arrow_y is None:
            bar_misses += 1
            if engine.step4_icon_tpl is None and bar_misses >= 10:
                logger.info("Step 4 finished (bar/arrow gone).")
                return True
            continue
        bar_misses = 0

        ts, te = block
        tc = (ts + te) // 2
        inside = (ts - hit_margin) <= arrow_y <= (te + hit_margin)
        if not inside:
            armed = True
        if last_target_center is not None and abs(tc - last_target_center) >= change_px:
            armed = True

        now = time.monotonic()
        if armed and inside and (now - last_press) >= STEP4_MIN_PRESS_INTERVAL:
            session.ctrl.post_click_key(VK_SPACE).wait()
            armed = False
            last_press = now
            last_target_center = tc
            logger.debug("Step 4 hit: arrow_y=%d inside [%d..%d]", arrow_y, ts, te)

    logger.info("Step 4 loop exited after %.1fs.", time.monotonic() - started)
    return True


def run_coffee_round(
    session: GameSession,
    engine: CoffeeVisionEngine,
    max_duration_sec: float = 420.0,
) -> str:
    """Play one full Coffee Workshop business round until settlement.

    Returns: 'completed' | 'failed' | 'aborted'
    """
    engine.reset_round_cache()
    advanced_step: str | None = None
    advanced_at = 0.0
    round_count = 0
    started = time.monotonic()
    last_ocr_check = 0.0

    while time.monotonic() - started < max_duration_sec:
        if session.stopping:
            return "aborted"

        frame = session.grab()
        transform = compute_viewport_transform(frame)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        # 1. Fast template check for Step 3 & Step 4 (< 1ms!)
        fast_step = engine.detect_step3_or_step4(frame, transform)
        if fast_step == "step3":
            if advanced_step == "step3" and (time.monotonic() - advanced_at) < 4.5:
                session.sleep(0.08)
                continue
            if _run_step3_hold(session, engine, frame, transform):
                advanced_step = "step3"
                advanced_at = time.monotonic()
            session.sleep(0.10)
            continue

        if fast_step == "step4":
            if advanced_step == "step4" and (time.monotonic() - advanced_at) < 4.5:
                session.sleep(0.08)
                continue
            if _run_step4_timing(session, engine, transform):
                advanced_step = "step4"
                advanced_at = time.monotonic()
            session.sleep(0.12)
            continue

        # 2. Fast right-panel ROI OCR to distinguish Step 1 vs Step 2
        r_roi = Rect(930, 80, 340, 560).scaled(*transform)
        r_items = session.ocr(frame, roi=[r_roi.x, r_roi.y, r_roi.w, r_roi.h])
        r_text = " ".join(t for t, _, _ in r_items)

        if "咖啡豆" in r_text or "果香型" in r_text or "杯型" in r_text:
            if advanced_step == "step1" and (time.monotonic() - advanced_at) < 2.2:
                session.sleep(0.08)
                continue
            if advanced_step != "step1":
                engine.clear_recorded_order()
                round_count += 1
            matches = engine.match_step1(frame, gray, transform, try_next_row=(round_count > 1))
            if not matches:
                session.sleep(0.08)
                continue
            unselected = [m for m in matches if not engine.is_marker_lit(gray, m.candidate, transform)]
            if unselected:
                logger.info(
                    "Order #%d Step 1: %s",
                    round_count,
                    [(m.candidate.name, round(m.combined_score, 1)) for m in unselected],
                )
                for m in unselected:
                    px, py = map_point(m.candidate.click, transform)
                    session.click(px, py, post_delay=0.06)
                if not _confirm_markers(session, engine, matches, transform):
                    # One quick retry on still-unselected cards
                    img2 = session.grab()
                    g2 = cv2.cvtColor(img2, cv2.COLOR_BGR2GRAY)
                    for m in matches:
                        if not engine.is_marker_lit(g2, m.candidate, transform):
                            px, py = map_point(m.candidate.click, transform)
                            session.click(px, py, post_delay=0.06)
                    _confirm_markers(session, engine, matches, transform, timeout=0.5)
            session.press_key(VK_SPACE, post_delay=0.22)
            advanced_step = "step1"
            advanced_at = time.monotonic()
            continue

        if "牛奶" in r_text or "冰块" in r_text or "基础配料" in r_text or "经典香草" in r_text:
            if advanced_step == "step2" and (time.monotonic() - advanced_at) < 2.2:
                session.sleep(0.08)
                continue
            matches = engine.match_step2(frame, gray, transform)
            unselected = [m for m in matches if not engine.is_marker_lit(gray, m.candidate, transform)]
            if unselected:
                logger.info(
                    "Order #%d Step 2: %s",
                    round_count,
                    [(m.candidate.name, round(m.combined_score, 1)) for m in unselected],
                )
                for m in unselected:
                    px, py = map_point(m.candidate.click, transform)
                    session.click(px, py, post_delay=0.06)
                if not _confirm_markers(session, engine, matches, transform):
                    img2 = session.grab()
                    g2 = cv2.cvtColor(img2, cv2.COLOR_BGR2GRAY)
                    for m in matches:
                        if not engine.is_marker_lit(g2, m.candidate, transform):
                            px, py = map_point(m.candidate.click, transform)
                            session.click(px, py, post_delay=0.06)
                    _confirm_markers(session, engine, matches, transform, timeout=0.5)
            session.press_key(VK_SPACE, post_delay=0.22)
            advanced_step = "step2"
            advanced_at = time.monotonic()
            continue

        # 3. Full-screen OCR for settlement, in-stage tutorial modals, or OCR fallback for Step 3/4
        now = time.monotonic()
        if now - last_ocr_check < 0.25:
            session.sleep(0.08)
            continue
        last_ocr_check = now

        all_items = session.ocr(frame)
        all_text = " ".join(t for t, _, _ in all_items)

        # In-stage tutorial popup
        ok_btns = [b for t, b, _ in all_items if t == "确定" and b[1] > 540]
        if ok_btns and any(k in all_text for k in ("小游戏", "操作", "配料", "营业", "火候", "打发")):
            logger.info("Dismissing in-stage Coffee Workshop tutorial modal...")
            session.click_box(ok_btns[0], post_delay=0.8)
            continue

        if "营业失败" in all_text:
            logger.warning("Coffee Workshop round ended with 「营业失败」.")
            return "failed"

        if any(k in all_text for k in ("营业完成", "经营评分", "领取奖励", "跳过并退出")):
            logger.info("Coffee Workshop round completed (orders processed=%d)!", round_count)
            return "completed"

        # OCR fallback if Step 3 / Step 4 icon templates were missing
        if any(k in all_text for k in ("火候控制", "精确火候", "布粉")):
            if advanced_step != "step3" or (now - advanced_at) >= 4.5:
                if _run_step3_hold(session, engine, frame, transform):
                    advanced_step = "step3"
                    advanced_at = time.monotonic()
            continue

        if any(k in all_text for k in ("牛奶打发", "打发", "Step4")):
            if advanced_step != "step4" or (now - advanced_at) >= 4.5:
                if _run_step4_timing(session, engine, transform):
                    advanced_step = "step4"
                    advanced_at = time.monotonic()
            continue

        # Transition animation between steps — clear advanced_step once we've left it
        if advanced_step is not None and (now - advanced_at) > 1.2:
            advanced_step = None

        session.sleep(0.08)

    logger.warning("Coffee Workshop round timed out after %.0fs.", max_duration_sec)
    return "aborted"
