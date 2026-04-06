"""LLM narrator — backend-agnostic wrapper for structured generation and free-text narration."""

from __future__ import annotations

import json
import logging
import random
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable, Optional

from llm_backend import create_backend, LLMBackend
from schemas import (
    DungeonSkeleton, GameState, GeneratedEvent, GeneratedItem,
    GeneratedNPC, NarratorConfig, NPC, PlayerState, RoomDetail, RoomSkeleton,
)

logger = logging.getLogger(__name__)

DEFAULT_VARIETY_SEEDS = [
    "focus on what the player hears",
    "focus on what the player smells",
    "focus on texture and feel",
    "focus on light or darkness",
    "make it visceral and physical",
    "make it atmospheric and moody",
    "make it abrupt and sudden",
    "focus on a small telling detail",
]


class Narrator:
    """Handles all LLM communication — generation (JSON) and narration (text)."""

    def __init__(
        self,
        config: NarratorConfig,
        rng: random.Random,
        base_dir: Path | None = None,
    ) -> None:
        self.config = config
        self.rng = rng
        self.base_dir = base_dir or Path(".")
        self.history: deque[str] = deque(maxlen=15)
        self.available = True  # set False if backend can't connect
        self.on_llm_call: Callable[[float], None] | None = None  # perf monitor callback

        # Load persona
        persona_path = self.base_dir / config.persona_path
        if persona_path.exists():
            self.persona = persona_path.read_text()
        else:
            self.persona = "You are a dark fantasy dungeon master. Second person, present tense. 2-3 sentences max."

        # Load templates
        self.templates: dict[str, str] = {}
        templates_dir = self.base_dir / config.templates_dir
        if templates_dir.exists():
            for f in templates_dir.glob("*.txt"):
                self.templates[f.stem] = f.read_text()

        # Load variety seeds
        seeds_path = templates_dir / "variety_seeds.txt"
        if seeds_path.exists():
            self.variety_seeds = [
                line.strip() for line in seeds_path.read_text().splitlines()
                if line.strip()
            ]
        else:
            self.variety_seeds = DEFAULT_VARIETY_SEEDS

        # Create backend
        self.backend = create_backend(config.backend, config.api_key)
        self.available = self.backend.is_available()
        if not self.available:
            logger.warning(f"{config.backend} not available — falling back to static text")

    # ------------------------------------------------------------------
    # Core LLM calls
    # ------------------------------------------------------------------

    def _call_json(self, prompt: str, schema: dict, system: str | None = None) -> dict:
        """Call LLM with structured JSON output. Retries on failure."""
        if not self.available:
            raise ConnectionError("LLM backend not available")

        sys_prompt = system or self.persona
        messages = [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": prompt},
        ]
        for attempt in range(self.config.max_retries):
            try:
                t0 = time.monotonic()
                result = self.backend.chat_json(
                    model=self.config.model,
                    messages=messages,
                    schema=schema,
                    temperature=0.8,
                    max_tokens=4096,
                )
                elapsed = (time.monotonic() - t0) * 1000
                if self.on_llm_call:
                    self.on_llm_call(elapsed)
                return result
            except json.JSONDecodeError:
                logger.warning(f"JSON parse failed (attempt {attempt + 1})")
                continue
            except Exception as e:
                logger.warning(f"LLM call failed (attempt {attempt + 1}): {e}")
                if "connection" in str(e).lower() or "refused" in str(e).lower():
                    self.available = False
                    raise ConnectionError("LLM connection lost") from e
                continue
        raise RuntimeError(f"LLM JSON call failed after {self.config.max_retries} retries")

    def _call_text(
        self,
        prompt: str,
        system: str | None = None,
        max_tokens: int = 200,
        add_to_history: bool = True,
    ) -> str:
        """Call LLM for free-text narration. Returns fallback on failure.

        `add_to_history=False` skips appending to `self.history` (the global
        anti-repetition deque). Use it for NPC dialogue lines so they don't
        get fed back to room/event narration as "phrasing to avoid".
        """
        if not self.available:
            return ""

        sys_prompt = system or self.persona
        messages = [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": prompt},
        ]
        try:
            t0 = time.monotonic()
            text = self.backend.chat(
                model=self.config.model,
                messages=messages,
                temperature=0.9,
                max_tokens=max_tokens,
            )
            elapsed = (time.monotonic() - t0) * 1000
            if self.on_llm_call:
                self.on_llm_call(elapsed)
            if add_to_history:
                self.history.append(text)
            return text
        except Exception as e:
            logger.warning(f"Narration call failed: {e}")
            return ""

    # ------------------------------------------------------------------
    # Context building
    # ------------------------------------------------------------------

    def _build_player_context(self, player: PlayerState | None, game_state: GameState | None) -> str:
        if not player or not game_state:
            return "No player context available."
        lines = [
            f"HP: {player.hp}/{player.max_hp}",
        ]

        # HP description
        ratio = player.hp / player.max_hp if player.max_hp > 0 else 1
        if ratio > 0.7:
            lines.append("Condition: healthy")
        elif ratio > 0.4:
            lines.append("Condition: wounded")
        elif ratio > 0.15:
            lines.append("Condition: badly wounded, struggling")
        else:
            lines.append("Condition: near death, barely standing")

        # Equipment
        weapon = "unarmed"
        if player.equipped_weapon and player.equipped_weapon in game_state.items:
            weapon = game_state.items[player.equipped_weapon].name
        armor = "unarmored"
        if player.equipped_armor and player.equipped_armor in game_state.items:
            armor = game_state.items[player.equipped_armor].name
        lines.append(f"Weapon: {weapon}, Armor: {armor}")

        # Status effects
        if player.active_effects:
            effects = ", ".join(e.name for e in player.active_effects)
            lines.append(f"Afflictions: {effects}")

        # Flags
        if player.flags:
            lines.append(f"Status flags: {', '.join(player.flags)}")

        # Tension
        lines.append(f"Tension level: {game_state.tension:.1f}/1.0")

        return "\n".join(lines)

    def _get_variety_seed(self) -> str:
        return self.rng.choice(self.variety_seeds)

    def _get_anti_repeat_block(self) -> str:
        if not self.history:
            return ""
        recent = list(self.history)[-5:]
        excerpts = [text[:80] + "..." if len(text) > 80 else text for text in recent]
        lines = ["IMPORTANT: You recently narrated these. Do NOT reuse similar phrasing:"]
        for excerpt in excerpts:
            lines.append(f'- "{excerpt}"')
        lines.append("Find a fresh angle.")
        return "\n".join(lines)

    def _fill_template(self, template_name: str, **kwargs: Any) -> str:
        template = self.templates.get(template_name, "")
        if not template:
            # Fallback: just describe what happened
            return f"Describe: {kwargs}"
        try:
            return template.format(**kwargs)
        except KeyError:
            # If template has placeholders we didn't provide, use partial formatting
            for key, val in kwargs.items():
                template = template.replace(f"{{{key}}}", str(val))
            return template

    # ------------------------------------------------------------------
    # Generation (structured JSON output)
    # ------------------------------------------------------------------

    def generate_dungeon_skeleton(
        self,
        room_count: int = 14,
        theme: str = "dark fantasy dungeon",
        feedback: str = "",
    ) -> DungeonSkeleton:
        """Ask the LLM for a dungeon skeleton.

        `feedback` is appended to the prompt — used by Seeder to inject
        a stronger bidirectionality reminder on retry attempts.
        """
        prompt = self._fill_template(
            "dungeon_skeleton",
            room_count=room_count,
            theme=theme,
        )
        if feedback:
            prompt = prompt + feedback
        schema = DungeonSkeleton.model_json_schema()
        data = self._call_json(prompt, schema)

        # Handle models that return a list of rooms instead of the full object
        data = self._normalize_skeleton(data)
        skeleton = DungeonSkeleton.model_validate(data)

        # Filter dead-link targets (Seeder's connectivity validator assumes
        # all target IDs are real)
        room_ids = {r.id for r in skeleton.rooms}
        for room in skeleton.rooms:
            room.connections = [c for c in room.connections if c.target_room_id in room_ids]

        # Ensure start room exists
        if skeleton.start_room_id not in room_ids:
            skeleton.start_room_id = skeleton.rooms[0].id

        return skeleton

    # Room-level field aliases some models emit instead of the canonical names.
    # Keys are alternate names, values are the canonical RoomSkeleton field.
    # Only promoted when the value is actually a bool — list/dict values are
    # left in place and Pydantic's extra=ignore silently drops them.
    _ROOM_FIELD_ALIASES = {
        "hostile_npc": "has_npc",
        "has_hostile_npc": "has_npc",
        "friendly_npc": "has_npc",
        "npc": "has_npc",
        "locked_door": "has_locked_door",
        "has_locked": "has_locked_door",
        "locked": "has_locked_door",
        "hidden_passage": "has_hidden_passage",
        "secret_passage": "has_hidden_passage",
        "has_hidden": "has_hidden_passage",
        "hidden": "has_hidden_passage",
    }

    # Single-key envelope wrappers some models like to emit:
    # {"dungeon": {...}}, {"skeleton": {...}}, etc. Unwrapped if the inner
    # object looks like a DungeonSkeleton (has a "rooms" list or similar).
    _ENVELOPE_KEYS = ("dungeon", "skeleton", "output", "result", "data", "layout", "map")

    def _normalize_skeleton(self, data: Any) -> dict:
        """Fix common LLM output quirks for dungeon skeletons."""
        import re

        # If the model returned a list, wrap it
        if isinstance(data, list):
            data = {"rooms": data, "start_room_id": "", "theme": "dark fantasy dungeon"}

        # Unwrap single-key envelopes like {"dungeon": {"rooms": [...]}} that
        # some models emit instead of the flat DungeonSkeleton shape.
        if isinstance(data, dict) and "rooms" not in data:
            for envelope_key in self._ENVELOPE_KEYS:
                inner = data.get(envelope_key)
                if isinstance(inner, dict) and (
                    "rooms" in inner
                    or any(
                        isinstance(v, list) and v and isinstance(v[0], dict)
                        for v in inner.values()
                    )
                ):
                    data = inner
                    break

        # If rooms is missing but there's another key with a list
        if "rooms" not in data:
            for key, val in data.items():
                if isinstance(val, list) and len(val) > 0 and isinstance(val[0], dict):
                    data["rooms"] = val
                    break

        # Normalize each room
        for room in data.get("rooms", []):
            # Coerce id to string
            if "id" in room:
                room["id"] = str(room["id"])
                # If id is just a number, generate a slug from the name
                if room["id"].isdigit() and "name" in room:
                    room["id"] = re.sub(r"[^a-z0-9\s]", "", room["name"].lower())
                    room["id"] = re.sub(r"\s+", "_", room["id"].strip())

            # Normalize connections — models return varied formats
            conns = room.get("connections", [])
            if isinstance(conns, dict):
                # {"north": "room_id", "south": "room_id"} -> list format
                room["connections"] = [
                    {"direction": d, "target_room_id": str(t)}
                    for d, t in conns.items()
                ]
            elif isinstance(conns, list):
                for conn in conns:
                    if not isinstance(conn, dict):
                        continue
                    if "target_room_id" in conn:
                        conn["target_room_id"] = str(conn["target_room_id"])
                    elif "target" in conn:
                        conn["target_room_id"] = str(conn.pop("target"))
                    elif "to" in conn:
                        conn["target_room_id"] = str(conn.pop("to"))
                    elif "room_id" in conn:
                        conn["target_room_id"] = str(conn.pop("room_id"))
            else:
                room["connections"] = []

            # Alias alternate field names for the bool flags. Only promote
            # when the value is a bool — list/dict values are left alone so
            # Pydantic's extra=ignore can drop them.
            for alias, canonical in self._ROOM_FIELD_ALIASES.items():
                if alias in room and canonical not in room:
                    val = room[alias]
                    if isinstance(val, bool):
                        room[canonical] = val
                        room.pop(alias, None)

            # Special case: "items" can be either a bool flag or a list of
            # item objects depending on how the model interpreted the schema.
            # If it's a bool, treat it as has_items. If it's a list, derive
            # has_items from whether the list is non-empty.
            if "items" in room and "has_items" not in room:
                val = room["items"]
                if isinstance(val, bool):
                    room["has_items"] = val
                    room.pop("items", None)
                elif isinstance(val, list):
                    room["has_items"] = len(val) > 0
                    # Leave the list in place — Pydantic's extra=ignore drops it

            # Ensure boolean fields exist
            for field in ["has_npc", "has_items", "has_locked_door", "has_hidden_passage"]:
                if field not in room:
                    room[field] = False

        # Set start_room_id if missing — use the first room's id
        if not data.get("start_room_id") and data.get("rooms"):
            data["start_room_id"] = str(data["rooms"][0].get("id", ""))

        return data

    def generate_room_detail(
        self,
        skeleton: RoomSkeleton,
        game_state: GameState | None = None,
    ) -> RoomDetail:
        connections_str = ", ".join(
            f"{c.direction} → {c.target_room_id}" for c in skeleton.connections
        )
        prompt = self._fill_template(
            "room_detail",
            room_name=skeleton.name,
            room_tags=", ".join(skeleton.tags),
            connections=connections_str,
            has_npc="yes" if skeleton.has_npc else "no",
            has_items="yes" if skeleton.has_items else "no",
        )
        schema = RoomDetail.model_json_schema()
        data = self._call_json(prompt, schema)
        # Ensure expected structure
        if isinstance(data, str):
            data = {"description": data, "items": [], "events": []}
        if "description" not in data:
            data["description"] = data.get("room_description", data.get("desc", "A dark room."))
        if "items" not in data:
            data["items"] = []
        if "events" not in data:
            data["events"] = []
        # Normalize items — models often omit item_type
        for item in data.get("items", []):
            if "item_type" not in item:
                # Guess from other fields
                if item.get("damage_dice") or item.get("damage"):
                    item["item_type"] = "weapon"
                elif item.get("ac_bonus"):
                    item["item_type"] = "armor"
                elif item.get("hp_delta") or item.get("healing"):
                    item["item_type"] = "consumable"
                else:
                    item["item_type"] = "misc"
            if "name" not in item:
                item["name"] = "Strange Object"
        # Normalize events
        for event in data.get("events", []):
            if "title" not in event:
                event["title"] = event.get("name", "Unknown Event")
            if "description" not in event:
                event["description"] = event.get("desc", event.get("description_prompt", "Something happens."))
        return RoomDetail.model_validate(data)

    def generate_event_pool(
        self, room_name: str, room_tags: list[str], count: int = 3
    ) -> list[GeneratedEvent]:
        prompt = self._fill_template(
            "event_pool",
            room_name=room_name,
            room_tags=", ".join(room_tags),
            count=count,
        )
        schema = {
            "type": "object",
            "properties": {
                "events": {
                    "type": "array",
                    "items": GeneratedEvent.model_json_schema(),
                },
            },
            "required": ["events"],
        }
        data = self._call_json(prompt, schema)
        # Handle models returning a list directly or nested under various keys
        if isinstance(data, list):
            events_data = data
        else:
            events_data = data.get("events", data.get("event_pool", []))
        result = []
        for e in events_data:
            if not isinstance(e, dict):
                continue
            if "title" not in e:
                e["title"] = e.get("name", "Unknown Event")
            if "description" not in e:
                e["description"] = e.get("desc", e.get("description_prompt", "Something happens."))
            try:
                result.append(GeneratedEvent.model_validate(e))
            except Exception:
                continue
        return result

    # ------------------------------------------------------------------
    # Narration (free text)
    # ------------------------------------------------------------------

    def narrate_room(
        self,
        room_name: str,
        description: str,
        tags: list[str],
        first_visit: bool,
        items: list[str],
        npcs: list[str],
        exits: list[str],
        player: PlayerState,
        game_state: GameState,
    ) -> str:
        prompt = self._fill_template(
            "narrate_room",
            room_name=room_name,
            description=description,
            tags=", ".join(tags),
            first_visit="yes" if first_visit else "no (player has been here before, keep it brief)",
            items=", ".join(items) if items else "none",
            npcs=", ".join(npcs) if npcs else "none",
            exits=", ".join(exits),
            player_context=self._build_player_context(player, game_state),
            variety_seed=self._get_variety_seed(),
            anti_repeat_block=self._get_anti_repeat_block(),
        )
        result = self._call_text(prompt)
        return result or description  # fallback to raw description

    def narrate_combat(
        self,
        action_summary: str,
        attacker_name: str,
        defender_name: str,
        weapon: str,
        hit_or_miss: str,
        damage: int,
        damage_type: str,
        defender_hp: int,
        defender_max_hp: int,
        killed: bool,
        round_number: int,
        player: PlayerState,
        game_state: GameState,
    ) -> str:
        prompt = self._fill_template(
            "narrate_combat",
            action_summary=action_summary,
            attacker_name=attacker_name,
            defender_name=defender_name,
            weapon=weapon,
            hit_or_miss=hit_or_miss,
            damage=damage,
            damage_type=damage_type,
            defender_hp=defender_hp,
            defender_max_hp=defender_max_hp,
            killed="yes — they fall" if killed else "no",
            round_number=round_number,
            player_context=self._build_player_context(player, game_state),
            variety_seed=self._get_variety_seed(),
            anti_repeat_block=self._get_anti_repeat_block(),
        )
        result = self._call_text(prompt, max_tokens=60)
        return result or action_summary

    def narrate_event(
        self,
        event_title: str,
        description: str,
        severity: int,
        consequences: str,
        room_name: str,
        player: PlayerState,
        game_state: GameState,
    ) -> str:
        prompt = self._fill_template(
            "narrate_event",
            event_title=event_title,
            description=description,
            severity=severity,
            consequences=consequences,
            room_name=room_name,
            player_context=self._build_player_context(player, game_state),
            variety_seed=self._get_variety_seed(),
            anti_repeat_block=self._get_anti_repeat_block(),
        )
        result = self._call_text(prompt)
        return result or f"{event_title}: {description}"

    def narrate_death(
        self,
        cause: str,
        room_name: str,
        turns: int,
        player_name: str,
        player: PlayerState,
        game_state: GameState,
    ) -> str:
        prompt = self._fill_template(
            "narrate_death",
            cause=cause,
            room_name=room_name,
            turns=turns,
            player_name=player_name,
            player_context=self._build_player_context(player, game_state),
        )
        result = self._call_text(prompt)
        return result or f"{player_name} fell in the {room_name}. {cause}."

    def narrate_free_text(
        self,
        player_text: str,
        room_name: str,
        npcs_present: list[str],
        secrets: list | None,
        player: PlayerState | None,
        game_state: GameState | None,
    ) -> tuple[str, str | None]:
        """DM responds to player free text. Returns (narration, discovered_secret_id or None)."""
        npc_str = ", ".join(npcs_present) if npcs_present else "no one"

        # Build secrets context
        secrets_block = ""
        if secrets:
            undiscovered = [s for s in secrets if not s.discovered]
            if undiscovered:
                secret_lines = []
                for s in undiscovered:
                    secret_lines.append(
                        f"  - ID: {s.id} | Trigger: {s.trigger_concept} | "
                        f"Discovery: {s.discovery_narration}"
                    )
                secrets_block = (
                    f"\n\nHIDDEN SECRETS in this room (player does NOT know about these):\n"
                    + "\n".join(secret_lines) +
                    "\n\nIf the player's action would logically uncover one of these secrets, "
                    "include the tag [SECRET:secret_id] at the END of your response "
                    "(after the narration). Only trigger a secret if the player's action is "
                    "clearly investigating the right thing. Do NOT hint that secrets exist."
                )

        prompt = (
            f"The player says or does: \"{player_text}\"\n\n"
            f"Current room: {room_name}\n"
            f"NPCs present: {npc_str}\n"
            f"Player state:\n{self._build_player_context(player, game_state)}\n\n"
            f"Respond as the DM in 1-2 sentences. React to what they said through "
            f"the world, environment, or NPCs present. Stay in character."
            f"{secrets_block}"
        )
        result = self._call_text(prompt, max_tokens=120)
        if not result:
            return "", None

        # Parse [SECRET:id] tag
        import re
        secret_match = re.search(r"\[SECRET:(\S+)\]", result)
        discovered_id = None
        if secret_match:
            discovered_id = secret_match.group(1)
            # Remove the tag from display text
            result = re.sub(r"\s*\[SECRET:\S+\]", "", result).strip()

        return result, discovered_id

    # ------------------------------------------------------------------
    # NPC dialogue (respond as a specific NPC, drawing on the wiki)
    # ------------------------------------------------------------------

    def respond_as_npc(
        self,
        npc: NPC,
        player_text: str,
        candidate_facts: list[dict],
        told_summary: list[str],
        disposition_word: str,
    ) -> tuple[str, list[str]]:
        """One LLM call: select relevant facts AND voice them as the NPC.

        Pattern C from the design: rather than separate "select" and "voice"
        calls, the model sees the pre-filtered candidate set and is told to
        use only the ones that actually answer the question, then speak in
        first person as `npc`. The `USED:` tail records which facts were
        cited so the engine can mark them told/discovered.

        Returns (npc_response_text, used_fact_ids). On LLM unavailable or
        no candidates, returns a hand-authored canned response and an empty
        used list — the player still sees something in-character.

        Critical: this method passes its own `system=` prompt instead of
        relying on `self.persona` (the DM persona file), which would force
        the LLM into "second person, present tense" framing — wrong for
        first-person NPC speech. It also passes `add_to_history=False` so
        dialogue lines don't pollute the room-narration anti-repeat history.
        """
        # Hand-authored fallback for the no-candidates case AND the LLM-unavailable case
        canned_shrugs = {
            "wary":     f"{npc.name} watches you in silence.",
            "neutral":  f"{npc.name} considers your words but says nothing useful.",
            "friendly": f"{npc.name} starts to speak, then shakes their head. \"I don't know.\"",
        }
        fallback = canned_shrugs.get(disposition_word, canned_shrugs["neutral"])

        if not self.available:
            return fallback, []

        if not candidate_facts:
            return fallback, []

        voice_line = npc.voice or npc.description_prompt or "an NPC in a dark fantasy dungeon"
        fact_block = "\n".join(
            f"[{f['id']}] ({f['category']}, importance {f['importance']}) {f['text']}"
            for f in candidate_facts
        )
        told_block = ""
        if told_summary:
            told_block = (
                f"\nFacts you have ALREADY told this player about: {', '.join(told_summary)}. "
                f"You can mention them again if relevant, but try to add new color or "
                f"refer back briefly rather than repeating verbatim."
            )

        system_prompt = (
            f"You are speaking AS the NPC named {npc.name} in a dark fantasy roleplaying game.\n"
            f"Voice: {voice_line}\n"
            f"Speak in FIRST PERSON. 1-3 sentences. No quotation marks needed.\n"
            f"Stay in character. The DM persona rules about second person and present "
            f"tense do NOT apply — you are the character, not the DM."
        )

        user_prompt = (
            f"Disposition toward the player: {disposition_word}{told_block}\n\n"
            f"The player just said: \"{player_text}\"\n\n"
            f"Here are facts you might know that could be relevant. Only use the ones "
            f"that ACTUALLY answer their question — ignore irrelevant facts. If none "
            f"of these answer the question, say so in character without inventing.\n\n"
            f"Available knowledge:\n{fact_block}\n\n"
            f"End your response with a new line: USED: <comma-separated fact IDs you "
            f"drew from> or USED: none"
        )

        result = self._call_text(
            user_prompt,
            system=system_prompt,
            max_tokens=200,
            add_to_history=False,
        )
        if not result:
            return fallback, []

        return self._parse_used_tail(result)

    @staticmethod
    def _parse_used_tail(text: str) -> tuple[str, list[str]]:
        """Extract a `USED: id1, id2` tail from a dialogue response.

        Returns (clean_text, used_ids). Tolerant of:
        - 'USED: none' / 'USED:' (empty) → []
        - missing tail entirely → []
        - comma-separated, space-separated, or mixed
        - trailing punctuation/whitespace
        - case-insensitive 'USED' / 'used'

        If the tail is missing the whole text is returned as clean_text and
        used_ids is []. The caller (engine.mark_facts_told) silently drops
        any IDs that don't exist in the world_facts dict, so hallucinated
        IDs from the LLM are harmless.
        """
        import re
        used_ids: list[str] = []
        match = re.search(r"\n\s*USED\s*:\s*([^\n]*)\s*$", text, re.IGNORECASE)
        if match:
            tail = match.group(1).strip()
            if tail and tail.lower() != "none":
                # Accept either commas or whitespace as separators
                used_ids = [s.strip() for s in re.split(r"[,\s]+", tail) if s.strip()]
            clean = text[: match.start()].rstrip()
        else:
            clean = text.strip()
        return clean, used_ids

    def narrate_combat_round(
        self,
        round_summary: list[str],
        round_number: int,
        player: PlayerState | None,
        game_state: GameState | None,
    ) -> str:
        """One-line DM flavor for a combat round after the mechanical results."""
        summary = " ".join(round_summary)
        prompt = (
            f"Combat round {round_number} just happened. Here's what occurred mechanically:\n"
            f"{summary}\n\n"
            f"Player state:\n{self._build_player_context(player, game_state)}\n\n"
            f"Add ONE short sentence of DM flavor/observation. Not a recap — "
            f"an observation, a sensory detail, or a wry comment about how the fight is going. "
            f"Maximum 12 words."
        )
        result = self._call_text(prompt, max_tokens=40)
        return result or ""

    def narrate_interjection(
        self,
        room_name: str,
        recent_action: str,
        secret_hints: list[str] | None,
        player: PlayerState | None,
        game_state: GameState | None,
    ) -> str:
        """Occasional DM observation/hint between actions. References secret hints if available."""
        hint_block = ""
        if secret_hints:
            # Pick one hint to reference
            hint = self.rng.choice(secret_hints)
            hint_block = (
                f"\n\nYou want to subtly reference this environmental detail "
                f"(do NOT reveal it as a secret, just mention it naturally): \"{hint}\""
            )

        prompt = (
            f"The player just: {recent_action}\n"
            f"Room: {room_name}\n"
            f"Player state:\n{self._build_player_context(player, game_state)}\n\n"
            f"As the DM, add a brief environmental observation or atmospheric detail. "
            f"Something the player notices — a sound, a smell, a feeling, a detail about the room. "
            f"ONE sentence, maximum 15 words. Do NOT give directions or instructions."
            f"{hint_block}"
        )
        result = self._call_text(prompt, max_tokens=40)
        return result or ""
