"""Regression tests for Narrator._normalize_skeleton.

Each case mirrors a specific LLM output quirk observed in the wild. The
tests call the normalizer on a raw dict, then validate the result against
the DungeonSkeleton schema — so any drift between the normalizer and the
schema contract shows up immediately.
"""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from narrator import Narrator
from schemas import DungeonSkeleton, NarratorConfig


@pytest.fixture
def narrator():
    """Bare narrator instance for calling _normalize_skeleton directly.

    Uses a fake OpenRouter config so no backend is contacted.
    """
    config = NarratorConfig(backend="openrouter", model="test", api_key="fake")
    return Narrator(config, random.Random(0), Path("."))


# ---------------------------------------------------------------------------
# Envelope unwrapping
# ---------------------------------------------------------------------------


def test_unwrap_dungeon_envelope(narrator):
    """The exact LLM output shape that crashed the live run —
    `{"dungeon": {"rooms": [...], "name": "...", "theme": "..."}}` with
    no `rooms` at the top level."""
    payload = {
        "dungeon": {
            "name": "The Sunken Ossuary",
            "theme": "dark fantasy dungeon",
            "rooms": [
                {
                    "id": "crumbling_entrance",
                    "name": "Crumbling Entrance",
                    "tags": ["entrance"],
                    "connections": [
                        {"direction": "north", "target": "skeletal_passage"}
                    ],
                    "hostile_npc": False,
                    "items": True,
                    "locked_door": False,
                    "hidden_passage": False,
                },
                {
                    "id": "skeletal_passage",
                    "name": "Skeletal Passage",
                    "tags": ["cramped"],
                    "connections": [
                        {"direction": "south", "target": "crumbling_entrance"}
                    ],
                    "hostile_npc": True,
                    "items": False,
                    "locked_door": False,
                    "hidden_passage": False,
                },
            ],
        }
    }
    data = narrator._normalize_skeleton(payload)
    skel = DungeonSkeleton.model_validate(data)
    assert len(skel.rooms) == 2
    assert skel.start_room_id == "crumbling_entrance"


def test_unwrap_skeleton_envelope(narrator):
    payload = {"skeleton": {"rooms": [{"id": "a", "name": "A"}]}}
    data = narrator._normalize_skeleton(payload)
    skel = DungeonSkeleton.model_validate(data)
    assert len(skel.rooms) == 1
    assert skel.start_room_id == "a"


def test_unwrap_output_envelope(narrator):
    payload = {"output": {"rooms": [{"id": "a", "name": "A"}]}}
    data = narrator._normalize_skeleton(payload)
    skel = DungeonSkeleton.model_validate(data)
    assert len(skel.rooms) == 1


def test_does_not_unwrap_if_rooms_already_present(narrator):
    """If the top-level already has `rooms`, we don't try to unwrap."""
    payload = {
        "rooms": [{"id": "a", "name": "A"}],
        "dungeon": "some sibling value",
    }
    data = narrator._normalize_skeleton(payload)
    skel = DungeonSkeleton.model_validate(data)
    assert skel.rooms[0].id == "a"


# ---------------------------------------------------------------------------
# Room field aliases
# ---------------------------------------------------------------------------


def test_hostile_npc_alias(narrator):
    payload = {
        "rooms": [
            {"id": "a", "name": "A", "hostile_npc": True},
            {"id": "b", "name": "B", "hostile_npc": False},
        ]
    }
    data = narrator._normalize_skeleton(payload)
    skel = DungeonSkeleton.model_validate(data)
    assert skel.rooms[0].has_npc is True
    assert skel.rooms[1].has_npc is False


def test_locked_door_and_hidden_passage_aliases(narrator):
    payload = {
        "rooms": [
            {
                "id": "a",
                "name": "A",
                "locked_door": True,
                "hidden_passage": True,
            }
        ]
    }
    data = narrator._normalize_skeleton(payload)
    skel = DungeonSkeleton.model_validate(data)
    assert skel.rooms[0].has_locked_door is True
    assert skel.rooms[0].has_hidden_passage is True


def test_items_bool_alias(narrator):
    """`items: True` (bool, not list) aliases to `has_items: True`."""
    payload = {"rooms": [{"id": "a", "name": "A", "items": True}]}
    data = narrator._normalize_skeleton(payload)
    skel = DungeonSkeleton.model_validate(data)
    assert skel.rooms[0].has_items is True


def test_items_list_sets_has_items_from_non_empty(narrator):
    """`items: [...]` (list) sets has_items based on whether the list is
    non-empty. The list itself is silently dropped by Pydantic's extra=ignore."""
    payload = {
        "rooms": [
            {"id": "a", "name": "A", "items": [{"name": "sword"}, {"name": "potion"}]},
            {"id": "b", "name": "B", "items": []},
        ]
    }
    data = narrator._normalize_skeleton(payload)
    skel = DungeonSkeleton.model_validate(data)
    assert skel.rooms[0].has_items is True
    assert skel.rooms[1].has_items is False


def test_has_items_respected_if_already_present(narrator):
    """If the room already has `has_items`, the `items` alias is ignored."""
    payload = {
        "rooms": [
            {"id": "a", "name": "A", "has_items": True, "items": False}
        ]
    }
    data = narrator._normalize_skeleton(payload)
    skel = DungeonSkeleton.model_validate(data)
    assert skel.rooms[0].has_items is True


# ---------------------------------------------------------------------------
# Connection target aliases
# ---------------------------------------------------------------------------


def test_connection_target_alias(narrator):
    """LLMs commonly emit `target` instead of `target_room_id`."""
    payload = {
        "rooms": [
            {
                "id": "a",
                "name": "A",
                "connections": [{"direction": "north", "target": "b"}],
            },
            {"id": "b", "name": "B"},
        ]
    }
    data = narrator._normalize_skeleton(payload)
    skel = DungeonSkeleton.model_validate(data)
    assert skel.rooms[0].connections[0].target_room_id == "b"


def test_connection_to_alias(narrator):
    """Alternate alias: `to` instead of `target_room_id`."""
    payload = {
        "rooms": [
            {
                "id": "a",
                "name": "A",
                "connections": [{"direction": "north", "to": "b"}],
            },
            {"id": "b", "name": "B"},
        ]
    }
    data = narrator._normalize_skeleton(payload)
    skel = DungeonSkeleton.model_validate(data)
    assert skel.rooms[0].connections[0].target_room_id == "b"


def test_connection_dict_format_preserved(narrator):
    """`connections: {"north": "b"}` dict format still works."""
    payload = {
        "rooms": [
            {
                "id": "a",
                "name": "A",
                "connections": {"north": "b"},
            },
            {"id": "b", "name": "B"},
        ]
    }
    data = narrator._normalize_skeleton(payload)
    skel = DungeonSkeleton.model_validate(data)
    assert skel.rooms[0].connections[0].direction == "north"
    assert skel.rooms[0].connections[0].target_room_id == "b"


# ---------------------------------------------------------------------------
# start_room_id synthesis
# ---------------------------------------------------------------------------


def test_start_room_id_synthesized_from_first_room(narrator):
    payload = {"rooms": [{"id": "first", "name": "First"}, {"id": "second", "name": "Second"}]}
    data = narrator._normalize_skeleton(payload)
    skel = DungeonSkeleton.model_validate(data)
    assert skel.start_room_id == "first"


def test_start_room_id_respected_if_already_present(narrator):
    payload = {
        "rooms": [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}],
        "start_room_id": "b",
    }
    data = narrator._normalize_skeleton(payload)
    skel = DungeonSkeleton.model_validate(data)
    assert skel.start_room_id == "b"


# ---------------------------------------------------------------------------
# Plain list fallback
# ---------------------------------------------------------------------------


def test_plain_list_is_wrapped(narrator):
    payload = [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}]
    data = narrator._normalize_skeleton(payload)
    skel = DungeonSkeleton.model_validate(data)
    assert len(skel.rooms) == 2
    assert skel.start_room_id == "a"


# ---------------------------------------------------------------------------
# Numeric id coercion
# ---------------------------------------------------------------------------


def test_numeric_id_slugified_from_name(narrator):
    """LLMs sometimes emit integer room IDs. We coerce them to slugs."""
    payload = {
        "rooms": [
            {"id": 1, "name": "Crypt of Bones"},
            {"id": 2, "name": "Echoing Hall"},
        ]
    }
    data = narrator._normalize_skeleton(payload)
    skel = DungeonSkeleton.model_validate(data)
    assert skel.rooms[0].id == "crypt_of_bones"
    assert skel.rooms[1].id == "echoing_hall"
