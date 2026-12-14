from __future__ import annotations

import json
import math
from typing import Any

import polars as pl

from modules.base.systems.politics.country_capital_policy import (
    process_country_capital_change,
)
from modules.base.systems.politics.election_policy import (
    resolve_election,
    validate_election_override,
)
from modules.base.systems.politics.government_form_policy import (
    process_government_form_change,
)
from modules.base.systems.politics.government_transition import (
    apply_government_transition,
)
from modules.base.systems.politics.law_transition_policy import (
    LawChangeDecision,
    normalize_law_rows,
    validate_law_change,
)
from modules.base.systems.politics.party_eligibility_policy import process_party_changes
from modules.base.systems.politics.political_crisis_policy import (
    RegimeChangeAssessment,
    assess_regime_change,
    normalize_regime_change_paths,
)
from modules.base.systems.politics.political_policy import (
    DEFAULT_ELECTION_INTERVAL_MINUTES,
    default_government_form_rules,
    initialize_country_politics,
    normalize_political_indicators,
)
from modules.base.systems.world.authority_policy import (
    LOCAL_CLIENT_ACTORS,
    player_controls_country,
)
from src.shared.actions import (
    ActionChangePoliticalLaw,
    ActionResolvePoliticalCrisis,
    ActionSetCountryCapital,
    ActionSetElectionOverride,
    ActionSetGovernmentForm,
    ActionSetPartyEligibility,
)
from src.shared.determinism import DeterministicRuntime
from src.shared.events import (
    EventGovernmentFormChanged,
    EventMessageCreated,
    EventPoliticalCrisisChanged,
    EventPoliticalElectionOverrideApplied,
    EventPoliticalElectionResolved,
    EventPoliticalLawTransitionResolved,
    EventPoliticalLawTransitionScheduled,
)
from src.shared.state import GameState
from src.shared.system_interfaces import ISystem, SystemAccess, SystemPhase
from src.shared.system_state import SYSTEM_STATE_CACHE


class PoliticalLifecycleSystem(ISystem):
    """Own normalized political state and effective-dated law transitions."""

    runtime_state_contract = {
        "_last_revisions": SYSTEM_STATE_CACHE,
        "_last_law_revision": SYSTEM_STATE_CACHE,
        "_last_transition_revision": SYSTEM_STATE_CACHE,
        "_next_law_deadline": SYSTEM_STATE_CACHE,
        "_last_election_revisions": SYSTEM_STATE_CACHE,
        "_next_election_deadline": SYSTEM_STATE_CACHE,
    }

    access = SystemAccess(
        reads=frozenset(
            {
                "countries",
                "regions",
                "country_governments",
                "government_form_rules",
                "political_parties",
                "country_laws",
                "law_transitions",
                "political_crises",
                "countries_relations",
                "countries_wars",
                "countries_treaties",
                "treaty_effects",
                "occupations",
                "political_elections",
                "political_history",
                "political_effects",
                "messages",
                "news_items",
            }
        ),
        writes=frozenset(
            {
                "countries",
                "country_governments",
                "government_form_rules",
                "political_parties",
                "country_laws",
                "law_transitions",
                "political_effects",
                "political_history",
                "political_elections",
                "political_crises",
                "countries_relations",
                "countries_treaties",
                "treaty_effects",
                "regions",
                "occupations",
                "messages",
                "news_items",
            }
        ),
        handles=frozenset(
            {
                ActionChangePoliticalLaw,
                ActionSetElectionOverride,
                ActionResolvePoliticalCrisis,
                ActionSetPartyEligibility,
                ActionSetCountryCapital,
                ActionSetGovernmentForm,
            }
        ),
        phase=SystemPhase.POLITICS,
    )

    def __init__(self) -> None:
        self._last_revisions: tuple[object, ...] | None = None
        self._last_law_revision = -1
        self._last_transition_revision = -1
        self._next_law_deadline = -1
        self._last_election_revisions: tuple[object, ...] | None = None
        self._next_election_deadline = -1

    @property
    def id(self) -> str:
        return "base.political_lifecycle"

    @property
    def dependencies(self) -> list[str]:
        return ["base.bootstrap", "base.politics"]

    def _reject_unavailable_actions(self, state: GameState, reason: str) -> None:
        # A handled command must not look successful when required tables are missing.
        for action in state.current_actions:
            if type(action) in self.access.handles:
                state.journal.append_command_result(
                    {
                        "tick": int(state.globals.get("tick", 0)),
                        "player_id": str(action.player_id),
                        "action_type": type(action).__name__,
                        "status": "rejected",
                        "reason": reason,
                        "system_id": self.id,
                    }
                )

    def update(self, state: GameState, delta_time: float) -> None:
        countries = self._validate_required_state(state)
        if countries is None:
            return

        self._initialize_political_state(state, countries)
        self._normalize_country_laws_if_needed(state)

        now = max(0, int(state.time.total_minutes))
        self._dispatch_current_actions(state, now)
        self._resolve_due_schedules(state, now)
        self._last_law_revision = state.table_revisions.get("country_laws", 0)

    def _validate_required_state(self, state: GameState) -> pl.DataFrame | None:
        required = {
            "countries",
            "country_governments",
            "government_form_rules",
            "political_parties",
            "country_laws",
            "law_transitions",
            "political_crises",
            "political_elections",
            "political_effects",
            "political_history",
            "messages",
            "news_items",
        }
        if not required.issubset(state.tables):
            self._reject_unavailable_actions(state, "Political data is unavailable.")
            return None

        countries = state.tables["countries"]
        if countries.is_empty() or "id" not in countries.columns:
            self._reject_unavailable_actions(state, "Country data is unavailable.")
            return None
        return countries

    def _normalize_country_laws_if_needed(self, state: GameState) -> None:
        if self._last_law_revision != state.table_revisions.get("country_laws", 0):
            laws = normalize_law_rows(state.tables["country_laws"])
            self._update_if_changed(state, "country_laws", laws)
            self._last_law_revision = state.table_revisions.get("country_laws", 0)

    def _dispatch_current_actions(self, state: GameState, now: int) -> None:
        for action in state.current_actions:
            if isinstance(action, ActionSetCountryCapital):
                process_country_capital_change(state, action, now)
            elif isinstance(action, ActionSetGovernmentForm):
                process_government_form_change(state, action, now)

        transition_revision = state.table_revisions.get("law_transitions", 0)
        if transition_revision != self._last_transition_revision:
            self._refresh_next_law_deadline(state)

        law_actions = [
            action
            for action in state.current_actions
            if isinstance(action, ActionChangePoliticalLaw)
        ]
        if law_actions:
            self._process_law_actions(state, law_actions, now)
            self._refresh_next_law_deadline(state)

        election_override_actions = [
            action
            for action in state.current_actions
            if isinstance(action, ActionSetElectionOverride)
        ]
        if election_override_actions:
            self._process_election_override_actions(
                state, election_override_actions, now
            )

        regime_change_actions = [
            action
            for action in state.current_actions
            if isinstance(action, ActionResolvePoliticalCrisis)
        ]
        if regime_change_actions:
            self._process_regime_change_actions(state, regime_change_actions, now)

        for action in state.current_actions:
            if isinstance(action, ActionSetPartyEligibility):
                process_party_changes(state, action, now)

    def _resolve_due_schedules(self, state: GameState, now: int) -> None:
        if self._next_law_deadline >= 0 and now >= self._next_law_deadline:
            self._resolve_due_law_transitions(state, now)
        self._refresh_next_law_deadline(state)

        if self._election_revision_key(state) != self._last_election_revisions:
            self._ensure_scheduled_elections(state, now)
            self._refresh_next_election_deadline(state)
        if self._next_election_deadline >= 0 and now >= self._next_election_deadline:
            self._resolve_due_elections(state, now)
            self._ensure_scheduled_elections(state, now)
        self._refresh_next_election_deadline(state)

    def _process_regime_change_actions(
        self,
        state: GameState,
        actions: list[ActionResolvePoliticalCrisis],
        now: int,
    ) -> None:
        table_names = (
            "countries",
            "country_governments",
            "government_form_rules",
            "political_parties",
            "country_laws",
            "law_transitions",
            "political_crises",
            "political_elections",
            "political_history",
            "political_effects",
            "messages",
            "news_items",
        )
        rows = {name: state.tables[name].to_dicts() for name in table_names}
        relations_frame = state.tables.get("countries_relations")
        relations = relations_frame.to_dicts() if relations_frame is not None else None

        country_index = {self._tag(row.get("id")): row for row in rows["countries"]}
        government_index = {
            self._tag(row.get("country_id")): row for row in rows["country_governments"]
        }
        crisis_index = {
            str(row.get("id") or ""): row for row in rows["political_crises"]
        }

        changed: set[str] = set()
        relations_changed = False
        runtime = DeterministicRuntime(state.determinism)

        for action in actions:
            relations_changed = self._process_single_regime_change_action(
                state=state,
                action=action,
                now=now,
                rows=rows,
                relations=relations,
                country_index=country_index,
                government_index=government_index,
                crisis_index=crisis_index,
                changed=changed,
                relations_changed=relations_changed,
                runtime=runtime,
            )

        for table_name in table_names:
            if table_name in changed:
                self._store_rows(state, table_name, rows[table_name])
        if relations_changed and relations is not None and relations_frame is not None:
            self._update_if_changed(
                state,
                "countries_relations",
                pl.DataFrame(relations, schema=relations_frame.schema, strict=False),
            )

    def _process_single_regime_change_action(
        self,
        state: GameState,
        action: ActionResolvePoliticalCrisis,
        now: int,
        rows: dict[str, list[dict[str, Any]]],
        relations: list[dict[str, Any]] | None,
        country_index: dict[str, dict[str, Any]],
        government_index: dict[str, dict[str, Any]],
        crisis_index: dict[str, dict[str, Any]],
        changed: set[str],
        relations_changed: bool,
        runtime: DeterministicRuntime,
    ) -> bool:
        country_id = self._tag(action.country_tag)
        crisis_id = str(action.crisis_id or "").strip()
        country = country_index.get(country_id)
        government = government_index.get(country_id)
        crisis = crisis_index.get(crisis_id)

        reason, current_form, current_rule = self._validate_regime_change_target(
            state,
            action,
            country_id,
            country,
            government,
            crisis,
            rows["government_form_rules"],
        )

        assessment: RegimeChangeAssessment | None = None
        if not reason and current_rule and country and government and crisis:
            assessment, reason = assess_regime_change(
                paths=normalize_regime_change_paths(
                    current_rule.get("regime_change_paths_json")
                ),
                path_id=action.decision,
                crisis=crisis,
                current_form_id=current_form,
                government=government,
                country=country,
                form_rules=rows["government_form_rules"],
                parties=rows["political_parties"],
                laws=rows["country_laws"],
                countries=rows["countries"],
                relations=relations,
                now_minute=now,
            )

        if (
            reason
            or assessment is None
            or country is None
            or government is None
            or crisis is None
        ):
            reason = reason or "The regime-change decision could not be validated."
            self._handle_rejected_regime_change(
                state,
                action,
                reason,
                now,
                country_id,
                crisis_id,
                rows["messages"],
                rows["news_items"],
                changed,
            )
            return relations_changed

        return self._apply_regime_change_success(
            state,
            action,
            now,
            country_id,
            crisis_id,
            country,
            government,
            crisis,
            assessment,
            current_form,
            rows,
            relations,
            relations_changed,
            changed,
            runtime,
        )

    def _validate_regime_change_target(
        self,
        state: GameState,
        action: ActionResolvePoliticalCrisis,
        country_id: str,
        country: dict[str, Any] | None,
        government: dict[str, Any] | None,
        crisis: dict[str, Any] | None,
        form_rules: list[dict[str, Any]],
    ) -> tuple[str, str, dict[str, Any] | None]:
        reason = ""
        if country is None or government is None or crisis is None:
            reason = (
                "The country, government, or requested political crisis is unavailable."
            )
        elif self._tag(crisis.get("country_id")) != country_id:
            reason = "The requested political crisis belongs to another country."
        elif not player_controls_country(state, action.player_id, country_id):
            reason = "The actor does not control this country."

        current_form = (
            self._form_id(government.get("government_form_id")) if government else ""
        )
        current_rule = next(
            (
                row
                for row in form_rules
                if self._form_id(row.get("government_form_id")) == current_form
            ),
            None,
        )
        if not reason and current_rule is None:
            reason = "The current government form has no regime-change rules."

        return reason, current_form, current_rule

    def _handle_rejected_regime_change(
        self,
        state: GameState,
        action: ActionResolvePoliticalCrisis,
        reason: str,
        now: int,
        country_id: str,
        crisis_id: str,
        messages: list[dict[str, Any]],
        news: list[dict[str, Any]],
        changed: set[str],
    ) -> None:
        self._record_regime_change_result(
            state, action, "rejected", reason, now, country_id, crisis_id
        )
        notified, news_added = self._notify_regime_change_actor(
            state,
            messages,
            news,
            action,
            country_id,
            "Regime change rejected",
            reason,
            now,
        )
        if notified or news_added:
            if notified:
                changed.add("messages")
            if news_added:
                changed.add("news_items")

    def _apply_regime_change_success(
        self,
        state: GameState,
        action: ActionResolvePoliticalCrisis,
        now: int,
        country_id: str,
        crisis_id: str,
        country: dict[str, Any],
        government: dict[str, Any],
        crisis: dict[str, Any],
        assessment: RegimeChangeAssessment,
        current_form: str,
        rows: dict[str, list[dict[str, Any]]],
        relations: list[dict[str, Any]] | None,
        relations_changed: bool,
        changed: set[str],
        runtime: DeterministicRuntime,
    ) -> bool:
        path = assessment.path
        old_form = current_form
        old_party = self._party_id(government.get("ruling_party_id"))
        outcome = "success" if assessment.success else "failed"

        self._apply_regime_change_deltas(country, path, assessment.success, changed)

        if assessment.success:
            self._apply_regime_change_government_and_laws(
                state,
                now,
                country_id,
                crisis_id,
                assessment,
                path,
                government,
                rows,
                changed,
            )
            relations_changed = self._apply_regime_change_relations(
                country_id, path, relations, relations_changed
            )

        self._finalize_crisis_resolution(
            state,
            action,
            now,
            country_id,
            crisis_id,
            country,
            government,
            crisis,
            assessment,
            old_form,
            old_party,
            outcome,
            rows,
            changed,
            runtime,
        )
        return relations_changed

    def _apply_regime_change_deltas(
        self,
        country: dict[str, Any],
        path: Any,
        success: bool,
        changed: set[str],
    ) -> None:
        deltas = (
            (path.approval_delta, path.stability_delta, path.corruption_delta)
            if success
            else (
                path.failure_approval_delta,
                path.failure_stability_delta,
                path.failure_corruption_delta,
            )
        )
        for column, delta, fallback in zip(
            ("gvt_approval", "gvt_stability", "gvt_corruption"),
            deltas,
            (50.0, 50.0, 10.0),
            strict=False,
        ):
            if delta == 0.0:
                continue
            current = self._finite(country.get(column), fallback)
            if 0.0 <= current <= 1.0:
                current *= 100.0
            country[column] = min(100.0, max(0.0, current + delta))
            changed.add("countries")

    def _apply_regime_change_government_and_laws(
        self,
        state: GameState,
        now: int,
        country_id: str,
        crisis_id: str,
        assessment: RegimeChangeAssessment,
        path: Any,
        government: dict[str, Any],
        rows: dict[str, list[dict[str, Any]]],
        changed: set[str],
    ) -> None:
        target_rule = next(
            row
            for row in rows["government_form_rules"]
            if self._form_id(row.get("government_form_id"))
            == assessment.government_form_id
        )
        changed.update(
            apply_government_transition(
                government,
                target_rule,
                assessment.government_form_id,
                assessment.ruling_party_id,
                assessment.next_election_at_minute,
                now,
                country_id,
                rows["political_parties"],
                rows["law_transitions"],
                rows["political_elections"],
            )
        )

        for law, target_value in self._validated_law_updates(
            rows["country_laws"], country_id, path.law_values
        ):
            if str(law.get("value") or "") == target_value:
                continue
            law["value"] = target_value
            law["last_changed_at_minute"] = now
            law["cooldown_until_minute"] = now + max(
                0, int(law.get("cooldown_minutes") or 0)
            )
            changed.add("country_laws")
            declared_by_value = self._decode_effects_by_value(
                law.get("effects_by_value_json")
            )
            declared_effects = self._decode_effects(
                declared_by_value.get(target_value, [])
            )
            for index, declared in enumerate(declared_effects):
                domain = str(declared.get("domain") or "").strip().casefold()
                effect_name = str(declared.get("effect") or "").strip().casefold()
                value = self._finite(declared.get("value"), 0.0)
                if not domain or not effect_name or value == 0.0:
                    continue
                rows["political_effects"].append(
                    {
                        "id": f"{crisis_id}:law:{self._law_id(law.get('law_id'))}:{index}",
                        "country_id": country_id,
                        "source_type": "regime_change",
                        "source_id": crisis_id,
                        "domain": domain,
                        "effect": effect_name,
                        "value": min(1.0, max(-1.0, value)),
                        "effective_at_minute": now,
                        "expires_at_minute": 0,
                        "status": "active",
                        "reason": assessment.reason,
                    }
                )
                changed.add("political_effects")

    def _apply_regime_change_relations(
        self,
        country_id: str,
        path: Any,
        relations: list[dict[str, Any]] | None,
        relations_changed: bool,
    ) -> bool:
        if relations is not None:
            for relation_effect in path.relation_effects:
                directions = [(country_id, relation_effect.target_country_id)]
                if relation_effect.reciprocal:
                    directions.append((relation_effect.target_country_id, country_id))
                for source, target in directions:
                    relation = next(
                        row
                        for row in relations
                        if self._tag(row.get("source")) == source
                        and self._tag(row.get("target")) == target
                    )
                    relation["value"] = min(
                        100.0,
                        max(
                            -100.0,
                            self._finite(relation.get("value")) + relation_effect.delta,
                        ),
                    )
                    relations_changed = True
        return relations_changed

    def _finalize_crisis_resolution(
        self,
        state: GameState,
        action: ActionResolvePoliticalCrisis,
        now: int,
        country_id: str,
        crisis_id: str,
        country: dict[str, Any],
        government: dict[str, Any],
        crisis: dict[str, Any],
        assessment: RegimeChangeAssessment,
        old_form: str,
        old_party: str,
        outcome: str,
        rows: dict[str, list[dict[str, Any]]],
        changed: set[str],
        runtime: DeterministicRuntime,
    ) -> None:
        active_crises = [
            row
            for row in rows["political_crises"]
            if self._tag(row.get("country_id")) == country_id
            and row is not crisis
            and str(row.get("status") or "").strip().casefold()
            in {"pending", "active", "open", "escalated"}
        ]
        crisis.update(
            {
                "status": "resolved",
                "outcome": outcome,
                "resolved_at_minute": now,
                "reason": assessment.reason,
            }
        )
        changed.add("political_crises")
        if active_crises:
            selected = max(
                active_crises,
                key=lambda row: (
                    int(row.get("created_at_minute") or 0),
                    str(row.get("crisis_type") or "").strip(),
                    str(row.get("id") or "").strip(),
                ),
            )
            government["crisis_status"] = str(
                selected.get("crisis_type") or "none"
            ).strip()
        else:
            government["crisis_status"] = "none"
        government["updated_at_minute"] = now
        changed.add("country_governments")
        rows["political_history"].append(
            {
                "id": runtime.next_id(
                    "political-history", int(state.globals.get("tick", 0))
                ),
                "country_id": country_id,
                "event_type": "regime_change_resolved",
                "source_type": "regime_change_path",
                "source_id": crisis_id,
                "game_minute": now,
                "previous_value": f"{old_form}|{old_party}",
                "new_value": (
                    f"{assessment.government_form_id}|{assessment.ruling_party_id}"
                    if assessment.success
                    else f"{old_form}|{old_party}"
                ),
                "reason": assessment.reason,
                "result": outcome,
            }
        )
        changed.add("political_history")
        state.events.append(
            EventPoliticalCrisisChanged(
                country_id=country_id,
                crisis_id=crisis_id,
                crisis_type=str(crisis.get("crisis_type") or "").strip(),
                status="resolved",
                reason=assessment.reason,
                at_minute=now,
            )
        )
        if assessment.success and old_form != assessment.government_form_id:
            state.events.append(
                EventGovernmentFormChanged(
                    country_id=country_id,
                    previous_form_id=old_form,
                    new_form_id=assessment.government_form_id,
                    ruling_party_id=assessment.ruling_party_id,
                    at_minute=now,
                    reason=assessment.reason,
                )
            )
        self._record_regime_change_result(
            state, action, outcome, assessment.reason, now, country_id, crisis_id
        )
        notified, news_added = self._notify(
            state,
            rows["messages"],
            rows["news_items"],
            country_id,
            "Regime change " + ("succeeded" if assessment.success else "failed"),
            assessment.reason,
            now,
            crisis_id + ":regime-change-resolved",
        )
        if notified:
            changed.add("messages")
        if news_added:
            changed.add("news_items")

    @staticmethod
    def _validated_law_updates(
        laws: list[dict[str, Any]],
        country_id: str,
        law_values: tuple[tuple[str, str], ...],
    ) -> list[tuple[dict[str, Any], str]]:
        index = {
            (
                str(row.get("country_id") or "").strip().upper(),
                str(row.get("law_id") or "").strip().casefold(),
            ): row
            for row in laws
        }
        validated: list[tuple[dict[str, Any], str]] = []
        for law_id, target_value in law_values:
            law = index[(country_id, law_id)]
            try:
                allowed = json.loads(str(law.get("allowed_values_json") or "[]"))
            except (TypeError, ValueError, json.JSONDecodeError):
                allowed = []
            canonical = next(
                (
                    value
                    for value in allowed
                    if isinstance(value, str)
                    and value.casefold() == target_value.casefold()
                ),
                target_value,
            )
            validated.append((law, canonical))
        return validated

    @staticmethod
    def _decode_effects_by_value(value: Any) -> dict[str, Any]:
        try:
            parsed = (
                value if isinstance(value, dict) else json.loads(str(value or "{}"))
            )
        except (TypeError, ValueError, json.JSONDecodeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def _record_regime_change_result(
        self,
        state: GameState,
        action: ActionResolvePoliticalCrisis,
        status: str,
        reason: str,
        now: int,
        country_id: str,
        crisis_id: str,
    ) -> None:
        runtime = DeterministicRuntime(state.determinism)
        state.journal.append_command_result(
            {
                "result_id": runtime.next_id(
                    "political-command", int(state.globals.get("tick", 0))
                ),
                "action_type": type(action).__name__,
                "player_id": str(action.player_id),
                "status": status,
                "reason": reason,
                "game_minute": now,
                "country_id": country_id,
                "crisis_id": crisis_id,
                "decision": str(action.decision),
                "decision_reason": str(getattr(action, "decision_reason", "") or ""),
            }
        )

    def _notify_regime_change_actor(
        self,
        state: GameState,
        messages: list[dict[str, Any]],
        news: list[dict[str, Any]],
        action: ActionResolvePoliticalCrisis,
        requested_country_id: str,
        subject: str,
        body: str,
        now: int,
    ) -> tuple[bool, bool]:
        mapping = state.globals.get("player_country_map", {})
        actor_country = (
            self._tag(mapping.get(str(action.player_id)))
            if isinstance(mapping, dict)
            else ""
        )
        if not actor_country and self._tag(action.player_id) in {
            "SERVER",
            "AI",
            "AI_SYSTEM",
        }:
            actor_country = requested_country_id
        if not actor_country:
            return False, False
        return self._notify(
            state,
            messages,
            news,
            actor_country,
            subject,
            body,
            now,
            f"political-crisis-rejection:{int(state.globals.get('tick', 0))}:{action.player_id}:{action.crisis_id}",
        )

    def _initialize_political_state(
        self, state: GameState, countries: pl.DataFrame
    ) -> None:
        country_ids = tuple(countries["id"].to_list())
        political_revisions = tuple(
            state.table_revisions.get(name, 0)
            for name in (
                "country_governments",
                "government_form_rules",
                "political_parties",
            )
        )
        revision_key = (country_ids, political_revisions)
        if revision_key == self._last_revisions:
            return

        normalized_countries = normalize_political_indicators(countries)
        governments, parties, rules = initialize_country_politics(
            normalized_countries,
            state.tables.get("country_governments", pl.DataFrame()),
            state.tables.get("political_parties", pl.DataFrame()),
            default_government_form_rules(
                state.tables.get("government_form_rules", pl.DataFrame())
            ),
            int(state.time.total_minutes),
        )
        self._update_if_changed(state, "government_form_rules", rules)
        self._update_if_changed(state, "political_parties", parties)
        self._update_if_changed(state, "country_governments", governments)
        self._update_if_changed(state, "countries", normalized_countries)
        self._last_revisions = (
            country_ids,
            tuple(
                state.table_revisions.get(name, 0)
                for name in (
                    "country_governments",
                    "government_form_rules",
                    "political_parties",
                )
            ),
        )

    def _process_law_actions(
        self,
        state: GameState,
        actions: list[ActionChangePoliticalLaw],
        now: int,
    ) -> None:
        table_names = (
            "countries",
            "country_governments",
            "government_form_rules",
            "country_laws",
            "law_transitions",
            "political_crises",
            "political_history",
            "messages",
            "news_items",
        )
        rows = {name: state.tables[name].to_dicts() for name in table_names}
        changed: set[str] = set()
        country_index = {self._tag(row.get("id")): row for row in rows["countries"]}
        government_index = {
            self._tag(row.get("country_id")): row for row in rows["country_governments"]
        }
        form_index = {
            self._form_id(row.get("government_form_id")): row
            for row in rows["government_form_rules"]
        }
        law_index = {
            (self._tag(row.get("country_id")), self._law_id(row.get("law_id"))): row
            for row in rows["country_laws"]
        }
        pending = {
            (self._tag(row.get("country_id")), self._law_id(row.get("law_id")))
            for row in rows["law_transitions"]
            if str(row.get("status") or "") == "scheduled"
        }
        active_crises = {
            self._tag(row.get("country_id"))
            for row in rows["political_crises"]
            if str(row.get("status") or "").lower() in {"pending", "active", "open"}
        }

        for action in actions:
            self._process_single_law_action(
                state=state,
                action=action,
                now=now,
                rows=rows,
                country_index=country_index,
                government_index=government_index,
                form_index=form_index,
                law_index=law_index,
                pending=pending,
                active_crises=active_crises,
                changed=changed,
            )

        self._store_changed_tables(state, rows, changed)

    def _process_single_law_action(
        self,
        state: GameState,
        action: ActionChangePoliticalLaw,
        now: int,
        rows: dict[str, list[dict[str, Any]]],
        country_index: dict[str, dict[str, Any]],
        government_index: dict[str, dict[str, Any]],
        form_index: dict[str, dict[str, Any]],
        law_index: dict[tuple[str, str], dict[str, Any]],
        pending: set[tuple[str, str]],
        active_crises: set[str],
        changed: set[str],
    ) -> None:
        country_id = self._tag(action.country_tag)
        law_id = self._law_id(action.law_id)
        country = country_index.get(country_id)
        government = government_index.get(country_id)
        law = law_index.get((country_id, law_id))
        form_rule = (
            form_index.get(self._form_id(government.get("government_form_id")))
            if government is not None
            else None
        )

        decision, reason = self._validate_law_action_target(
            state=state,
            action=action,
            country_id=country_id,
            law_id=law_id,
            country=country,
            government=government,
            law=law,
            form_rule=form_rule,
            now=now,
            has_pending_transition=(country_id, law_id) in pending,
            crisis_active=country_id in active_crises,
        )
        if (
            reason
            or decision is None
            or law is None
            or government is None
            or country is None
        ):
            reason = reason or "The law change could not be validated."
            self._record_command_result(
                state, action, "rejected", reason, now, country_id, law_id
            )
            notified, news_added = self._notify_actor(
                state,
                rows["messages"],
                rows["news_items"],
                action,
                country_id,
                "Law change rejected",
                reason,
                now,
            )
            if notified:
                changed.add("messages")
            if news_added:
                changed.add("news_items")
            return

        self._apply_law_change_decision(
            state=state,
            action=action,
            now=now,
            country_id=country_id,
            law_id=law_id,
            country=country,
            government=government,
            law=law,
            decision=decision,
            rows=rows,
            pending=pending,
            changed=changed,
        )

    def _validate_law_action_target(
        self,
        state: GameState,
        action: ActionChangePoliticalLaw,
        country_id: str,
        law_id: str,
        country: dict[str, Any] | None,
        government: dict[str, Any] | None,
        law: dict[str, Any] | None,
        form_rule: dict[str, Any] | None,
        now: int,
        has_pending_transition: bool,
        crisis_active: bool,
    ) -> tuple[LawChangeDecision | None, str]:
        if country is None or government is None or law is None or form_rule is None:
            return None, "The country, government, or requested law is unavailable."
        if not player_controls_country(state, action.player_id, country_id):
            return None, "The actor does not control this country."
        return validate_law_change(
            law=law,
            government=government,
            form_rule=form_rule,
            target_value=action.target_value,
            now_minute=now,
            treasury=country.get("money_reserves"),
            has_pending_transition=has_pending_transition,
            crisis_active=crisis_active,
        )

    def _apply_law_change_decision(
        self,
        state: GameState,
        action: ActionChangePoliticalLaw,
        now: int,
        country_id: str,
        law_id: str,
        country: dict[str, Any],
        government: dict[str, Any],
        law: dict[str, Any],
        decision: LawChangeDecision,
        rows: dict[str, list[dict[str, Any]]],
        pending: set[tuple[str, str]],
        changed: set[str],
    ) -> None:
        runtime = DeterministicRuntime(state.determinism)
        transition_id = runtime.next_id(
            "political-law", int(state.globals.get("tick", 0))
        )
        effective_at = now + decision.transition_minutes
        cooldown_until = effective_at + decision.cooldown_minutes
        transition = {
            "id": transition_id,
            "country_id": country_id,
            "law_id": law_id,
            "player_id": str(action.player_id),
            "government_form_id": self._form_id(government.get("government_form_id")),
            "previous_value": str(law.get("value") or ""),
            "target_value": decision.target_value,
            "transition_cost": decision.change_cost,
            "legal_authority": decision.legal_authority,
            "created_at_minute": now,
            "effective_at_minute": effective_at,
            "cooldown_until_minute": cooldown_until,
            "carry_over_rule": decision.carry_over_rule,
            "effects_json": self._json(list(decision.effects)),
            "status": "scheduled",
            "reason": "Authorized change scheduled for its configured effective minute.",
        }
        rows["law_transitions"].append(transition)
        pending.add((country_id, law_id))
        changed.add("law_transitions")

        country["money_reserves"] = (
            self._finite(country.get("money_reserves")) - decision.change_cost
        )
        if decision.change_cost > 0.0:
            changed.add("countries")
        law["cooldown_until_minute"] = cooldown_until
        changed.add("country_laws")
        rows["political_history"].append(
            {
                "id": runtime.next_id(
                    "political-history", int(state.globals.get("tick", 0))
                ),
                "country_id": country_id,
                "event_type": "law_transition_scheduled",
                "source_type": "action",
                "source_id": transition_id,
                "game_minute": now,
                "previous_value": transition["previous_value"],
                "new_value": decision.target_value,
                "reason": transition["reason"],
                "result": "scheduled",
            }
        )
        changed.add("political_history")
        state.events.append(
            EventPoliticalLawTransitionScheduled(
                country_id=country_id,
                law_id=law_id,
                transition_id=transition_id,
                effective_at_minute=effective_at,
            )
        )
        self._record_command_result(
            state,
            action,
            "applied",
            transition["reason"],
            now,
            country_id,
            law_id,
            transition_id,
        )
        notified, news_added = self._notify(
            state,
            rows["messages"],
            rows["news_items"],
            country_id,
            "Law change scheduled",
            f"{law.get('title') or law_id} will change to {decision.target_value} at game minute {effective_at}.",
            now,
            transition_id,
        )
        if notified:
            changed.add("messages")
        if news_added:
            changed.add("news_items")

    def _resolve_due_law_transitions(self, state: GameState, now: int) -> None:
        transitions = state.tables["law_transitions"].to_dicts()
        due = sorted(
            (
                row
                for row in transitions
                if str(row.get("status") or "") == "scheduled"
                and int(row.get("effective_at_minute") or 0) <= now
            ),
            key=lambda row: (
                int(row.get("effective_at_minute") or 0),
                str(row.get("id") or ""),
            ),
        )
        if not due:
            return

        rows = {
            "law_transitions": transitions,
            "countries": state.tables["countries"].to_dicts(),
            "country_governments": state.tables["country_governments"].to_dicts(),
            "country_laws": state.tables["country_laws"].to_dicts(),
            "political_history": state.tables["political_history"].to_dicts(),
            "political_effects": state.tables["political_effects"].to_dicts(),
            "messages": state.tables["messages"].to_dicts(),
            "news_items": state.tables["news_items"].to_dicts(),
        }
        country_index = {self._tag(row.get("id")): row for row in rows["countries"]}
        government_index = {
            self._tag(row.get("country_id")): row for row in rows["country_governments"]
        }
        law_index = {
            (self._tag(row.get("country_id")), self._law_id(row.get("law_id"))): row
            for row in rows["country_laws"]
        }
        transition_index = {str(row.get("id") or ""): row for row in transitions}
        runtime = DeterministicRuntime(state.determinism)
        changed: set[str] = {"law_transitions"}

        for transition in due:
            self._resolve_single_law_transition(
                state=state,
                transition=transition,
                now=now,
                rows=rows,
                country_index=country_index,
                government_index=government_index,
                law_index=law_index,
                transition_index=transition_index,
                runtime=runtime,
                changed=changed,
            )

        self._store_changed_tables(state, rows, changed)

    def _resolve_single_law_transition(
        self,
        state: GameState,
        transition: dict[str, Any],
        now: int,
        rows: dict[str, list[dict[str, Any]]],
        country_index: dict[str, dict[str, Any]],
        government_index: dict[str, dict[str, Any]],
        law_index: dict[tuple[str, str], dict[str, Any]],
        transition_index: dict[str, dict[str, Any]],
        runtime: DeterministicRuntime,
        changed: set[str],
    ) -> None:
        transition_id = str(transition.get("id") or "")
        country_id = self._tag(transition.get("country_id"))
        law_id = self._law_id(transition.get("law_id"))
        government = government_index.get(country_id)
        law = law_index.get((country_id, law_id))
        outcome, reason = self._evaluate_law_transition_outcome(
            transition, country_id, country_index, government, law
        )

        transition_row = transition_index[transition_id]
        transition_row["status"] = outcome
        transition_row["reason"] = (
            reason or "The law became effective at its scheduled game minute."
        )
        if outcome == "effective" and law is not None:
            self._apply_effective_law_transition(
                state,
                transition,
                transition_row,
                law,
                country_id,
                transition_id,
                now,
                rows,
                runtime,
                changed,
            )
        elif outcome != "effective":
            self._record_failed_law_transition(
                state,
                transition,
                transition_row,
                law,
                country_id,
                law_id,
                transition_id,
                outcome,
                now,
                rows,
                runtime,
                changed,
            )

        state.events.append(
            EventPoliticalLawTransitionResolved(
                country_id=country_id,
                law_id=law_id,
                transition_id=transition_id,
                status=outcome,
                reason=transition_row["reason"],
                at_minute=now,
            )
        )
        notified, news_added = self._notify(
            state,
            rows["messages"],
            rows["news_items"],
            country_id,
            "Law change " + ("effective" if outcome == "effective" else outcome),
            transition_row["reason"],
            now,
            transition_id + ":resolved",
        )
        if notified:
            changed.add("messages")
        if news_added:
            changed.add("news_items")

    def _evaluate_law_transition_outcome(
        self,
        transition: dict[str, Any],
        country_id: str,
        country_index: dict[str, dict[str, Any]],
        government: dict[str, Any] | None,
        law: dict[str, Any] | None,
    ) -> tuple[str, str]:
        current_form = (
            self._form_id(government.get("government_form_id")) if government else ""
        )
        previous_form = self._form_id(transition.get("government_form_id"))
        if law is None or country_id not in country_index:
            return "rejected", "The country or law no longer exists."
        if (
            transition.get("carry_over_rule") == "cancel_on_regime_change"
            and previous_form
            and current_form != previous_form
        ):
            return (
                "cancelled",
                "The government form changed before the law became effective.",
            )
        if str(law.get("value") or "") != str(transition.get("previous_value") or ""):
            return "cancelled", "The law changed after this request was scheduled."
        return "effective", ""

    def _apply_effective_law_transition(
        self,
        state: GameState,
        transition: dict[str, Any],
        transition_row: dict[str, Any],
        law: dict[str, Any],
        country_id: str,
        transition_id: str,
        now: int,
        rows: dict[str, list[dict[str, Any]]],
        runtime: DeterministicRuntime,
        changed: set[str],
    ) -> None:
        old_value = str(law.get("value") or "")
        new_value = str(transition.get("target_value") or "")
        law["value"] = new_value
        law["last_changed_at_minute"] = now
        law["cooldown_until_minute"] = int(
            transition.get("cooldown_until_minute") or now
        )
        changed.add("country_laws")
        for declared in self._decode_effects(transition.get("effects_json")):
            value = self._finite(declared.get("value"))
            if not math.isfinite(value):
                continue
            rows["political_effects"].append(
                {
                    "id": runtime.next_id(
                        "political-effect", int(state.globals.get("tick", 0))
                    ),
                    "country_id": country_id,
                    "source_type": "law_transition",
                    "source_id": transition_id,
                    "domain": str(declared.get("domain") or ""),
                    "effect": str(declared.get("effect") or ""),
                    "value": min(1.0, max(-1.0, value)),
                    "effective_at_minute": now,
                    "expires_at_minute": 0,
                    "status": "active",
                    "reason": transition_row["reason"],
                }
            )
            changed.add("political_effects")
        rows["political_history"].append(
            {
                "id": runtime.next_id(
                    "political-history", int(state.globals.get("tick", 0))
                ),
                "country_id": country_id,
                "event_type": "law_changed",
                "source_type": "law_transition",
                "source_id": transition_id,
                "game_minute": now,
                "previous_value": old_value,
                "new_value": new_value,
                "reason": transition_row["reason"],
                "result": "effective",
            }
        )
        changed.add("political_history")

    def _record_failed_law_transition(
        self,
        state: GameState,
        transition: dict[str, Any],
        transition_row: dict[str, Any],
        law: dict[str, Any] | None,
        country_id: str,
        law_id: str,
        transition_id: str,
        outcome: str,
        now: int,
        rows: dict[str, list[dict[str, Any]]],
        runtime: DeterministicRuntime,
        changed: set[str],
    ) -> None:
        player_id = str(transition.get("player_id") or "")
        if player_id:
            state.journal.append_command_result(
                {
                    "tick": int(state.globals.get("tick", 0)),
                    "player_id": player_id,
                    "action_type": ActionChangePoliticalLaw.__name__,
                    "status": "rejected",
                    "reason": f"Scheduled law change {outcome}. {transition_row['reason']}",
                    "country_id": country_id,
                    "law_id": law_id,
                    "transition_id": transition_id,
                }
            )
        # The overview reads history, so failed transitions must remain inspectable after notification.
        rows["political_history"].append(
            {
                "id": runtime.next_id(
                    "political-history", int(state.globals.get("tick", 0))
                ),
                "country_id": country_id,
                "event_type": f"law_change_{outcome}",
                "source_type": "law_transition",
                "source_id": transition_id,
                "game_minute": now,
                "previous_value": str(transition.get("previous_value") or ""),
                "new_value": str(law.get("value") or "") if law is not None else "",
                "reason": transition_row["reason"],
                "result": outcome,
            }
        )
        changed.add("political_history")

    def _record_command_result(
        self,
        state: GameState,
        action: ActionChangePoliticalLaw,
        status: str,
        reason: str,
        now: int,
        country_id: str,
        law_id: str,
        transition_id: str = "",
    ) -> None:
        runtime = DeterministicRuntime(state.determinism)
        state.journal.append_command_result(
            {
                "result_id": runtime.next_id(
                    "political-command", int(state.globals.get("tick", 0))
                ),
                "action_type": type(action).__name__,
                "player_id": str(action.player_id),
                "status": status,
                "reason": reason,
                "game_minute": now,
                "country_id": country_id,
                "law_id": law_id,
                "target_value": str(action.target_value),
                "transition_id": transition_id,
                "decision_reason": str(getattr(action, "decision_reason", "") or ""),
            }
        )

    def _notify_actor(
        self,
        state: GameState,
        messages: list[dict[str, Any]],
        news: list[dict[str, Any]],
        action: ActionChangePoliticalLaw,
        requested_country_id: str,
        subject: str,
        body: str,
        now: int,
    ) -> tuple[bool, bool]:
        mapping = state.globals.get("player_country_map", {})
        actor_country = (
            self._tag(mapping.get(str(action.player_id)))
            if isinstance(mapping, dict)
            else ""
        )
        if not actor_country and self._tag(action.player_id) in LOCAL_CLIENT_ACTORS:
            # Offline sessions identify their player by the selected country, without a player map.
            actor_country = self._tag(state.globals.get("player_tag"))
        if not actor_country and str(action.player_id).strip().upper() in {
            "SERVER",
            "AI",
            "AI_SYSTEM",
        }:
            actor_country = requested_country_id
        if not actor_country:
            return False, False
        return self._notify(
            state,
            messages,
            news,
            actor_country,
            subject,
            body,
            now,
            f"political-rejection:{int(state.globals.get('tick', 0))}:{action.player_id}:{action.law_id}",
        )

    def _notify(
        self,
        state: GameState,
        messages: list[dict[str, Any]],
        news: list[dict[str, Any]],
        country_id: str,
        subject: str,
        body: str,
        now: int,
        source_id: str,
    ) -> tuple[bool, bool]:
        message_id = f"{source_id}:message:{country_id}"
        changed_message = message_id not in {
            str(row.get("id") or "") for row in messages
        }
        if changed_message:
            messages.append(
                {
                    "id": message_id,
                    "country_id": country_id,
                    "category": "politics",
                    "subject": subject,
                    "body": body,
                    "is_read": False,
                    "created_at": str(state.time.date_str),
                }
            )
            state.events.append(
                EventMessageCreated(
                    message_id=message_id, country_tag=country_id, category="politics"
                )
            )
        news_id = f"{source_id}:news"
        changed_news = news_id not in {str(row.get("id") or "") for row in news}
        if changed_news:
            news.append(
                {
                    "id": news_id,
                    "headline": subject,
                    "body": body,
                    "category": "politics",
                    "severity": "info",
                    "related_country_id": country_id,
                    "created_at": str(state.time.date_str),
                }
            )
        return changed_message, changed_news

    def _refresh_next_law_deadline(self, state: GameState) -> None:
        transitions = state.tables["law_transitions"]
        scheduled = transitions.filter(pl.col("status") == "scheduled")
        self._next_law_deadline = (
            int(scheduled["effective_at_minute"].min())
            if not scheduled.is_empty()
            else -1
        )
        self._last_transition_revision = state.table_revisions.get("law_transitions", 0)

    @staticmethod
    def _election_revision_key(state: GameState) -> tuple[int, ...]:
        return tuple(
            state.table_revisions.get(name, 0)
            for name in (
                "country_governments",
                "government_form_rules",
                "political_parties",
                "political_elections",
            )
        )

    def _process_election_override_actions(
        self,
        state: GameState,
        actions: list[ActionSetElectionOverride],
        now: int,
    ) -> None:
        table_names = (
            "countries",
            "country_governments",
            "government_form_rules",
            "political_parties",
            "political_elections",
            "political_crises",
            "political_effects",
            "political_history",
            "messages",
            "news_items",
        )
        rows = {name: state.tables[name].to_dicts() for name in table_names}
        country_index = {self._tag(row.get("id")): row for row in rows["countries"]}
        government_index = {
            self._tag(row.get("country_id")): row for row in rows["country_governments"]
        }
        rule_index = {
            self._form_id(row.get("government_form_id")): row
            for row in rows["government_form_rules"]
        }
        parties_by_country: dict[str, list[dict[str, Any]]] = {}
        for party in rows["political_parties"]:
            parties_by_country.setdefault(
                self._tag(party.get("country_id")), []
            ).append(party)

        changed: set[str] = set()
        runtime = DeterministicRuntime(state.determinism)

        for action in actions:
            self._process_single_election_override(
                state=state,
                action=action,
                now=now,
                rows=rows,
                country_index=country_index,
                government_index=government_index,
                rule_index=rule_index,
                parties_by_country=parties_by_country,
                runtime=runtime,
                changed=changed,
            )

        self._store_changed_tables(state, rows, changed)

    def _process_single_election_override(
        self,
        state: GameState,
        action: ActionSetElectionOverride,
        now: int,
        rows: dict[str, list[dict[str, Any]]],
        country_index: dict[str, dict[str, Any]],
        government_index: dict[str, dict[str, Any]],
        rule_index: dict[str, dict[str, Any]],
        parties_by_country: dict[str, list[dict[str, Any]]],
        runtime: DeterministicRuntime,
        changed: set[str],
    ) -> None:
        country_id = self._tag(action.country_tag)
        country = country_index.get(country_id)
        government = government_index.get(country_id)
        form_rule = (
            rule_index.get(self._form_id(government.get("government_form_id")))
            if government is not None
            else None
        )
        scheduled = sorted(
            (
                row
                for row in rows["political_elections"]
                if self._tag(row.get("country_id")) == country_id
                and str(row.get("status") or "") == "scheduled"
            ),
            key=lambda row: (
                int(row.get("scheduled_at_minute") or 0),
                str(row.get("id") or ""),
            ),
        )
        decision, reason = self._validate_election_override_target(
            state=state,
            action=action,
            country_id=country_id,
            country=country,
            government=government,
            form_rule=form_rule,
            scheduled=scheduled,
            now=now,
            history=rows["political_history"],
            crises=rows["political_crises"],
            country_parties=parties_by_country.get(country_id, []),
        )
        if reason or decision is None or country is None or government is None:
            reason = reason or "The election override could not be validated."
            self._record_election_override_result(
                state, action, "rejected", reason, now, country_id
            )
            notified, news_added = self._notify_election_override_actor(
                state,
                rows["messages"],
                rows["news_items"],
                action,
                country_id,
                "Election override rejected",
                reason,
                now,
            )
            if notified:
                changed.add("messages")
            if news_added:
                changed.add("news_items")
            return

        self._apply_election_override_decision(
            state=state,
            action=action,
            now=now,
            country_id=country_id,
            country=country,
            government=government,
            election=scheduled[0] if scheduled else None,
            decision=decision,
            rows=rows,
            country_parties=parties_by_country.get(country_id, []),
            runtime=runtime,
            changed=changed,
        )

    def _validate_election_override_target(
        self,
        state: GameState,
        action: ActionSetElectionOverride,
        country_id: str,
        country: dict[str, Any] | None,
        government: dict[str, Any] | None,
        form_rule: dict[str, Any] | None,
        scheduled: list[dict[str, Any]],
        now: int,
        history: list[dict[str, Any]],
        crises: list[dict[str, Any]],
        country_parties: list[dict[str, Any]],
    ) -> tuple[Any | None, str]:
        if country is None or government is None or form_rule is None:
            return (
                None,
                "The country, government, or scheduled election is unavailable.",
            )
        if not player_controls_country(state, action.player_id, country_id):
            return None, "The actor does not control this country."

        last_override = max(
            (
                int(row.get("game_minute") or 0)
                for row in history
                if self._tag(row.get("country_id")) == country_id
                and str(row.get("event_type") or "") == "election_override_applied"
            ),
            default=None,
        )
        active_crisis = any(
            self._tag(row.get("country_id")) == country_id
            and str(row.get("status") or "").strip().casefold()
            in {"pending", "active", "open"}
            for row in crises
        )
        return validate_election_override(
            override_type=action.override_type,
            duration_days=action.duration_days,
            now_minute=now,
            current_election_minute=(
                scheduled[0].get("scheduled_at_minute")
                if scheduled
                else government.get("next_election_at_minute")
            ),
            form_rule=form_rule,
            government=government,
            treasury=country.get("money_reserves"),
            last_override_at_minute=last_override,
            party_ids=(row.get("party_id") for row in country_parties),
            crisis_active=active_crisis,
        )

    def _apply_election_override_decision(
        self,
        state: GameState,
        action: ActionSetElectionOverride,
        now: int,
        country_id: str,
        country: dict[str, Any],
        government: dict[str, Any],
        election: dict[str, Any] | None,
        decision: Any,
        rows: dict[str, list[dict[str, Any]]],
        country_parties: list[dict[str, Any]],
        runtime: DeterministicRuntime,
        changed: set[str],
    ) -> None:
        previous_date = int(
            (election or {}).get("scheduled_at_minute")
            or government.get("next_election_at_minute")
            or 0
        )
        previous_ruling = self._party_id(government.get("ruling_party_id"))
        override_id = runtime.next_id(
            "political-election-override", int(state.globals.get("tick", 0))
        )
        reason = (
            f"The {decision.override_type} election override was authorized; "
            f"the next legal election is at game minute {decision.next_election_at_minute}."
        )

        country["money_reserves"] = (
            self._finite(country.get("money_reserves")) - decision.cost
        )
        government.update(
            {
                "next_election_at_minute": decision.next_election_at_minute,
                "updated_at_minute": now,
            }
        )
        successor = self._apply_election_override_successor(
            government,
            country_parties,
            decision.successor_party_id,
            previous_ruling,
            now,
        )
        self._upsert_scheduled_election_override(
            rows["political_elections"],
            election,
            country_id,
            government,
            decision,
            override_id,
            reason,
        )
        rows["political_history"].append(
            {
                "id": runtime.next_id(
                    "political-history", int(state.globals.get("tick", 0))
                ),
                "country_id": country_id,
                "event_type": "election_override_applied",
                "source_type": "action",
                "source_id": override_id,
                "game_minute": now,
                "previous_value": str(previous_date),
                "new_value": str(decision.next_election_at_minute),
                "reason": reason,
                "result": "applied",
            }
        )
        for effect_name, value in (
            ("approval_delta", decision.approval_delta),
            ("stability_delta", decision.stability_delta),
        ):
            if value == 0.0:
                continue
            rows["political_effects"].append(
                {
                    "id": f"{override_id}:{effect_name}",
                    "country_id": country_id,
                    "source_type": "election_override",
                    "source_id": override_id,
                    "domain": "override",
                    "effect": effect_name,
                    "value": value,
                    "effective_at_minute": now,
                    "expires_at_minute": 0,
                    "status": "pending",
                    "reason": reason,
                }
            )

        state.events.append(
            EventPoliticalElectionOverrideApplied(
                country_id=country_id,
                override_id=override_id,
                override_type=decision.override_type,
                next_election_at_minute=decision.next_election_at_minute,
                at_minute=now,
                ruling_party_id=successor,
            )
        )
        self._record_election_override_result(
            state, action, "applied", reason, now, country_id, override_id
        )
        notified, news_added = self._notify_election_override_actor(
            state,
            rows["messages"],
            rows["news_items"],
            action,
            country_id,
            "Election override applied",
            reason,
            now,
        )
        changed.update(
            {
                "countries",
                "country_governments",
                "political_parties",
                "political_elections",
                "political_effects",
                "political_history",
            }
        )
        if notified:
            changed.add("messages")
        if news_added:
            changed.add("news_items")

    def _apply_election_override_successor(
        self,
        government: dict[str, Any],
        country_parties: list[dict[str, Any]],
        successor_party_id: str | None,
        previous_ruling: str,
        now: int,
    ) -> str:
        if not successor_party_id:
            return previous_ruling
        successor = self._party_id(successor_party_id)
        government["ruling_party_id"] = successor
        government["succession_party_id"] = successor
        for party in country_parties:
            party_id = self._party_id(party.get("party_id"))
            party["is_ruling"] = party_id == successor
            if party_id == successor:
                party["updated_at_minute"] = now
        return successor

    def _upsert_scheduled_election_override(
        self,
        elections: list[dict[str, Any]],
        election: dict[str, Any] | None,
        country_id: str,
        government: dict[str, Any],
        decision: Any,
        override_id: str,
        reason: str,
    ) -> None:
        if election is None:
            elections.append(
                {
                    "id": (
                        f"election-{country_id.lower()}-"
                        f"{decision.next_election_at_minute:012d}-{override_id}"
                    ),
                    "country_id": country_id,
                    "government_form_id": self._form_id(
                        government.get("government_form_id")
                    ),
                    "scheduled_at_minute": decision.next_election_at_minute,
                    "resolved_at_minute": 0,
                    "eligible_party_ids": [],
                    "coalition_party_ids": [],
                    "support_snapshot_json": "{}",
                    "results_json": "{}",
                    "turnout": 0.0,
                    "winner_party_id": "",
                    "override_type": decision.override_type,
                    "status": "scheduled",
                    "reason": reason,
                }
            )
            return
        election.update(
            {
                "scheduled_at_minute": decision.next_election_at_minute,
                "override_type": decision.override_type,
                "reason": reason,
            }
        )

    def _record_election_override_result(
        self,
        state: GameState,
        action: ActionSetElectionOverride,
        status: str,
        reason: str,
        now: int,
        country_id: str,
        override_id: str = "",
    ) -> None:
        runtime = DeterministicRuntime(state.determinism)
        state.journal.append_command_result(
            {
                "result_id": runtime.next_id(
                    "political-command", int(state.globals.get("tick", 0))
                ),
                "action_type": type(action).__name__,
                "player_id": str(action.player_id),
                "status": status,
                "reason": reason,
                "game_minute": now,
                "country_id": country_id,
                "override_type": str(action.override_type),
                "duration_days": action.duration_days,
                "override_id": override_id,
                "decision_reason": str(getattr(action, "decision_reason", "") or ""),
            }
        )

    def _notify_election_override_actor(
        self,
        state: GameState,
        messages: list[dict[str, Any]],
        news: list[dict[str, Any]],
        action: ActionSetElectionOverride,
        requested_country_id: str,
        subject: str,
        body: str,
        now: int,
    ) -> tuple[bool, bool]:
        mapping = state.globals.get("player_country_map", {})
        actor_country = (
            self._tag(mapping.get(str(action.player_id)))
            if isinstance(mapping, dict)
            else ""
        )
        if not actor_country and str(action.player_id).strip().upper() in {
            "SERVER",
            "AI",
            "AI_SYSTEM",
        }:
            actor_country = requested_country_id
        if not actor_country:
            return False, False
        source_id = (
            f"election-override:{int(state.globals.get('tick', 0))}:"
            f"{action.player_id}:{requested_country_id}:{action.override_type}"
        )
        return self._notify(
            state,
            messages,
            news,
            actor_country,
            subject,
            body,
            now,
            source_id,
        )

    def _ensure_scheduled_elections(self, state: GameState, now: int) -> None:
        election_rows = state.tables["political_elections"].to_dicts()
        governments = state.tables["country_governments"].to_dicts()
        rules = {
            self._form_id(row.get("government_form_id")): row
            for row in state.tables["government_form_rules"].to_dicts()
        }
        scheduled_by_country: dict[str, list[dict[str, Any]]] = {}
        for row in election_rows:
            if str(row.get("status") or "") == "scheduled":
                scheduled_by_country.setdefault(
                    self._tag(row.get("country_id")), []
                ).append(row)

        changed = False
        for government in sorted(
            governments, key=lambda row: self._tag(row.get("country_id"))
        ):
            changed |= self._reconcile_country_scheduled_elections(
                government, rules, scheduled_by_country, election_rows, now
            )

        if changed:
            self._store_rows(state, "political_elections", election_rows)

    def _reconcile_country_scheduled_elections(
        self,
        government: dict[str, Any],
        rules: dict[str, dict[str, Any]],
        scheduled_by_country: dict[str, list[dict[str, Any]]],
        election_rows: list[dict[str, Any]],
        now: int,
    ) -> bool:
        country_id = self._tag(government.get("country_id"))
        if not country_id:
            return False
        form_id = self._form_id(government.get("government_form_id"))
        rule = rules.get(form_id, {})
        scheduled_at = max(0, int(government.get("next_election_at_minute") or 0))
        electoral = bool(government.get("election_eligible")) and bool(
            rule.get("election_eligible", False)
        )
        existing = sorted(
            scheduled_by_country.get(country_id, []),
            key=lambda row: (
                int(row.get("scheduled_at_minute") or 0),
                str(row.get("id") or ""),
            ),
        )
        if not electoral or scheduled_at <= 0:
            for row in existing:
                row["status"] = "cancelled"
                row["resolved_at_minute"] = now
                row["reason"] = "The current government has no scheduled election."
            return bool(existing)

        matching = [
            row
            for row in existing
            if int(row.get("scheduled_at_minute") or 0) == scheduled_at
        ]
        keep = matching[0] if matching else None
        changed = False
        for row in existing:
            if row is keep:
                if self._form_id(row.get("government_form_id")) != form_id:
                    row["government_form_id"] = form_id
                    changed = True
                continue
            row["status"] = "superseded"
            row["resolved_at_minute"] = now
            row["reason"] = "The canonical government election date changed."
            changed = True
        if keep is None:
            election_rows.append(
                {
                    "id": f"election-{country_id.lower()}-{scheduled_at:012d}",
                    "country_id": country_id,
                    "government_form_id": form_id,
                    "scheduled_at_minute": scheduled_at,
                    "resolved_at_minute": 0,
                    "eligible_party_ids": [],
                    "coalition_party_ids": [],
                    "support_snapshot_json": "{}",
                    "results_json": "{}",
                    "turnout": 0.0,
                    "winner_party_id": "",
                    "override_type": "",
                    "status": "scheduled",
                    "reason": "Election is scheduled by the current government rules.",
                }
            )
            changed = True
        return changed

    def _resolve_due_elections(self, state: GameState, now: int) -> None:
        election_rows = state.tables["political_elections"].to_dicts()
        due = sorted(
            (
                row
                for row in election_rows
                if str(row.get("status") or "") == "scheduled"
                and int(row.get("scheduled_at_minute") or 0) <= now
            ),
            key=lambda row: (
                int(row.get("scheduled_at_minute") or 0),
                self._tag(row.get("country_id")),
                str(row.get("id") or ""),
            ),
        )
        if not due:
            return

        rows = {
            "political_elections": election_rows,
            "countries": state.tables["countries"].to_dicts(),
            "country_governments": state.tables["country_governments"].to_dicts(),
            "political_parties": state.tables["political_parties"].to_dicts(),
            "government_form_rules": state.tables["government_form_rules"].to_dicts(),
            "political_history": state.tables["political_history"].to_dicts(),
            "messages": state.tables["messages"].to_dicts(),
            "news_items": state.tables["news_items"].to_dicts(),
        }
        country_index = {self._tag(row.get("id")): row for row in rows["countries"]}
        government_index = {
            self._tag(row.get("country_id")): row for row in rows["country_governments"]
        }
        rule_index = {
            self._form_id(row.get("government_form_id")): row
            for row in rows["government_form_rules"]
        }
        party_index: dict[str, list[dict[str, Any]]] = {}
        for party in rows["political_parties"]:
            party_index.setdefault(self._tag(party.get("country_id")), []).append(party)
        election_index = {str(row.get("id") or ""): row for row in election_rows}
        runtime = DeterministicRuntime(state.determinism)
        changed: set[str] = {"political_elections"}

        for election in due:
            self._resolve_single_due_election(
                state=state,
                election=election,
                now=now,
                rows=rows,
                country_index=country_index,
                government_index=government_index,
                rule_index=rule_index,
                party_index=party_index,
                election_index=election_index,
                runtime=runtime,
                changed=changed,
            )

        self._store_changed_tables(state, rows, changed)

    def _resolve_single_due_election(
        self,
        state: GameState,
        election: dict[str, Any],
        now: int,
        rows: dict[str, list[dict[str, Any]]],
        country_index: dict[str, dict[str, Any]],
        government_index: dict[str, dict[str, Any]],
        rule_index: dict[str, dict[str, Any]],
        party_index: dict[str, list[dict[str, Any]]],
        election_index: dict[str, dict[str, Any]],
        runtime: DeterministicRuntime,
        changed: set[str],
    ) -> None:
        country_id = self._tag(election.get("country_id"))
        election_id = str(election.get("id") or "")
        government = government_index.get(country_id)
        country = country_index.get(country_id)
        form_id = (
            self._form_id(government.get("government_form_id")) if government else ""
        )
        rule = rule_index.get(form_id, {})
        election_row = election_index[election_id]
        if (
            government is None
            or country is None
            or not bool(government.get("election_eligible"))
            or not bool(rule.get("election_eligible", False))
        ):
            election_row["status"] = "cancelled"
            election_row["resolved_at_minute"] = now
            election_row["reason"] = (
                "The government is no longer eligible to hold this election."
            )
            return

        country_parties = party_index.get(country_id, [])
        outcome = resolve_election(
            country_parties,
            ruling_party_id=government.get("ruling_party_id"),
            succession_party_id=government.get("succession_party_id"),
            approval=country.get("gvt_approval"),
            stability=country.get("gvt_stability"),
            form_rule=rule,
        )
        winner = outcome.winner_party_id
        election_row.update(
            {
                "government_form_id": form_id,
                "resolved_at_minute": now,
                "eligible_party_ids": list(outcome.eligible_party_ids),
                "coalition_party_ids": list(outcome.coalition_party_ids),
                "support_snapshot_json": outcome.support_snapshot_json,
                "results_json": outcome.results_json,
                "turnout": outcome.turnout,
                "winner_party_id": winner,
                "status": "resolved",
                "reason": "Election results were resolved from the captured eligible-party support snapshot.",
            }
        )
        interval = (
            max(
                0,
                int(
                    rule.get("election_interval_minutes")
                    or DEFAULT_ELECTION_INTERVAL_MINUTES
                ),
            )
            or DEFAULT_ELECTION_INTERVAL_MINUTES
        )
        previous_ruling = str(government.get("ruling_party_id") or "")
        government.update(
            {
                "ruling_party_id": winner,
                "succession_party_id": winner,
                "last_election_id": election_id,
                "next_election_at_minute": now + interval,
                "updated_at_minute": now,
            }
        )
        changed.add("country_governments")
        if self._update_ruling_party_rows(
            rows["political_parties"], country_parties, country_id, winner, now
        ):
            changed.add("political_parties")

        rows["political_history"].append(
            {
                "id": runtime.next_id(
                    "political-history", int(state.globals.get("tick", 0))
                ),
                "country_id": country_id,
                "event_type": "election_resolved",
                "source_type": "election",
                "source_id": election_id,
                "game_minute": now,
                "previous_value": previous_ruling,
                "new_value": winner,
                "reason": election_row["reason"],
                "result": "resolved",
            }
        )
        changed.add("political_history")
        state.events.append(
            EventPoliticalElectionResolved(
                country_id=country_id,
                election_id=election_id,
                winner_party_id=winner,
                turnout=outcome.turnout,
                at_minute=now,
                coalition_party_ids=outcome.coalition_party_ids,
            )
        )
        coalition_text = (
            f" The governing coalition is {', '.join(outcome.coalition_party_ids)}."
            if len(outcome.coalition_party_ids) > 1
            else ""
        )
        notified, news_added = self._notify(
            state,
            rows["messages"],
            rows["news_items"],
            country_id,
            "Election results",
            f"{winner} won the election with turnout of {outcome.turnout:.1%}.{coalition_text} The next election is scheduled at game minute {now + interval}.",
            now,
            election_id + ":resolved",
        )
        if notified:
            changed.add("messages")
        if news_added:
            changed.add("news_items")

    def _update_ruling_party_rows(
        self,
        parties: list[dict[str, Any]],
        country_parties: list[dict[str, Any]],
        country_id: str,
        winner: str,
        now: int,
    ) -> bool:
        changed_parties = False
        for party in country_parties:
            party_id = self._party_id(party.get("party_id"))
            is_ruling = party_id == winner
            if bool(party.get("is_ruling")) != is_ruling:
                party["is_ruling"] = is_ruling
                party["updated_at_minute"] = now
                changed_parties = True
        if not any(
            self._party_id(row.get("party_id")) == winner for row in country_parties
        ):
            parties.append(
                {
                    "country_id": country_id,
                    "party_id": winner,
                    "display_name": "Incumbent",
                    "support_share": 1.0,
                    "organization": 0.5,
                    "policy_positions_json": "{}",
                    "eligible": True,
                    "is_ruling": True,
                    "updated_at_minute": now,
                }
            )
            changed_parties = True
        return changed_parties

    def _refresh_next_election_deadline(self, state: GameState) -> None:
        elections = state.tables["political_elections"]
        scheduled = elections.filter(pl.col("status") == "scheduled")
        self._next_election_deadline = (
            int(scheduled["scheduled_at_minute"].min())
            if not scheduled.is_empty()
            else -1
        )
        self._last_election_revisions = self._election_revision_key(state)

    @classmethod
    def _store_changed_tables(
        cls,
        state: GameState,
        rows: dict[str, list[dict[str, Any]]],
        changed: set[str],
    ) -> None:
        for table_name, table_rows in rows.items():
            if table_name in changed:
                cls._store_rows(state, table_name, table_rows)

    @staticmethod
    def _store_rows(
        state: GameState, table_name: str, rows: list[dict[str, Any]]
    ) -> None:
        current = state.tables[table_name]
        updated = (
            pl.DataFrame(rows, schema=current.schema, strict=False)
            if rows
            else current.clear()
        )
        if not updated.equals(current):
            state.update_table(table_name, updated)

    @staticmethod
    def _update_if_changed(
        state: GameState, table_name: str, updated: pl.DataFrame
    ) -> None:
        current = state.tables.get(table_name)
        if current is None or not current.equals(updated):
            state.update_table(table_name, updated)

    @staticmethod
    def _decode_effects(value: Any) -> list[dict[str, Any]]:
        if isinstance(value, list):
            parsed = value
        else:
            try:
                parsed = json.loads(str(value or "[]"))
            except (TypeError, ValueError, json.JSONDecodeError):
                return []
        return (
            [item for item in parsed if isinstance(item, dict)]
            if isinstance(parsed, list)
            else []
        )

    @staticmethod
    def _json(value: Any) -> str:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )

    @staticmethod
    def _finite(value: Any, default: float = 0.0) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return default
        return number if math.isfinite(number) else default

    @staticmethod
    def _tag(value: Any) -> str:
        return str(value or "").strip().upper()

    @staticmethod
    def _law_id(value: Any) -> str:
        return str(value or "").strip().lower()

    @staticmethod
    def _form_id(value: Any) -> str:
        return " ".join(str(value or "").strip().lower().split())

    @staticmethod
    def _party_id(value: Any) -> str:
        return str(value or "").strip().lower()
