"""Deterministic game engine. Owns all state, randomness, and rule adjudication."""

from __future__ import annotations

import json
import random
import re
from pathlib import Path
from typing import Optional

from schemas import (
    Action, ActionResult, ActionType, CombatAction, GameState, Item,
    ItemType, NPC, PlayerState, Room, Stats, StatusEffect, WorldFact,
)


DICE_PATTERN = re.compile(r"^(\d+)d(\d+)(?:([+-])(\d+))?$")
BASE_AC = 10
MAX_CARRY_WEIGHT = 50.0
DEFEND_AC_BONUS = 4


class GameEngine:
    """Core deterministic game engine. All randomness via seeded RNG."""

    def __init__(self, seed: int = 0) -> None:
        self.seed = seed
        self.rng = random.Random(seed)
        self.state: Optional[GameState] = None

    # ------------------------------------------------------------------
    # Setup
    # ------------------------------------------------------------------

    def new_game(
        self,
        player_name: str,
        stats: Stats,
        rooms: dict[str, Room],
        items: dict[str, Item],
        npcs: dict[str, NPC],
        start_room: str,
        starting_items: list[str] | None = None,
        world_facts: dict[str, WorldFact] | None = None,
    ) -> GameState:
        max_hp = 20 + stats.modifier("constitution") * 4
        player = PlayerState(
            name=player_name,
            stats=stats,
            hp=max_hp,
            max_hp=max_hp,
            ac=BASE_AC + stats.modifier("dexterity"),
            inventory=list(starting_items or []),
            position=start_room,
        )
        self.state = GameState(
            player=player,
            rooms=rooms,
            items=items,
            npcs=npcs,
            world_facts=world_facts or {},
            seed=self.seed,
        )
        if start_room in self.state.rooms:
            self.state.rooms[start_room].visited = True
        return self.state

    # ------------------------------------------------------------------
    # Dice
    # ------------------------------------------------------------------

    def roll(self, dice: str) -> int:
        """Parse and roll dice notation like '2d6+3'. Uses seeded RNG."""
        m = DICE_PATTERN.match(dice.strip())
        if not m:
            raise ValueError(f"Invalid dice notation: {dice}")
        count, sides = int(m.group(1)), int(m.group(2))
        total = sum(self.rng.randint(1, sides) for _ in range(count))
        if m.group(3):
            mod = int(m.group(4))
            total = total + mod if m.group(3) == "+" else total - mod
        return max(total, 0)

    def roll_d20(self) -> int:
        return self.rng.randint(1, 20)

    # ------------------------------------------------------------------
    # Stat checks
    # ------------------------------------------------------------------

    def stat_check(self, stat: str, dc: int) -> tuple[int, bool]:
        """Roll d20 + stat modifier vs DC. Returns (roll_total, success)."""
        mod = self._effective_modifier(stat)
        roll = self.roll_d20()
        total = roll + mod
        return total, total >= dc

    def _effective_modifier(self, stat: str) -> int:
        """Stat modifier including active status effects."""
        assert self.state
        base = self.state.player.stats.modifier(stat)
        for effect in self.state.player.active_effects:
            base += effect.stat_modifiers.get(stat, 0)
        return base

    # ------------------------------------------------------------------
    # AC calculation
    # ------------------------------------------------------------------

    def recalculate_ac(self) -> int:
        assert self.state
        player = self.state.player
        ac = BASE_AC + player.stats.modifier("dexterity")
        if player.equipped_armor and player.equipped_armor in self.state.items:
            armor = self.state.items[player.equipped_armor]
            if armor.armor_stats:
                ac += armor.armor_stats.ac_bonus
        self.state.player.ac = ac
        return ac

    # ------------------------------------------------------------------
    # Available actions
    # ------------------------------------------------------------------

    def get_available_actions(self) -> list[Action]:
        assert self.state
        actions: list[Action] = []

        if self.state.combat and self.state.combat.is_active:
            return self._get_combat_actions()

        room = self.state.rooms[self.state.player.position]

        # Movement
        for exit_ in room.exits:
            if exit_.hidden:
                continue
            target_name = exit_.target_room_id
            if exit_.target_room_id in self.state.rooms:
                target_name = self.state.rooms[exit_.target_room_id].name
            label = f"Go {exit_.direction} — {target_name}"
            if exit_.locked:
                label += " [locked]"
            actions.append(Action(
                action_type=ActionType.MOVE,
                label=label,
                target=exit_.direction,
            ))

        # Items on ground
        for item_id in room.items_on_ground:
            if item_id in self.state.items:
                item = self.state.items[item_id]
                actions.append(Action(
                    action_type=ActionType.PICKUP,
                    label=f"Pick up {item.name}",
                    target=item_id,
                ))

        # NPCs
        for npc_id in room.npcs:
            if npc_id in self.state.npcs:
                npc = self.state.npcs[npc_id]
                if not npc.hostile:
                    actions.append(Action(
                        action_type=ActionType.TALK,
                        label=f"Talk to {npc.name}",
                        target=npc_id,
                    ))

        # Utility actions
        actions.append(Action(
            action_type=ActionType.SEARCH,
            label="Search the area",
        ))
        actions.append(Action(
            action_type=ActionType.INVENTORY,
            label="Check inventory",
        ))
        if self.state.player.hp < self.state.player.max_hp:
            actions.append(Action(
                action_type=ActionType.REST,
                label="Rest",
            ))

        return actions

    def _get_combat_actions(self) -> list[Action]:
        assert self.state and self.state.combat
        actions: list[Action] = []

        # Attack — with target selection if multiple enemies
        living_enemies = [
            c for c in self.state.combat.combatants
            if not c.is_player and c.id in self.state.npcs and self.state.npcs[c.id].hp > 0
        ]
        if len(living_enemies) == 1:
            enemy = living_enemies[0]
            npc = self.state.npcs[enemy.id]
            actions.append(Action(
                action_type=ActionType.COMBAT_ACTION,
                label=f"Attack {npc.name} (HP:{npc.hp}/{npc.max_hp})",
                combat_action=CombatAction.ATTACK,
                target=enemy.id,
            ))
        else:
            for enemy in living_enemies:
                npc = self.state.npcs[enemy.id]
                actions.append(Action(
                    action_type=ActionType.COMBAT_ACTION,
                    label=f"Attack {npc.name} (HP:{npc.hp}/{npc.max_hp})",
                    combat_action=CombatAction.ATTACK,
                    target=enemy.id,
                ))

        actions.append(Action(
            action_type=ActionType.COMBAT_ACTION,
            label="Defend (+4 AC this round)",
            combat_action=CombatAction.DEFEND,
        ))

        # Consumables in inventory
        for item_id in self.state.player.inventory:
            if item_id in self.state.items:
                item = self.state.items[item_id]
                if item.item_type == ItemType.CONSUMABLE:
                    actions.append(Action(
                        action_type=ActionType.COMBAT_ACTION,
                        label=f"Use {item.name}",
                        combat_action=CombatAction.USE_ITEM,
                        target=item_id,
                    ))
        actions.append(Action(
            action_type=ActionType.COMBAT_ACTION,
            label="Flee",
            combat_action=CombatAction.FLEE,
        ))
        return actions

    # ------------------------------------------------------------------
    # Action processing
    # ------------------------------------------------------------------

    def process_action(self, action: Action) -> ActionResult:
        assert self.state
        handlers = {
            ActionType.MOVE: self._handle_move,
            ActionType.PICKUP: self._handle_pickup,
            ActionType.DROP: self._handle_drop,
            ActionType.EQUIP: self._handle_equip,
            ActionType.UNEQUIP: self._handle_unequip,
            ActionType.USE_ITEM: self._handle_use_item,
            ActionType.SEARCH: self._handle_search,
            ActionType.REST: self._handle_rest,
            ActionType.INVENTORY: self._handle_inventory,
            ActionType.TALK: self._handle_talk,
        }
        handler = handlers.get(action.action_type)
        if handler:
            result = handler(action)
        else:
            result = ActionResult(action=action, success=False, message="Unknown action.")

        if action.action_type != ActionType.INVENTORY:
            self.state.turn_number += 1
            self._tick_status_effects()
            self._tick_cooldowns()

        return result

    # ------------------------------------------------------------------
    # Movement
    # ------------------------------------------------------------------

    def _handle_move(self, action: Action) -> ActionResult:
        assert self.state
        room = self.state.rooms[self.state.player.position]
        direction = action.target

        exit_ = next((e for e in room.exits if e.direction == direction), None)
        if not exit_:
            return ActionResult(action=action, success=False, message=f"No exit to the {direction}.")
        if exit_.locked:
            # Check if player has the key
            if exit_.key_item_id and exit_.key_item_id in self.state.player.inventory:
                exit_.locked = False
                return ActionResult(
                    action=action, success=True,
                    message=f"Unlocked the way {direction} with {self.state.items.get(exit_.key_item_id, exit_.key_item_id)}.",
                    details={"unlocked": True, "direction": direction},
                )
            return ActionResult(action=action, success=False, message=f"The way {direction} is locked.")
        if exit_.hidden:
            return ActionResult(action=action, success=False, message=f"No exit to the {direction}.")

        old_room = self.state.player.position
        self.state.player.position = exit_.target_room_id
        new_room = self.state.rooms[exit_.target_room_id]
        first_visit = not new_room.visited
        new_room.visited = True

        return ActionResult(
            action=action, success=True,
            message=f"Moved {direction} to {new_room.name}.",
            details={
                "from_room": old_room,
                "to_room": exit_.target_room_id,
                "first_visit": first_visit,
                "room_name": new_room.name,
            },
        )

    # ------------------------------------------------------------------
    # Items
    # ------------------------------------------------------------------

    def _handle_pickup(self, action: Action) -> ActionResult:
        assert self.state and action.target
        item_id = action.target
        room = self.state.rooms[self.state.player.position]

        if item_id not in room.items_on_ground:
            return ActionResult(action=action, success=False, message="Item not here.")
        if item_id not in self.state.items:
            return ActionResult(action=action, success=False, message="Unknown item.")

        item = self.state.items[item_id]
        current_weight = self._inventory_weight()
        if current_weight + item.weight > MAX_CARRY_WEIGHT:
            return ActionResult(action=action, success=False, message="Too heavy to carry.")

        room.items_on_ground.remove(item_id)
        self.state.player.inventory.append(item_id)
        return ActionResult(
            action=action, success=True,
            message=f"Picked up {item.name}.",
            details={"item": item.name, "item_id": item_id},
        )

    def _handle_drop(self, action: Action) -> ActionResult:
        assert self.state and action.target
        item_id = action.target
        if item_id not in self.state.player.inventory:
            return ActionResult(action=action, success=False, message="Not in inventory.")

        # Unequip if equipped
        if self.state.player.equipped_weapon == item_id:
            self.state.player.equipped_weapon = None
        if self.state.player.equipped_armor == item_id:
            self.state.player.equipped_armor = None
            self.recalculate_ac()

        self.state.player.inventory.remove(item_id)
        room = self.state.rooms[self.state.player.position]
        room.items_on_ground.append(item_id)
        item_name = self.state.items[item_id].name if item_id in self.state.items else item_id
        return ActionResult(action=action, success=True, message=f"Dropped {item_name}.")

    def _handle_equip(self, action: Action) -> ActionResult:
        assert self.state and action.target
        item_id = action.target
        if item_id not in self.state.player.inventory:
            return ActionResult(action=action, success=False, message="Not in inventory.")
        if item_id not in self.state.items:
            return ActionResult(action=action, success=False, message="Unknown item.")

        item = self.state.items[item_id]
        if item.item_type == ItemType.WEAPON:
            self.state.player.equipped_weapon = item_id
            return ActionResult(
                action=action, success=True,
                message=f"Equipped {item.name}.",
                details={"slot": "weapon"},
            )
        elif item.item_type == ItemType.ARMOR:
            self.state.player.equipped_armor = item_id
            self.recalculate_ac()
            return ActionResult(
                action=action, success=True,
                message=f"Equipped {item.name}. AC is now {self.state.player.ac}.",
                details={"slot": "armor", "new_ac": self.state.player.ac},
            )
        return ActionResult(action=action, success=False, message=f"Can't equip {item.name}.")

    def _handle_unequip(self, action: Action) -> ActionResult:
        assert self.state and action.target
        slot = action.target
        if slot == "weapon":
            if not self.state.player.equipped_weapon:
                return ActionResult(action=action, success=False, message="Nothing equipped in weapon slot.")
            name = self.state.items.get(self.state.player.equipped_weapon)
            self.state.player.equipped_weapon = None
            return ActionResult(action=action, success=True, message=f"Unequipped {name.name if name else 'weapon'}.")
        elif slot == "armor":
            if not self.state.player.equipped_armor:
                return ActionResult(action=action, success=False, message="Nothing equipped in armor slot.")
            name = self.state.items.get(self.state.player.equipped_armor)
            self.state.player.equipped_armor = None
            self.recalculate_ac()
            return ActionResult(action=action, success=True, message=f"Unequipped {name.name if name else 'armor'}.")
        return ActionResult(action=action, success=False, message=f"Unknown slot: {slot}")

    def _handle_use_item(self, action: Action) -> ActionResult:
        assert self.state and action.target
        item_id = action.target
        if item_id not in self.state.player.inventory:
            return ActionResult(action=action, success=False, message="Not in inventory.")
        if item_id not in self.state.items:
            return ActionResult(action=action, success=False, message="Unknown item.")

        item = self.state.items[item_id]
        if item.item_type != ItemType.CONSUMABLE or not item.consumable_effect:
            return ActionResult(action=action, success=False, message=f"Can't use {item.name}.")

        effect = item.consumable_effect
        details: dict = {"item": item.name}

        if effect.hp_delta:
            old_hp = self.state.player.hp
            self.state.player.hp = min(
                self.state.player.hp + effect.hp_delta,
                self.state.player.max_hp,
            )
            details["hp_healed"] = self.state.player.hp - old_hp

        if effect.cure_status:
            self.state.player.active_effects = [
                e for e in self.state.player.active_effects
                if e.id != effect.cure_status
            ]
            details["cured"] = effect.cure_status

        if effect.apply_status:
            self.state.player.active_effects.append(effect.apply_status)
            details["applied_status"] = effect.apply_status.name

        if effect.stat_buff:
            self.state.player.active_effects.append(effect.stat_buff)
            details["stat_buff"] = effect.stat_buff.name

        # Consume the item
        self.state.player.inventory.remove(item_id)
        return ActionResult(action=action, success=True, message=f"Used {item.name}.", details=details)

    # ------------------------------------------------------------------
    # Utility actions
    # ------------------------------------------------------------------

    def _handle_search(self, action: Action) -> ActionResult:
        assert self.state
        room = self.state.rooms[self.state.player.position]

        # Reveal hidden exits on WIS check
        hidden_exits = [e for e in room.exits if e.hidden]
        found: list[str] = []
        for exit_ in hidden_exits:
            _, success = self.stat_check("wisdom", 12)
            if success:
                exit_.hidden = False
                target = self.state.rooms.get(exit_.target_room_id)
                found.append(f"a hidden path {exit_.direction} to {target.name if target else exit_.target_room_id}")

        if found:
            return ActionResult(
                action=action, success=True,
                message=f"Found: {', '.join(found)}.",
                details={"found_exits": found},
            )
        return ActionResult(
            action=action, success=True,
            message="You search carefully but find nothing new.",
        )

    def _handle_rest(self, action: Action) -> ActionResult:
        assert self.state
        heal = self.roll("1d4") + self.state.player.stats.modifier("constitution")
        heal = max(heal, 1)
        old_hp = self.state.player.hp
        self.state.player.hp = min(self.state.player.hp + heal, self.state.player.max_hp)
        actual = self.state.player.hp - old_hp
        return ActionResult(
            action=action, success=True,
            message=f"Rested and recovered {actual} HP.",
            details={"hp_healed": actual},
        )

    def _handle_inventory(self, action: Action) -> ActionResult:
        assert self.state
        inv_items = []
        for item_id in self.state.player.inventory:
            if item_id in self.state.items:
                item = self.state.items[item_id]
                equipped = ""
                if item_id == self.state.player.equipped_weapon:
                    equipped = " [equipped - weapon]"
                elif item_id == self.state.player.equipped_armor:
                    equipped = " [equipped - armor]"
                inv_items.append(f"{item.name}{equipped}")
        return ActionResult(
            action=action, success=True,
            message=f"Inventory: {', '.join(inv_items) if inv_items else 'empty'}",
            details={"items": inv_items},
        )

    # ------------------------------------------------------------------
    # Status effects
    # ------------------------------------------------------------------

    def _tick_status_effects(self) -> None:
        assert self.state
        remaining: list[StatusEffect] = []
        for effect in self.state.player.active_effects:
            if effect.hp_per_turn:
                self.state.player.hp = min(
                    self.state.player.hp + effect.hp_per_turn,
                    self.state.player.max_hp,
                )
            effect.duration_turns -= 1
            if effect.duration_turns > 0:
                remaining.append(effect)
        self.state.player.active_effects = remaining

        if self.state.player.hp <= 0:
            self.state.game_over = True

    def _tick_cooldowns(self) -> None:
        assert self.state
        expired = []
        for event_id, turns in self.state.event_cooldowns.items():
            if turns <= 1:
                expired.append(event_id)
            else:
                self.state.event_cooldowns[event_id] = turns - 1
        for event_id in expired:
            del self.state.event_cooldowns[event_id]

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _inventory_weight(self) -> float:
        assert self.state
        total = 0.0
        for item_id in self.state.player.inventory:
            if item_id in self.state.items:
                total += self.state.items[item_id].weight
        return total

    def apply_damage(self, target_id: str, damage: int) -> int:
        """Apply damage to player or NPC. Returns actual damage dealt."""
        assert self.state
        if target_id == "player":
            self.state.player.hp = max(0, self.state.player.hp - damage)
            if self.state.player.hp <= 0:
                self.state.game_over = True
            return damage
        elif target_id in self.state.npcs:
            npc = self.state.npcs[target_id]
            npc.hp = max(0, npc.hp - damage)
            return damage
        return 0

    def heal(self, target_id: str, amount: int) -> int:
        assert self.state
        if target_id == "player":
            old = self.state.player.hp
            self.state.player.hp = min(self.state.player.hp + amount, self.state.player.max_hp)
            return self.state.player.hp - old
        return 0

    # ------------------------------------------------------------------
    # Secret discovery
    # ------------------------------------------------------------------

    def discover_secret(self, secret_id: str) -> dict:
        """Apply a secret's reward. Returns details about what happened."""
        assert self.state
        room = self.state.rooms[self.state.player.position]
        secret = next((s for s in room.secrets if s.id == secret_id and not s.discovered), None)
        if not secret:
            return {"found": False}

        # Optional stat check (with defensive validation)
        if secret.stat_check:
            if secret.stat_check not in Stats.VALID_STATS:
                # Invalid stat slipped through — skip the check rather than crash
                pass
            else:
                roll, passed = self.stat_check(secret.stat_check, secret.stat_dc)
                if not passed:
                    return {
                        "found": False,
                        "stat_failed": True,
                        "stat": secret.stat_check,
                        "roll": roll,
                        "dc": secret.stat_dc,
                    }

        secret.discovered = True
        result: dict = {"found": True, "reward_type": secret.reward_type, "narration": secret.discovery_narration}

        if secret.reward_type == "heal" and secret.reward_hp:
            healed = self.heal("player", secret.reward_hp)
            result["healed"] = healed

        if secret.reward_type == "flag" and secret.reward_flag:
            self.state.player.flags.add(secret.reward_flag)
            result["flag"] = secret.reward_flag

        if secret.reward_type == "item" and secret.reward_item_id:
            self.state.player.inventory.append(secret.reward_item_id)
            result["item_id"] = secret.reward_item_id

        if secret.reward_type == "reveal_exit" and secret.reward_exit_direction:
            for exit_ in room.exits:
                if exit_.direction == secret.reward_exit_direction and exit_.hidden:
                    exit_.hidden = False
                    result["revealed_exit"] = exit_.direction

        if secret.reward_type == "lore":
            lore_flag = f"lore_{secret.id}"
            self.state.player.flags.add(lore_flag)
            result["flag"] = lore_flag
            result["lore"] = True

        return result

    # ------------------------------------------------------------------
    # NPC dialogue (wiki-driven, voiced via narrator.respond_as_npc)
    # ------------------------------------------------------------------

    def _handle_talk(self, action: Action) -> ActionResult:
        """TALK action: enters dialogue mode for the targeted NPC.

        The actual conversation runs in the UI's `DialogueScreen` modal,
        which calls back into `query_npc_dialogue` and `mark_facts_told`
        between LLM calls. This handler just produces the entry-point
        ActionResult and lets the existing turn-tick run once for the
        whole conversation (TALK + N questions = 1 game turn).
        """
        assert self.state
        if not action.target:
            return ActionResult(action=action, success=False, message="No NPC specified.")
        npc = self.state.npcs.get(action.target)
        if not npc:
            return ActionResult(
                action=action, success=False,
                message=f"There's no one called {action.target!r} here.",
            )
        if npc.hostile:
            return ActionResult(
                action=action, success=False,
                message=f"{npc.name} won't speak with you.",
            )
        return ActionResult(
            action=action,
            success=True,
            message=f"You begin speaking with {npc.name}.",
            details={"dialogue_mode": True, "npc_id": npc.id},
        )

    def query_npc_dialogue(
        self,
        npc_id: str,
        candidate_facts: list[dict],
    ) -> dict:
        """Filter wiki candidates by what `npc_id` plausibly knows.

        Pure read: does NOT advance state, does NOT touch turn_number,
        does NOT modify the NPC. Used by the UI inside the dialogue modal
        between LLM calls. Each question the player asks calls this once
        with the wiki search results as `candidate_facts`.

        Returns:
            {
                "npc": NPC,                                  # the npc object
                "filtered_facts": list[dict],                # candidates this NPC knows
                "told_summary": list[str],                   # already-told fact IDs
                                                              # intersected with filtered_facts
                "disposition_word": "wary"|"neutral"|"friendly",
            }
            or {"error": "..."} on bad input.

        `told_summary` is intersected with `filtered_facts` so the prompt
        budget stays bounded regardless of how many facts the NPC has
        revealed in past turns.
        """
        assert self.state
        npc = self.state.npcs.get(npc_id)
        if not npc:
            return {"error": f"NPC {npc_id!r} not found"}
        if npc.hostile:
            return {"error": f"{npc.name} won't speak with you."}

        filtered = [f for f in candidate_facts if self._npc_knows(f, npc)]

        # Intersection only — don't dump the entire told_player set into the prompt.
        candidate_ids = {f["id"] for f in filtered}
        told_summary = sorted(npc.told_player & candidate_ids)

        return {
            "npc": npc,
            "filtered_facts": filtered,
            "told_summary": told_summary,
            "disposition_word": self._disposition_word(npc.disposition),
        }

    def mark_facts_told(self, npc_id: str, fact_ids: list[str]) -> None:
        """Record that `npc_id` revealed `fact_ids` in the current dialogue turn.

        Updates `npc.told_player` (deduped via set semantics) and sets the
        global `WorldFact.discovered` flag for future event/quest gating.
        Silently drops fact IDs that don't exist in `world_facts` — the LLM
        may hallucinate IDs in its USED tail and we just ignore them.
        """
        assert self.state
        npc = self.state.npcs.get(npc_id)
        if not npc:
            return
        for fid in fact_ids:
            if fid in self.state.world_facts:
                self.state.world_facts[fid].discovered = True
                npc.told_player.add(fid)

    def _npc_knows(self, fact_meta: dict, npc: NPC) -> bool:
        """Two-tier knowledge filter for NPC dialogue.

        - Explicit override: if `fact.id` is in `npc.known_fact_ids`, the NPC
          always knows it (bypasses tag intersection and disposition gate).
        - Tag intersection: if `audience_tags` is empty, the fact is common
          knowledge and passes. Otherwise it requires
          `audience_tags ∩ npc.knowledge_tags` to be non-empty.
        - Disposition gate: friendly NPCs (>= 30) share all importance levels.
          Neutral NPCs (< 30) share only common-tier facts (importance ≤ 3).

        Hostile NPCs never reach this method — they're filtered out at TALK time.
        """
        if fact_meta["id"] in npc.known_fact_ids:
            return True
        audience = fact_meta.get("audience_tags", [])
        if audience and not (set(audience) & set(npc.knowledge_tags)):
            return False
        importance = fact_meta.get("importance", 3)
        if npc.disposition >= 30:
            return True
        return importance <= 3

    def _disposition_word(self, d: int) -> str:
        """Map a disposition int (-100..+100) to a word for the LLM prompt
        and the dialogue UI header."""
        if d < 0:
            return "wary"
        if d < 30:
            return "neutral"
        return "friendly"

    # ------------------------------------------------------------------
    # Serialization
    # ------------------------------------------------------------------

    def save(self, path: str | Path) -> None:
        assert self.state
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = self.state.model_dump(mode="json")
        path.write_text(json.dumps(data, indent=2))

    def load(self, path: str | Path) -> GameState:
        path = Path(path)
        data = json.loads(path.read_text())
        self.state = GameState.model_validate(data)
        self.seed = self.state.seed
        self.rng = random.Random(self.seed)
        # Advance RNG to match turn count (approximate replay)
        for _ in range(self.state.turn_number * 3):
            self.rng.random()
        return self.state
