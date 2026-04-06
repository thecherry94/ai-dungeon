"""In-game wiki — searchable knowledge base for NPC dialogue.

Wraps SQLite FTS5 (in-memory) over GameState.world_facts. Rebuilt from the
authoritative source (engine.state.world_facts) by ui.app._post_world_setup
after every game start, every save load, and any future runtime fact addition.

Storage choice: SQLite FTS5 (Python stdlib, zero new deps). At 50-300 facts
per game, vector search is two orders of magnitude below where it pays off.
BM25 with porter stemming finds the right fact faster and is debuggable by
reading. Escape hatch: sqlite-vec is a known upgrade path if quality ever
falls short.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from typing import Iterable

from schemas import WorldFact

logger = logging.getLogger(__name__)


class WikiStore:
    """In-memory FTS5 index over a WorldFact corpus.

    Knowledge filtering (by NPC.knowledge_tags / .known_fact_ids / .disposition)
    is the engine's job, not the store's. The store just returns top-K BM25
    candidates with metadata; the engine filters them per-NPC after.
    """

    def __init__(self) -> None:
        # check_same_thread=False: Textual's run_worker(thread=True) creates
        # the worker thread that initializes runtime services (including this
        # store), but the main thread's _post_world_setup ALSO touches the
        # store after the worker finishes and schedules _finish_world_gen via
        # call_from_thread. The dialogue modal's worker thread also calls
        # search() from yet another thread. Access is naturally serialized
        # by the game flow (no two threads touch the store at the same time),
        # so disabling the thread check is safe.
        self.conn = sqlite3.connect(":memory:", check_same_thread=False)
        self.conn.execute("""
            CREATE VIRTUAL TABLE facts USING fts5(
                id UNINDEXED,
                subject,            -- searchable, weighted high
                text,               -- searchable, weighted medium
                aliases,            -- searchable, weighted high
                category UNINDEXED,
                audience_tags UNINDEXED,
                importance UNINDEXED,
                tokenize='porter unicode61'
            )
        """)

    def load(self, facts: dict[str, WorldFact] | Iterable[WorldFact]) -> None:
        """Destructively rebuild the index from a fact corpus."""
        self.conn.execute("DELETE FROM facts")
        if isinstance(facts, dict):
            facts = facts.values()
        rows = [
            (
                f.id,
                f.subject,
                f.text,
                " ".join(f.aliases),
                f.category,
                json.dumps(f.audience_tags),
                f.importance,
            )
            for f in facts
        ]
        if rows:
            self.conn.executemany(
                "INSERT INTO facts VALUES (?, ?, ?, ?, ?, ?, ?)", rows
            )

    def add_fact(self, fact: WorldFact) -> None:
        """Insert a single fact (for future runtime fact addition; v1 doesn't
        call this but the API exists so v2 doesn't need a refactor)."""
        self.conn.execute(
            "INSERT INTO facts VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                fact.id,
                fact.subject,
                fact.text,
                " ".join(fact.aliases),
                fact.category,
                json.dumps(fact.audience_tags),
                fact.importance,
            ),
        )

    def search(self, query: str, k: int = 8) -> list[dict]:
        """Top-K candidates by BM25. Caller filters by NPC knowledge afterward.

        Each query term is wrapped in double quotes individually so that FTS5
        reserved keywords (`AND`, `OR`, `NOT`, `NEAR`) the player might type
        are treated as literal strings rather than operators.

        Returns dicts with keys: id, subject, text, category, audience_tags
        (parsed list), importance, score. Empty list on parse failure or
        whitespace-only query.
        """
        # Tokenize: word characters only, drop very short tokens (catches "is", "to", "a")
        terms = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2]
        if not terms:
            return []
        # Wrap each term in double quotes — FTS5 reserved words inside quotes
        # are literal, not operators. This defangs player input.
        match_expr = " OR ".join(f'"{t}"' for t in terms)
        try:
            rows = self.conn.execute(
                """
                SELECT id, subject, text, category, audience_tags, importance,
                       bm25(facts, 0, 5.0, 1.0, 3.0, 0, 0, 0) AS score
                FROM facts WHERE facts MATCH ?
                ORDER BY score LIMIT ?
                """,
                (match_expr, k),
            ).fetchall()
        except sqlite3.OperationalError as e:
            logger.warning(f"FTS5 query failed for {query!r}: {e}")
            return []
        return [
            {
                "id": r[0],
                "subject": r[1],
                "text": r[2],
                "category": r[3],
                "audience_tags": json.loads(r[4]),
                "importance": r[5],
                "score": r[6],
            }
            for r in rows
        ]
