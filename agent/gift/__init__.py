"""MaaSP automatic gift buying (银河商港) and office character gifting (同谋 → 事务所) package."""

from gift.config import (
    ALL_CHARACTER_NAMES,
    CHARACTER_FAVORITES_CACHE,
    GIFT_CATALOG,
    GIFT_NAME_TO_KEY,
    GOLD_GIFT_PRICE,
    MAX_GIFTS_PER_CHAR,
    MAX_GIFTS_PER_DAY,
    PURPLE_GIFT_PRICE,
    CharacterFavorites,
    CharacterGiftPlan,
    GiftExecutionPlan,
    GiftItem,
    GiftTaskConfig,
    build_gift_execution_plan,
)

__all__ = [
    "ALL_CHARACTER_NAMES",
    "CHARACTER_FAVORITES_CACHE",
    "GIFT_CATALOG",
    "GIFT_NAME_TO_KEY",
    "GOLD_GIFT_PRICE",
    "MAX_GIFTS_PER_CHAR",
    "MAX_GIFTS_PER_DAY",
    "PURPLE_GIFT_PRICE",
    "CharacterFavorites",
    "CharacterGiftPlan",
    "GiftExecutionPlan",
    "GiftItem",
    "GiftTaskConfig",
    "build_gift_execution_plan",
]
