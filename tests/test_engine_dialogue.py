"""Pytest tests for engine.py NPC dialogue methods (Step 2 of the dialogue plan).

Covers:
- TALK action handler (success, hostile NPC, missing NPC, missing target)
- Turn ticking on TALK (one game turn per conversation, not per question)
- query_npc_dialogue knowledge filter (tag intersection, explicit override,
  empty audience tags as common knowledge, disposition tier gate)
- mark_facts_told (set semantics, hallucinated ID drop, global discovered flag)
- _disposition_word mapping
- new_game world_facts param + save/load round-trip with populated facts
- told_summary intersection bound (doesn't grow with conversation length)
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from engine import GameEngine
from schemas import (
    Action, ActionType, NPC, Room, Stats, WorldFact,
)


# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------

def _stats() -> Stats:
    return Stats(
        strength=10, dexterity=10, constitution=10,
        intelligence=10, wisdom=10, charisma=10,
    )


def _hermit(disposition: int = 10, **kwargs) -> NPC:
    return NPC(
        id="hermit",
        name="Old Hermit",
        hostile=False,
        voice="terse and bitter",
        knowledge_tags=["scholar", "self"],
        disposition=disposition,
        **kwargs,
    )


def _rat() -> NPC:
    return NPC(id="rat", name="Rat Swarm", hostile=True)


def _start_room(npc_ids: list[str] | None = None) -> Room:
    return Room(id="start", name="Start", npcs=npc_ids or [])


def _basic_facts() -> dict[str, WorldFact]:
    return {
        "fact_self": WorldFact(
            id="fact_self",
            subject="hermit",
            category="person",
            text="I have lived here for forty years.",
            audience_tags=["self"],
            importance=2,
        ),
        "fact_history": WorldFact(
            id="fact_history",
            subject="catacombs",
            category="history",
            text="The catacombs were sealed during the Long Eclipse.",
            audience_tags=["scholar", "history"],
            importance=3,
        ),
        "fact_secret": WorldFact(
            id="fact_secret",
            subject="dragon",
            category="rumor",
            text="A dragon sleeps in the eastern crypt.",
            audience_tags=["scholar"],
            importance=5,
        ),
        "fact_common": WorldFact(
            id="fact_common",
            subject="weather",
            category="rumor",
            text="It rains often above ground.",
            audience_tags=[],   # empty = common knowledge
            importance=1,
        ),
    }


@pytest.fixture
def engine_with_npcs():
    """Engine seeded with one friendly + one hostile NPC and 4 facts."""
    engine = GameEngine(seed=1)
    hermit = _hermit()
    rat = _rat()
    room = _start_room(npc_ids=["hermit", "rat"])
    engine.new_game(
        player_name="Tester",
        stats=_stats(),
        rooms={"start": room},
        items={},
        npcs={"hermit": hermit, "rat": rat},
        start_room="start",
        world_facts=_basic_facts(),
    )
    return engine


def _candidate(fid: str, audience: list[str], importance: int) -> dict:
    """Build a wiki search candidate dict (mimics WikiStore.search output)."""
    return {
        "id": fid,
        "subject": fid,
        "text": "...",
        "category": "test",
        "audience_tags": audience,
        "importance": importance,
        "score": -1.0,
    }


# ---------------------------------------------------------------------------
# TALK action handler
# ---------------------------------------------------------------------------


def test_talk_friendly_npc_returns_dialogue_mode_signal(engine_with_npcs):
    result = engine_with_npcs.process_action(
        Action(action_type=ActionType.TALK, label="Talk", target="hermit")
    )
    assert result.success
    assert result.details["dialogue_mode"] is True
    assert result.details["npc_id"] == "hermit"
    assert "speaking with Old Hermit" in result.message


def test_talk_advances_one_turn(engine_with_npcs):
    """One TALK action = one game turn, regardless of how many questions follow."""
    assert engine_with_npcs.state.turn_number == 0
    engine_with_npcs.process_action(
        Action(action_type=ActionType.TALK, label="Talk", target="hermit")
    )
    assert engine_with_npcs.state.turn_number == 1


def test_talk_hostile_npc_fails(engine_with_npcs):
    result = engine_with_npcs.process_action(
        Action(action_type=ActionType.TALK, label="Talk", target="rat")
    )
    assert not result.success
    assert "won't speak" in result.message


def test_talk_unknown_npc_fails(engine_with_npcs):
    result = engine_with_npcs.process_action(
        Action(action_type=ActionType.TALK, label="Talk", target="ghost")
    )
    assert not result.success
    assert "no one called" in result.message


def test_talk_no_target_fails(engine_with_npcs):
    result = engine_with_npcs.process_action(
        Action(action_type=ActionType.TALK, label="Talk", target=None)
    )
    assert not result.success


# ---------------------------------------------------------------------------
# query_npc_dialogue — knowledge filter
# ---------------------------------------------------------------------------


def test_query_returns_facts_matching_knowledge_tags(engine_with_npcs):
    """Hermit (knowledge_tags=['scholar', 'self'], disposition=10) knows
    facts whose audience_tags overlap with his tags AND are common-tier."""
    candidates = [
        _candidate("fact_self", ["self"], 2),         # ✓ overlap, importance ≤ 3
        _candidate("fact_history", ["scholar"], 3),    # ✓ overlap, importance ≤ 3
        _candidate("fact_other", ["veteran"], 2),      # ✗ no overlap
    ]
    info = engine_with_npcs.query_npc_dialogue("hermit", candidates)
    ids = {f["id"] for f in info["filtered_facts"]}
    assert ids == {"fact_self", "fact_history"}
    assert info["disposition_word"] == "neutral"


def test_query_disposition_friendly_unlocks_high_importance(engine_with_npcs):
    """Friendly NPC (disposition >= 30) shares all importance levels."""
    engine_with_npcs.state.npcs["hermit"].disposition = 50
    candidates = [
        _candidate("fact_low", ["scholar"], 2),
        _candidate("fact_high", ["scholar"], 5),
    ]
    info = engine_with_npcs.query_npc_dialogue("hermit", candidates)
    ids = {f["id"] for f in info["filtered_facts"]}
    assert ids == {"fact_low", "fact_high"}
    assert info["disposition_word"] == "friendly"


def test_query_disposition_neutral_caps_importance_at_3(engine_with_npcs):
    candidates = [
        _candidate("fact_low", ["scholar"], 2),
        _candidate("fact_mid", ["scholar"], 3),
        _candidate("fact_high", ["scholar"], 4),
        _candidate("fact_huge", ["scholar"], 5),
    ]
    info = engine_with_npcs.query_npc_dialogue("hermit", candidates)
    ids = {f["id"] for f in info["filtered_facts"]}
    assert ids == {"fact_low", "fact_mid"}


def test_query_known_fact_ids_explicit_override(engine_with_npcs):
    """A fact in known_fact_ids passes the filter regardless of audience_tags
    OR disposition tier. Explicit overrides win."""
    engine_with_npcs.state.npcs["hermit"].known_fact_ids = ["fact_secret"]
    candidates = [
        _candidate("fact_secret", ["faction_only"], 5),  # would normally fail both gates
    ]
    info = engine_with_npcs.query_npc_dialogue("hermit", candidates)
    assert {f["id"] for f in info["filtered_facts"]} == {"fact_secret"}


def test_query_empty_audience_tags_is_common_knowledge(engine_with_npcs):
    """Facts with empty audience_tags pass the filter for any (non-hostile)
    NPC. Importance gate still applies."""
    candidates = [
        _candidate("fact_common_low", [], 1),    # ✓ common knowledge, low importance
        _candidate("fact_common_high", [], 5),   # ✗ common knowledge but disposition < 30
    ]
    info = engine_with_npcs.query_npc_dialogue("hermit", candidates)
    ids = {f["id"] for f in info["filtered_facts"]}
    assert ids == {"fact_common_low"}


def test_query_hostile_npc_returns_error(engine_with_npcs):
    info = engine_with_npcs.query_npc_dialogue("rat", [])
    assert "error" in info


def test_query_unknown_npc_returns_error(engine_with_npcs):
    info = engine_with_npcs.query_npc_dialogue("ghost", [])
    assert "error" in info


# ---------------------------------------------------------------------------
# mark_facts_told
# ---------------------------------------------------------------------------


def test_mark_facts_told_adds_to_npc_set_and_global_discovered(engine_with_npcs):
    engine_with_npcs.mark_facts_told("hermit", ["fact_self", "fact_history"])
    npc = engine_with_npcs.state.npcs["hermit"]
    assert npc.told_player == {"fact_self", "fact_history"}
    assert engine_with_npcs.state.world_facts["fact_self"].discovered is True
    assert engine_with_npcs.state.world_facts["fact_history"].discovered is True


def test_mark_facts_told_silently_drops_unknown_ids(engine_with_npcs):
    """LLM may hallucinate fact IDs in its USED tail. Drop them, don't crash."""
    engine_with_npcs.mark_facts_told("hermit", ["fact_self", "ghost_fact"])
    npc = engine_with_npcs.state.npcs["hermit"]
    assert npc.told_player == {"fact_self"}
    # ghost_fact is not in world_facts, so it shouldn't appear anywhere
    assert "ghost_fact" not in engine_with_npcs.state.world_facts


def test_mark_facts_told_dedupes_via_set_semantics(engine_with_npcs):
    engine_with_npcs.mark_facts_told("hermit", ["fact_self"])
    engine_with_npcs.mark_facts_told("hermit", ["fact_self", "fact_history"])
    npc = engine_with_npcs.state.npcs["hermit"]
    assert npc.told_player == {"fact_self", "fact_history"}


def test_mark_facts_told_unknown_npc_is_no_op(engine_with_npcs):
    """Defensive: caller passing a stale npc_id shouldn't crash."""
    engine_with_npcs.mark_facts_told("ghost", ["fact_self"])  # no exception


# ---------------------------------------------------------------------------
# told_summary intersection bound
# ---------------------------------------------------------------------------


def test_told_summary_only_intersects_with_current_candidates(engine_with_npcs):
    """If the NPC has revealed 5 facts but only 2 overlap with the current
    query candidates, told_summary should contain only those 2 — not all 5.
    This bounds the prompt budget regardless of conversation length."""
    npc = engine_with_npcs.state.npcs["hermit"]
    # Pretend the hermit has told the player 5 things in past turns
    npc.told_player = {"fact_a", "fact_b", "fact_c", "fact_d", "fact_e"}
    # The current query only returns 2 candidates that intersect
    candidates = [
        _candidate("fact_a", ["scholar"], 2),
        _candidate("fact_b", ["scholar"], 2),
        _candidate("fact_z", ["scholar"], 2),  # not in told_player
    ]
    info = engine_with_npcs.query_npc_dialogue("hermit", candidates)
    assert set(info["told_summary"]) == {"fact_a", "fact_b"}
    assert "fact_c" not in info["told_summary"]
    assert "fact_d" not in info["told_summary"]


# ---------------------------------------------------------------------------
# _disposition_word
# ---------------------------------------------------------------------------


def test_disposition_word_buckets():
    engine = GameEngine(seed=0)
    assert engine._disposition_word(-50) == "wary"
    assert engine._disposition_word(-1) == "wary"
    assert engine._disposition_word(0) == "neutral"
    assert engine._disposition_word(15) == "neutral"
    assert engine._disposition_word(29) == "neutral"
    assert engine._disposition_word(30) == "friendly"
    assert engine._disposition_word(100) == "friendly"


# ---------------------------------------------------------------------------
# new_game + save/load with world_facts
# ---------------------------------------------------------------------------


def test_new_game_accepts_world_facts_param():
    engine = GameEngine(seed=0)
    facts = _basic_facts()
    state = engine.new_game(
        player_name="T",
        stats=_stats(),
        rooms={"start": _start_room()},
        items={},
        npcs={},
        start_room="start",
        world_facts=facts,
    )
    assert state.world_facts == facts


def test_new_game_world_facts_defaults_to_empty():
    engine = GameEngine(seed=0)
    state = engine.new_game(
        player_name="T",
        stats=_stats(),
        rooms={"start": _start_room()},
        items={},
        npcs={},
        start_room="start",
    )
    assert state.world_facts == {}


def test_save_load_round_trip_with_dialogue_state(engine_with_npcs):
    """A save with non-empty world_facts, told_player, and disposition must
    survive a round-trip through engine.save / engine.load."""
    # Talk to the hermit and reveal some facts
    engine_with_npcs.process_action(
        Action(action_type=ActionType.TALK, label="Talk", target="hermit")
    )
    engine_with_npcs.mark_facts_told("hermit", ["fact_self", "fact_history"])
    engine_with_npcs.state.npcs["hermit"].disposition = 25  # changed mid-game

    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        path = Path(f.name)
    try:
        engine_with_npcs.save(path)
        engine2 = GameEngine(seed=0)
        engine2.load(path)
        # World facts survived
        assert "fact_self" in engine2.state.world_facts
        assert engine2.state.world_facts["fact_self"].discovered is True
        assert engine2.state.world_facts["fact_history"].discovered is True
        # NPC dialogue state survived
        h = engine2.state.npcs["hermit"]
        assert h.told_player == {"fact_self", "fact_history"}
        assert h.disposition == 25
        assert h.voice == "terse and bitter"
        assert h.knowledge_tags == ["scholar", "self"]
    finally:
        path.unlink(missing_ok=True)


def test_save_load_old_save_without_world_facts_or_dialogue_fields():
    """Loading an old save without world_facts / NPC dialogue fields should
    fall back to defaults via Pydantic, no migration needed."""
    engine = GameEngine(seed=0)
    engine.new_game(
        player_name="T",
        stats=_stats(),
        rooms={"start": _start_room()},
        items={},
        npcs={"old_npc": NPC(id="old_npc", name="Old NPC")},
        start_room="start",
    )
    # Build an old-style save: no world_facts key, NPC has no dialogue fields
    data = json.loads(engine.state.model_dump_json())
    data.pop("world_facts", None)
    npc_data = data["npcs"]["old_npc"]
    for k in ("voice", "knowledge_tags", "known_fact_ids", "told_player", "disposition"):
        npc_data.pop(k, None)

    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        path = Path(f.name)
    try:
        path.write_text(json.dumps(data))
        engine2 = GameEngine(seed=0)
        engine2.load(path)
        assert engine2.state.world_facts == {}
        loaded_npc = engine2.state.npcs["old_npc"]
        assert loaded_npc.voice == ""
        assert loaded_npc.knowledge_tags == []
        assert loaded_npc.known_fact_ids == []
        assert loaded_npc.told_player == set()
        assert loaded_npc.disposition == 0
    finally:
        path.unlink(missing_ok=True)
