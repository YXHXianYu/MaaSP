"""Gift catalog, verified character favorite cache, constants, and 3-phase planning logic."""

from __future__ import annotations

from dataclasses import dataclass, field

# Daily gifting limits (centralized constants in case game rules change in future patches)
MAX_GIFTS_PER_CHAR = 3
MAX_GIFTS_PER_DAY = 12
MAX_PRIORITY_SLOTS = 10

GOLD_GIFT_PRICE = 10000
PURPLE_GIFT_PRICE = 2000


@dataclass(frozen=True)
class GiftItem:
    """Single gift item sold in 银河商港 → 礼物."""

    key: str
    name: str
    tier: str  # "gold" | "purple"
    price: int
    shop_row: int  # 0 = top gold row, 1 = bottom purple row
    shop_col: int  # 0..8 left-to-right


# Verified 18 gifts in 银河商港 → 礼物 (9 gold top row, 9 purple bottom row)
GIFT_ITEMS: tuple[GiftItem, ...] = (
    # Top row: Gold (10,000 silver coins each)
    GiftItem("eternal_bouquet", "永生花束", "gold", GOLD_GIFT_PRICE, 0, 0),
    GiftItem("honey_gin", "柔蜜金酒", "gold", GOLD_GIFT_PRICE, 0, 1),
    GiftItem("mini_gym_set", "小型训练器械组", "gold", GOLD_GIFT_PRICE, 0, 2),
    GiftItem("silver_caliper", "袖珍液银卡尺", "gold", GOLD_GIFT_PRICE, 0, 3),
    GiftItem("silver_creature", "观赏型液银生物", "gold", GOLD_GIFT_PRICE, 0, 4),
    GiftItem("key_intel", "关键情报", "gold", GOLD_GIFT_PRICE, 0, 5),
    GiftItem("limited_lipstick", "限量口红", "gold", GOLD_GIFT_PRICE, 0, 6),
    GiftItem("exotic_attire", "精致的异国衣装", "gold", GOLD_GIFT_PRICE, 0, 7),
    GiftItem("tropical_fruit", "珍稀热带水果", "gold", GOLD_GIFT_PRICE, 0, 8),
    # Bottom row: Purple (2,000 silver coins each)
    GiftItem("rabbit_candy", "大耳兔奶糖", "purple", PURPLE_GIFT_PRICE, 1, 0),
    GiftItem("tabloid_mag", "花边杂志", "purple", PURPLE_GIFT_PRICE, 1, 1),
    GiftItem("science_frontier", "《科学前沿》合订本", "purple", PURPLE_GIFT_PRICE, 1, 2),
    GiftItem("potted_plant", "观叶植物", "purple", PURPLE_GIFT_PRICE, 1, 3),
    GiftItem("robot_cat_plush", "自律机械猫咪玩偶", "purple", PURPLE_GIFT_PRICE, 1, 4),
    GiftItem("vintage_record", "复古唱片", "purple", PURPLE_GIFT_PRICE, 1, 5),
    GiftItem("enamel_watch", "珐琅怀表", "purple", PURPLE_GIFT_PRICE, 1, 6),
    GiftItem("lucky_charm", "好运护符", "purple", PURPLE_GIFT_PRICE, 1, 7),
    GiftItem("magic_cards", "魔术扑克", "purple", PURPLE_GIFT_PRICE, 1, 8),
)

GIFT_CATALOG: dict[str, GiftItem] = {item.key: item for item in GIFT_ITEMS}
GIFT_NAME_TO_KEY: dict[str, str] = {item.name: item.key for item in GIFT_ITEMS}


@dataclass(frozen=True)
class CharacterFavorites:
    """Favorite gifts for a character (gold keys and purple keys)."""

    name: str
    gold: tuple[str, ...]
    purple: tuple[str, ...]

    @property
    def all_keys(self) -> tuple[str, ...]:
        return self.gold + self.purple


# Live-scanned & verified favorite gifts for all 14 current characters (同谋 → 记录 → 送礼指南).
# Future / unlisted characters automatically fall back to live icon scanning in 送礼指南.
CHARACTER_FAVORITES_CACHE: dict[str, CharacterFavorites] = {
    "阿芙": CharacterFavorites("阿芙", ("silver_creature",), ("rabbit_candy", "robot_cat_plush")),
    "菲斯": CharacterFavorites("菲斯", ("limited_lipstick", "tropical_fruit"), ("tabloid_mag",)),
    "法索": CharacterFavorites("法索", ("silver_creature",), ("science_frontier", "enamel_watch")),
    "考狄莱": CharacterFavorites("考狄莱", ("limited_lipstick", "exotic_attire"), ("potted_plant",)),
    "边沁": CharacterFavorites("边沁", ("key_intel",), ("vintage_record", "enamel_watch")),
    "厄什栗": CharacterFavorites("厄什栗", ("eternal_bouquet", "exotic_attire"), ("science_frontier",)),
    "雷可司": CharacterFavorites("雷可司", ("mini_gym_set",), ("enamel_watch",)),
    "馨西亚二世": CharacterFavorites("馨西亚二世", ("tropical_fruit",), ("rabbit_candy", "robot_cat_plush")),
    "格林": CharacterFavorites("格林", ("exotic_attire",), ("tabloid_mag", "magic_cards")),
    "劳伦": CharacterFavorites("劳伦", ("honey_gin", "key_intel"), ("robot_cat_plush",)),
    "咯噔队长": CharacterFavorites("咯噔队长", ("silver_caliper",), ("rabbit_candy", "magic_cards")),
    "蓝舌": CharacterFavorites("蓝舌", ("key_intel",), ("vintage_record", "magic_cards")),
    "梭闪": CharacterFavorites("梭闪", ("mini_gym_set", "tropical_fruit"), ("robot_cat_plush",)),
    "古科": CharacterFavorites("古科", ("silver_caliper", "silver_creature"), ("potted_plant",)),
}

ALL_CHARACTER_NAMES: tuple[str, ...] = tuple(CHARACTER_FAVORITES_CACHE.keys())


# 720p shop card centers (1280x720 baseline; 16:10 scales relative to screen width/height)
SHOP_COL_XS_720P: tuple[int, ...] = (98, 231, 364, 497, 630, 762, 895, 1028, 1161)
SHOP_ROW_YS_720P: tuple[int, ...] = (210, 415)


@dataclass(frozen=True)
class CharacterGiftPlan:
    """User-configured target gifting counts and auto-buy flags for one character."""

    character: str
    gold_count: int = 0
    purple_count: int = MAX_GIFTS_PER_CHAR
    auto_buy_gold: bool = False
    auto_buy_purple: bool = True

    def normalized(self, max_per_char: int = MAX_GIFTS_PER_CHAR) -> CharacterGiftPlan:
        """Clamp gold + purple <= max_per_char (gold keeps priority, purple fills remainder)."""
        g = max(0, min(max_per_char, int(self.gold_count)))
        p = max(0, min(max_per_char - g, int(self.purple_count)))
        return CharacterGiftPlan(
            character=self.character.strip(),
            gold_count=g,
            purple_count=p,
            auto_buy_gold=bool(self.auto_buy_gold),
            auto_buy_purple=bool(self.auto_buy_purple),
        )


@dataclass
class GiftTaskConfig:
    """Resolved task configuration merged from interface.json options."""

    entries: list[CharacterGiftPlan] = field(default_factory=list)
    min_coin_reserve: int = 50000
    default_gold: int = 0
    default_purple: int = MAX_GIFTS_PER_CHAR
    default_auto_buy_gold: bool = False
    default_auto_buy_purple: bool = True
    force_dynamic_scan: bool = False


@dataclass(frozen=True)
class ResolvedCharPlan:
    """Per-character execution plan after inventory & daily-cap calculation."""

    character: str
    favorites: CharacterFavorites
    gold_target: int
    purple_target: int
    planned_gifts: dict[str, int]  # gift_key -> count to give
    buy_gifts: dict[str, int]  # gift_key -> count needed to buy for this char


@dataclass(frozen=True)
class GiftExecutionPlan:
    """Aggregated 3-phase execution plan (Scan -> Batch Buy -> Batch Gift)."""

    char_plans: list[ResolvedCharPlan]
    shopping_list: dict[str, int]  # gift_key -> total count to buy in 银河商港
    estimated_cost: int
    total_gifts: int


def _allocate_tier(
    need: int,
    fav_keys: tuple[str, ...],
    auto_buy: bool,
    virtual_inv: dict[str, int],
) -> tuple[dict[str, int], dict[str, int]]:
    """Allocate `need` gifts of one tier from virtual_inv, returning (planned, to_buy)."""
    planned: dict[str, int] = {}
    to_buy: dict[str, int] = {}
    if need <= 0 or not fav_keys:
        return planned, to_buy

    rem = need
    # 1. Consume existing inventory first (prefer whichever favorite gift currently has the most stock)
    ranked = sorted(fav_keys, key=lambda k: (-virtual_inv.get(k, 0), fav_keys.index(k)))
    for key in ranked:
        avail = virtual_inv.get(key, 0)
        if avail <= 0 or rem <= 0:
            continue
        take = min(avail, rem)
        virtual_inv[key] = avail - take
        planned[key] = planned.get(key, 0) + take
        rem -= take

    # 2. If short and auto_buy enabled, concentrate purchase on 1 gift to minimize shop clicks
    if rem > 0 and auto_buy:
        buy_key = ranked[0]
        to_buy[buy_key] = to_buy.get(buy_key, 0) + rem
        planned[buy_key] = planned.get(buy_key, 0) + rem

    return planned, to_buy


def build_gift_execution_plan(
    entries: list[CharacterGiftPlan],
    favorites_map: dict[str, CharacterFavorites],
    inventory: dict[str, int],
    *,
    max_per_char: int = MAX_GIFTS_PER_CHAR,
    max_per_day: int = MAX_GIFTS_PER_DAY,
) -> GiftExecutionPlan:
    """Compute exact per-character gifting plan and unified shopping list respecting priority & caps."""
    virtual_inv = {k: max(0, int(v)) for k, v in inventory.items()}
    seen_chars: set[str] = set()
    remaining_day = max(0, int(max_per_day))

    char_plans: list[ResolvedCharPlan] = []
    shopping_list: dict[str, int] = {}
    total_gifts = 0

    for raw_entry in entries:
        if remaining_day <= 0:
            break
        entry = raw_entry.normalized(max_per_char=max_per_char)
        if not entry.character or entry.character in seen_chars:
            continue
        favs = favorites_map.get(entry.character)
        if favs is None:
            continue
        seen_chars.add(entry.character)

        # Trim request against global remaining daily quota (gold first, then purple)
        gold_need = min(entry.gold_count, remaining_day)
        purple_need = min(entry.purple_count, remaining_day - gold_need)

        g_plan, g_buy = _allocate_tier(gold_need, favs.gold, entry.auto_buy_gold, virtual_inv)
        p_plan, p_buy = _allocate_tier(purple_need, favs.purple, entry.auto_buy_purple, virtual_inv)

        planned: dict[str, int] = {}
        for src in (g_plan, p_plan):
            for k, v in src.items():
                planned[k] = planned.get(k, 0) + v

        buy_for_char: dict[str, int] = {}
        for src in (g_buy, p_buy):
            for k, v in src.items():
                buy_for_char[k] = buy_for_char.get(k, 0) + v
                shopping_list[k] = shopping_list.get(k, 0) + v

        gold_actual = sum(g_plan.values())
        purple_actual = sum(p_plan.values())
        char_total = gold_actual + purple_actual
        if char_total <= 0:
            continue

        remaining_day -= char_total
        total_gifts += char_total
        char_plans.append(
            ResolvedCharPlan(
                character=entry.character,
                favorites=favs,
                gold_target=gold_actual,
                purple_target=purple_actual,
                planned_gifts=planned,
                buy_gifts=buy_for_char,
            )
        )

    estimated_cost = sum(
        qty * GIFT_CATALOG[k].price for k, qty in shopping_list.items() if k in GIFT_CATALOG
    )
    return GiftExecutionPlan(
        char_plans=char_plans,
        shopping_list=shopping_list,
        estimated_cost=estimated_cost,
        total_gifts=total_gifts,
    )
