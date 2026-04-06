"""Main Textual application — bridges UI to game engine with LLM narration."""

from __future__ import annotations

import json
import time
from pathlib import Path

from textual.app import App
from textual.widgets import Static

from combat import CombatManager
from engine import GameEngine
from events import EventEngine
from narrator import Narrator
from schemas import (
    Action, ActionType, CombatAction, ItemType, NarratorConfig, Stats,
)
from seeder import Seeder
from ui.screens import (
    CharacterCreationScreen, DialogueScreen, GameOverScreen, GameScreen,
    InventoryScreen, LoadingScreen, SaveLoadScreen, SettingsScreen,
    TitleScreen, _load_settings,
)
from ui.widgets import ActionPanel, NarrativeLog, PerfMonitor, StatsBar
from wiki import WikiStore
from world import WorldManager

DATA_DIR = Path(__file__).parent.parent / "data"
BASE_DIR = Path(__file__).parent.parent
SAVES_DIR = BASE_DIR / "saves"


class GameApp(App):
    CSS_PATH = "styles.tcss"
    TITLE = "Catacombs"

    def __init__(self) -> None:
        super().__init__()
        self.engine: GameEngine | None = None
        self.combat_mgr = CombatManager()
        self.event_engine: EventEngine | None = None
        self.narrator: Narrator | None = None
        self.seeder: Seeder | None = None
        self.wiki: WikiStore | None = None
        self.current_actions: list[Action] = []
        self._pending_name: str = ""
        self._pending_stats: Stats | None = None

    def on_mount(self) -> None:
        self.push_screen(TitleScreen())

    # ------------------------------------------------------------------
    # Game lifecycle
    # ------------------------------------------------------------------

    def start_game(self, name: str, stats: Stats) -> None:
        """Called from CharacterCreationScreen when player hits Start."""
        self._pending_name = name
        self._pending_stats = stats

        # Show loading screen
        self.pop_screen()  # remove creation screen
        loading = LoadingScreen()
        self.push_screen(loading)

        # Run dungeon generation in a worker thread
        self.run_worker(self._generate_world, thread=True)

    def _init_runtime_services(self) -> None:
        """Initialize narrator, seeder, event_engine, and wiki from current engine.

        Precondition: self.engine exists (state may or may not be loaded).
        Called by both _generate_world (new game) and _load_from_slot (load).
        Note: WikiStore is created EMPTY here; it must be populated from
        engine.state.world_facts via `_post_world_setup` after new_game/load
        actually fills the state.
        """
        assert self.engine
        config = _load_settings()
        self.narrator = Narrator(config, self.engine.rng, BASE_DIR)
        self.narrator.on_llm_call = self._on_llm_call
        self.seeder = Seeder(self.narrator)
        self.event_engine = EventEngine(self.engine.rng)
        self.wiki = WikiStore()  # empty until _post_world_setup populates it

    def _post_world_setup(self) -> None:
        """Run after `engine.state` is populated (new game OR load).

        Currently rebuilds the in-memory wiki index from `state.world_facts`.
        Future runtime fact additions (e.g., Phase B authoring) should also
        re-call this hook so the index stays in sync.

        Both `_finish_world_gen` and `_load_from_slot` call this — they're
        the only two paths that populate `engine.state`.
        """
        if self.engine and self.engine.state and self.wiki:
            self.wiki.load(self.engine.state.world_facts)

    def _generate_world(self) -> None:
        """Worker: generate dungeon via LLM, then switch to game screen."""
        seed = int(time.time())
        self.engine = GameEngine(seed=seed)
        self._init_runtime_services()
        assert self.narrator
        config = self.narrator.config

        if not self.narrator.available:
            self.call_from_thread(self._loading_status, f"{config.backend} not available — using test dungeon...", 0.3)
            self._fallback_static_world()
            self.call_from_thread(self._loading_status, "Done!", 1.0)
            import time as t; t.sleep(0.5)
            self.call_from_thread(self._finish_world_gen)
            return

        # Phase A: Generate skeleton
        self.call_from_thread(self._loading_status, f"Connecting to {config.backend} ({config.model})...", 0.05)
        self.call_from_thread(self._loading_status, "Asking the LLM to design a dungeon layout...", 0.1)
        try:
            skeleton = self.seeder.generate_skeleton(
                room_count=14,
                on_status=lambda msg: self.call_from_thread(self._loading_status, msg, 0.2),
            )
        except Exception as e:
            self.call_from_thread(self._loading_status, f"LLM generation failed: {e}", 0.3)
            self.call_from_thread(self._loading_status, "Falling back to test dungeon...", 0.4)
            self._fallback_static_world()
            self.call_from_thread(self._loading_status, "Done!", 1.0)
            import time as t; t.sleep(0.5)
            self.call_from_thread(self._finish_world_gen)
            return

        self.call_from_thread(self._loading_status, f"LLM generated {len(skeleton.rooms)} rooms!", 0.4)

        # Log each room name
        for i, room_skel in enumerate(skeleton.rooms):
            tags = ", ".join(room_skel.tags[:3])
            self.call_from_thread(
                self._loading_status,
                f"  Room {i+1}: {room_skel.name} [{tags}]",
                0.4 + (0.3 * (i + 1) / len(skeleton.rooms)),
            )

        # Convert skeleton to rooms
        rooms = self.seeder.skeleton_to_rooms(skeleton)
        start_room = skeleton.start_room_id

        self.call_from_thread(self._loading_status, f"Start room: {skeleton.rooms[0].name}", 0.75)
        self.call_from_thread(self._loading_status, "Building room connections...", 0.8)

        # Create a basic starting weapon
        from schemas import Item, WeaponStats, DamageType
        rusty_dagger = Item(
            id="rusty_dagger",
            name="Rusty Dagger",
            tags=["weapon", "starter"],
            item_type=ItemType.WEAPON,
            weight=1.0,
            weapon_stats=WeaponStats(
                damage_dice="1d4",
                damage_type=DamageType.PIERCING,
            ),
            description_prompt="A pitted dagger with a leather-wrapped hilt.",
        )
        items = {"rusty_dagger": rusty_dagger}
        npcs: dict = {}

        # Init game state
        assert self._pending_stats
        self.engine.new_game(
            player_name=self._pending_name,
            stats=self._pending_stats,
            rooms=rooms,
            items=items,
            npcs=npcs,
            start_room=start_room,
            starting_items=["rusty_dagger"],
        )
        assert self.engine.state
        self.engine.state.player.equipped_weapon = "rusty_dagger"

        # Detail the starting room immediately
        self.call_from_thread(self._loading_status, "Asking LLM to detail the entrance room...", 0.85)
        try:
            self._detail_current_room()
            self.call_from_thread(self._loading_status, "Entrance room populated with items, NPCs, and events.", 0.95)
        except Exception as e:
            self.call_from_thread(self._loading_status, f"Room detail failed: {e} (will use basic description)", 0.95)

        self.call_from_thread(self._loading_status, "The dungeon awaits. Enter if you dare.", 1.0)
        import time as t; t.sleep(0.8)
        self.call_from_thread(self._finish_world_gen)

    def _fallback_static_world(self) -> None:
        """Load the hand-authored test dungeon as fallback."""
        wm = WorldManager()
        wm.load_rooms(DATA_DIR / "rooms")
        wm.load_items(DATA_DIR / "items")
        wm.load_npcs(DATA_DIR / "npcs")
        wm.load_world_facts(DATA_DIR / "wiki")  # NEW: hand-authored seed wiki

        assert self.engine and self._pending_stats
        self.engine.new_game(
            player_name=self._pending_name,
            stats=self._pending_stats,
            rooms=wm.rooms,
            items=wm.items,
            npcs=wm.npcs,
            start_room="entrance_hall",
            starting_items=["rusty_dagger"],
            world_facts=wm.world_facts,
        )
        self.engine.state.player.equipped_weapon = "rusty_dagger"

        # event_engine already created by _init_runtime_services()
        assert self.event_engine
        self.event_engine.load_events(DATA_DIR / "events")

    def _loading_status(self, text: str, progress: float) -> None:
        """Update the loading screen (must be called from main thread)."""
        try:
            screen = self.screen
            if isinstance(screen, LoadingScreen):
                screen.update_status(text, progress)
        except Exception:
            pass

    def _finish_world_gen(self) -> None:
        """Switch from loading screen to game screen."""
        self._post_world_setup()  # populate wiki from engine.state.world_facts
        self.pop_screen()  # remove loading screen
        game_screen = GameScreen()
        self.push_screen(game_screen)

    # ------------------------------------------------------------------
    # Save / Load
    # ------------------------------------------------------------------

    def _open_save_screen(self) -> None:
        """Called by GameScreen when player presses `s`."""
        self.push_screen(SaveLoadScreen(mode="save"))

    def _save_to_slot(self, slot: int) -> None:
        """Save current game state to slot_{slot}.json. Raises on failure."""
        assert self.engine and self.engine.state, "No game in progress"
        assert 1 <= slot <= 3, f"Invalid slot: {slot}"
        path = SAVES_DIR / f"slot_{slot}.json"
        self.engine.save(path)

    def _load_from_slot(self, slot: int) -> None:
        """Load a saved game and push GameScreen.

        Called from SaveLoadScreen (already dismissed by the time this runs).
        """
        path = SAVES_DIR / f"slot_{slot}.json"
        try:
            self.engine = GameEngine(seed=0)  # seed overwritten by load()
            self.engine.load(path)
        except FileNotFoundError:
            self.notify(f"Slot {slot} is empty.", severity="error")
            self.engine = None
            return
        except Exception as e:
            self.notify(f"Load failed: {e}", severity="error")
            self.engine = None
            return
        self._init_runtime_services()
        self._post_world_setup()  # populate wiki from loaded state.world_facts
        self.push_screen(GameScreen())

    # ------------------------------------------------------------------
    # Room detailing (on-the-fly)
    # ------------------------------------------------------------------

    def _detail_current_room(self) -> None:
        """Detail the current room if not already detailed."""
        assert self.engine and self.engine.state and self.seeder
        room_id = self.engine.state.player.position
        room, new_items, new_npcs, new_events = self.seeder.detail_room(
            room_id, self.engine.state
        )
        # Merge new content into game state
        self.engine.state.items.update(new_items)
        self.engine.state.npcs.update(new_npcs)
        if new_events and self.event_engine:
            self.event_engine.event_pool.extend(new_events)

    # ------------------------------------------------------------------
    # Game screen ready
    # ------------------------------------------------------------------

    def on_game_screen_ready(self) -> None:
        """Called by GameScreen.on_mount when the screen is fully mounted."""
        assert self.engine and self.engine.state
        log = self.screen.query_one("#narrative-log", NarrativeLog)
        room = self.engine.state.rooms.get(self.engine.state.player.position)

        log.narrate_system("═" * 50)
        log.narrate_system(f"  Welcome, {self.engine.state.player.name}.")
        log.narrate_system(f"  Seed: {self.engine.seed}")
        if self.narrator and self.narrator.available:
            log.narrate_system(f"  Narrator: {self.narrator.config.model}")
        else:
            log.narrate_system("  Narrator: offline (static text)")
        log.narrate_system("═" * 50)
        log.narrate("")

        if room:
            self._narrate_room_entry(log, room, first_visit=True)

        self._refresh_ui()

    # ------------------------------------------------------------------
    # Narration helpers
    # ------------------------------------------------------------------

    def _narrate_room_entry(self, log: NarrativeLog, room, first_visit: bool) -> None:
        assert self.engine and self.engine.state

        # Get room content names for context
        item_names = [
            self.engine.state.items[iid].name
            for iid in room.items_on_ground
            if iid in self.engine.state.items
        ]
        npc_names = [
            self.engine.state.npcs[nid].name
            for nid in room.npcs
            if nid in self.engine.state.npcs
        ]
        exit_dirs = [e.direction for e in room.exits if not e.hidden]

        if first_visit:
            # First visit — call LLM and cache the result
            if self.narrator and self.narrator.available:
                narration = self.narrator.narrate_room(
                    room_name=room.name,
                    description=room.description_prompt,
                    tags=room.tags,
                    first_visit=True,
                    items=item_names,
                    npcs=npc_names,
                    exits=exit_dirs,
                    player=self.engine.state.player,
                    game_state=self.engine.state,
                )
                room.cached_narration = narration
                log.narrate(narration)
            else:
                log.narrate(f"You enter the {room.name}.")
                log.narrate(room.description_prompt)
        elif room.cached_narration:
            # Revisit with cache — skip LLM entirely
            log.narrate(f"You return to the {room.name}.")
        else:
            # Revisit without cache (old save or edge case) — call LLM once, cache it
            if self.narrator and self.narrator.available:
                narration = self.narrator.narrate_room(
                    room_name=room.name,
                    description=room.description_prompt,
                    tags=room.tags,
                    first_visit=False,
                    items=item_names,
                    npcs=npc_names,
                    exits=exit_dirs,
                    player=self.engine.state.player,
                    game_state=self.engine.state,
                )
                room.cached_narration = narration
                log.narrate(narration)
            else:
                log.narrate(f"You return to the {room.name}.")

        log.narrate("")

        # Show items and NPCs
        for item_id in room.items_on_ground:
            item = self.engine.state.items.get(item_id)
            if item:
                log.narrate_loot(f"You see: {item.name}")

        for npc_id in room.npcs:
            npc = self.engine.state.npcs.get(npc_id)
            if npc and npc.hp > 0:
                if npc.hostile:
                    log.narrate_combat(f"A hostile {npc.name} lurks here!")
                else:
                    log.narrate(f"{npc.name} is here.")
        log.narrate("")

    def _narrate_combat_result(self, log: NarrativeLog, result) -> None:
        """Display combat results. Uses mechanical messages — fast and clear."""
        if result.attack_result:
            log.narrate_combat(result.message)
        elif result.fled:
            log.narrate_success(result.message)
        else:
            log.narrate(result.message)

    # ------------------------------------------------------------------
    # Input handling
    # ------------------------------------------------------------------

    def handle_player_input(self, value: str) -> None:
        assert self.engine and self.engine.state

        if self.engine.state.game_over:
            return

        log = self.screen.query_one("#narrative-log", NarrativeLog)

        # Try to parse as action number
        try:
            choice = int(value)
            if 1 <= choice <= len(self.current_actions):
                action = self.current_actions[choice - 1]
                self._execute_action(action)
                return
            else:
                log.narrate_failure(f"Invalid choice. Enter 1-{len(self.current_actions)}.")
                return
        except ValueError:
            pass

        # Free text — DM responds, may trigger secret discovery
        log.narrate(f'> "{value}"')
        if self.narrator and self.narrator.available:
            room = self.engine.state.rooms.get(self.engine.state.player.position)
            npcs = [
                self.engine.state.npcs[nid].name
                for nid in (room.npcs if room else [])
                if nid in self.engine.state.npcs
            ]
            response, secret_id = self.narrator.narrate_free_text(
                player_text=value,
                room_name=room.name if room else "unknown",
                npcs_present=npcs,
                secrets=room.secrets if room else None,
                player=self.engine.state.player,
                game_state=self.engine.state,
            )
            if response:
                log.narrate_system(response)

            # Handle secret discovery
            if secret_id:
                discovery = self.engine.discover_secret(secret_id)
                if discovery.get("found"):
                    log.narrate_event(f"Discovery: {discovery.get('narration', '')}")
                    if discovery.get("healed"):
                        log.narrate_success(f"Recovered {discovery['healed']} HP.")
                        self.notify(f"Secret found — +{discovery['healed']} HP", severity="information")
                    elif discovery.get("item_id"):
                        item = self.engine.state.items.get(discovery["item_id"])
                        log.narrate_loot(f"Found: {item.name if item else discovery['item_id']}")
                        self.notify(f"Secret found — {item.name if item else 'item'}", severity="information")
                    elif discovery.get("lore"):
                        self.notify("Ancient lore discovered", severity="information")
                    elif discovery.get("flag"):
                        self.notify(f"Discovered: {discovery['flag']}", severity="information")
                    elif discovery.get("revealed_exit"):
                        log.narrate_success(f"A hidden path {discovery['revealed_exit']} is revealed.")
                        self.notify("Hidden passage found", severity="information")
                    else:
                        self.notify("You discovered something.", severity="information")
                    self._refresh_ui()
                elif discovery.get("stat_failed"):
                    log.narrate_system(
                        f"  You sense there's something here, but can't quite reach it. "
                        f"({discovery['stat'].upper()} check failed)"
                    )
        log.narrate("")
        self._refresh_ui()

    def _execute_action(self, action: Action) -> None:
        assert self.engine and self.engine.state
        log = self.screen.query_one("#narrative-log", NarrativeLog)

        if action.action_type == ActionType.INVENTORY:
            self._show_inventory()
            return

        if action.action_type == ActionType.COMBAT_ACTION and self.engine.state.combat:
            self._execute_combat_action(action)
            return

        # Process regular action
        result = self.engine.process_action(action)

        # NPC dialogue mode: open the modal and skip the rest of the
        # post-action machinery (no event tick, no auto-combat scan).
        # The TALK action already advanced the turn in process_action;
        # subsequent questions inside the modal cost zero turns.
        if result.success and result.details and result.details.get("dialogue_mode"):
            log.narrate_success(result.message)
            log.narrate("")
            self._open_dialogue_modal(result.details["npc_id"])
            return

        if result.success:
            log.narrate_success(result.message)
            # Toast for key actions
            if action.action_type == ActionType.PICKUP:
                self.notify(f"Picked up: {result.details.get('item', '?')}", severity="information")
            elif action.action_type == ActionType.EQUIP:
                self.notify(f"Equipped: {result.details.get('slot', 'item')}", severity="information")
        else:
            log.narrate_failure(result.message)
        log.narrate("")

        # Room entry
        if action.action_type == ActionType.MOVE and result.success:
            # Detail the new room on-the-fly if needed
            if self.seeder:
                try:
                    log.loading = True
                    self._detail_current_room()
                except Exception:
                    pass
                finally:
                    log.loading = False

            room = self.engine.state.rooms.get(self.engine.state.player.position)
            if room:
                first_visit = result.details.get("first_visit", False)
                self._narrate_room_entry(log, room, first_visit)

        # Auto-initiate combat with hostile NPCs
        if not self.engine.state.combat:
            room = self.engine.state.rooms.get(self.engine.state.player.position)
            if room:
                hostile_ids = [
                    npc_id for npc_id in room.npcs
                    if npc_id in self.engine.state.npcs
                    and self.engine.state.npcs[npc_id].hostile
                    and self.engine.state.npcs[npc_id].hp > 0
                ]
                if hostile_ids:
                    self._start_combat(hostile_ids)

        # Run event engine
        if self.event_engine and not self.engine.state.combat:
            event = self.event_engine.tick(self.engine)
            if event:
                # LLM narration for events
                consequences_str = []
                if event.consequences.hp_delta:
                    consequences_str.append(f"HP change: {event.consequences.hp_delta}")
                if event.consequences.set_flag:
                    consequences_str.append(f"Status: {event.consequences.set_flag}")
                if event.consequences.add_item:
                    consequences_str.append(f"Found item")

                if self.narrator and self.narrator.available:
                    narration = self.narrator.narrate_event(
                        event_title=event.title,
                        description=event.description_prompt,
                        severity=event.severity,
                        consequences=", ".join(consequences_str) or "atmospheric",
                        room_name=self.engine.state.rooms.get(
                            self.engine.state.player.position, None
                        ).name if self.engine.state.player.position in self.engine.state.rooms else "unknown",
                        player=self.engine.state.player,
                        game_state=self.engine.state,
                    )
                    log.narrate_event(narration)
                else:
                    log.narrate_event(f"{event.title}: {event.description_prompt}")
                    if event.consequences.hp_delta and event.consequences.hp_delta < 0:
                        log.narrate_combat(f"You take {abs(event.consequences.hp_delta)} damage!")
                    elif event.consequences.hp_delta and event.consequences.hp_delta > 0:
                        log.narrate_success(f"You recover {event.consequences.hp_delta} HP.")
                    if event.consequences.set_flag:
                        log.narrate_system(f"[Status: {event.consequences.set_flag}]")

                # Toast for events
                if event.consequences.hp_delta and event.consequences.hp_delta < 0:
                    self.notify(f"{event.title}: -{abs(event.consequences.hp_delta)} HP", severity="warning")
                if event.consequences.set_flag:
                    self.notify(f"Status: {event.consequences.set_flag}", severity="warning")

                log.narrate("")

        # Check game over
        if self.engine.state.game_over:
            cause = "Your wounds proved fatal."
            death_narration = ""
            if self.narrator and self.narrator.available:
                room = self.engine.state.rooms.get(self.engine.state.player.position)
                death_narration = self.narrator.narrate_death(
                    cause=cause,
                    room_name=room.name if room else "the depths",
                    turns=self.engine.state.turn_number,
                    player_name=self.engine.state.player.name,
                    player=self.engine.state.player,
                    game_state=self.engine.state,
                )
            if death_narration:
                log.narrate("")
                log.narrate(death_narration)

            self.push_screen(GameOverScreen(
                turns=self.engine.state.turn_number,
                cause=death_narration or cause,
            ))
            return

        # DM interjection — higher chance when room has undiscovered secrets
        room = self.engine.state.rooms.get(self.engine.state.player.position)
        has_secrets = room and any(not s.discovered for s in room.secrets)
        interjection_chance = 0.4 if has_secrets else 0.2

        if (
            self.narrator and self.narrator.available
            and self.engine.rng.random() < interjection_chance
            and not self.engine.state.combat
        ):
            # Gather secret hints for rooms with undiscovered secrets
            secret_hints = None
            if room and has_secrets:
                secret_hints = [s.hint for s in room.secrets if not s.discovered]

            interjection = self.narrator.narrate_interjection(
                room_name=room.name if room else "unknown",
                recent_action=result.message,
                secret_hints=secret_hints,
                player=self.engine.state.player,
                game_state=self.engine.state,
            )
            if interjection:
                log.narrate_system(f"  {interjection}")
                log.narrate("")

        self._refresh_ui()

    # ------------------------------------------------------------------
    # Combat
    # ------------------------------------------------------------------

    def _start_combat(self, enemy_ids: list[str]) -> None:
        assert self.engine and self.engine.state
        log = self.screen.query_one("#narrative-log", NarrativeLog)

        combat = self.combat_mgr.initiate_combat(self.engine, enemy_ids)

        enemy_names = [c.name for c in combat.combatants if not c.is_player]
        log.narrate_combat(f"Combat begins! Facing: {', '.join(enemy_names)}")
        self.notify(f"Combat! {', '.join(enemy_names)}", severity="error")

        log.narrate_system("Initiative order:")
        for c in combat.combatants:
            marker = "►" if c.is_player else " "
            log.narrate_system(f"  {marker} {c.name} (initiative: {c.initiative_roll})")
        log.narrate("")

        self._refresh_ui()

    def _execute_combat_action(self, action: Action) -> None:
        assert self.engine and self.engine.state and self.engine.state.combat
        log = self.screen.query_one("#narrative-log", NarrativeLog)

        combat_action = action.combat_action or CombatAction.ATTACK
        results = self.combat_mgr.process_round(
            self.engine,
            combat_action,
            target_id=action.target,
            item_id=action.target if combat_action == CombatAction.USE_ITEM else None,
        )

        round_messages = []
        for result in results:
            self._narrate_combat_result(log, result)
            round_messages.append(result.message)

        # DM combat flavor — one atmospheric line after the mechanical results
        if self.narrator and self.narrator.available and round_messages:
            flavor = self.narrator.narrate_combat_round(
                round_summary=round_messages,
                round_number=self.engine.state.combat.round_number if self.engine.state.combat else 1,
                player=self.engine.state.player,
                game_state=self.engine.state,
            )
            if flavor:
                log.narrate_system(f"  {flavor}")

        outcome = self.combat_mgr.check_combat_end(self.engine)
        if outcome:
            if outcome.victory:
                log.narrate("")
                log.narrate_success("Victory!")
                self.notify("Victory!", severity="information")
                if outcome.loot:
                    for item_id in outcome.loot:
                        item = self.engine.state.items.get(item_id)
                        log.narrate_loot(f"Looted: {item.name if item else item_id}")
                        if item:
                            self.notify(f"Looted: {item.name}", severity="information")
                room = self.engine.state.rooms.get(self.engine.state.player.position)
                if room:
                    room.npcs = [
                        npc_id for npc_id in room.npcs
                        if npc_id in self.engine.state.npcs and self.engine.state.npcs[npc_id].hp > 0
                    ]
            elif outcome.defeat:
                cause = "Killed in combat."
                death_narration = ""
                if self.narrator and self.narrator.available:
                    room = self.engine.state.rooms.get(self.engine.state.player.position)
                    death_narration = self.narrator.narrate_death(
                        cause=cause,
                        room_name=room.name if room else "the depths",
                        turns=self.engine.state.turn_number,
                        player_name=self.engine.state.player.name,
                        player=self.engine.state.player,
                        game_state=self.engine.state,
                    )
                if death_narration:
                    log.narrate("")
                    log.narrate(death_narration)
                else:
                    log.narrate_combat("You have been slain...")

                self.push_screen(GameOverScreen(
                    turns=self.engine.state.turn_number,
                    cause=death_narration or cause,
                ))
                return
            elif outcome.fled:
                log.narrate_success("You escaped the fight!")

        log.narrate("")
        self._refresh_ui()

    # ------------------------------------------------------------------
    # Inventory
    # ------------------------------------------------------------------

    def _show_inventory(self) -> None:
        assert self.engine and self.engine.state
        player = self.engine.state.player
        items_data: list[dict] = []
        for item_id in player.inventory:
            item = self.engine.state.items.get(item_id)
            if item:
                status = ""
                if item_id == player.equipped_weapon:
                    status = "equipped (weapon)"
                elif item_id == player.equipped_armor:
                    status = "equipped (armor)"
                items_data.append({
                    "item_id": item_id,
                    "name": item.name,
                    "type": item.item_type.value,
                    "weight": item.weight,
                    "status": status,
                })
        self.push_screen(InventoryScreen(items_data))

    # ------------------------------------------------------------------
    # NPC dialogue
    # ------------------------------------------------------------------

    def _open_dialogue_modal(self, npc_id: str) -> None:
        """Push the DialogueScreen for the given NPC.

        Looks up disposition_word via a zero-candidate query so the modal
        header has the right tone label. The modal owns its own input and
        runs LLM calls in worker threads via `handle_dialogue_question`.
        """
        assert self.engine and self.engine.state
        npc = self.engine.state.npcs.get(npc_id)
        if not npc:
            self.notify(f"NPC {npc_id} not found.", severity="error")
            return
        info = self.engine.query_npc_dialogue(npc_id, [])
        disposition_word = info.get("disposition_word", "neutral")
        self.push_screen(DialogueScreen(
            npc_id=npc_id,
            npc_name=npc.name,
            disposition_word=disposition_word,
        ))

    def handle_dialogue_question(self, npc_id: str, question: str) -> str:
        """Synchronous orchestrator for one dialogue turn.

        Called from `DialogueScreen._fetch_response_sync` (worker thread).
        Performs:
            1. WikiStore search → top-K candidate facts
            2. engine.query_npc_dialogue → filter by NPC knowledge
            3. narrator.respond_as_npc → LLM call (with persona override)
            4. engine.mark_facts_told → record what the NPC revealed
        Returns the NPC's response string.

        Errors are returned as in-character text rather than raised, so the
        modal never crashes mid-conversation.
        """
        if not (self.engine and self.engine.state and self.wiki and self.narrator):
            return "(The world is silent. Something is missing.)"

        candidates = self.wiki.search(question, k=8)
        info = self.engine.query_npc_dialogue(npc_id, candidates)
        if "error" in info:
            return info["error"]

        response, used_ids = self.narrator.respond_as_npc(
            npc=info["npc"],
            player_text=question,
            candidate_facts=info["filtered_facts"],
            told_summary=info["told_summary"],
            disposition_word=info["disposition_word"],
        )
        if used_ids:
            self.engine.mark_facts_told(npc_id, used_ids)
        return response

    # ------------------------------------------------------------------
    # Performance monitoring
    # ------------------------------------------------------------------

    def _on_llm_call(self, duration_ms: float) -> None:
        """Callback from narrator when an LLM call completes."""
        try:
            perf = self.screen.query_one("#perf-monitor", PerfMonitor)
            perf.record_llm_call(duration_ms)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # UI refresh
    # ------------------------------------------------------------------

    def _refresh_ui(self) -> None:
        assert self.engine and self.engine.state

        stats_bar = self.screen.query_one("#stats-bar", StatsBar)
        stats_bar.render_player(self.engine.state)

        self.current_actions = self.engine.get_available_actions()
        action_panel = self.screen.query_one("#action-panel", ActionPanel)

        if self.engine.state.combat and self.engine.state.combat.is_active:
            enemies_info = []
            for c in self.engine.state.combat.combatants:
                if not c.is_player and c.id in self.engine.state.npcs:
                    npc = self.engine.state.npcs[c.id]
                    enemies_info.append(f"{npc.name} HP:{npc.hp}/{npc.max_hp}")
            action_panel.render_combat_status(self.current_actions, " | ".join(enemies_info))
        else:
            action_panel.render_actions(self.current_actions)

        # Refresh perf monitor if visible
        try:
            perf = self.screen.query_one("#perf-monitor", PerfMonitor)
            if perf.display:
                perf.refresh_stats()
        except Exception:
            pass
