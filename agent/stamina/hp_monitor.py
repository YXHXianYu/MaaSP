"""Fast (<0.1ms) pixel-based combat HP bar detector and backend telemetry monitor.

Calibrated on live 720p Silver Palace combat frames:
- Bottom-center silver-white HP bar sits at x=[524..756] (width 232px), y=[668..674]
  with crisp silver horizontal borders at y=666 and y=675, dark empty track (~BGR 30),
  and coral-red damage trail on hit.
- During enemy hits, the HP bar briefly shakes vertically by ±1..4px; a small vertical
  search window tracks the shaken bar without losing readings.
- Uses a 1D signed change-point estimator (`argmax(cumsum(white - dark - 1.25*red))`)
  so the centered numeric overlay (`4706/4706`) never biases low-HP readings (0%..100%).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class HpReading:
    """Single-frame player HP bar measurement."""

    ratio: float
    red_ratio: float
    dy: int = 0

    @property
    def pct(self) -> int:
        return int(round(max(0.0, min(1.0, self.ratio)) * 100.0))


@dataclass
class PendingDefenseCheck:
    """Scheduled post-parry / post-dodge HP delta verification."""

    kind: str  # "parry" | "dodge"
    seq: int
    trigger_t: float
    check_at: float
    hp_before: float | None
    min_hp_during: float | None


def _eval_border_at_dy(
    img: np.ndarray,
    x0: int,
    x1: int,
    h: int,
    scale: float,
    dy: int,
) -> tuple[float, float, int, int] | None:
    """Score top/bottom silver frame lines at vertical offset `dy` from bottom-anchored baseline."""
    y_top_border = h - int(round(54.0 * scale)) + dy
    y_bot_border = h - int(round(45.0 * scale)) + dy
    y_above = h - int(round(56.0 * scale)) + dy
    y_below = h - int(round(44.0 * scale)) + dy
    y0 = h - int(round(52.0 * scale)) + dy
    y1 = max(y0 + 2, h - int(round(46.0 * scale)) + dy)

    if y_above < 0 or y_below >= h or y0 < 0 or y1 > h:
        return None

    top_b = img[y_top_border, x0:x1].astype(np.int16)
    bot_b = img[y_bot_border, x0:x1].astype(np.int16)
    abv = img[y_above, x0:x1].astype(np.int16)
    blw = img[y_below, x0:x1].astype(np.int16)

    top_mean = top_b.mean(axis=1)
    bot_mean = bot_b.mean(axis=1)
    top_gray = (np.abs(top_b[:, 2] - top_b[:, 0]) < 38) & (top_mean >= 100)
    bot_gray = (np.abs(bot_b[:, 2] - bot_b[:, 0]) < 38) & (bot_mean >= 110)
    top_contrast = (top_mean - abv.mean(axis=1)) >= 18
    bot_contrast = (bot_mean - blw.mean(axis=1)) >= 22

    border_score = float(0.5 * (top_gray.mean() + bot_gray.mean()))
    contrast_score = float(0.5 * (top_contrast.mean() + bot_contrast.mean()))
    return border_score, contrast_score, y0, y1


def detect_hp_bar(img: np.ndarray | None) -> HpReading | None:
    """Detect player's bottom-center HP bar fill ratio in <0.1ms (returns None if hidden)."""
    if img is None or img.size == 0 or img.ndim != 3:
        return None
    h, w = img.shape[:2]
    if h < 200 or w < 320:
        return None

    scale = min(w / 1280.0, h / 720.0)
    bar_w = max(20, int(round(232.0 * scale)))
    x0 = int(round(w * 0.5 - bar_w * 0.5))
    x1 = x0 + bar_w
    if x0 < 0 or x1 > w:
        return None

    best = _eval_border_at_dy(img, x0, x1, h, scale, 0)
    best_dy = 0
    if best is None or best[0] < 0.80 or best[1] < 0.70:
        max_shift = max(4, int(round(5.0 * scale)))
        for dy in range(-max_shift, max_shift + 1):
            if dy == 0:
                continue
            cand = _eval_border_at_dy(img, x0, x1, h, scale, dy)
            if cand is not None and (best is None or (cand[0] + cand[1]) > (best[0] + best[1])):
                best = cand
                best_dy = dy

    if best is None:
        return None
    border_score, contrast_score, y0, y1 = best
    if border_score < 0.65 or contrast_score < 0.45:
        return None

    band = img[y0:y1, x0:x1].astype(np.int16)
    b, g, r = band[:, :, 0], band[:, :, 1], band[:, :, 2]

    white_mask = (b >= 170) & (g >= 170) & (r >= 170) & (np.abs(r - b) <= 32) & (np.abs(r - g) <= 25)
    red_mask = (r >= 145) & ((r - g) >= 50) & ((r - b) >= 50)
    dark_mask = (b <= 90) & (g <= 90) & (r <= 90) & (np.abs(r - b) <= 35)
    neutral_text = (np.abs(r - b) <= 28) & (np.abs(r - g) <= 25)
    valid_interior = float((white_mask | red_mask | dark_mask | neutral_text).mean())
    if valid_interior < 0.82:
        return None

    w_col = white_mask.mean(axis=0)
    r_col = red_mask.mean(axis=0)
    d_col = dark_mask.mean(axis=0)

    # Optimal 1D step change-point: filled white (+1) on left, empty dark (-1) / red trail (-1.25) on right.
    col_score = w_col - (d_col + 1.25 * r_col)
    csum = np.concatenate(([0.0], np.cumsum(col_score)))
    k_best = int(np.argmax(csum))
    ratio = max(0.0, min(1.0, k_best / float(bar_w)))
    red_ratio = float((r_col >= 0.45).sum()) / float(bar_w)
    return HpReading(ratio=ratio, red_ratio=red_ratio, dy=best_dy)


class CombatHpMonitor:
    """Backend-only combat HP sampler (0.5s) and post-parry/dodge no-damage verifier."""

    def __init__(
        self,
        start_t: float,
        *,
        sample_interval_sec: float = 0.5,
        defense_check_delay_sec: float = 0.55,
        damage_drop_threshold: float = 0.015,
    ) -> None:
        self.start_t = start_t
        self.sample_interval_sec = sample_interval_sec
        self.defense_check_delay_sec = defense_check_delay_sec
        self.damage_drop_threshold = damage_drop_threshold

        self._last_sample_t = -1e9
        self._last_probe_t = -1e9
        self._last_logged_pct: int | None = None
        self._miss_streak = 0

        self.first_ratio: float | None = None
        self.last_ratio: float | None = None
        self.min_ratio: float | None = None

        self.parry_checked = 0
        self.parry_no_dmg = 0
        self.dodge_checked = 0
        self.dodge_no_dmg = 0
        self._armed_dodge_hp: tuple[float, float] | None = None
        self._pending: list[PendingDefenseCheck] = []

    def _observe_reading(self, reading: HpReading | None) -> None:
        if reading is None:
            return
        if self.first_ratio is None:
            self.first_ratio = reading.ratio
        self.last_ratio = reading.ratio
        if self.min_ratio is None or reading.ratio < self.min_ratio:
            self.min_ratio = reading.ratio
        for check in self._pending:
            if check.min_hp_during is None or reading.ratio < check.min_hp_during:
                check.min_hp_during = reading.ratio

    def snapshot_armed_dodge(self, now: float, img: np.ndarray | None) -> None:
        """Capture pre-attack HP when a red flash first arms a delayed dodge."""
        reading = detect_hp_bar(img) if img is not None else None
        self._observe_reading(reading)
        hp_val = reading.ratio if reading is not None else self.last_ratio
        if hp_val is not None:
            self._armed_dodge_hp = (now, hp_val)

    def record_defense(
        self,
        kind: str,
        seq: int,
        now: float,
        img: np.ndarray | None = None,
    ) -> None:
        """Snapshot pre-impact HP when a parry or dodge fires, scheduling post-impact check."""
        reading = detect_hp_bar(img) if img is not None else None
        self._observe_reading(reading)
        hp_now = reading.ratio if reading is not None else self.last_ratio
        hp_before = hp_now
        if kind == "dodge" and self._armed_dodge_hp is not None:
            armed_t, armed_hp = self._armed_dodge_hp
            self._armed_dodge_hp = None
            if (now - armed_t) <= 0.60:
                hp_before = max(armed_hp, hp_now) if hp_now is not None else armed_hp
        min_hp = hp_now if hp_now is not None else hp_before
        self._pending.append(
            PendingDefenseCheck(
                kind=kind,
                seq=seq,
                trigger_t=now,
                check_at=now + self.defense_check_delay_sec,
                hp_before=hp_before,
                min_hp_during=min_hp,
            )
        )

    def update(self, img: np.ndarray | None, now: float) -> list[str]:
        """Run periodic 0.5s HP sampling and due defense checks; return concise log lines."""
        sample_due = (now - self._last_sample_t) >= self.sample_interval_sec
        check_due = any(now >= c.check_at for c in self._pending)
        pending_probe = bool(self._pending) and (now - self._last_probe_t) >= 0.10

        if not (sample_due or check_due or pending_probe):
            return []

        reading = detect_hp_bar(img)
        self._last_probe_t = now
        self._observe_reading(reading)
        lines: list[str] = []

        if sample_due:
            self._last_sample_t = now
            elapsed = max(0.0, now - self.start_t)
            if reading is not None:
                self._miss_streak = 0
                pct = reading.pct
                if self._last_logged_pct is None or pct == self._last_logged_pct:
                    lines.append(f"[HP] {elapsed:.1f}s {pct}%")
                else:
                    delta = pct - self._last_logged_pct
                    lines.append(f"[HP] {elapsed:.1f}s {pct}% ({delta:+d}%)")
                self._last_logged_pct = pct
            else:
                self._miss_streak += 1
                if self._miss_streak <= 2:
                    lines.append(f"[HP] {elapsed:.1f}s --")

        if check_due:
            still_pending: list[PendingDefenseCheck] = []
            for check in self._pending:
                if now < check.check_at:
                    still_pending.append(check)
                    continue
                hp_after = reading.ratio if reading is not None else self.last_ratio
                if check.hp_before is None or hp_after is None:
                    lines.append(f"[Def] {check.kind}#{check.seq} --")
                    continue

                hp_eval = hp_after
                if check.min_hp_during is not None and check.min_hp_during < hp_eval:
                    hp_eval = check.min_hp_during

                drop = check.hp_before - hp_eval
                before_pct = int(round(check.hp_before * 100.0))
                eval_pct = int(round(hp_eval * 100.0))
                took_damage = drop >= self.damage_drop_threshold

                if check.kind == "parry":
                    self.parry_checked += 1
                    if not took_damage:
                        self.parry_no_dmg += 1
                elif check.kind == "dodge":
                    self.dodge_checked += 1
                    if not took_damage:
                        self.dodge_no_dmg += 1

                if took_damage:
                    delta_pct = eval_pct - before_pct
                    lines.append(f"[Def] {check.kind}#{check.seq} {before_pct}%->{eval_pct}% 受击({delta_pct:+d}%)")
                else:
                    lines.append(f"[Def] {check.kind}#{check.seq} {before_pct}%->{eval_pct}% 无伤")
            self._pending = still_pending

        return lines

    def summary(self) -> str:
        """Format compact combat-end HP and defense summary for backend logs."""
        parts: list[str] = []
        if self.first_ratio is not None and self.last_ratio is not None and self.min_ratio is not None:
            p0 = int(round(self.first_ratio * 100.0))
            p1 = int(round(self.last_ratio * 100.0))
            pmin = int(round(self.min_ratio * 100.0))
            parts.append(f"hp={p0}%->{p1}% min={pmin}%")
        else:
            parts.append("hp=--")
        if self.parry_checked > 0:
            parts.append(f"parry_ok={self.parry_no_dmg}/{self.parry_checked}")
        if self.dodge_checked > 0:
            parts.append(f"dodge_ok={self.dodge_no_dmg}/{self.dodge_checked}")
        return " ".join(parts)
