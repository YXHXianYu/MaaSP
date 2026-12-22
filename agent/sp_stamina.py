"""Backwards-compatible facade for MaaSP stamina clearing CustomAction.

Implementation lives under `agent/stamina/` (`catalog`, `session`, `navigation`, `combat`, `action`).
Importing this module registers `SP_StaminaDailyPrep` with MaaFramework's `AgentServer`.
"""

from stamina import (  # noqa: F401
    AUTO_PRIORITY_ORDER,
    FORBIDDEN_REFILL_KEYWORDS,
    TRAINING_CATEGORIES,
    TRAINING_DUNGEONS,
    GameSession,
    TrainingCategory,
    TrainingDungeon,
    find_card_go_button,
    has_forbidden_refill,
    is_unsafe_stamina_click,
    parse_stamina_items,
)
from stamina.action import (  # noqa: F401
    SPStaminaDailyPrep,
    build_ordered_dungeon_keys,
    merge_action_params,
)
