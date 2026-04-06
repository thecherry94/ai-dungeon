"""Topological validation of generated dungeon skeletons.

Runs after Pydantic parsing in Seeder.generate_skeleton. Catches:
- Orphaned rooms (unreachable from start)
- One-way exits (auto-repaired when cardinal direction)
- Duplicate-direction exits (auto-deduplicated)
- Disconnected islands

Does NOT check locked-door / hidden-passage solvability — those are
Phase B concerns and depend on key placement that hasn't happened yet.
"""

from __future__ import annotations

import logging

from schemas import DungeonSkeleton, RoomConnection

logger = logging.getLogger(__name__)

OPPOSITE = {
    "north": "south", "south": "north",
    "east": "west", "west": "east",
    "up": "down", "down": "up",
    "northeast": "southwest", "southwest": "northeast",
    "northwest": "southeast", "southeast": "northwest",
}


class ConnectivityError(Exception):
    """Raised when a generated dungeon skeleton fails topological checks."""


def deduplicate_exits(skeleton: DungeonSkeleton) -> int:
    """Drop multiple exits in the same direction from one room.

    The engine resolves movement by `next((e for e in exits if e.direction == d), None)`,
    which silently picks the first match — so any second exit in the same direction
    is unreachable. Keep the first, drop the rest. Returns count of removals.
    """
    removed = 0
    for room in skeleton.rooms:
        seen_directions: set[str] = set()
        kept: list[RoomConnection] = []
        for conn in room.connections:
            d = conn.direction.lower()
            if d in seen_directions:
                logger.warning(
                    f"Dropping duplicate {d!r} exit from {room.id!r} "
                    f"(target {conn.target_room_id!r})"
                )
                removed += 1
                continue
            seen_directions.add(d)
            kept.append(conn)
        room.connections = kept
    return removed


def repair_bidirectional(skeleton: DungeonSkeleton) -> int:
    """For every cardinal forward edge missing its reverse, inject the reverse.

    Mutates target rooms' `connections` lists in place. Returns count of injections.

    Only operates on cardinal directions (n/s/e/w/up/down/diagonals). Non-cardinal
    directions (e.g. "through the arch") are skipped — those are treated as
    intentional one-way passages by `validate_skeleton`.

    Skips an injection if the target room already has an exit in the opposite
    direction (which would create a duplicate-direction conflict). Such cases
    are surfaced by `validate_skeleton` instead.

    Repairs are APPENDED, not prepended. Seeder.generate_skeleton snapshots
    the original `connections` lengths BEFORE calling this function so that
    `skeleton_to_rooms`'s lock/hide selection still picks the LLM's original
    first/last exit, not a freshly injected reverse edge.
    """
    rooms_by_id = {r.id: r for r in skeleton.rooms}
    repairs = 0
    for room in skeleton.rooms:
        for conn in list(room.connections):  # snapshot before mutating siblings
            target = rooms_by_id.get(conn.target_room_id)
            if not target:
                continue
            opposite = OPPOSITE.get(conn.direction.lower())
            if opposite is None:
                continue  # non-cardinal, can't infer reverse
            has_pair = any(
                rc.target_room_id == room.id
                and rc.direction.lower() == opposite
                for rc in target.connections
            )
            if has_pair:
                continue
            # Don't inject if target already uses the opposite direction
            # for something else — that would be a duplicate.
            target_uses_opposite = any(
                rc.direction.lower() == opposite for rc in target.connections
            )
            if target_uses_opposite:
                logger.warning(
                    f"Cannot repair {room.id} -{conn.direction}-> {target.id}: "
                    f"target already has a {opposite!r} exit"
                )
                continue
            target.connections.append(RoomConnection(
                direction=opposite,
                target_room_id=room.id,
            ))
            repairs += 1
            logger.info(
                f"Auto-repaired reverse edge: {target.id} -{opposite}-> {room.id}"
            )
    return repairs


def validate_skeleton(skeleton: DungeonSkeleton) -> None:
    """Raise ConnectivityError if skeleton has unfixable structural problems.

    Checks (in order):
    1. Non-empty room list
    2. start_room_id exists in rooms
    3. All rooms reachable from start (BFS, all edges treated as open)
    4. Pair-matched bidirectionality for cardinal directions

    Non-cardinal exits get a free pass on the bidirectionality check —
    they're treated as intentional one-way passages.
    """
    if not skeleton.rooms:
        raise ConnectivityError("skeleton has zero rooms")

    rooms_by_id = {r.id: r for r in skeleton.rooms}

    if skeleton.start_room_id not in rooms_by_id:
        raise ConnectivityError(
            f"start_room_id {skeleton.start_room_id!r} not in rooms"
        )

    # 1. BFS reachability from start
    visited: set[str] = set()
    frontier: list[str] = [skeleton.start_room_id]
    while frontier:
        current = frontier.pop(0)
        if current in visited:
            continue
        visited.add(current)
        for conn in rooms_by_id[current].connections:
            if conn.target_room_id in rooms_by_id and conn.target_room_id not in visited:
                frontier.append(conn.target_room_id)

    unreachable = sorted(set(rooms_by_id) - visited)
    if unreachable:
        raise ConnectivityError(
            f"{len(unreachable)} rooms unreachable from {skeleton.start_room_id!r}: "
            f"{unreachable[:5]}"
        )

    # 2. Pair-matched bidirectionality (cardinal only)
    missing: list[str] = []
    for room in skeleton.rooms:
        for conn in room.connections:
            target = rooms_by_id.get(conn.target_room_id)
            if not target:
                continue
            opposite = OPPOSITE.get(conn.direction.lower())
            if opposite is None:
                continue  # non-cardinal: intentional one-way
            has_pair = any(
                rc.target_room_id == room.id
                and rc.direction.lower() == opposite
                for rc in target.connections
            )
            if not has_pair:
                missing.append(
                    f"{room.id} -{conn.direction}-> {conn.target_room_id}"
                )
    if missing:
        raise ConnectivityError(
            f"{len(missing)} non-bidirectional cardinal exits: {missing[:3]}"
        )
