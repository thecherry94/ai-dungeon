---
description: Review recent code changes and update CLAUDE.md + ARCHITECTURE.md to match
---

Review all code changes made in this session (or since the last commit) and update `CLAUDE.md` and `ARCHITECTURE.md` to accurately reflect the current state of the codebase.

**Process:**

1. Run `git status` and `git diff HEAD --stat` to see what changed since the last commit.
2. For each changed file, determine what systems it affects:
   - `schemas.py` → update Data Model Hierarchy diagram in ARCHITECTURE.md and Key Data Models in CLAUDE.md
   - `engine.py` / `combat.py` / `events.py` → update relevant system section in both docs
   - `narrator.py` / `seeder.py` / `llm_backend.py` → update Narrator System / Seeding sections
   - `ui/*.py` → update UI Structure in CLAUDE.md and the relevant screens list
   - `data/templates/*.txt` / `data/templates/dm_persona.md` → update LLM Prompt Strategy / DM Persona
   - New files → update Project Structure in CLAUDE.md AND File Structure in ARCHITECTURE.md
3. Check if any **Open Design Questions** in CLAUDE.md have been resolved — move them to Design Decisions.
4. Check if any **roadmap items** in ARCHITECTURE.md have been completed — mark them `[x]`.
5. Verify the Mermaid diagrams in ARCHITECTURE.md still reflect the current data model (Room, Stats, RoomSecret, etc).
6. Do NOT add speculative / future features that aren't implemented. Docs describe what exists, not what might exist.
7. Keep the style consistent with the existing docs — terse, dark fantasy tone, concrete examples over abstractions.

**After updating:**
- Read both files back to verify no contradictions
- Report a brief summary of what changed in the docs and why
