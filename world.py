"""World management — loading rooms, placing items/NPCs, managing exits."""

from __future__ import annotations

import json
from pathlib import Path

from schemas import Exit, Item, NPC, Room, WorldFact


class WorldManager:
    """Handles loading and querying the room/item/NPC graph."""

    def __init__(self) -> None:
        self.rooms: dict[str, Room] = {}
        self.items: dict[str, Item] = {}
        self.npcs: dict[str, NPC] = {}
        self.world_facts: dict[str, WorldFact] = {}

    # ------------------------------------------------------------------
    # Loading
    # ------------------------------------------------------------------

    def load_rooms(self, data_dir: str | Path) -> dict[str, Room]:
        return self._load_entities(data_dir, Room, self.rooms)

    def load_items(self, data_dir: str | Path) -> dict[str, Item]:
        return self._load_entities(data_dir, Item, self.items)

    def load_npcs(self, data_dir: str | Path) -> dict[str, NPC]:
        return self._load_entities(data_dir, NPC, self.npcs)

    def load_world_facts(self, data_dir: str | Path) -> dict[str, WorldFact]:
        """Load all *.json files in `data_dir` as WorldFact entries.

        Each file should be a JSON list (or single object) of WorldFact-shaped
        dicts. Used by the static-fallback path in `ui/app.py:_fallback_static_world`
        to seed the in-game wiki for the test dungeon.
        """
        return self._load_entities(data_dir, WorldFact, self.world_facts)

    def _load_entities(self, data_dir: str | Path, model_cls: type, store: dict) -> dict:
        data_dir = Path(data_dir)
        if not data_dir.exists():
            return store
        for path in data_dir.glob("*.json"):
            data = json.loads(path.read_text())
            entries = data if isinstance(data, list) else [data]
            for entry in entries:
                obj = model_cls.model_validate(entry)
                store[obj.id] = obj
        return store

    # ------------------------------------------------------------------
    # Room queries
    # ------------------------------------------------------------------

    def get_room(self, room_id: str) -> Room | None:
        return self.rooms.get(room_id)

    def get_exits(self, room_id: str, show_hidden: bool = False) -> list[Exit]:
        room = self.rooms.get(room_id)
        if not room:
            return []
        if show_hidden:
            return room.exits
        return [e for e in room.exits if not e.hidden]

    def unlock_exit(self, room_id: str, direction: str, key_item_id: str) -> bool:
        room = self.rooms.get(room_id)
        if not room:
            return False
        for exit_ in room.exits:
            if exit_.direction == direction and exit_.locked and exit_.key_item_id == key_item_id:
                exit_.locked = False
                return True
        return False

    # ------------------------------------------------------------------
    # NPC/Item placement
    # ------------------------------------------------------------------

    def spawn_npc(self, room_id: str, npc_id: str) -> bool:
        room = self.rooms.get(room_id)
        if room and npc_id not in room.npcs:
            room.npcs.append(npc_id)
            return True
        return False

    def remove_npc(self, room_id: str, npc_id: str) -> bool:
        room = self.rooms.get(room_id)
        if room and npc_id in room.npcs:
            room.npcs.remove(npc_id)
            return True
        return False

    def place_item(self, room_id: str, item_id: str) -> bool:
        room = self.rooms.get(room_id)
        if room and item_id not in room.items_on_ground:
            room.items_on_ground.append(item_id)
            return True
        return False

    def remove_item(self, room_id: str, item_id: str) -> bool:
        room = self.rooms.get(room_id)
        if room and item_id in room.items_on_ground:
            room.items_on_ground.remove(item_id)
            return True
        return False
