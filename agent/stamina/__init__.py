"""MaaSP stamina clearing package (3 categories, 16 30-stamina Training dungeons)."""

from stamina.catalog import (
    AUTO_PRIORITY_ORDER,
    FORBIDDEN_REFILL_KEYWORDS,
    TRAINING_CATEGORIES,
    TRAINING_DUNGEONS,
    TrainingCategory,
    TrainingDungeon,
)
from stamina.session import (
    GameSession,
    find_card_go_button,
    has_forbidden_refill,
    is_unsafe_stamina_click,
    parse_stamina_items,
)

__all__ = [
    "AUTO_PRIORITY_ORDER",
    "FORBIDDEN_REFILL_KEYWORDS",
    "GameSession",
    "TRAINING_CATEGORIES",
    "TRAINING_DUNGEONS",
    "TrainingCategory",
    "TrainingDungeon",
    "find_card_go_button",
    "has_forbidden_refill",
    "is_unsafe_stamina_click",
    "parse_stamina_items",
]
