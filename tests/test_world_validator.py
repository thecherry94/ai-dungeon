"""Pytest tests for world_validator (topological skeleton validation).

Migrated from the standalone case-decorator runner. Same coverage:
15 cases for valid graphs, orphans, islands, duplicate exits, self-loops,
asymmetric pairs, the lock/hide ordering fix, and the hand-authored
test_dungeon.json regression check.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from schemas import DungeonSkeleton, RoomConnection, RoomSkeleton
from world_validator import (
    ConnectivityError,
    deduplicate_exits,
    repair_bidirectional,
    validate_skeleton,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_room(
    room_id: str,
    *connections: tuple[str, str],
    has_locked_door: bool = False,
    has_hidden_passage: bool = False,
) -> RoomSkeleton:
    """Build a RoomSkeleton from (direction, target_id) tuples."""
    return RoomSkeleton(
        id=room_id,
        name=room_id.replace("_", " ").title(),
        tags=["test"],
        connections=[RoomConnection(direction=d, target_room_id=t) for d, t in connections],
        has_locked_door=has_locked_door,
        has_hidden_passage=has_hidden_passage,
    )


def make_skeleton(*rooms: RoomSkeleton, start: str | None = None) -> DungeonSkeleton:
    return DungeonSkeleton(
        rooms=list(rooms),
        start_room_id=start or rooms[0].id,
        theme="test",
    )


# ---------------------------------------------------------------------------
# Cases
# ---------------------------------------------------------------------------


def test_valid_4_room_linear_chain_passes():
    skel = make_skeleton(
        make_room("a", ("east", "b")),
        make_room("b", ("west", "a"), ("east", "c")),
        make_room("c", ("west", "b"), ("east", "d")),
        make_room("d", ("west", "c")),
    )
    repair_bidirectional(skel)
    validate_skeleton(skel)


def test_single_room_with_no_exits_passes():
    skel = make_skeleton(make_room("only"))
    repair_bidirectional(skel)
    validate_skeleton(skel)


def test_two_room_bidirectional_passes_without_repair():
    skel = make_skeleton(
        make_room("a", ("east", "b")),
        make_room("b", ("west", "a")),
    )
    repairs = repair_bidirectional(skel)
    assert repairs == 0
    validate_skeleton(skel)


def test_two_room_one_way_cardinal_is_repaired_then_passes():
    skel = make_skeleton(
        make_room("a", ("east", "b")),
        make_room("b"),  # missing west→a
    )
    repairs = repair_bidirectional(skel)
    assert repairs == 1
    validate_skeleton(skel)
    b = next(r for r in skel.rooms if r.id == "b")
    assert any(c.direction == "west" and c.target_room_id == "a" for c in b.connections)


def test_two_room_one_way_non_cardinal_passes_intentional_one_way():
    skel = make_skeleton(
        make_room("a", ("through_arch", "b")),
        make_room("b"),  # no reverse — non-cardinal so we don't require one
    )
    repairs = repair_bidirectional(skel)
    assert repairs == 0, "non-cardinal should not be auto-repaired"
    validate_skeleton(skel)


def test_orphan_room_fails_with_reachability_error():
    skel = make_skeleton(
        make_room("a", ("east", "b")),
        make_room("b", ("west", "a")),
        make_room("orphan"),  # no edges in or out
    )
    repair_bidirectional(skel)
    with pytest.raises(ConnectivityError, match="unreachable"):
        validate_skeleton(skel)


def test_two_disconnected_islands_fails():
    skel = make_skeleton(
        make_room("a", ("east", "b")),
        make_room("b", ("west", "a")),
        make_room("c", ("east", "d")),
        make_room("d", ("west", "c")),
    )
    repair_bidirectional(skel)
    with pytest.raises(ConnectivityError, match="unreachable"):
        validate_skeleton(skel)


def test_empty_skeleton_fails():
    # Pydantic requires start_room_id, so we have to fake it
    skel = DungeonSkeleton(rooms=[], start_room_id="ghost", theme="test")
    with pytest.raises(ConnectivityError, match="zero rooms"):
        validate_skeleton(skel)


def test_start_room_id_pointing_to_nonexistent_room_fails():
    skel = DungeonSkeleton(
        rooms=[make_room("real")],
        start_room_id="ghost",
        theme="test",
    )
    with pytest.raises(ConnectivityError, match="not in rooms"):
        validate_skeleton(skel)


def test_exact_duplicate_exits_get_deduped_valid_graph_passes():
    skel = make_skeleton(
        make_room("a", ("north", "b"), ("north", "b")),  # exact duplicate
        make_room("b", ("south", "a")),
    )
    removed = deduplicate_exits(skel)
    assert removed == 1
    repair_bidirectional(skel)
    validate_skeleton(skel)


def test_duplicate_direction_different_target_dedup_surfaces_orphan():
    """Two `north` exits to different rooms — dedup keeps the first and drops
    the second, which orphans the second target. This is correct: the original
    graph was already broken (engine would never reach the second target)."""
    skel = make_skeleton(
        make_room("a", ("north", "b"), ("north", "c")),
        make_room("b", ("south", "a")),
        make_room("c", ("south", "a")),
    )
    removed = deduplicate_exits(skel)
    assert removed == 1
    repair_bidirectional(skel)
    with pytest.raises(ConnectivityError, match="unreachable"):
        validate_skeleton(skel)


def test_self_loop_on_a_single_room_passes():
    skel = make_skeleton(
        make_room("a", ("north", "a")),  # self-loop only
    )
    repair_bidirectional(skel)
    # Self-loop a→north→a needs a→south→a as the reverse pair. Repair adds it.
    a = next(r for r in skel.rooms if r.id == "a")
    has_south_loop = any(
        c.direction == "south" and c.target_room_id == "a" for c in a.connections
    )
    assert has_south_loop, "self-loop should get its reverse injected"
    validate_skeleton(skel)


def test_validator_pair_match_flags_asymmetric_edges_if_repair_is_skipped():
    """Tests validator strictness directly. Normally repair runs first
    and would fix this case, but pair-match is the safety net."""
    skel = make_skeleton(
        make_room("a", ("north", "b")),
        make_room("b", ("east", "a")),  # mismatched: should be south→a
    )
    # Skip repair — directly validate to test pair-match strictness
    with pytest.raises(ConnectivityError, match="non-bidirectional"):
        validate_skeleton(skel)


def test_lock_hide_ordering_preserved_when_repair_adds_reverse_edges():
    """Test the snapshot-original-counts fix in seeder.skeleton_to_rooms.

    Setup: Room 'crypt' originally has 1 connection [west→shrine] with
    has_hidden_passage=True. After repair adds a reverse from another room,
    crypt.connections becomes [west→shrine, south→tomb] (2 entries).
    The hidden flag should still apply to the LLM's original last entry
    (index 0 = west→shrine), not the new last entry (index 1 = south→tomb).
    """
    from seeder import Seeder

    crypt = make_room("crypt", ("west", "shrine"), has_hidden_passage=True)
    shrine = make_room("shrine", ("east", "crypt"))
    tomb = make_room("tomb", ("north", "crypt"))  # missing reverse

    skel = make_skeleton(crypt, shrine, tomb, start="shrine")

    # Simulate Seeder snapshot
    seeder_like = type("S", (), {})()
    seeder_like._original_connection_counts = {r.id: len(r.connections) for r in skel.rooms}
    assert seeder_like._original_connection_counts["crypt"] == 1

    # Now repair — this should add south→crypt via tomb's reverse
    repair_bidirectional(skel)
    crypt_after = next(r for r in skel.rooms if r.id == "crypt")
    assert len(crypt_after.connections) == 2

    # Now call skeleton_to_rooms via the real Seeder method.
    # Can't easily instantiate Seeder (needs a Narrator), so we call as unbound.
    rooms = Seeder.skeleton_to_rooms(seeder_like, skel)

    # The crypt's hidden exit should be the LLM's original last (index 0 = west→shrine)
    crypt_room = rooms["crypt"]
    hidden_exits = [e for e in crypt_room.exits if e.hidden]
    assert len(hidden_exits) == 1
    assert hidden_exits[0].direction == "west"
    assert hidden_exits[0].target_room_id == "shrine"


def test_hand_authored_test_dungeon_json_validates_clean(project_root):
    """Reverse-construct a DungeonSkeleton from the static fallback dungeon
    and verify it passes the validator. Catches future regressions in the
    hand-authored data."""
    path = project_root / "data" / "rooms" / "test_dungeon.json"
    if not path.exists():
        pytest.skip(f"{path} missing")

    data = json.loads(path.read_text())
    rooms_data = data if isinstance(data, list) else data.get("rooms", [])
    if not rooms_data:
        pytest.skip("test_dungeon.json is empty")

    rooms: list[RoomSkeleton] = []
    for r in rooms_data:
        conns = [
            RoomConnection(direction=e["direction"], target_room_id=e["target_room_id"])
            for e in r.get("exits", [])
        ]
        rooms.append(RoomSkeleton(
            id=r["id"],
            name=r.get("name", r["id"]),
            tags=r.get("tags", []),
            connections=conns,
        ))

    # Hand-authored fallback uses entrance_hall as the start (see ui/app.py:185)
    start = "entrance_hall" if any(r.id == "entrance_hall" for r in rooms) else rooms[0].id
    skel = DungeonSkeleton(rooms=rooms, start_room_id=start, theme="static fallback")

    # The fallback has hidden exits but they're still in the connection list,
    # so BFS reaches them. Bidirectionality should hold.
    validate_skeleton(skel)
