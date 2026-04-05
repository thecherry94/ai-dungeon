"""Event engine with pacing controller and cascade system."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import TYPE_CHECKING

from schemas import ActiveCascade, Event, EventConsequence, GameState

if TYPE_CHECKING:
    from engine import GameEngine

BASE_EVENT_CHANCE = 0.30
TENSION_FORCE_THRESHOLD = 0.2
TENSION_SUPPRESS_THRESHOLD = 0.8
TENSION_DECAY_RATE = 0.05
MAX_RECENT_TYPES = 10
STREAK_LIMIT = 3  # max same-type events before forced variety


class PacingController:
    """Tracks narrative tension to prevent boring or overwhelming stretches."""

    def __init__(self, initial_tension: float = 0.5) -> None:
        self.tension = initial_tension
        self.recent_event_tags: list[str] = []

    def update(self, severity: int) -> None:
        """Increase tension proportional to event severity (1-5)."""
        bump = severity * 0.08
        self.tension = min(1.0, self.tension + bump)

    def decay(self) -> None:
        """Reduce tension on uneventful turns."""
        self.tension = max(0.0, self.tension - TENSION_DECAY_RATE)

    def should_force_event(self) -> bool:
        return self.tension < TENSION_FORCE_THRESHOLD

    def should_suppress_event(self) -> bool:
        return self.tension > TENSION_SUPPRESS_THRESHOLD

    def record_event_tags(self, tags: list[str]) -> None:
        self.recent_event_tags.extend(tags)
        if len(self.recent_event_tags) > MAX_RECENT_TYPES:
            self.recent_event_tags = self.recent_event_tags[-MAX_RECENT_TYPES:]

    def is_streak(self, tags: list[str]) -> bool:
        """Check if any tag in the event would create a streak."""
        for tag in tags:
            count = self.recent_event_tags[-STREAK_LIMIT:].count(tag)
            if count >= STREAK_LIMIT - 1:
                return True
        return False


class EventEngine:
    """Selects and fires events from pre-generated pools based on game context."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.event_pool: list[Event] = []
        self.pacing = PacingController()

    def load_events(self, data_dir: str | Path) -> None:
        """Load all event JSON files from a directory."""
        data_dir = Path(data_dir)
        if not data_dir.exists():
            return
        for path in data_dir.glob("*.json"):
            data = json.loads(path.read_text())
            if isinstance(data, list):
                for entry in data:
                    self.event_pool.append(Event.model_validate(entry))
            else:
                self.event_pool.append(Event.model_validate(data))

    def tick(self, engine: GameEngine) -> Event | None:
        """Main event loop tick. Called once per turn by the engine."""
        assert engine.state
        state = engine.state

        # Process cascades — check if any are ready to fire
        cascade_event = self._process_cascades(state)
        if cascade_event:
            self._fire_event(cascade_event, engine)
            return cascade_event

        # Should we even try to fire an event?
        if self.pacing.should_suppress_event():
            self.pacing.decay()
            return None

        # Roll for event
        chance = BASE_EVENT_CHANCE
        if self.pacing.should_force_event():
            chance = 1.0  # guaranteed event when tension is too low

        # Modify chance by game state
        if state.player.hp < state.player.max_hp * 0.3:
            chance *= 0.5  # mercy: fewer events when dying
        if "cursed" in state.player.flags:
            chance *= 1.5

        if self.rng.random() > chance:
            self.pacing.decay()
            return None

        # Filter eligible events
        eligible = self._filter_eligible(state)
        if not eligible:
            self.pacing.decay()
            return None

        # Weighted selection
        event = self._weighted_select(eligible, state)
        self._fire_event(event, engine)
        return event

    def _filter_eligible(self, state: GameState) -> list[Event]:
        """Filter events by location tags, prerequisites, and cooldowns."""
        room = state.rooms.get(state.player.position)
        room_tags = set(room.tags) if room else set()
        eligible: list[Event] = []

        for event in self.event_pool:
            # Check cooldown
            if event.id in state.event_cooldowns:
                continue

            # Check tag overlap (event must share at least one tag with room)
            if event.tags and not set(event.tags) & room_tags:
                continue

            # Check prerequisites
            prereqs = event.prerequisites
            if prereqs.required_flags and not all(f in state.player.flags for f in prereqs.required_flags):
                continue
            if prereqs.forbidden_flags and any(f in state.player.flags for f in prereqs.forbidden_flags):
                continue

            # Avoid streaks
            if self.pacing.is_streak(event.tags):
                continue

            eligible.append(event)

        return eligible

    def _weighted_select(self, events: list[Event], state: GameState) -> Event:
        """Weighted random selection with dynamic adjustments."""
        weights: list[float] = []
        for event in events:
            w = event.weight

            # Mercy weighting: reduce severity when HP is low
            if state.player.hp < state.player.max_hp * 0.3:
                if event.severity >= 4:
                    w *= 0.3
                elif event.severity >= 3:
                    w *= 0.6

            # Escalation: boost when tension is too low
            if self.pacing.tension < 0.3:
                if event.severity >= 3:
                    w *= 2.0

            # Check for cascade boosts
            for cascade in state.active_cascades:
                if cascade.event_id == event.id:
                    w *= cascade.weight_boost

            weights.append(max(w, 0.01))

        # Weighted random choice
        total = sum(weights)
        r = self.rng.random() * total
        cumulative = 0.0
        for event, w in zip(events, weights):
            cumulative += w
            if r <= cumulative:
                return event
        return events[-1]  # fallback

    def _fire_event(self, event: Event, engine: GameEngine) -> None:
        """Apply event consequences and update pacing."""
        assert engine.state
        state = engine.state

        # Apply consequences
        cons = event.consequences
        if cons.hp_delta:
            if cons.hp_delta < 0:
                engine.apply_damage("player", abs(cons.hp_delta))
            else:
                engine.heal("player", cons.hp_delta)

        if cons.add_item:
            state.player.inventory.append(cons.add_item)

        if cons.remove_item and cons.remove_item in state.player.inventory:
            state.player.inventory.remove(cons.remove_item)

        if cons.set_flag:
            state.player.flags.add(cons.set_flag)

        if cons.clear_flag and cons.clear_flag in state.player.flags:
            state.player.flags.discard(cons.clear_flag)

        # Set cooldown
        if event.cooldown > 0:
            state.event_cooldowns[event.id] = event.cooldown

        # Inject cascades
        for cascade in event.inject_events:
            state.active_cascades.append(ActiveCascade(
                event_id=cascade.event_id,
                turns_remaining=cascade.delay_turns,
                weight_boost=cascade.weight_boost,
            ))

        # Update pacing
        self.pacing.update(event.severity)
        self.pacing.record_event_tags(event.tags)

    def _process_cascades(self, state: GameState) -> Event | None:
        """Tick down cascade timers and fire any that are ready."""
        remaining: list[ActiveCascade] = []
        fired_event: Event | None = None

        for cascade in state.active_cascades:
            cascade.turns_remaining -= 1
            if cascade.turns_remaining <= 0 and fired_event is None:
                # Find the event in the pool
                event = next((e for e in self.event_pool if e.id == cascade.event_id), None)
                if event:
                    fired_event = event
                # Don't keep this cascade
            else:
                remaining.append(cascade)

        state.active_cascades = remaining
        return fired_event
