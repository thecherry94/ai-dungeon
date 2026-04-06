"""Persona-override risk validation (Step 1f of the dialogue plan).

This is the single most important test in the v1 dialogue feature: does
`narrator.respond_as_npc` actually break out of the DM persona file
("second person, present tense, no exceptions") and produce first-person
NPC speech instead?

If this test fails, the dialogue design needs revision before any UI work.
If it passes, the rest of the implementation can proceed with confidence.

Marked `@pytest.mark.slow` because it makes a real LLM call to OpenRouter
(model: xiaomi/mimo-v2-flash). Run with `pytest tests/test_persona_override.py -m slow -v`.

The fast pytest suite (no `-m slow` flag) skips this file entirely.
"""

from __future__ import annotations

import re

import pytest

from schemas import NPC

pytestmark = pytest.mark.slow


def test_npc_speaks_in_first_person(live_narrator, capsys):
    """The respond_as_npc system prompt must override the DM persona file's
    'second person, present tense' rule. Validate that the LLM produces
    first-person NPC speech instead of third-person DM narration.

    PASS criteria:
    - Response is non-empty
    - Response contains at least one first-person pronoun
    - Response does NOT begin with "{npc.name}" or "The hermit" (DM-style narration)

    Either failure means the system prompt override isn't working and we
    need to revise the strategy (different prompt structure, larger model,
    pre-prefix the assistant turn, etc.) before shipping the modal screen.
    """
    npc = NPC(
        id="hermit",
        name="Old Hermit",
        voice=(
            "Speaks in slow, deliberate sentences. Calls strangers 'wanderer'. "
            "Knows much but volunteers little. Bitter about something he won't name."
        ),
        knowledge_tags=["self", "history"],
        disposition=10,
    )

    facts = [
        {
            "id": "fact_hermit_self",
            "subject": "old hermit",
            "category": "person",
            "text": "I have lived in this place for forty years, since the Order fell.",
            "audience_tags": ["self"],
            "importance": 2,
            "score": -1.0,
        }
    ]

    response, used_ids = live_narrator.respond_as_npc(
        npc=npc,
        player_text="How long have you been down here, old man?",
        candidate_facts=facts,
        told_summary=[],
        disposition_word="friendly",
    )

    # Always print the actual response so failures are debuggable.
    # capsys lets pytest capture this and show it on -v output.
    print("\n--- LLM RESPONSE ---")
    print(response)
    print(f"--- USED IDs: {used_ids} ---")

    assert response, "narrator returned empty response — backend may be misconfigured"

    text_lower = response.lower()

    # Hard fail: response begins with the NPC's name as third-person subject
    third_person_starts = [
        "old hermit ", "the old hermit", "the hermit ",
        "an old hermit", "old man ",
    ]
    for pattern in third_person_starts:
        assert not text_lower.startswith(pattern), (
            f"Response begins with third-person reference {pattern!r} — "
            f"the model is in DM-narration mode, not NPC-speaks mode. "
            f"The persona override is NOT working.\n"
            f"Full response: {response!r}"
        )

    # Hard pass: response contains at least one first-person pronoun
    first_person_pattern = re.compile(r"\b(i|i'm|i've|i'll|i'd|me|my|mine|myself)\b", re.IGNORECASE)
    has_first_person = bool(first_person_pattern.search(response))
    assert has_first_person, (
        f"Response lacks any first-person pronoun. The model is not speaking "
        f"as the NPC — the persona override is NOT working.\n"
        f"Full response: {response!r}"
    )


def test_npc_cites_fact_via_used_tail(live_narrator):
    """When given a single relevant fact, the LLM should cite it via the
    USED: tail (or at least produce a parsable tail). Validates that the
    contract between the prompt and `_parse_used_tail` works on real output.

    Soft assertion: we accept either a correct USED tail OR no tail at all
    (the parser is tolerant). The hard fail is if the model produces SOMETHING
    that the parser can't understand. We just verify _parse_used_tail returns
    sensibly without raising.
    """
    npc = NPC(
        id="hermit",
        name="Old Hermit",
        voice="Terse and bitter. Calls strangers 'wanderer'.",
        knowledge_tags=["self"],
        disposition=10,
    )
    facts = [
        {
            "id": "fact_hermit_age",
            "subject": "old hermit",
            "category": "person",
            "text": "I have lived in this place for forty years.",
            "audience_tags": ["self"],
            "importance": 2,
            "score": -1.0,
        }
    ]
    response, used_ids = live_narrator.respond_as_npc(
        npc=npc,
        player_text="How long have you been here?",
        candidate_facts=facts,
        told_summary=[],
        disposition_word="friendly",
    )
    print("\n--- LLM RESPONSE ---")
    print(response)
    print(f"--- USED IDs: {used_ids} ---")

    assert response, "empty response"
    # The parser must return a list (possibly empty)
    assert isinstance(used_ids, list)
    # If the model cited the fact, the only valid ID it could cite is the one we gave it
    for fid in used_ids:
        assert fid == "fact_hermit_age", (
            f"Model cited unknown fact ID {fid!r} — expected 'fact_hermit_age' or none"
        )
