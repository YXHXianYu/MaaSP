"""Compatibility facade registering SP_GiftDailySend CustomAction."""

from __future__ import annotations

from gift.action import SPGiftDailySend, merge_gift_config, parse_ratio_preset, resolve_favorites_for_entries
from gift.config import (
    ALL_CHARACTER_NAMES,
    CHARACTER_FAVORITES_CACHE,
    GIFT_CATALOG,
    MAX_GIFTS_PER_CHAR,
    MAX_GIFTS_PER_DAY,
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
    "MAX_GIFTS_PER_CHAR",
    "MAX_GIFTS_PER_DAY",
    "CharacterFavorites",
    "CharacterGiftPlan",
    "GiftExecutionPlan",
    "GiftItem",
    "GiftTaskConfig",
    "SPGiftDailySend",
    "build_gift_execution_plan",
    "merge_gift_config",
    "parse_ratio_preset",
    "resolve_favorites_for_entries",
]
