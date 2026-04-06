"""All Pydantic data models for the game engine. Single source of truth."""

from __future__ import annotations

from enum import Enum
from typing import ClassVar, Optional

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Stats & Status Effects
# ---------------------------------------------------------------------------

class Stats(BaseModel):
    """Classic 6 ability scores, range 3-18."""
    VALID_STATS: ClassVar[set[str]] = {
        "strength", "dexterity", "constitution",
        "intelligence", "wisdom", "charisma",
    }

    strength: int = Field(ge=3, le=18)
    dexterity: int = Field(ge=3, le=18)
    constitution: int = Field(ge=3, le=18)
    intelligence: int = Field(ge=3, le=18)
    wisdom: int = Field(ge=3, le=18)
    charisma: int = Field(ge=3, le=18)

    def modifier(self, stat: str) -> int:
        """D&D-style modifier: (value - 10) // 2."""
        return (getattr(self, stat) - 10) // 2


class StatusEffect(BaseModel):
    id: str
    name: str
    stat_modifiers: dict[str, int] = Field(default_factory=dict)  # e.g. {"strength": -2}
    hp_per_turn: int = 0  # negative = damage, positive = regen
    duration_turns: int = 1
    source: str = ""


# ---------------------------------------------------------------------------
# Items
# ---------------------------------------------------------------------------

class DamageType(str, Enum):
    SLASHING = "slashing"
    PIERCING = "piercing"
    BLUDGEONING = "bludgeoning"
    FIRE = "fire"
    COLD = "cold"
    POISON = "poison"


class WeaponStats(BaseModel):
    damage_dice: str = "1d4"  # e.g. "2d6"
    damage_bonus: int = 0
    attack_bonus: int = 0
    damage_type: DamageType = DamageType.SLASHING
    two_handed: bool = False


class ArmorStats(BaseModel):
    ac_bonus: int = 0
    stealth_disadvantage: bool = False


class ConsumableEffect(BaseModel):
    hp_delta: int = 0
    cure_status: Optional[str] = None
    apply_status: Optional[StatusEffect] = None
    stat_buff: Optional[StatusEffect] = None  # temporary stat mod


class ItemType(str, Enum):
    WEAPON = "weapon"
    ARMOR = "armor"
    CONSUMABLE = "consumable"
    KEY = "key"
    MISC = "misc"


class Item(BaseModel):
    id: str
    name: str
    tags: list[str] = Field(default_factory=list)
    item_type: ItemType
    weight: float = 1.0
    weapon_stats: Optional[WeaponStats] = None
    armor_stats: Optional[ArmorStats] = None
    consumable_effect: Optional[ConsumableEffect] = None
    description_prompt: str = ""


# ---------------------------------------------------------------------------
# NPCs
# ---------------------------------------------------------------------------

class LootEntry(BaseModel):
    item_id: str
    drop_chance: float = Field(ge=0.0, le=1.0)  # 0.0 - 1.0


class WorldFact(BaseModel):
    """A canonical world-knowledge fact NPCs can reveal in dialogue.

    Lives on GameState.world_facts. Indexed by wiki.WikiStore (SQLite FTS5)
    for keyword retrieval. Filtered per-NPC by audience_tags ∩ knowledge_tags
    (with explicit known_fact_ids overrides) and disposition tier.
    """
    id: str
    subject: str                                              # primary thing this is about, e.g. "deepwarden"
    category: str                                             # free-text: "location" | "history" | "rumor" | "person" | "item_lore" | "faction"
    text: str                                                 # the fact, 1-3 sentences
    aliases: list[str] = Field(default_factory=list)          # alternate names/spellings the player might use
    audience_tags: list[str] = Field(default_factory=list)    # who plausibly knows this; intersected with NPC.knowledge_tags
    importance: int = 3                                       # 1-5; ≤3 = common-tier, 4-5 = closely-held, gated by disposition
    discovered: bool = False                                  # global "any NPC has revealed" flag — reserved for future event gating, unused in v1


class NPC(BaseModel):
    id: str
    name: str
    tags: list[str] = Field(default_factory=list)
    hostile: bool = False
    dialogue_pool_id: Optional[str] = None
    voice: str = ""                                                 # NEW: 1-line voice/personality grounding for narrator.respond_as_npc; falls back to description_prompt
    knowledge_tags: list[str] = Field(default_factory=list)         # NEW: intersected with WorldFact.audience_tags to decide what this NPC plausibly knows
    known_fact_ids: list[str] = Field(default_factory=list)         # NEW: explicit override; always known regardless of audience tags
    told_player: set[str] = Field(default_factory=set)              # NEW: per-NPC bounded set of fact IDs already revealed; passed-as-intersection-only into prompts
    disposition: int = 0                                            # NEW: -100..+100; v1 fixed at NPC creation; gates importance tier
    stats: Stats = Field(default_factory=lambda: Stats(
        strength=10, dexterity=10, constitution=10,
        intelligence=10, wisdom=10, charisma=10,
    ))
    hp: int = 10
    max_hp: int = 10
    ac: int = 10
    equipped_weapon: Optional[str] = None  # item ID
    loot_table: list[LootEntry] = Field(default_factory=list)
    abilities: list[str] = Field(default_factory=list)
    description_prompt: str = ""


# ---------------------------------------------------------------------------
# World / Rooms
# ---------------------------------------------------------------------------

class Exit(BaseModel):
    direction: str
    target_room_id: str
    locked: bool = False
    key_item_id: Optional[str] = None
    hidden: bool = False


class RoomSecret(BaseModel):
    """A hidden discoverable in a room, found through free text interaction."""
    id: str
    trigger_concept: str  # what the player needs to do/investigate
    hint: str  # DM drops this in interjections
    discovery_narration: str  # shown when discovered
    reward_type: str = "lore"  # "item", "flag", "heal", "reveal_exit", "lore"
    reward_item_id: Optional[str] = None
    reward_flag: Optional[str] = None
    reward_hp: int = 0
    reward_exit_direction: Optional[str] = None
    discovered: bool = False
    stat_check: Optional[str] = None  # e.g. "wisdom", "intelligence"
    stat_dc: int = 10


class Room(BaseModel):
    id: str
    name: str
    tags: list[str] = Field(default_factory=list)
    exits: list[Exit] = Field(default_factory=list)
    event_pool_tags: list[str] = Field(default_factory=list)
    npcs: list[str] = Field(default_factory=list)
    items_on_ground: list[str] = Field(default_factory=list)
    secrets: list[RoomSecret] = Field(default_factory=list)
    visited: bool = False
    description_prompt: str = ""
    cached_narration: Optional[str] = None


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

class EventConsequence(BaseModel):
    hp_delta: int = 0
    add_item: Optional[str] = None  # item ID
    remove_item: Optional[str] = None  # item ID
    set_flag: Optional[str] = None
    clear_flag: Optional[str] = None


class EventPrerequisites(BaseModel):
    required_flags: list[str] = Field(default_factory=list)
    forbidden_flags: list[str] = Field(default_factory=list)


class CascadeEntry(BaseModel):
    event_id: str
    delay_turns: int = 1
    weight_boost: float = 1.0


class Event(BaseModel):
    id: str
    title: str
    description_prompt: str = ""
    tags: list[str] = Field(default_factory=list)
    severity: int = Field(ge=1, le=5, default=1)
    prerequisites: EventPrerequisites = Field(default_factory=EventPrerequisites)
    consequences: EventConsequence = Field(default_factory=EventConsequence)
    inject_events: list[CascadeEntry] = Field(default_factory=list)
    weight: float = 1.0
    cooldown: int = 0  # turns before it can fire again


# ---------------------------------------------------------------------------
# Combat
# ---------------------------------------------------------------------------

class CombatAction(str, Enum):
    ATTACK = "attack"
    DEFEND = "defend"
    USE_ITEM = "use_item"
    ABILITY = "ability"
    FLEE = "flee"


class Combatant(BaseModel):
    id: str  # player ID or NPC ID
    name: str
    is_player: bool = False
    initiative_roll: int = 0
    is_defending: bool = False
    temp_ac_bonus: int = 0


class CombatState(BaseModel):
    combatants: list[Combatant] = Field(default_factory=list)
    current_turn_index: int = 0
    round_number: int = 1
    is_active: bool = True

    @property
    def current_combatant(self) -> Combatant:
        return self.combatants[self.current_turn_index]

    def advance_turn(self) -> None:
        self.current_turn_index = (self.current_turn_index + 1) % len(self.combatants)
        if self.current_turn_index == 0:
            self.round_number += 1
            # Reset defending status at start of each combatant's turn
            for c in self.combatants:
                c.is_defending = False
                c.temp_ac_bonus = 0


# ---------------------------------------------------------------------------
# Player
# ---------------------------------------------------------------------------

class PlayerState(BaseModel):
    name: str
    stats: Stats
    hp: int
    max_hp: int
    ac: int = 10  # base AC, recalculated with armor
    inventory: list[str] = Field(default_factory=list)  # item IDs
    equipped_weapon: Optional[str] = None  # item ID
    equipped_armor: Optional[str] = None  # item ID
    active_effects: list[StatusEffect] = Field(default_factory=list)
    position: str = ""  # current room ID
    flags: set[str] = Field(default_factory=set)


# ---------------------------------------------------------------------------
# Action / Result types (engine I/O)
# ---------------------------------------------------------------------------

class ActionType(str, Enum):
    MOVE = "move"
    PICKUP = "pickup"
    DROP = "drop"
    EQUIP = "equip"
    UNEQUIP = "unequip"
    USE_ITEM = "use_item"
    SEARCH = "search"
    REST = "rest"
    TALK = "talk"
    INVENTORY = "inventory"
    COMBAT_ACTION = "combat_action"
    FREE_TEXT = "free_text"


class Action(BaseModel):
    """A mechanical action the player can take."""
    action_type: ActionType
    label: str  # display text for the UI
    target: Optional[str] = None  # item_id, npc_id, direction, etc.
    combat_action: Optional[CombatAction] = None


class ActionResult(BaseModel):
    """What happened after processing an action. Fed to LLM for narration."""
    action: Action
    success: bool = True
    message: str = ""  # mechanical summary (e.g. "Dealt 8 damage to Wolf")
    details: dict = Field(default_factory=dict)  # arbitrary data for narration context
    events_triggered: list[str] = Field(default_factory=list)  # event IDs


# ---------------------------------------------------------------------------
# Cascade tracking (runtime)
# ---------------------------------------------------------------------------

class ActiveCascade(BaseModel):
    event_id: str
    turns_remaining: int
    weight_boost: float = 1.0


# ---------------------------------------------------------------------------
# Game State (top-level)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Generation schemas (for LLM seeding)
# ---------------------------------------------------------------------------

class RoomConnection(BaseModel):
    direction: str
    target_room_id: str


class RoomSkeleton(BaseModel):
    id: str
    name: str
    tags: list[str] = Field(default_factory=list)
    connections: list[RoomConnection] = Field(default_factory=list)
    has_npc: bool = False
    has_items: bool = False
    has_locked_door: bool = False
    has_hidden_passage: bool = False


class DungeonSkeleton(BaseModel):
    rooms: list[RoomSkeleton]
    start_room_id: str
    theme: str = "dark fantasy dungeon"


class GeneratedItem(BaseModel):
    """Simplified item for LLM generation — converted to full Item after."""
    name: str
    item_type: str  # weapon, armor, consumable, key, misc
    description: str = ""
    damage_dice: Optional[str] = None  # for weapons
    damage_type: Optional[str] = None
    ac_bonus: Optional[int] = None  # for armor
    hp_delta: Optional[int] = None  # for consumables


class GeneratedNPC(BaseModel):
    """Simplified NPC for LLM generation — converted to full NPC after."""
    name: str
    description: str = ""
    hostile: bool = True
    strength: int = 10
    dexterity: int = 10
    constitution: int = 10
    intelligence: int = 10
    wisdom: int = 10
    charisma: int = 10
    hp: int = 15
    ac: int = 11
    weapon_name: Optional[str] = None
    weapon_damage: Optional[str] = None
    weapon_type: Optional[str] = None
    loot_item: Optional[str] = None
    loot_chance: float = 0.5


class GeneratedEvent(BaseModel):
    """Simplified event for LLM generation — converted to full Event after."""
    title: str
    description: str
    tags: list[str] = Field(default_factory=list)
    severity: int = Field(ge=1, le=5, default=2)
    hp_delta: int = 0
    set_flag: Optional[str] = None
    clear_flag: Optional[str] = None
    add_item: Optional[str] = None
    weight: float = 1.0
    cooldown: int = 5


class GeneratedSecret(BaseModel):
    """Simplified secret for LLM generation — converted to full RoomSecret after."""
    trigger_concept: str  # "investigating the eastern wall" or "touching the altar"
    hint: str  # what the DM hints at
    discovery_narration: str  # what happens when discovered
    reward_type: str = "lore"  # item, flag, heal, reveal_exit, lore
    reward_description: Optional[str] = None  # item name or flag name
    reward_hp: int = 0
    reward_exit_direction: Optional[str] = None  # for reveal_exit: "north", "east", etc.
    stat_check: Optional[str] = None
    stat_dc: int = 10


class RoomDetail(BaseModel):
    """Full room detail generated on-the-fly when player explores."""
    description: str
    items: list[GeneratedItem] = Field(default_factory=list)
    npc: Optional[GeneratedNPC] = None
    events: list[GeneratedEvent] = Field(default_factory=list)
    secrets: list[GeneratedSecret] = Field(default_factory=list)


class NarratorConfig(BaseModel):
    backend: str = "ollama"  # "ollama" or "openrouter"
    model: str = "qwen3:14b-q4_K_M"
    api_key: str = ""  # for OpenRouter
    persona_path: str = "data/templates/dm_persona.md"
    templates_dir: str = "data/templates"
    timeout: float = 30.0
    max_retries: int = 3


# ---------------------------------------------------------------------------
# Game State (top-level)
# ---------------------------------------------------------------------------

class GameState(BaseModel):
    player: PlayerState
    rooms: dict[str, Room] = Field(default_factory=dict)
    items: dict[str, Item] = Field(default_factory=dict)  # all items in the game
    npcs: dict[str, NPC] = Field(default_factory=dict)  # all NPCs in the game
    world_facts: dict[str, WorldFact] = Field(default_factory=dict)  # NEW: in-game wiki — see wiki.py
    turn_number: int = 0
    seed: int = 0
    tension: float = 0.5
    event_cooldowns: dict[str, int] = Field(default_factory=dict)
    active_cascades: list[ActiveCascade] = Field(default_factory=list)
    combat: Optional[CombatState] = None
    game_over: bool = False
