"""Layout geometry, constants, and safety definitions for Coffee Workshop (720p 16:9 baseline)."""

from __future__ import annotations

from dataclasses import dataclass

# Reference scale factors converting sp-auto-coffee 2730x1536 coordinates to 1280x720
_SX = 1280.0 / 2730.0
_SY = 720.0 / 1536.0


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    def scaled(self, sx: float, sy: float, ox: int = 0, oy: int = 0) -> Rect:
        return Rect(
            ox + round(self.x * sx),
            oy + round(self.y * sy),
            max(1, round(self.w * sx)),
            max(1, round(self.h * sy)),
        )


@dataclass(frozen=True)
class CandidateDef:
    name: str
    category: str
    rect: Rect
    click: tuple[int, int]
    multi_select: bool = False  # True for Step 2 base ingredients (checkboxes)


def _r720(x: int, y: int, w: int, h: int) -> Rect:
    return Rect(round(x * _SX), round(y * _SY), round(w * _SX), round(h * _SY))


def _p720(x: int, y: int) -> tuple[int, int]:
    return (round(x * _SX), round(y * _SY))


# Order icon slots (Row 1 and Row 2 for row-removal transition)
STEP1_SLOTS: tuple[Rect, ...] = (
    _r720(225, 330, 135, 135),
    _r720(360, 330, 150, 135),
    _r720(515, 330, 145, 135),
    _r720(660, 330, 145, 135),
)

STEP1_NEXT_ROW_SLOTS: tuple[Rect, ...] = (
    _r720(225, 540, 135, 135),
    _r720(360, 540, 150, 135),
    _r720(515, 540, 145, 135),
    _r720(660, 540, 145, 135),
)

STEP2_SLOTS: tuple[Rect, ...] = (
    _r720(360, 325, 150, 150),
    _r720(515, 325, 145, 150),
    _r720(660, 325, 145, 150),
)

STEP1_CANDIDATES: tuple[CandidateDef, ...] = (
    CandidateDef("果香型", "bean", _r720(2050, 292, 178, 220), _p720(2139, 402), multi_select=False),
    CandidateDef("酒香型", "bean", _r720(2253, 292, 183, 220), _p720(2345, 402), multi_select=False),
    CandidateDef("木香型", "bean", _r720(2458, 292, 180, 220), _p720(2548, 402), multi_select=False),
    CandidateDef("小杯", "cup", _r720(2043, 590, 184, 248), _p720(2135, 714), multi_select=False),
    CandidateDef("中杯", "cup", _r720(2248, 590, 189, 248), _p720(2342, 714), multi_select=False),
    CandidateDef("大杯", "cup", _r720(2453, 590, 184, 248), _p720(2545, 714), multi_select=False),
)

STEP2_CANDIDATES: tuple[CandidateDef, ...] = (
    # Base ingredients have square checkboxes -> multi-select (e.g. 牛奶 + 冰块 together!)
    CandidateDef("牛奶", "base", _r720(2045, 300, 180, 210), _p720(2139, 405), multi_select=True),
    CandidateDef("冰块", "base", _r720(2250, 300, 185, 210), _p720(2344, 405), multi_select=True),
    CandidateDef("热水", "base", _r720(2455, 300, 180, 210), _p720(2547, 405), multi_select=True),
    # Syrups & topping have radio circles -> single-select per category
    CandidateDef("经典香草", "syrup", _r720(2045, 620, 180, 210), _p720(2139, 720), multi_select=False),
    CandidateDef("馥郁榛果", "syrup", _r720(2250, 620, 185, 210), _p720(2344, 720), multi_select=False),
    CandidateDef("琥珀焦糖", "syrup", _r720(2455, 620, 180, 210), _p720(2547, 720), multi_select=False),
    CandidateDef("雪顶", "topping", _r720(2045, 940, 180, 210), _p720(2139, 1045), multi_select=False),
)

# Selection marker offset inside a candidate card (720p)
MARKER_RIGHT_INSET = round(52 * _SX)
MARKER_TOP_OFFSET = round(3 * _SY)
MARKER_W = round(48 * _SX)
MARKER_H = round(48 * _SY)
MARKER_MIN_P90 = 190.0

# Step 3 & Step 4 control regions (720p)
BAR_RECT = _r720(1796, 405, 40, 720)
ARROW_ROI = _r720(1680, 340, 150, 830)
STEP_ICON_ROI = Rect(1080, 540, 150, 150)

# Step 3 hold control thresholds (720p)
FIRE_TARGET_LINE_THRESHOLD = 60.0
FIRE_FILL_THRESHOLD = 90.0
FIRE_RELEASE_LEAD_PX = max(4, round(12 * _SY))
FIRE_MAX_HOLD_SEC = 5.0

# Step 4 timing control thresholds (720p)
STEP4_BLOCK_BRIGHTNESS = 175.0
STEP4_ARROW_MATCH_THRESHOLD = 0.80
STEP4_HIT_MARGIN_PX = 3
STEP4_MIN_PRESS_INTERVAL = 0.12
STEP4_TARGET_CHANGE_PX = 7
STEP4_MAX_SEC = 45.0

# Daily Business 7-stage sidebar centers (Stage 7 -> Stage 1, 720p)
DAILY_STAGE_ROWS: tuple[tuple[int, str, int], ...] = (
    (7, "理论与实践", 590),
    (6, "一点小小的挑战", 519),
    (5, "大胆的新尝试", 448),
    (4, "苦中亦有甜", 377),
    (3, "奶与咖的交织", 306),
    (2, "小杯、中杯、大杯？", 235),
    (1, "入门指南", 164),
)

# Safety guard keywords (NEVER buy or use items to refill idle schedule)
FORBIDDEN_IDLE_REFILL_KEYWORDS: tuple[str, ...] = (
    "补充空闲",
    "恢复空闲",
    "购买空闲",
    "补充精力",
    "恢复精力",
    "购买精力",
    "消耗道具",
    "使用恢复",
    "充值",
)

IDLE_CAP = 300
PEAK_UNIT_COST = 2
DAILY_FINAL_UNIT_COST = 20
