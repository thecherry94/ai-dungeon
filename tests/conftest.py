"""Shared pytest fixtures for the Catacombs test suite.

`pythonpath = .` in pytest.ini makes project-root modules (schemas, engine,
narrator, wiki, world_validator, ...) importable as if from the project root.
"""

from __future__ import annotations

from collections import deque
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------

@pytest.fixture
def project_root() -> Path:
    """Absolute path to the project root (where main.py lives)."""
    return Path(__file__).parent.parent


# ---------------------------------------------------------------------------
# Wiki / dialogue fixtures (used by Step 1 onward)
# ---------------------------------------------------------------------------

@pytest.fixture
def sample_facts():
    """A small hand-crafted WorldFact corpus covering the dialogue test scenarios.

    Imported lazily so this fixture file can be collected even before
    schemas.WorldFact exists in the codebase.
    """
    from schemas import WorldFact
    facts = [
        WorldFact(
            id="fact_dungeon_origin",
            subject="the catacombs",
            category="history",
            text="These catacombs were a resting place for the priests of the Sun Lord, sealed during the Long Eclipse.",
            aliases=["catacombs", "tombs", "sun lord"],
            audience_tags=["scholar", "history"],
            importance=3,
        ),
        WorldFact(
            id="fact_rusty_key",
            subject="rusty key",
            category="item_lore",
            text="The rusted iron key fits the old armory door. The last guardsman dropped it at the entrance.",
            aliases=["key", "armory key"],
            audience_tags=["scout", "veteran"],
            importance=4,
        ),
        WorldFact(
            id="fact_shrine_curse",
            subject="defiled shrine",
            category="location",
            text="Whatever performed the rite still walks the chamber. I have heard its bones drag across the stone.",
            aliases=["shrine", "altar"],
            audience_tags=["shrine", "scholar"],
            importance=4,
        ),
        WorldFact(
            id="fact_hermit_self",
            subject="old hermit",
            category="person",
            text="I have lived here for forty years, since the Order fell.",
            aliases=["hermit", "old man"],
            audience_tags=["self"],
            importance=2,
        ),
        WorldFact(
            id="fact_secret_tunnel",
            subject="hidden tunnel",
            category="location",
            text="There is a hidden way west from the dark corridor. Only those who search the rubble find it.",
            aliases=["tunnel", "passage", "hidden way"],
            audience_tags=["scout"],
            importance=5,
        ),
    ]
    return {f.id: f for f in facts}


@pytest.fixture(scope="session")
def live_narrator():
    """Real Narrator wired to OpenRouter via the project's apikey.txt.

    Used by `@pytest.mark.slow` tests that need a real LLM round-trip.
    Skips cleanly if apikey.txt is missing/empty or the backend init fails.

    Model: xiaomi/mimo-v2-flash (small, fast, cheap — picked by the user
    for development LLM tests).
    """
    import random

    from narrator import Narrator
    from schemas import NarratorConfig

    project = Path(__file__).parent.parent
    api_key_path = project / "apikey.txt"
    if not api_key_path.exists():
        pytest.skip(f"apikey.txt not found at {api_key_path}")
    api_key = api_key_path.read_text().strip()
    if not api_key:
        pytest.skip("apikey.txt is empty")

    config = NarratorConfig(
        backend="openrouter",
        model="xiaomi/mimo-v2-flash",
        api_key=api_key,
    )
    narrator = Narrator(config, random.Random(42), project)
    if not narrator.available:
        pytest.skip("Narrator not available (OpenRouter init failed)")
    return narrator


@pytest.fixture
def fake_narrator():
    """A minimal narrator stub with a controllable response queue.

    Tests push fake LLM responses into `narrator.next_responses` and the
    narrator pops them in order on each `_call_text` invocation. Captures
    every prompt + system arg in `narrator.calls` for assertion.

    Imported lazily because Narrator construction touches the LLM backend
    config; tests using this fixture should not depend on Narrator's real
    init path.
    """
    class FakeNarrator:
        def __init__(self):
            self.next_responses: deque[str] = deque()
            self.calls: list[dict] = []
            self.history: list[str] = []
            self.available = True

        def _call_text(
            self,
            prompt: str,
            system: str | None = None,
            max_tokens: int = 200,
            add_to_history: bool = True,
        ) -> str:
            self.calls.append({
                "prompt": prompt,
                "system": system,
                "max_tokens": max_tokens,
                "add_to_history": add_to_history,
            })
            text = self.next_responses.popleft() if self.next_responses else ""
            if add_to_history and text:
                self.history.append(text)
            return text

        def queue(self, *responses: str) -> None:
            """Push responses onto the queue (FIFO order)."""
            self.next_responses.extend(responses)

    return FakeNarrator()
