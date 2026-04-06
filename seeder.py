"""World generation — builds dungeons from LLM output at game start and on-the-fly."""

from __future__ import annotations

import logging
import re
from typing import Callable, Optional

from narrator import Narrator
from schemas import (
    DamageType, DungeonSkeleton, Event, EventConsequence, EventPrerequisites,
    Exit, GameState, GeneratedEvent, GeneratedItem, GeneratedNPC,
    GeneratedSecret, Item, ItemType, LootEntry, NPC, Room, RoomDetail,
    RoomSecret, RoomSkeleton, Stats, WeaponStats, ArmorStats, ConsumableEffect,
)
from world_validator import (
    ConnectivityError, deduplicate_exits, repair_bidirectional, validate_skeleton,
)

logger = logging.getLogger(__name__)

MAX_VALIDATION_ATTEMPTS = 2


def _slugify(name: str) -> str:
    """Convert a name to a snake_case ID."""
    s = re.sub(r"[^a-z0-9\s]", "", name.lower())
    return re.sub(r"\s+", "_", s.strip())


def _parse_damage_type(s: str | None) -> DamageType:
    if not s:
        return DamageType.SLASHING
    s = s.lower().strip()
    for dt in DamageType:
        if dt.value == s:
            return dt
    return DamageType.SLASHING


class Seeder:
    """Generates dungeon content using the Narrator's LLM backend."""

    def __init__(self, narrator: Narrator) -> None:
        self.narrator = narrator
        self.skeletons: dict[str, RoomSkeleton] = {}
        self.detailed_rooms: set[str] = set()
        self._item_counter = 0
        self._npc_counter = 0
        # Maps room_id -> number of connections the LLM ORIGINALLY produced,
        # before deduplication and bidirectional repair. Used by
        # skeleton_to_rooms to pick lock/hide targets from the LLM's intended
        # last/first exit, not from a freshly injected reverse edge.
        self._original_connection_counts: dict[str, int] = {}

    # ------------------------------------------------------------------
    # Phase A: Skeleton generation (at game start)
    # ------------------------------------------------------------------

    def generate_skeleton(
        self,
        room_count: int = 14,
        theme: str = "dark fantasy dungeon",
        on_status: Optional[Callable[[str], None]] = None,
    ) -> DungeonSkeleton:
        """Generate the dungeon room graph. Validates connectivity and retries on failure.

        On failure after `MAX_VALIDATION_ATTEMPTS` retries, raises RuntimeError.
        The caller (`ui/app.py:_generate_world`) catches this and falls back to
        the hand-authored test dungeon, so the user always gets a playable game.

        `on_status` is an optional callback to update the loading screen during
        retries — if omitted, retries are silent (logged only).
        """
        last_error: Optional[ConnectivityError] = None
        for attempt in range(MAX_VALIDATION_ATTEMPTS):
            feedback = ""
            if attempt > 0:
                feedback = (
                    "\n\nIMPORTANT: Your previous attempt produced a broken graph. "
                    "Every connection from A to B MUST have a matching reverse "
                    "connection from B to A in the opposite direction. "
                    "Re-check every room before responding."
                )
                if on_status:
                    on_status(
                        f"Skeleton failed validation, retrying "
                        f"({attempt + 1}/{MAX_VALIDATION_ATTEMPTS})..."
                    )

            skeleton = self.narrator.generate_dungeon_skeleton(
                room_count, theme, feedback=feedback
            )

            # Snapshot original connection counts BEFORE any mutation so
            # skeleton_to_rooms picks lock/hide targets from the LLM's original
            # list, not from the post-repair list (which would shift indices).
            self._original_connection_counts = {
                r.id: len(r.connections) for r in skeleton.rooms
            }

            removed = deduplicate_exits(skeleton)
            if removed:
                logger.info(f"Dropped {removed} duplicate-direction exits")
            repairs = repair_bidirectional(skeleton)
            if repairs:
                logger.info(f"Auto-repaired {repairs} missing reverse edges")

            try:
                validate_skeleton(skeleton)
            except ConnectivityError as e:
                logger.warning(
                    f"Skeleton attempt {attempt + 1}/{MAX_VALIDATION_ATTEMPTS} "
                    f"failed validation: {e}"
                )
                last_error = e
                continue

            # Success — store for Phase B
            for room in skeleton.rooms:
                self.skeletons[room.id] = room
            return skeleton

        raise RuntimeError(
            f"Skeleton failed connectivity validation after "
            f"{MAX_VALIDATION_ATTEMPTS} attempts: {last_error}"
        )

    def skeleton_to_rooms(self, skeleton: DungeonSkeleton) -> dict[str, Room]:
        """Convert a DungeonSkeleton into Room objects for the engine.

        Lock/hide selection uses the LLM's ORIGINAL connection count
        (snapshotted by `generate_skeleton` before repair) so that injected
        reverse edges don't shift which exit ends up locked or hidden.
        Falls back to the current length if no snapshot exists (e.g., when
        called outside the seeder's normal flow).
        """
        rooms: dict[str, Room] = {}
        for rs in skeleton.rooms:
            original_count = self._original_connection_counts.get(
                rs.id, len(rs.connections)
            )
            original_last_idx = max(0, original_count - 1)

            exits = []
            for i, conn in enumerate(rs.connections):
                exits.append(Exit(
                    direction=conn.direction,
                    target_room_id=conn.target_room_id,
                    locked=rs.has_locked_door and i == 0,
                    hidden=rs.has_hidden_passage and i == original_last_idx,
                ))
            rooms[rs.id] = Room(
                id=rs.id,
                name=rs.name,
                tags=rs.tags,
                exits=exits,
                event_pool_tags=rs.tags,
                description_prompt=f"A room called {rs.name}. ({', '.join(rs.tags)})",
            )
        return rooms

    # ------------------------------------------------------------------
    # Phase B: On-the-fly room detailing
    # ------------------------------------------------------------------

    def detail_room(
        self,
        room_id: str,
        game_state: GameState,
    ) -> tuple[Room, dict[str, Item], dict[str, NPC], list[Event]]:
        """Flesh out a room with LLM-generated content. Called on first visit."""
        if room_id in self.detailed_rooms:
            # Already detailed
            room = game_state.rooms[room_id]
            return room, {}, {}, []

        skeleton = self.skeletons.get(room_id)
        if not skeleton:
            room = game_state.rooms[room_id]
            return room, {}, {}, []

        self.detailed_rooms.add(room_id)
        room = game_state.rooms[room_id]

        try:
            detail = self.narrator.generate_room_detail(skeleton, game_state)
        except Exception as e:
            logger.warning(f"Failed to generate room detail for {room_id}: {e}")
            return room, {}, {}, []

        # Apply description
        room.description_prompt = detail.description

        # Convert generated items
        new_items: dict[str, Item] = {}
        for gen_item in detail.items:
            item = self._convert_item(gen_item, room_id)
            new_items[item.id] = item
            room.items_on_ground.append(item.id)

        # Convert generated NPC
        new_npcs: dict[str, NPC] = {}
        if detail.npc:
            npc = self._convert_npc(detail.npc, room_id)
            new_npcs[npc.id] = npc
            room.npcs.append(npc.id)

        # Convert generated events
        new_events: list[Event] = []
        for gen_event in detail.events:
            event = self._convert_event(gen_event, room_id, room.tags)
            new_events.append(event)

        # Generate event pool if none came with the detail
        if not new_events:
            try:
                gen_events = self.narrator.generate_event_pool(
                    room.name, room.tags, count=3
                )
                for ge in gen_events:
                    new_events.append(self._convert_event(ge, room_id, room.tags))
            except Exception as e:
                logger.warning(f"Failed to generate events for {room_id}: {e}")

        # Convert generated secrets
        for gen_secret in detail.secrets:
            secret = self._convert_secret(gen_secret, room_id, new_items)
            room.secrets.append(secret)

        return room, new_items, new_npcs, new_events

    # ------------------------------------------------------------------
    # Conversion helpers
    # ------------------------------------------------------------------

    def _convert_item(self, gen: GeneratedItem, room_id: str) -> Item:
        self._item_counter += 1
        item_id = f"{_slugify(gen.name)}_{self._item_counter}"

        item_type_map = {
            "weapon": ItemType.WEAPON,
            "armor": ItemType.ARMOR,
            "consumable": ItemType.CONSUMABLE,
            "key": ItemType.KEY,
            "misc": ItemType.MISC,
        }
        item_type = item_type_map.get(gen.item_type.lower(), ItemType.MISC)

        weapon_stats = None
        armor_stats = None
        consumable_effect = None

        if item_type == ItemType.WEAPON and gen.damage_dice:
            weapon_stats = WeaponStats(
                damage_dice=gen.damage_dice,
                damage_type=_parse_damage_type(gen.damage_type),
            )

        if item_type == ItemType.ARMOR and gen.ac_bonus:
            armor_stats = ArmorStats(ac_bonus=gen.ac_bonus)

        if item_type == ItemType.CONSUMABLE and gen.hp_delta:
            consumable_effect = ConsumableEffect(hp_delta=gen.hp_delta)

        return Item(
            id=item_id,
            name=gen.name,
            tags=[room_id],
            item_type=item_type,
            weight=1.0 if item_type != ItemType.KEY else 0.1,
            weapon_stats=weapon_stats,
            armor_stats=armor_stats,
            consumable_effect=consumable_effect,
            description_prompt=gen.description,
        )

    def _convert_npc(self, gen: GeneratedNPC, room_id: str) -> NPC:
        self._npc_counter += 1
        npc_id = f"{_slugify(gen.name)}_{self._npc_counter}"

        # Create weapon item if NPC has one
        equipped_weapon = None
        if gen.weapon_name and gen.weapon_damage:
            self._item_counter += 1
            weapon_id = f"{_slugify(gen.weapon_name)}_{self._item_counter}"
            equipped_weapon = weapon_id

        # Build loot table
        loot_table: list[LootEntry] = []
        if gen.loot_item:
            loot_table.append(LootEntry(
                item_id=gen.loot_item,
                drop_chance=gen.loot_chance,
            ))

        return NPC(
            id=npc_id,
            name=gen.name,
            tags=[room_id],
            hostile=gen.hostile,
            stats=Stats(
                strength=max(3, min(18, gen.strength)),
                dexterity=max(3, min(18, gen.dexterity)),
                constitution=max(3, min(18, gen.constitution)),
                intelligence=max(3, min(18, gen.intelligence)),
                wisdom=max(3, min(18, gen.wisdom)),
                charisma=max(3, min(18, gen.charisma)),
            ),
            hp=gen.hp,
            max_hp=gen.hp,
            ac=gen.ac,
            equipped_weapon=equipped_weapon,
            description_prompt=gen.description,
        )

    def _convert_event(
        self, gen: GeneratedEvent, room_id: str, room_tags: list[str]
    ) -> Event:
        event_id = f"{_slugify(gen.title)}_{room_id}"
        tags = gen.tags if gen.tags else list(room_tags)

        return Event(
            id=event_id,
            title=gen.title,
            description_prompt=gen.description,
            tags=tags,
            severity=max(1, min(5, gen.severity)),
            prerequisites=EventPrerequisites(),
            consequences=EventConsequence(
                hp_delta=gen.hp_delta,
                set_flag=gen.set_flag,
                clear_flag=gen.clear_flag,
                add_item=gen.add_item,
            ),
            weight=max(0.1, min(3.0, gen.weight)),
            cooldown=max(3, min(15, gen.cooldown)),
        )

    # Common LLM stat name variations → canonical stat names
    _STAT_ALIASES: dict[str, str] = {
        "str": "strength", "dex": "dexterity", "con": "constitution",
        "int": "intelligence", "wis": "wisdom", "cha": "charisma",
        "perception": "wisdom", "insight": "wisdom",
        "athletics": "strength", "acrobatics": "dexterity",
        "stealth": "dexterity", "arcana": "intelligence",
        "investigation": "intelligence", "nature": "intelligence",
        "religion": "intelligence", "persuasion": "charisma",
        "deception": "charisma", "intimidation": "charisma",
        "medicine": "wisdom", "survival": "wisdom",
    }

    def _resolve_stat_check(self, raw: str | None) -> str | None:
        """Resolve a stat name from LLM output to a valid canonical stat."""
        if not raw:
            return None
        normalized = raw.lower().strip()
        if normalized in Stats.VALID_STATS:
            return normalized
        mapped = self._STAT_ALIASES.get(normalized)
        if mapped:
            return mapped
        logger.warning(f"Invalid stat check '{raw}', disabling stat gate")
        return None

    def _convert_secret(
        self, gen: GeneratedSecret, room_id: str, available_items: dict[str, Item]
    ) -> RoomSecret:
        secret_id = f"{_slugify(gen.trigger_concept[:30])}_{room_id}"

        # For item rewards, create a real Item object
        reward_item_id = None
        if gen.reward_type == "item" and gen.reward_description:
            self._item_counter += 1
            item_id = f"secret_{_slugify(gen.reward_description)}_{self._item_counter}"
            reward_item_id = item_id

            # Determine item type from name heuristics
            name_lower = gen.reward_description.lower()
            if "key" in name_lower:
                item_type = ItemType.KEY
            elif any(w in name_lower for w in ("potion", "salve", "elixir", "balm", "herb")):
                item_type = ItemType.CONSUMABLE
            else:
                item_type = ItemType.MISC

            item = Item(
                id=item_id,
                name=gen.reward_description,
                tags=[room_id, "secret"],
                item_type=item_type,
                weight=0.5 if item_type == ItemType.KEY else 1.0,
                description_prompt=f"Discovered hidden in {room_id}.",
            )
            # Add to available_items so it flows into GameState.items
            available_items[item_id] = item

        # Resolve reveal_exit direction
        reward_exit_dir = None
        if gen.reward_type == "reveal_exit":
            reward_exit_dir = gen.reward_exit_direction or gen.reward_description

        # Validate stat check
        stat_check = self._resolve_stat_check(gen.stat_check)

        return RoomSecret(
            id=secret_id,
            trigger_concept=gen.trigger_concept,
            hint=gen.hint,
            discovery_narration=gen.discovery_narration,
            reward_type=gen.reward_type,
            reward_item_id=reward_item_id,
            reward_flag=gen.reward_description if gen.reward_type == "flag" else None,
            reward_hp=gen.reward_hp if gen.reward_type == "heal" else 0,
            reward_exit_direction=reward_exit_dir,
            stat_check=stat_check,
            stat_dc=max(5, min(20, gen.stat_dc)),
        )
