"""Pytest tests for the wiki module + dialogue support primitives.

Covers what Step 1 of the dialogue plan can validate without the engine
methods (which land in Step 2):

- WikiStore.load and .search (BM25, aliases, stemming, FTS5 escape)
- Empty / whitespace / stopword-only / reserved-keyword queries
- Narrator._parse_used_tail edge cases
- WorldFact + extended NPC + GameState save/load round-trip
- GameState save/load migration (old save without world_facts key)
"""

from __future__ import annotations

import json

import pytest

from narrator import Narrator
from schemas import GameState, NPC, PlayerState, Stats, WorldFact
from wiki import WikiStore


# ---------------------------------------------------------------------------
# WikiStore — load + search basics
# ---------------------------------------------------------------------------


def test_wiki_load_and_basic_search(sample_facts):
    store = WikiStore()
    store.load(sample_facts)
    hits = store.search("deepwarden")
    # sample_facts has no "deepwarden" — verify empty search doesn't crash
    assert isinstance(hits, list)
    # Search for something that IS in sample_facts
    hits = store.search("catacombs")
    assert any(h["id"] == "fact_dungeon_origin" for h in hits)


def test_wiki_search_subject_ranks_higher_than_text(sample_facts):
    """A query that matches the subject column should rank that fact above
    one that only matches the text column. Verifies BM25 weight tuning."""
    store = WikiStore()
    store.load(sample_facts)
    # "rusty key" is the subject of fact_rusty_key — should be top hit
    hits = store.search("rusty key")
    assert hits, "expected at least one hit"
    assert hits[0]["id"] == "fact_rusty_key"


def test_wiki_search_alias_matches(sample_facts):
    """Aliases column should match — searching 'tombs' should find the
    catacombs fact via its `aliases: ['catacombs', 'tombs', 'sun lord']`."""
    store = WikiStore()
    store.load(sample_facts)
    hits = store.search("tombs")
    assert any(h["id"] == "fact_dungeon_origin" for h in hits)


def test_wiki_search_porter_stemming(sample_facts):
    """Porter stemming should match singular/plural variants."""
    store = WikiStore()
    store.load(sample_facts)
    # "catacomb" (singular) should still match "catacombs" via stemming
    hits = store.search("catacomb")
    assert any(h["id"] == "fact_dungeon_origin" for h in hits)


def test_wiki_search_handles_fts5_reserved_keywords(sample_facts):
    """Player typing 'and or not near' should NOT crash FTS5. Each term is
    quoted so reserved keywords become literals."""
    store = WikiStore()
    store.load(sample_facts)
    # Should return [] without crashing — none of the reserved words match facts
    hits = store.search("and or not near")
    assert hits == []


def test_wiki_search_empty_query():
    store = WikiStore()
    assert store.search("") == []
    assert store.search("   ") == []


def test_wiki_search_short_stopwords_only():
    """Tokens of length ≤ 2 are dropped → effectively empty query → []."""
    store = WikiStore()
    assert store.search("is a it to be") == []


def test_wiki_load_dict_or_iterable(sample_facts):
    """`load` should accept either a dict[str, WorldFact] or an iterable of WorldFact."""
    store_a = WikiStore()
    store_a.load(sample_facts)  # dict
    store_b = WikiStore()
    store_b.load(list(sample_facts.values()))  # iterable
    a_hits = store_a.search("hermit")
    b_hits = store_b.search("hermit")
    assert {h["id"] for h in a_hits} == {h["id"] for h in b_hits}


def test_wiki_load_is_destructive(sample_facts):
    """Calling load() a second time should DELETE the previous corpus, not append."""
    store = WikiStore()
    store.load(sample_facts)
    # Load a single different fact — the old facts should be gone
    new_fact = WorldFact(
        id="fact_only",
        subject="loneliness",
        category="rumor",
        text="Only this remains.",
    )
    store.load({"fact_only": new_fact})
    hits = store.search("catacombs")
    assert hits == [], "previous corpus should have been wiped"
    hits = store.search("loneliness")
    assert any(h["id"] == "fact_only" for h in hits)


def test_wiki_add_fact_inserts_into_existing_corpus(sample_facts):
    """add_fact should append to the existing index without rebuilding."""
    store = WikiStore()
    store.load(sample_facts)
    new_fact = WorldFact(
        id="fact_new",
        subject="newcomer",
        category="rumor",
        text="A stranger arrived recently.",
        aliases=["stranger"],
    )
    store.add_fact(new_fact)
    hits = store.search("stranger")
    assert any(h["id"] == "fact_new" for h in hits)
    # Existing facts should still be searchable
    hits = store.search("hermit")
    assert any(h["id"] == "fact_hermit_self" for h in hits)


def test_wiki_search_returns_metadata(sample_facts):
    store = WikiStore()
    store.load(sample_facts)
    hits = store.search("catacombs")
    assert hits
    fact = hits[0]
    assert fact["id"] == "fact_dungeon_origin"
    assert fact["subject"] == "the catacombs"
    assert fact["category"] == "history"
    assert isinstance(fact["audience_tags"], list)
    assert "scholar" in fact["audience_tags"]
    assert fact["importance"] == 3
    assert "score" in fact


def test_wiki_search_k_parameter_caps_results(sample_facts):
    """k=N should return at most N hits even when more facts could match."""
    store = WikiStore()
    store.load(sample_facts)
    # Query that intentionally matches multiple sample facts
    hits_unbounded = store.search("catacombs hermit shrine tunnel key")
    assert len(hits_unbounded) >= 2, "expected multiple matches"
    hits_capped = store.search("catacombs hermit shrine tunnel key", k=1)
    assert len(hits_capped) == 1
    hits_capped_2 = store.search("catacombs hermit shrine tunnel key", k=2)
    assert len(hits_capped_2) == 2


# ---------------------------------------------------------------------------
# Narrator._parse_used_tail
# ---------------------------------------------------------------------------


class TestParseUsedTail:
    """Edge cases for the LLM USED: tail parser."""

    def test_basic_single_fact(self):
        clean, ids = Narrator._parse_used_tail(
            "I have lived here forty years.\nUSED: fact_hermit_self"
        )
        assert ids == ["fact_hermit_self"]
        assert "USED" not in clean
        assert clean == "I have lived here forty years."

    def test_used_none_returns_empty_list(self):
        clean, ids = Narrator._parse_used_tail(
            "I do not know what you mean.\nUSED: none"
        )
        assert ids == []
        assert clean == "I do not know what you mean."

    def test_empty_tail_returns_empty_list(self):
        clean, ids = Narrator._parse_used_tail("Maybe.\nUSED:")
        assert ids == []
        assert clean == "Maybe."

    def test_missing_tail_returns_full_text_and_empty(self):
        clean, ids = Narrator._parse_used_tail("I have nothing to say.")
        assert ids == []
        assert clean == "I have nothing to say."

    def test_comma_separated_ids(self):
        clean, ids = Narrator._parse_used_tail("Two facts.\nUSED: fact_a, fact_b")
        assert ids == ["fact_a", "fact_b"]

    def test_space_separated_ids_also_accepted(self):
        clean, ids = Narrator._parse_used_tail("Two facts.\nUSED: fact_a fact_b")
        assert ids == ["fact_a", "fact_b"]

    def test_trailing_comma_tolerated(self):
        clean, ids = Narrator._parse_used_tail("Three.\nUSED: fact_a, fact_b,")
        assert ids == ["fact_a", "fact_b"]

    def test_case_insensitive(self):
        clean, ids = Narrator._parse_used_tail("Hi.\nused: fact_a")
        assert ids == ["fact_a"]

    def test_extra_whitespace(self):
        clean, ids = Narrator._parse_used_tail("Hi.\n  USED:   fact_a  ,  fact_b  ")
        assert ids == ["fact_a", "fact_b"]

    def test_multiline_response(self):
        text = "First line.\nSecond line.\nThird line.\nUSED: fact_x"
        clean, ids = Narrator._parse_used_tail(text)
        assert ids == ["fact_x"]
        assert clean == "First line.\nSecond line.\nThird line."


# ---------------------------------------------------------------------------
# Schema round-trip — WorldFact, NPC extensions, GameState.world_facts
# ---------------------------------------------------------------------------


def _basic_player() -> PlayerState:
    return PlayerState(
        name="Tester",
        stats=Stats(strength=10, dexterity=10, constitution=10,
                    intelligence=10, wisdom=10, charisma=10),
        hp=10, max_hp=10,
    )


def test_worldfact_default_values():
    f = WorldFact(id="f1", subject="x", category="history", text="Some text.")
    assert f.aliases == []
    assert f.audience_tags == []
    assert f.importance == 3
    assert f.discovered is False


def test_npc_new_fields_have_safe_defaults():
    n = NPC(id="n1", name="Test")
    assert n.voice == ""
    assert n.knowledge_tags == []
    assert n.known_fact_ids == []
    assert n.told_player == set()
    assert n.disposition == 0


def test_gamestate_round_trip_with_populated_world_facts(sample_facts):
    """Save → load preserves WorldFact, NPC dialogue fields, and the dict structure."""
    npc = NPC(
        id="hermit", name="Hermit",
        voice="terse", knowledge_tags=["scholar", "self"],
        known_fact_ids=["fact_dungeon_origin"],
        told_player={"fact_hermit_self", "fact_rusty_key"},
        disposition=10,
    )
    gs = GameState(
        player=_basic_player(),
        world_facts=sample_facts,
        npcs={"hermit": npc},
    )
    js = gs.model_dump_json()
    gs2 = GameState.model_validate_json(js)

    # World facts survived
    assert set(gs2.world_facts.keys()) == set(sample_facts.keys())
    f = gs2.world_facts["fact_dungeon_origin"]
    assert f.subject == "the catacombs"
    assert f.audience_tags == ["scholar", "history"]

    # NPC dialogue fields survived
    n = gs2.npcs["hermit"]
    assert n.voice == "terse"
    assert n.knowledge_tags == ["scholar", "self"]
    assert n.known_fact_ids == ["fact_dungeon_origin"]
    assert n.told_player == {"fact_hermit_self", "fact_rusty_key"}
    assert n.disposition == 10


def test_gamestate_load_migration_from_old_save_without_world_facts():
    """An old save file lacking the `world_facts` key must load cleanly with
    an empty default dict (no migration code needed)."""
    # Build an old-style save by serializing a fresh game state then stripping
    # the new field from the JSON, simulating a save written before the schema change.
    gs_new = GameState(player=_basic_player())
    data = json.loads(gs_new.model_dump_json())
    data.pop("world_facts", None)
    # Validate the trimmed dict — Pydantic should fill in default empty dict
    gs_loaded = GameState.model_validate(data)
    assert gs_loaded.world_facts == {}


def test_npc_load_migration_from_old_save_without_dialogue_fields():
    """An old NPC save dict without the new dialogue fields must load cleanly."""
    old_npc_dict = {
        "id": "old_n",
        "name": "Old NPC",
        "tags": ["test"],
        "hostile": False,
    }
    n = NPC.model_validate(old_npc_dict)
    assert n.voice == ""
    assert n.knowledge_tags == []
    assert n.known_fact_ids == []
    assert n.told_player == set()
    assert n.disposition == 0


# ---------------------------------------------------------------------------
# Regression — WikiStore thread safety
# ---------------------------------------------------------------------------


def test_wikistore_cross_thread_access_regression(sample_facts):
    """Regression test for a bug found on first live run: WikiStore was
    created in Textual's worker thread (via `run_worker(thread=True)` on
    `_generate_world`), then `_finish_world_gen` (called via
    `call_from_thread` on the main thread) touched the same connection
    and crashed with 'SQLite objects created in a thread can only be
    used in that same thread'.

    Fix: `check_same_thread=False` on the sqlite3.connect call. Access
    is naturally serialized by the game flow so the thread check is
    safe to disable."""
    import threading

    store: list[WikiStore] = []
    load_done = threading.Event()
    search_result: list[list[dict]] = []
    search_done = threading.Event()
    errors: list[Exception] = []

    def thread_a_create_and_load():
        try:
            s = WikiStore()
            s.load(sample_facts)
            store.append(s)
        except Exception as e:
            errors.append(e)
        finally:
            load_done.set()

    def thread_b_search():
        try:
            load_done.wait(timeout=5)
            if store:
                result = store[0].search("catacombs")
                search_result.append(result)
        except Exception as e:
            errors.append(e)
        finally:
            search_done.set()

    t_a = threading.Thread(target=thread_a_create_and_load)
    t_b = threading.Thread(target=thread_b_search)
    t_a.start()
    t_a.join()
    t_b.start()
    t_b.join()

    assert not errors, f"cross-thread access raised: {errors}"
    assert search_result, "search returned no results"
    assert any(h["id"] == "fact_dungeon_origin" for h in search_result[0]), (
        "search in thread B should find facts loaded in thread A"
    )


def test_wikistore_search_after_load_from_different_thread(sample_facts):
    """Main-thread creates + loads, worker-thread searches. Covers the
    reverse of the above: make sure a WikiStore created on one thread
    can be searched from another even without a handoff."""
    import threading

    store = WikiStore()
    store.load(sample_facts)

    results: list[list[dict]] = []
    errors: list[Exception] = []

    def worker_search():
        try:
            results.append(store.search("hermit"))
        except Exception as e:
            errors.append(e)

    t = threading.Thread(target=worker_search)
    t.start()
    t.join(timeout=5)

    assert not errors, f"worker thread raised: {errors}"
    assert results, "no result from worker thread"
