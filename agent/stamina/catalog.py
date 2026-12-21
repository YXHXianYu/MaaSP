"""Training dungeon catalog, category metadata, and safety constants for MaaSP."""

from __future__ import annotations

from dataclasses import dataclass

# Win32 virtual key codes used by stamina automation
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


@dataclass(frozen=True)
class TrainingCategory:
    key: str
    sidebar_label: str
    fallback_pos: tuple[int, int]  # 720p fallback click on left sidebar
    anchor_keyword: str            # unique card text confirming this tab is active


@dataclass(frozen=True)
class TrainingDungeon:
    key: str
    category: str
    name: str
    card_regex: str
    fallback_go_pos: tuple[int, int]  # 720p fallback for the card's 「前往」 button
    needs_scroll: bool = False        # True for Row 3 cards (e.g. 腐化实验)


TRAINING_CATEGORIES: dict[str, TrainingCategory] = {
    "daily_prep": TrainingCategory("daily_prep", "日常筹备", (240, 285), "动机分析"),
    "ascension_mat": TrainingCategory("ascension_mat", "潜质探索", (240, 350), "燃烧实验"),
    "skill_mat": TrainingCategory("skill_mat", "手法积累", (240, 412), "英雄的道路"),
}

TRAINING_DUNGEONS: dict[str, TrainingDungeon] = {
    # 日常筹备 (3)
    "combat_exp": TrainingDungeon("combat_exp", "daily_prep", "实战锻炼", r"实战锻炼", (580, 306)),
    "weapon_exp": TrainingDungeon("weapon_exp", "daily_prep", "动机分析", r"动机分析", (834, 306)),
    "money": TrainingDungeon("money", "daily_prep", "资金筹集", r"资金筹集", (1086, 306)),
    # 手法积累 - 角色技能材料 (6)
    "skill_hero": TrainingDungeon("skill_hero", "skill_mat", "英雄的道路", r"英雄的道路|钻研材料-英雄", (580, 306)),
    "skill_guard": TrainingDungeon("skill_guard", "skill_mat", "护卫的刚韧", r"护卫的刚韧|钻研材料-护卫", (834, 306)),
    "skill_killer": TrainingDungeon("skill_killer", "skill_mat", "凶手的执意", r"凶手的执意|钻研材料-凶手", (1086, 306)),
    "skill_dead": TrainingDungeon("skill_dead", "skill_mat", "亡者的谕示", r"亡者的谕示|钻研材料-亡者", (580, 442)),
    "skill_savior": TrainingDungeon("skill_savior", "skill_mat", "救星的援手", r"救星的援手|钻研材料-救星", (834, 442)),
    "skill_witness": TrainingDungeon("skill_witness", "skill_mat", "证人的裁决", r"证人的裁决|钻研材料-证人", (1086, 442)),
    # 潜质探索 - 角色突破材料 (7)
    "asc_burn": TrainingDungeon("asc_burn", "ascension_mat", "燃烧实验", r"燃烧实验|突破材料-燃烧", (580, 306)),
    "asc_freeze": TrainingDungeon("asc_freeze", "ascension_mat", "凝结实验", r"凝结实验|突破材料-凝结", (834, 306)),
    "asc_shock": TrainingDungeon("asc_shock", "ascension_mat", "电激实验", r"电激实验|突破材料-电激", (1086, 306)),
    "asc_gravity": TrainingDungeon("asc_gravity", "ascension_mat", "重力实验", r"重力实验|突破材料-重力", (580, 442)),
    "asc_radiation": TrainingDungeon("asc_radiation", "ascension_mat", "辐射实验", r"辐射实验|突破材料-辐射", (834, 442)),
    "asc_purify": TrainingDungeon("asc_purify", "ascension_mat", "纯化实验", r"纯化实验|突破材料-纯化", (1086, 442)),
    "asc_corrupt": TrainingDungeon("asc_corrupt", "ascension_mat", "腐化实验", r"腐化实验|突破材料-腐化", (580, 515), needs_scroll=True),
}

# Default priority order when target == "auto" inside daily_prep
AUTO_PRIORITY_ORDER: list[str] = ["money", "combat_exp", "weapon_exp"]

FORBIDDEN_REFILL_KEYWORDS: tuple[str, ...] = (
    "补充精力",
    "恢复精力",
    "精力恢复",
    "购买精力",
    "消耗道具",
    "使用恢复",
    "充值",
)

# Fixed 6-row difficulty panel centers at 720p (Tier 6 -> Tier 1)
FIXED_DIFFICULTY_TIERS: tuple[tuple[int, int], ...] = (
    (6, 364),
    (5, 310),
    (4, 256),
    (3, 202),
    (2, 148),
    (1, 94),
)
