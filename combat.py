"""Turn-based tactical combat system with initiative and action economy."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from schemas import (
    CombatAction, CombatState, Combatant, ItemType, LootEntry, NPC,
)

if TYPE_CHECKING:
    from engine import GameEngine


DEFEND_AC_BONUS = 4
FLEE_BASE_DC = 10


@dataclass
class AttackResult:
    attacker: str
    defender: str
    roll: int
    needed: int
    hit: bool
    damage: int = 0
    damage_type: str = ""
    defender_killed: bool = False


@dataclass
class CombatResult:
    action: CombatAction
    actor: str
    success: bool
    message: str
    attack_result: AttackResult | None = None
    fled: bool = False
    item_used: str | None = None


@dataclass
class CombatOutcome:
    victory: bool = False
    defeat: bool = False
    fled: bool = False
    loot: list[str] | None = None  # item IDs


class CombatManager:
    """Manages turn-based tactical combat. All rolls via engine's seeded RNG."""

    def initiate_combat(self, engine: GameEngine, enemy_ids: list[str]) -> CombatState:
        """Roll initiative, create combat state, sort by initiative."""
        assert engine.state
        combatants: list[Combatant] = []

        # Player
        player_init = engine.roll_d20() + engine.state.player.stats.modifier("dexterity")
        combatants.append(Combatant(
            id="player",
            name=engine.state.player.name,
            is_player=True,
            initiative_roll=player_init,
        ))

        # Enemies
        for npc_id in enemy_ids:
            if npc_id in engine.state.npcs:
                npc = engine.state.npcs[npc_id]
                npc_init = engine.roll_d20() + npc.stats.modifier("dexterity")
                combatants.append(Combatant(
                    id=npc_id,
                    name=npc.name,
                    is_player=False,
                    initiative_roll=npc_init,
                ))

        # Sort by initiative (highest first), break ties with DEX
        combatants.sort(key=lambda c: c.initiative_roll, reverse=True)

        combat = CombatState(combatants=combatants)
        engine.state.combat = combat
        return combat

    def execute_player_action(
        self,
        engine: GameEngine,
        action: CombatAction,
        target_id: str | None = None,
        item_id: str | None = None,
    ) -> CombatResult:
        """Execute the player's combat action."""
        assert engine.state and engine.state.combat

        if action == CombatAction.ATTACK:
            return self._do_attack(engine, "player", target_id or self._first_living_enemy(engine))
        elif action == CombatAction.DEFEND:
            return self._do_defend(engine, "player")
        elif action == CombatAction.USE_ITEM:
            return self._do_use_item(engine, item_id)
        elif action == CombatAction.FLEE:
            return self._do_flee(engine)
        return CombatResult(action=action, actor="player", success=False, message="Invalid action.")

    def execute_enemy_turn(self, engine: GameEngine, npc_id: str) -> CombatResult:
        """Simple deterministic enemy AI."""
        assert engine.state and engine.state.combat
        npc = engine.state.npcs.get(npc_id)
        if not npc or npc.hp <= 0:
            return CombatResult(
                action=CombatAction.DEFEND, actor=npc_id,
                success=True, message=f"{npc.name if npc else npc_id} is dead.",
            )

        # AI: if HP < 25%, 30% chance to defend. Otherwise attack.
        hp_ratio = npc.hp / npc.max_hp if npc.max_hp > 0 else 1.0
        if hp_ratio < 0.25 and engine.rng.random() < 0.3:
            return self._do_defend(engine, npc_id)

        return self._do_attack(engine, npc_id, "player")

    def process_round(self, engine: GameEngine, player_action: CombatAction, **kwargs) -> list[CombatResult]:
        """Process a full combat round. Returns results for each combatant's action."""
        assert engine.state and engine.state.combat
        combat = engine.state.combat
        results: list[CombatResult] = []

        # Reset defending at round start
        for c in combat.combatants:
            c.is_defending = False
            c.temp_ac_bonus = 0

        for combatant in combat.combatants:
            if not combat.is_active:
                break

            if combatant.is_player:
                result = self.execute_player_action(
                    engine, player_action,
                    target_id=kwargs.get("target_id"),
                    item_id=kwargs.get("item_id"),
                )
            else:
                # Skip dead enemies
                npc = engine.state.npcs.get(combatant.id)
                if npc and npc.hp <= 0:
                    continue
                result = self.execute_enemy_turn(engine, combatant.id)

            results.append(result)

            # Check for combat end after each action
            outcome = self.check_combat_end(engine)
            if outcome:
                if outcome.victory and outcome.loot:
                    for lid in outcome.loot:
                        engine.state.player.inventory.append(lid)
                break

        combat.round_number += 1
        return results

    # ------------------------------------------------------------------
    # Combat actions
    # ------------------------------------------------------------------

    def _do_attack(self, engine: GameEngine, attacker_id: str, defender_id: str) -> CombatResult:
        assert engine.state
        is_player = attacker_id == "player"

        # Get attacker stats
        if is_player:
            atk_mod = engine.state.player.stats.modifier("strength")
            weapon_id = engine.state.player.equipped_weapon
            atk_name = engine.state.player.name
        else:
            npc = engine.state.npcs[attacker_id]
            atk_mod = npc.stats.modifier("strength")
            weapon_id = npc.equipped_weapon
            atk_name = npc.name

        # Weapon bonuses
        atk_bonus = 0
        damage_dice = "1d4"  # unarmed
        damage_bonus = 0
        damage_type = "bludgeoning"
        if weapon_id and weapon_id in engine.state.items:
            weapon = engine.state.items[weapon_id]
            if weapon.weapon_stats:
                atk_bonus = weapon.weapon_stats.attack_bonus
                damage_dice = weapon.weapon_stats.damage_dice
                damage_bonus = weapon.weapon_stats.damage_bonus
                damage_type = weapon.weapon_stats.damage_type.value

        # Get defender AC
        if defender_id == "player":
            def_ac = engine.state.player.ac
            def_name = engine.state.player.name
        else:
            def_npc = engine.state.npcs[defender_id]
            def_ac = def_npc.ac
            def_name = def_npc.name

        # Check defending bonus
        combat = engine.state.combat
        if combat:
            def_combatant = next((c for c in combat.combatants if c.id == defender_id), None)
            if def_combatant and def_combatant.is_defending:
                def_ac += def_combatant.temp_ac_bonus

        # Roll to hit
        roll = engine.roll_d20()
        total_atk = roll + atk_mod + atk_bonus
        hit = total_atk >= def_ac

        attack_result = AttackResult(
            attacker=atk_name, defender=def_name,
            roll=total_atk, needed=def_ac, hit=hit,
            damage_type=damage_type,
        )

        if hit:
            damage = engine.roll(damage_dice) + damage_bonus + atk_mod
            damage = max(damage, 1)
            engine.apply_damage(defender_id, damage)
            attack_result.damage = damage

            # Check if defender died
            if defender_id == "player":
                attack_result.defender_killed = engine.state.player.hp <= 0
            else:
                attack_result.defender_killed = engine.state.npcs[defender_id].hp <= 0

            msg = f"{atk_name} hits {def_name} for {damage} {damage_type} damage!"
            if attack_result.defender_killed:
                msg += f" {def_name} falls!"
        else:
            msg = f"{atk_name} attacks {def_name} but misses. (rolled {total_atk} vs AC {def_ac})"

        return CombatResult(
            action=CombatAction.ATTACK, actor=attacker_id,
            success=hit, message=msg, attack_result=attack_result,
        )

    def _do_defend(self, engine: GameEngine, combatant_id: str) -> CombatResult:
        assert engine.state and engine.state.combat
        combatant = next(
            (c for c in engine.state.combat.combatants if c.id == combatant_id), None,
        )
        if combatant:
            combatant.is_defending = True
            combatant.temp_ac_bonus = DEFEND_AC_BONUS

        name = combatant.name if combatant else combatant_id
        return CombatResult(
            action=CombatAction.DEFEND, actor=combatant_id,
            success=True, message=f"{name} takes a defensive stance. (+{DEFEND_AC_BONUS} AC)",
        )

    def _do_use_item(self, engine: GameEngine, item_id: str | None) -> CombatResult:
        assert engine.state
        if not item_id or item_id not in engine.state.player.inventory:
            return CombatResult(
                action=CombatAction.USE_ITEM, actor="player",
                success=False, message="No item to use.",
            )
        from schemas import ActionType, Action
        action = Action(action_type=ActionType.USE_ITEM, label="", target=item_id)
        result = engine._handle_use_item(action)
        return CombatResult(
            action=CombatAction.USE_ITEM, actor="player",
            success=result.success, message=result.message,
            item_used=item_id,
        )

    def _do_flee(self, engine: GameEngine) -> CombatResult:
        assert engine.state and engine.state.combat
        enemy_count = sum(
            1 for c in engine.state.combat.combatants
            if not c.is_player and c.id in engine.state.npcs and engine.state.npcs[c.id].hp > 0
        )
        dc = FLEE_BASE_DC + enemy_count * 2
        roll, success = engine.stat_check("dexterity", dc)

        if success:
            engine.state.combat.is_active = False
            engine.state.combat = None
            return CombatResult(
                action=CombatAction.FLEE, actor="player",
                success=True, message=f"You escape! (rolled {roll} vs DC {dc})",
                fled=True,
            )
        return CombatResult(
            action=CombatAction.FLEE, actor="player",
            success=False, message=f"Failed to flee! (rolled {roll} vs DC {dc})",
        )

    # ------------------------------------------------------------------
    # End conditions
    # ------------------------------------------------------------------

    def check_combat_end(self, engine: GameEngine) -> CombatOutcome | None:
        assert engine.state
        if not engine.state.combat or not engine.state.combat.is_active:
            return None

        # Defeat
        if engine.state.player.hp <= 0:
            engine.state.combat.is_active = False
            engine.state.game_over = True
            return CombatOutcome(defeat=True)

        # Victory — all enemies dead
        all_dead = all(
            engine.state.npcs[c.id].hp <= 0
            for c in engine.state.combat.combatants
            if not c.is_player and c.id in engine.state.npcs
        )
        if all_dead:
            engine.state.combat.is_active = False
            loot = self._roll_loot(engine)
            engine.state.combat = None
            return CombatOutcome(victory=True, loot=loot)

        return None

    def _roll_loot(self, engine: GameEngine) -> list[str]:
        assert engine.state and engine.state.combat
        loot: list[str] = []
        for c in engine.state.combat.combatants:
            if c.is_player:
                continue
            npc = engine.state.npcs.get(c.id)
            if not npc or npc.hp > 0:
                continue
            for entry in npc.loot_table:
                if engine.rng.random() < entry.drop_chance:
                    loot.append(entry.item_id)
        return loot

    def _first_living_enemy(self, engine: GameEngine) -> str:
        assert engine.state and engine.state.combat
        for c in engine.state.combat.combatants:
            if not c.is_player and c.id in engine.state.npcs and engine.state.npcs[c.id].hp > 0:
                return c.id
        return ""
