import polars as pl

from src.shared.actions import (
    ActionAnnexRegion,
    ActionOccupyRegion,
    ActionSetRegionOwner,
)
from src.shared.events import EventTerritoryOwnershipChanged
from src.shared.state import GameState
from src.shared.system_interfaces import ISystem, SystemAccess, SystemPhase
from src.shared.system_state import SYSTEM_STATE_CACHE


class TerritorySystem(ISystem):
    access = SystemAccess(
        reads=frozenset({'regions'}),
        writes=frozenset({'regions'}),
        handles=frozenset(
            {ActionAnnexRegion, ActionOccupyRegion, ActionSetRegionOwner}
        ),
        phase=SystemPhase.TERRITORY,
    )
    runtime_state_contract = {
        "_missing_columns": SYSTEM_STATE_CACHE,
    }

    def __init__(self):
        self._missing_columns = set()

    @property
    def id(self) -> str:
        return "base.territory"

    @property
    def dependencies(self) -> list[str]:
        return ["base.time"]

    def update(self, state: GameState, delta_time: float) -> None:
        # Handle Instant Territory Changes
        # In a real game, this might take time or require a peace treaty
        
        relevant_actions = [
            a for a in state.current_actions 
            if isinstance(a, (ActionAnnexRegion, ActionSetRegionOwner, ActionOccupyRegion))
        ]
        
        if not relevant_actions:
            return

        regions = state.get_table("regions")
        
        # Ensure controller column exists
        if "controller" not in regions.columns:
            if "controller" not in self._missing_columns:
                print(f"[{self.id}] Column 'controller' not found in 'regions'. Defaulting to values from 'owner'.")
                self._missing_columns.add("controller")
            regions = regions.with_columns(pl.col("owner").alias("controller"))

        for action in relevant_actions:
            if isinstance(action, (ActionAnnexRegion, ActionSetRegionOwner)):
                matches = regions.filter(pl.col("id") == action.region_id)
                previous_owner = (
                    str(matches.item(0, "owner") or "").strip().upper()
                    if not matches.is_empty() and "owner" in matches.columns
                    else ""
                )
                new_owner = str(action.new_owner_tag or "").strip().upper()
                if previous_owner and new_owner and previous_owner != new_owner:
                    state.events.append(
                        EventTerritoryOwnershipChanged(
                            region_id=int(action.region_id),
                            previous_owner=previous_owner,
                            owner=new_owner,
                            source=type(action).__name__,
                            at_minute=int(state.time.total_minutes),
                        )
                    )
                # Change Owner AND Controller
                regions = regions.with_columns(
                    pl.when(pl.col("id") == action.region_id)
                    .then(pl.lit(action.new_owner_tag))
                    .otherwise(pl.col("owner"))
                    .alias("owner")
                )
                regions = regions.with_columns(
                    pl.when(pl.col("id") == action.region_id)
                    .then(pl.lit(action.new_owner_tag))
                    .otherwise(pl.col("controller"))
                    .alias("controller")
                )
                
            elif isinstance(action, ActionOccupyRegion):
                # Change Controller Only
                regions = regions.with_columns(
                    pl.when(pl.col("id") == action.region_id)
                    .then(pl.lit(action.new_controller_tag))
                    .otherwise(pl.col("controller"))
                    .alias("controller")
                )

        state.update_table("regions", regions)
