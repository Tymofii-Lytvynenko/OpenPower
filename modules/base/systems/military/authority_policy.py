"""Compatibility exports for military systems using shared command authority."""

from modules.base.systems.world.authority_policy import (
    TRUSTED_SYSTEM_ACTORS,
    player_controls_country,
)

__all__ = ["TRUSTED_SYSTEM_ACTORS", "player_controls_country"]
