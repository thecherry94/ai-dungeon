# Catacombs -- LLM-Powered Dark Fantasy Roguelike

## Project Overview

A terminal-based dark fantasy roguelike where an LLM acts as a **dungeon master narrator**, NOT the game engine. The game engine is deterministic Python. The LLM generates dungeon layouts, populates rooms with content on-the-fly, narrates events in character, and responds to player free-text through a DM persona. It never makes mechanical decisions.

**Core Principle:** The LLM is the DM's voice -- the engine rolls all dice and owns all state.

## Architecture

```
Player Input
    │
    ├── Number → Engine (deterministic action processing)
    │                │
    │                ├── owns HP, inventory, location, flags, combat
    │                ├── calculates combat (d20 rolls, damage dice)
    │                ├── validates player actions
    │                └── decides WHAT happens → Narrator decides HOW it's described
    │
    └── Free text → Narrator (DM persona responds, may trigger secrets)
                         │
                         └── LLM parses intent, reacts in-world
                             Secret discovery via [SECRET:id] tag parsing
```

### Hybrid World Generation

**Phase A -- Skeleton (game start, slow)**
- LLM generates a node graph of ~14 rooms with names, tags, connections, and flags (has_npc, has_items, has_locked_door, has_hidden_passage).
- Output is structured JSON validated against `DungeonSkeleton` Pydantic schema. Retried on parse failure.
- After Pydantic parsing, the seeder runs a **connectivity validation pass** (see below) that auto-repairs missing reverse edges and forces an LLM retry on hard graph failures.
- Skeleton is converted to `Room` objects with exits. Rooms start with placeholder descriptions.
- A loading screen shows real-time progress as the LLM works, including retry attempts.

**Connectivity Validation (Phase A post-processing)**
- Runs in `seeder.generate_skeleton` immediately after `narrator.generate_dungeon_skeleton` returns. Implemented in `world_validator.py`.
- **Three steps in order:**
  1. `deduplicate_exits` — drops same-direction multi-exits (the engine's `next((e for e in exits if direction))` silently picks the first, so the rest are unreachable). Keeps the first, drops the rest.
  2. `repair_bidirectional` — for every cardinal forward edge missing its reverse (n/s, e/w, up/down, diagonals), injects the opposite-direction edge into the target room. Skips non-cardinal directions (intentional one-ways) and skips if the target already has a different exit in that direction (would create a duplicate).
  3. `validate_skeleton` — BFS from `start_room_id` to confirm all rooms are reachable; pair-matched bidirectionality check on every cardinal edge.
- **Retry loop:** up to `MAX_VALIDATION_ATTEMPTS = 2` LLM calls. On the second attempt, the seeder appends a feedback string to the prompt reminding the LLM to make every connection bidirectional. If both attempts fail, raises `RuntimeError` and `ui/app.py:_generate_world` falls back to the hand-authored test dungeon.
- **Lock/hide ordering fix:** `seeder.skeleton_to_rooms` previously locked the first exit and hid the last exit by positional index. Auto-repair injecting reverse edges would shift these indices and silently mis-target locks/hides. Fixed by snapshotting the LLM's original `connections` length per room (in `_original_connection_counts`) BEFORE repair runs, and using that snapshot to pick the lock/hide target.
- **Out of scope** (deferred follow-ups): Phase A skeletons currently generate `locked=True` exits with `key_item_id=None`, which the engine treats as permanently sealed. A separate "key reachability" pass would need to coordinate with Phase B's per-room key placement.
- **Tests:** `test_world_validator.py` at project root — 15 standalone cases covering valid graphs, orphans, islands, duplicate exits, self-loops, asymmetric pairs, and the lock/hide ordering fix. Also reverse-validates the hand-authored fallback dungeon as a regression check. Wired into the `sanity-check` skill.

**Phase B -- Room Detail (on-the-fly, per room)**
- When the player first enters a room, the LLM generates `RoomDetail`: description, items, NPC, events, and secrets.
- Generated content is converted to full engine objects (`Item`, `NPC`, `Event`, `RoomSecret`) and merged into `GameState`.
- Events are added to the `EventEngine` pool.
- If the LLM is unavailable, hand-authored fallback data from `data/` is used instead.

**Runtime Narration (fast, narrow tasks)**
- The LLM is called for short, focused narration: room entry, events, combat flavor, death scenes, DM interjections, free-text responses.
- Each call gets heavy context (location, player state, tension, equipment) but a narrow job.
- Variety seeds rotate sensory focus (sound, smell, light, texture) to prevent repetition.
- An anti-repetition system feeds recent narration excerpts back to the LLM with instructions to avoid reusing phrasing.
- One call = one job. Never multi-task the LLM.

**Room Narration Cache**
- First-visit room narration is cached on the `Room` model (`cached_narration: Optional[str]`).
- On revisit, the UI shows "You return to the {room.name}." with the existing items/NPCs listing — NO LLM call. Events and DM interjections still fire normally.
- The cache persists through save/load automatically (it's a Pydantic field on the `Room` model).
- Old saves without the field degrade gracefully — cache fills on next visit.

### Event Engine

- Base event probability per turn (~30%), modified by game state (low HP reduces chance, "cursed" flag boosts it).
- Events are filtered by context: room tag overlap, prerequisite flags, forbidden flags, cooldowns, and streak prevention.
- Weighted random selection with dynamic adjustments: mercy weighting when HP is low (severity 4+ events get 0.3x weight), escalation when tension is low (severity 3+ events get 2.0x weight).
- Cooldown system prevents event repetition (configurable per-event, min 3 turns).

### Cascade System

Events can inject follow-up events into the pool with a delay and weight boost:
```json
{
  "inject_events": [
    {"event_id": "wolves_smell_blood", "delay_turns": 2, "weight_boost": 5.0},
    {"event_id": "find_healer_cabin", "delay_turns": 4, "weight_boost": 2.0}
  ]
}
```
Cascades tick down each turn and fire automatically when ready, creating emergent cause-and-effect chains.

### Pacing Controller

A tension tracker (0.0 = boring, 1.0 = overwhelming) that:
- Decays by 0.05 per uneventful turn.
- Increases proportional to event severity (severity * 0.08).
- Forces events (100% chance) when tension drops below 0.2.
- Suppresses events when tension exceeds 0.8.
- Prevents streaks of same-tag events (3 in a row triggers variety enforcement).

### Combat System

Turn-based tactical combat with initiative and action economy:
- **Initiative:** d20 + DEX modifier, sorted highest-first. Determines action order.
- **Actions:** Attack (d20 + STR mod + weapon bonus vs AC), Defend (+4 AC for the round), Use Item (consumables from inventory), Flee (DEX check vs DC 10 + 2 per living enemy).
- **Damage:** Weapon dice + STR modifier + weapon bonus. Damage types: slashing, piercing, bludgeoning, fire, cold, poison.
- **Enemy AI:** Simple deterministic -- attacks by default, 30% chance to defend when below 25% HP.
- **Loot:** Rolled from NPC loot tables on death (per-item drop chance).
- **Full round processing:** All combatants act each round in initiative order. Combat ends on all enemies dead (victory), player dead (defeat), or successful flee.

### NPC Dialogue & In-Game Wiki (v1)

NPCs speak in their own voice from a queryable knowledge base ("wiki") of canonical world facts. The architecture follows the project's core principle: **the engine owns state, the LLM is the voice**. Facts live as engine state; the LLM rephrases retrieved facts in the NPC's voice.

**Storage layer (`wiki.py`)**
- `WikiStore` wraps SQLite FTS5 (Python stdlib, zero new dependencies). At 50–300 facts per game, vector search is two orders of magnitude below where it pays off — keyword search with porter stemming is faster and debuggable.
- In-memory `:memory:` SQLite database, rebuilt at session start from `GameState.world_facts` via `GameApp._post_world_setup`.
- BM25 column weights: subject ×5, aliases ×3, text ×1. Each query term is wrapped in double quotes individually so player-typed FTS5 reserved keywords (`AND`, `OR`, `NOT`, `NEAR`) become literal strings rather than operators.
- `search(query, k=8)` returns the top-K candidates by BM25 score, leaving knowledge filtering to the engine.
- Escape hatch: `sqlite-vec` is a known upgrade path if quality ever falls short — same `.db` file format, just adds an embedding column.

**Schema additions (`schemas.py`)**
- `WorldFact`: id, subject, category, text, aliases, audience_tags, importance, discovered. Lives on `GameState.world_facts: dict[str, WorldFact]`.
- `NPC` gains five dialogue fields with safe defaults: `voice` (1-line persona for the LLM), `knowledge_tags` (intersected with fact `audience_tags`), `known_fact_ids` (explicit override), `told_player: set[str]` (per-NPC bounded set of revealed facts), `disposition` (-100..+100, currently fixed at NPC creation).

**Engine layer (`engine.py`)**
- `_handle_talk` is the TALK action handler. Returns an `ActionResult` with `details={"dialogue_mode": True, "npc_id": ...}`. The existing turn-tick / status-effect / cooldown machinery runs once per TALK, regardless of how many questions follow inside the modal.
- `query_npc_dialogue(npc_id, candidate_facts)` is a **read-only query** (does NOT advance state). Filters candidates by NPC knowledge and returns `{npc, filtered_facts, told_summary, disposition_word}`.
- `_npc_knows` is a two-tier filter: explicit `known_fact_ids` override → tag intersection (empty audience = common knowledge) → disposition gate (`< 30 → importance ≤ 3`, `>= 30 → all`).
- `mark_facts_told(npc_id, fact_ids)` records what the NPC revealed (set semantics). Silently drops hallucinated IDs from the LLM. Sets the global `WorldFact.discovered` flag for future event/quest gating.
- `_disposition_word` maps disposition int → `"wary" / "neutral" / "friendly"` for the prompt and modal header.
- `told_summary` returned from `query_npc_dialogue` is the **intersection** of `told_player` with the current candidates — prompt budget stays bounded regardless of conversation length.

**Narrator layer (`narrator.respond_as_npc`)**
- One LLM call per question. Pattern C from the design: the model sees pre-filtered candidate facts and is told to use only the ones that actually answer the question, then speak in first person.
- Critically passes its own `system=` prompt that explicitly overrides the DM persona file's "second person, present tense" rule. Without this, the persona file would force DM-narration framing instead of first-person NPC speech.
- Passes `add_to_history=False` to `_call_text` so dialogue lines don't pollute the global anti-repeat history (which is for room/event narration).
- `_parse_used_tail` extracts a `USED: id1, id2` tail (mirroring the existing `[SECRET:id]` pattern). Tolerant of missing tail, `USED: none`, comma- or space-separated, trailing junk.
- Hand-authored canned shrug fallbacks (per disposition tier) for the LLM-unavailable case AND the no-candidates-after-filtering case.
- **Validated against real LLM (xiaomi/mimo-v2-flash via OpenRouter)** — the persona override works, voice consistency is preserved (the model picked up "wanderer" from the voice line unprompted), and the USED tail contract holds. See `tests/test_persona_override.py` (slow test).

**UI layer (`ui/screens.py`, `ui/app.py`)**
- `DialogueScreen(ModalScreen)` is a multi-turn modal that owns its own input. The player enters via the existing "Talk to {npc}" action and can ask multiple questions in sequence — each question is a separate LLM call but the **whole conversation costs exactly one game turn** (the TALK action ticks the engine clock once).
- The modal shows the NPC name + disposition word in the header, scrolls a Q/A history, runs LLM calls in a worker thread (`run_worker(thread=True)`) so it doesn't freeze, and disables the input while a call is in flight. Esc or "Leave conversation" dismisses.
- `GameApp.handle_dialogue_question(npc_id, question)` is the synchronous orchestrator called from the modal's worker thread: WikiStore.search → engine.query_npc_dialogue → narrator.respond_as_npc → engine.mark_facts_told.
- `GameApp._post_world_setup()` is a new lifecycle hook that runs after `engine.state` is populated (called from BOTH `_finish_world_gen` and `_load_from_slot`). Rebuilds the WikiStore from `state.world_facts`.

**Hand-authored content (`data/wiki/seed_facts.json`)**
- 20 facts about the test dungeon: dungeon history, both friendly NPCs' backstories, item lore, location warnings, common-knowledge advice. Loaded into the static fallback dungeon by `WorldManager.load_world_facts`.
- The two friendly NPCs in the test dungeon have **disjoint** `knowledge_tags` so the filter is exercisable end-to-end:
  - `old_hermit`: `["scholar", "hermit_self", "history", "shrine"]`, disposition 10 (neutral)
  - `scarred_pilgrim`: `["veteran", "scout", "battle", "crypt", "pilgrim_self"]`, disposition 0 (neutral)
- Self-knowledge uses NPC-specific audience tags (`hermit_self`, `pilgrim_self`) so each NPC knows their own self-facts without dragging in the other NPC's selves. This was a content fix discovered by the e2e tests.
- Test dungeon edits: `old_hermit` placed in `entrance_hall` (start room — discoverable in 2 seconds), `scarred_pilgrim` placed in `crypt` (deeper room — exercises movement + dialogue).

**Limitations / scoped out for v1**
- Fact authoring: v1 ships hand-authored seed facts only. LLM-generated dungeons get an empty wiki, which means the dialogue feature is silent there. This is acceptable for v1; the fallback test dungeon exercises the full feature.
- v1.1 prerequisite: `data/templates/room_detail.txt` is hardcoded for hostile NPCs (`GeneratedNPC.hostile` defaults to `True`), so even if v1 facts existed in LLM dungeons there'd be no friendly NPCs to talk to. Flipping this is a separate change.
- NPC persona depth beyond a single `voice` field — mood, idiom packs, persona consistency across sessions.
- Multi-NPC conversations, NPC lying, disposition shifts from gameplay, event/cascade integration (the `WorldFact.discovered` field exists but no v1 event reads it), cross-run NPC memory.

### Room Secrets

Hidden discoverables in rooms, found through free-text interaction:
- Each secret has a `trigger_concept` (what the player needs to investigate) and reward (item, flag, heal, reveal_exit, or lore).
- The LLM receives secret data in its prompt and outputs `[SECRET:id]` tags when the player's free text matches a trigger.
- Secrets can require stat checks (e.g., WIS DC 12) before granting rewards.
- DM interjections subtly hint at undiscovered secrets (40% chance per action when secrets exist, vs 20% otherwise).
- **Item rewards create real `Item` objects** — when a secret grants an item, `seeder._convert_secret()` builds a full `Item` from the generated description (type heuristics: "key" → KEY, "potion/salve/elixir" → CONSUMABLE, else MISC) and adds it to `GameState.items`.
- **Lore rewards set a `lore_{secret_id}` flag** on the player so lore discoveries can gate future events or dialogue.
- **Stat check aliases** — LLMs often return stat names like "str", "perception", "stealth". The seeder maps these to canonical stats (strength, wisdom, dexterity). Invalid stats are silently disabled rather than crashing.
- **Description-anchored secrets** — `data/templates/room_detail.txt` instructs the LLM that every `trigger_concept` must reference a feature explicitly mentioned in the room description. Hints point toward the trigger from a different angle.

### Save / Load

Three manual save slots with a modal UI:
- **Press `S` in-game** to open `SaveLoadScreen` in save mode. Slots show character name, room name, turn count, and timestamp.
- **"Load Game" button on the title screen** opens the same screen in load mode.
- Save files: `saves/slot_{1,2,3}.json` (gitignored). Metadata is read directly from the save files — no sidecar files.
- **Overwrite confirmation** is inline (press occupied slot once → status prompt; press again → commit). Pressing a different slot clears the armed state.
- **Corrupt saves** are detected by `_read_slot_metadata()` and displayed as `<corrupt>` — they can't be loaded.
- Load is title-screen-only (roguelike convention). Save is in-game-only.
- `GameState.combat` serializes cleanly, so saving mid-combat works.
- Narrator, seeder, and event_engine are initialized via a shared `_init_runtime_services()` helper in `GameApp` — used by both the new-game path and the load path.

## Tech Stack

- **Language:** Python 3.12+
- **LLM Backend:** Backend-agnostic via `llm_backend.py` -- Ollama (local) or OpenRouter (cloud), selectable in settings UI
- **Model:** User-selectable. Default: `qwen3:14b-q4_K_M` for Ollama. OpenRouter supports any model on the platform (qwen3, gemma, mistral, llama, claude, deepseek, etc.)
- **Terminal UI:** Textual (full TUI framework, not just Rich)
- **Data:** JSON files on disk for fallback content pools, game state serialization, settings persistence
- **RNG:** `random.Random(seed)` for deterministic replayability
- **GPU Monitoring:** pynvml (optional, for F3 performance overlay)
- **HTTP:** httpx (for OpenRouter API calls)
- **In-game wiki storage:** SQLite FTS5 (Python stdlib, zero new deps) — see `wiki.py`
- **Test framework:** pytest 9.0.2 + pytest-asyncio 1.3.0. Test layout: `tests/` subdirectory with `pytest.ini` at project root configuring `pythonpath=.`, `testpaths=tests`, and a `slow` marker that's deselected by default. LLM-dependent tests run with `pytest -m slow`.

## Project Structure

```
ai-dungeon/
├── CLAUDE.md
├── ARCHITECTURE.md
├── .gitignore
├── main.py              # Entry point -- launches GameApp
├── schemas.py           # All Pydantic models (single source of truth)
├── engine.py            # GameEngine -- deterministic core (state, actions, dice, AC, secrets, save/load)
├── combat.py            # CombatManager -- tactical combat (initiative, attacks, loot, flee)
├── events.py            # EventEngine + PacingController -- event selection, cascades, tension
├── world.py             # WorldManager -- room/NPC/item loading and queries (fallback data)
├── narrator.py          # Narrator -- LLM wrapper (generation, narration, DM persona, anti-repetition)
├── seeder.py            # Seeder -- hybrid world gen (skeleton at start, room detail on-the-fly); validation retry loop
├── world_validator.py   # Topological validation for skeletons (deduplicate, repair, BFS reachability, pair-matched bidirectionality)
├── wiki.py              # WikiStore -- in-memory SQLite FTS5 wrapper for the in-game NPC knowledge base
├── llm_backend.py       # LLMBackend protocol + OllamaBackend + OpenRouterBackend
├── pytest.ini           # Pytest config (pythonpath=., testpaths=tests, slow marker)
├── tests/               # Pytest test suite (81 fast cases + 2 slow LLM cases)
│   ├── __init__.py
│   ├── conftest.py      # Shared fixtures: project_root, sample_facts, fake_narrator, live_narrator
│   ├── test_world_validator.py  # 15 cases for connectivity validation
│   ├── test_wiki.py             # 27 cases for WikiStore + USED parsing + schema round-trip
│   ├── test_engine_dialogue.py  # 22 cases for engine TALK / query / mark / disposition / save-load
│   ├── test_dialogue_e2e.py     # 17 e2e cases against real data files
│   └── test_persona_override.py # 2 slow LLM cases against OpenRouter (xiaomi/mimo-v2-flash)
├── ui/
│   ├── app.py           # GameApp -- Textual App, bridges UI to engine + narrator; _init_runtime_services helper
│   ├── screens.py       # TitleScreen, CharacterCreation, Settings, Loading, GameScreen, GameOver, InventoryScreen, SaveLoadScreen
│   ├── widgets.py       # StatsBar, NarrativeLog, ActionPanel, PerfMonitor
│   └── styles.tcss      # Dark fantasy Textual CSS theme
├── data/
│   ├── settings.json    # User settings (backend, model, API key) -- gitignored
│   ├── rooms/           # Hand-authored fallback room data (test_dungeon.json)
│   ├── items/           # Hand-authored fallback items (starting_items.json)
│   ├── npcs/            # Hand-authored fallback NPCs (test_npcs.json)
│   ├── events/          # Hand-authored fallback events (test_events.json)
│   ├── wiki/            # Hand-authored seed wiki for the test dungeon (seed_facts.json) -- 20 facts
│   └── templates/       # DM persona (dm_persona.md), narration templates (*.txt), variety seeds
├── saves/               # Game state saves (JSON)
└── knowledge/           # Textual library docs (local reference)
```

## LLM Prompt Strategy

- **Generation prompts (Phase A/B):** Ask for structured JSON. Ollama uses `format=schema` for constrained decoding. OpenRouter uses `response_format: json_object` with system prompt injection. Small batches. Validate against Pydantic schemas. Retry on failure (up to 3 attempts). Normalize quirky outputs (models return varied structures -- `_normalize_skeleton` handles common deviations).
- **Narration prompts (runtime):** Raw text output, no JSON. Heavy context injection (location, player HP/condition, equipment, status effects, tension level). Narrow task. Variety seeds rotate sensory focus. Anti-repetition block feeds back recent narration excerpts.
- **DM persona:** Loaded from `data/templates/dm_persona.md`. Dark fantasy tone, second person, present tense.
- **Free-text handling:** Player free text goes to the narrator with room context, NPC names, and undiscovered secrets. The LLM responds in character. Secret triggers are parsed via `[SECRET:id]` tags at the end of responses.
- **NPC dialogue (`respond_as_npc`):** When the player enters dialogue mode via the TALK action, each question goes to the narrator with the NPC's voice + a pre-filtered list of facts they know from the wiki. The narrator passes its OWN system prompt that explicitly overrides the DM persona's "second person, present tense" rule, so the LLM speaks AS the NPC in first person. The model writes a `USED: id1, id2` tail mirroring the `[SECRET:id]` pattern, and the engine marks those facts as told for that NPC.
- **Combat narration:** Short atmospheric flavor lines after mechanical combat results (max 12 words for round flavor, max 60 tokens for individual combat narration).
- **Never ask for multiple things in one call.** One call = one job.

## Key Data Models (schemas.py)

- `Stats` -- Classic 6 ability scores (STR/DEX/CON/INT/WIS/CHA, range 3-18), D&D-style modifiers
- `Item` -- Weapons (dice, damage type, bonuses), armor (AC bonus), consumables (HP, status cures/buffs), keys, misc
- `NPC` -- Stats, HP, AC, equipped weapon, loot table, hostile flag, dialogue fields (`voice`, `knowledge_tags`, `known_fact_ids`, `told_player`, `disposition`)
- `WorldFact` -- In-game wiki entry: id, subject, category, text, aliases, audience_tags, importance (1-5), discovered. Lives on `GameState.world_facts: dict[str, WorldFact]`.
- `Room` -- Exits (directional, lockable, hideable), secrets, item/NPC placement, tags
- `Event` -- Severity 1-5, prerequisites, consequences (HP delta, items, flags), cascade entries, cooldown
- `CombatState` -- Combatant list sorted by initiative, round tracking, defend/AC bonus tracking
- `PlayerState` -- Stats, HP, inventory, equipped gear, status effects, position, flags
- `GameState` -- Top-level container: player, rooms, items, NPCs, turn counter, seed, tension, cooldowns, cascades, combat
- Generation schemas: `DungeonSkeleton`, `RoomSkeleton`, `RoomDetail`, `GeneratedItem`, `GeneratedNPC`, `GeneratedEvent`, `GeneratedSecret`

## UI Structure

The TUI is built with Textual and uses a dark fantasy aesthetic (gold #c4a44a on dark backgrounds):

- **TitleScreen:** ASCII art title ("CATACOMBS"), New Game / Load Game / Settings / Quit buttons
- **CharacterCreationScreen:** Name input, point-buy stat allocation (72 points across 6 stats, range 3-18), random roll option
- **SettingsScreen:** Backend selector (Ollama/OpenRouter), model input with typeahead suggestions (fetches live model lists), API key input, test connection button, test prompt button
- **LoadingScreen:** Progress bar, status text, elapsed timer, scrolling log of generation steps
- **GameScreen:** StatsBar (top -- room name, HP bar, AC, equipment, status effects, all 6 stats), PerfMonitor (F3 toggle -- GPU util, VRAM, temp, LLM call timing), NarrativeLog (center -- scrolling narrative), ActionPanel (bottom -- numbered actions), text input (bottom -- number for actions, free text for RP)
- **GameOverScreen:** Death cause, turn count, restart/quit
- **InventoryScreen:** Modal with DataTable (item name, type, weight, status), equip/use/drop buttons
- **SaveLoadScreen:** Modal with 3 slots showing character name, room, turn count, timestamp. Single class handles both save and load via `mode` parameter. Press-twice overwrite confirmation via inline status line.

Key bindings: F3 (perf monitor), I (inventory), **S (save)**, Escape (quit).

## Design Decisions (Settled)

1. LLM never makes game-mechanical decisions. Engine handles all state.
2. Deterministic RNG via seeded `random.Random`. Same seed = same mechanical game.
3. Hybrid world generation: LLM builds skeleton at start, details rooms on-the-fly on first visit.
4. Hand-authored fallback data in `data/` for when LLM is unavailable.
5. Constrained decoding (Ollama JSON mode / OpenRouter json_object) for all structured LLM output.
6. Pacing controller prevents chaotic or boring stretches.
7. Cascade system creates emergent event chains.
8. Small, focused LLM prompts -- never multi-task a small model.
9. World structure: Node graph (rooms connected by directional exits).
10. Combat: Turn-based tactical with initiative, action economy, and d20 mechanics.
11. Stats: Classic 6 (STR/DEX/CON/INT/WIS/CHA) with D&D-style modifiers.
12. Player input: Hybrid -- numbered menu for mechanical actions, free text for RP/investigation.
13. NPC interaction: LLM-generated responses through free text.
14. Progression: Roguelike (no levels, power comes from items, death = restart).
15. Genre: Dark fantasy.
16. LLM backend: Backend-agnostic (Ollama local, OpenRouter cloud), configurable via settings UI.
17. Terminal UI: Textual (full TUI framework with screens, widgets, CSS theming).
18. Save/Load: 3 manual slots. Save in-game via `S` hotkey, load from title screen. Roguelike convention: load is title-screen-only, not mid-game.
19. Room narration caching: First visit calls LLM and caches result on the Room. Revisits skip the LLM entirely.
20. World connectivity validation: Phase A skeletons are auto-repaired (missing reverse edges, deduplicated multi-direction exits) and validated for full reachability + bidirectionality. Failed validation retries the LLM call once with stronger feedback, then falls back to the hand-authored test dungeon.
21. NPC dialogue v1: SQLite FTS5 wiki of canonical world facts (`wiki.py`), per-NPC knowledge filtering (`knowledge_tags` ∩ `audience_tags` + `known_fact_ids` override + 2-tier disposition gate), modal multi-turn `DialogueScreen`, single LLM call per question via `narrator.respond_as_npc` with explicit per-NPC system prompt overriding the DM persona's "second person, present tense" rule. The whole conversation costs exactly one game turn.
22. Test framework: pytest 9.0.2 + pytest-asyncio 1.3.0. Tests live in `tests/` with `pytest.ini` at project root. `slow` marker (deselected by default) gates LLM-dependent tests. Run with `python -m pytest tests/ -q` or `pytest -m slow` for the LLM tests.

## Open Design Questions (Still Brainstorming)

- Multi-run progression: roguelike unlocks across runs? Meta-progression?
- Quest system: how structured should quests be? Flag-based triggers exist but no formal quest tracking.
- **NPC dialogue v1.1+ depth** (v1 shipped — see settled #21): per-NPC personality voice depth beyond the `voice` field, multi-NPC conversations, NPC lying, gameplay-driven disposition shifts, cross-run memory, fact authoring (currently hand-authored seeds only — LLM-generated dungeons get an empty wiki).
- v1.1 prerequisite for LLM dungeon dialogue: flip `GeneratedNPC.hostile` default to `False` and update `data/templates/room_detail.txt` so LLM-generated rooms can spawn friendly NPCs. Without this the v1 dialogue feature only exercises in the fallback test dungeon.
- Locked-door key reachability: Phase A creates locked exits with `key_item_id=None` (functionally walls). Needs Phase B coordination so room detail places a key in a reachable room.
- Balancing: item power, enemy difficulty scaling, event severity tuning.
- Content variety: how many events/items/NPCs does the LLM need to generate to feel non-repetitive?
- Auto-save: currently manual only. Should we add optional auto-save on room transitions as a safety net?

## Code Style

- Type hints everywhere. Pydantic for all data models.
- No classes where a function suffices, but use classes for stateful systems (GameEngine, EventEngine, PacingController, CombatManager, Narrator, Seeder).
- Docstrings on public functions. No boilerplate comments.
- f-strings, not .format().
- Prefer composition over inheritance.
- All schemas in `schemas.py` (single source of truth).
- `TYPE_CHECKING` imports for circular dependency avoidance (combat.py, events.py reference GameEngine).
