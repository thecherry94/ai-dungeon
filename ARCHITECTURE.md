# Architecture Overview

## Vision

This is a **terminal-based dark fantasy roguelike** where an LLM runs as a dungeon master behind the scenes — narrating, generating content, and breathing life into a mechanically deterministic world. The player should feel like they're sitting at a table with a creative, unpredictable GM, but under the hood every dice roll, damage number, and event trigger is governed by a seeded RNG and explicit rules.

**The magic trick:** randomness feels organic because the LLM wraps it in narrative. The engine picks "wolf ambush, 12 damage." The LLM turns that into a paragraph that makes you *feel* the teeth at your throat. The player never sees the math — they see a story.

**What "done" looks like:** a deeply replayable solo experience you launch from a terminal. Every run tells a different story. The content pools are vast enough (LLM-seeded) that repeat encounters feel rare. The pacing controller keeps tension right. Combat is tactical enough to require thought. Death stings but restarts are fast. You keep coming back because the dungeon master always has something new.

**Development philosophy:** methodical craftsman. Every system is deliberate — plan before coding, test, iterate. Be precise where it matters (engine, combat math, event logic) and don't cut corners on the foundation. The architecture must stay clean enough that adding new content, new LLM backends, or even new genres doesn't require rewriting core systems. Quality over speed.

> **Core principle:** The LLM is a content factory, not a decision maker. All game logic is deterministic Python. The LLM generates flavor text and content pools — it never makes mechanical decisions.

## System Architecture

```mermaid
flowchart TB
    subgraph Input
        PI[Player Input]
    end

    subgraph TUI["Textual TUI (ui/)"]
        TS[TitleScreen]
        SS[SettingsScreen]
        CC[CharacterCreationScreen]
        LS[LoadingScreen]
        GS[GameScreen]
        GO[GameOverScreen]
        INV[InventoryScreen]

        subgraph Widgets
            SB[StatsBar]
            NL[NarrativeLog]
            AP[ActionPanel]
            PM[PerfMonitor]
        end
    end

    subgraph Engine["Deterministic Core"]
        GE[GameEngine]
        CM[CombatManager]
        EE[EventEngine]
        PC[PacingController]
        WM[WorldManager]
    end

    subgraph LLM["LLM Layer"]
        NR[Narrator]
        SD[Seeder]
        LB[LLMBackend Protocol]

        subgraph Backends
            OB[OllamaBackend]
            OR[OpenRouterBackend]
        end
    end

    subgraph Data["Data Layer (JSON on disk)"]
        RD[rooms/*.json]
        ID[items/*.json]
        ND[npcs/*.json]
        ED[events/*.json]
        TM[templates/*.txt + dm_persona.md]
        ST[settings.json]
    end

    PI --> GS
    GS --> GE
    GE --> CM
    GE --> EE
    EE --> PC
    GE --> WM

    WM --> RD
    WM --> ID
    WM --> ND
    EE --> ED

    GE -->|ActionResult| NL
    GE -->|PlayerState| SB
    GE -->|Actions| AP

    NR -->|narration text| NL
    NR -->|secret discovery| GE
    SD -->|skeleton + room detail| GE
    SD --> NR
    NR --> LB
    LB --> OB
    LB --> OR
    NR --> TM
    SS --> ST

    style Engine fill:#0d1b0d,stroke:#4a4
    style TUI fill:#1b1b0d,stroke:#aa4
    style Data fill:#1b0d0d,stroke:#a44
    style LLM fill:#1a1a2e,stroke:#66a
```

## Game Loop

```mermaid
flowchart TD
    A[Player sees actions in ActionPanel] --> B[Player enters choice or free text]
    B --> C{Is it a number?}
    C -->|Yes| D[Map to Action from current list]
    C -->|No| E[Free text → Narrator judges secrets, DM responds]
    D --> F{In combat?}
    F -->|Yes| G[CombatManager.process_round]
    F -->|No| H[GameEngine.process_action]
    H --> I[Apply consequences, advance turn]
    I --> J[Tick status effects & cooldowns]
    J --> K{Hostile NPCs in room?}
    K -->|Yes| L[Initiate combat]
    K -->|No| M[EventEngine.tick]
    M --> N{Event fired?}
    N -->|Yes| O[Apply event consequences + LLM narration]
    N -->|No| P[Pacing decay]
    O --> Q[Check cascades]
    G --> R{Combat ended?}
    R -->|Victory| S[Roll loot, remove dead NPCs]
    R -->|Defeat| T[Game Over screen]
    R -->|Fled| U[Clear combat state]
    R -->|Ongoing| V[DM combat flavor one-liner]
    S --> W[DM interjection chance]
    U --> W
    Q --> W
    P --> W
    L --> A
    E --> A
    V --> A
    W --> A

    style T fill:#8b0000,stroke:#ff0000
```

## Module Dependency Graph

```mermaid
flowchart LR
    main.py --> ui/app.py
    ui/app.py --> ui/screens.py
    ui/app.py --> ui/widgets.py
    ui/app.py --> engine.py
    ui/app.py --> combat.py
    ui/app.py --> events.py
    ui/app.py --> narrator.py
    ui/app.py --> seeder.py
    ui/app.py --> world.py
    ui/screens.py --> ui/widgets.py
    ui/screens.py --> schemas.py
    ui/screens.py --> llm_backend.py
    engine.py --> schemas.py
    combat.py --> schemas.py
    combat.py -.->|TYPE_CHECKING| engine.py
    events.py --> schemas.py
    events.py -.->|TYPE_CHECKING| engine.py
    world.py --> schemas.py
    narrator.py --> schemas.py
    narrator.py --> llm_backend.py
    seeder.py --> narrator.py
    seeder.py --> schemas.py

    style main.py fill:#c4a44a,stroke:#333,color:#000
    style schemas.py fill:#4a9,stroke:#333,color:#000
    style llm_backend.py fill:#66a,stroke:#333,color:#000
    style narrator.py fill:#66a,stroke:#333,color:#000
    style seeder.py fill:#66a,stroke:#333,color:#000
```

## Data Model Hierarchy

```mermaid
classDiagram
    class GameState {
        +PlayerState player
        +dict~str,Room~ rooms
        +dict~str,Item~ items
        +dict~str,NPC~ npcs
        +int turn_number
        +int seed
        +float tension
        +dict event_cooldowns
        +list~ActiveCascade~ active_cascades
        +CombatState? combat
        +bool game_over
    }

    class PlayerState {
        +str name
        +Stats stats
        +int hp / max_hp
        +int ac
        +list~str~ inventory
        +str? equipped_weapon
        +str? equipped_armor
        +list~StatusEffect~ active_effects
        +str position
        +set~str~ flags
    }

    class Stats {
        +int strength
        +int dexterity
        +int constitution
        +int intelligence
        +int wisdom
        +int charisma
        +modifier(stat) int
    }

    class Room {
        +str id / name
        +list~str~ tags
        +list~Exit~ exits
        +list~str~ npcs
        +list~str~ items_on_ground
        +list~RoomSecret~ secrets
        +bool visited
        +str description_prompt
    }

    class RoomSecret {
        +str id
        +str trigger_concept
        +str hint
        +str discovery_narration
        +str reward_type
        +str? reward_item_id
        +str? reward_flag
        +int reward_hp
        +str? reward_exit_direction
        +bool discovered
        +str? stat_check
        +int stat_dc
    }

    class Exit {
        +str direction
        +str target_room_id
        +bool locked / hidden
        +str? key_item_id
    }

    class Item {
        +str id / name
        +ItemType item_type
        +float weight
        +WeaponStats? weapon_stats
        +ArmorStats? armor_stats
        +ConsumableEffect? consumable_effect
    }

    class NPC {
        +str id / name
        +bool hostile
        +Stats stats
        +int hp / max_hp / ac
        +str? equipped_weapon
        +list~LootEntry~ loot_table
    }

    class Event {
        +str id / title
        +list~str~ tags
        +int severity
        +EventPrerequisites prerequisites
        +EventConsequence consequences
        +list~CascadeEntry~ inject_events
        +float weight
        +int cooldown
    }

    class CombatState {
        +list~Combatant~ combatants
        +int current_turn_index
        +int round_number
        +bool is_active
    }

    class NarratorConfig {
        +str backend
        +str model
        +str api_key
        +str persona_path
        +str templates_dir
        +float timeout
        +int max_retries
    }

    GameState --> PlayerState
    GameState --> Room
    GameState --> Item
    GameState --> NPC
    GameState --> CombatState
    PlayerState --> Stats
    Room --> Exit
    Room --> RoomSecret
    Event --> EventConsequence
    Event --> CascadeEntry
```

## Combat System

```mermaid
flowchart TD
    A[Combat Initiated] --> B[Roll Initiative: DEX + d20 per combatant]
    B --> C[Sort by initiative, highest first]
    C --> D[Start Round]

    D --> E{Current combatant?}
    E -->|Player| F[Show combat actions]
    E -->|Enemy| G[Enemy AI decides]

    F --> H{Player chooses}
    H -->|Attack| I[d20 + STR mod + weapon bonus vs AC]
    H -->|Defend| J[+4 AC until next turn]
    H -->|Use Item| K[Consume item, apply effect]
    H -->|Flee| L[DEX check vs DC 10 + 2 per enemy]

    G --> M{HP < 25%?}
    M -->|Yes, 30% chance| J
    M -->|No / 70%| I

    I --> N{Hit?}
    N -->|Yes| O[Roll weapon damage + STR mod]
    N -->|No| P[Miss]
    O --> Q{Target dead?}
    Q -->|Yes, all enemies| R[Victory - roll loot]
    Q -->|Yes, player| S[Defeat - game over]
    Q -->|No| T[DM combat flavor one-liner]
    P --> T
    J --> T
    K --> T
    L -->|Success| U[Escape combat]
    L -->|Fail| T
    T --> D

    style S fill:#8b0000,stroke:#ff0000
    style R fill:#0d4d0d,stroke:#4a4
```

## Event & Pacing System

```mermaid
flowchart TD
    A[EventEngine.tick called each turn] --> B{Cascade events ready?}
    B -->|Yes| C[Fire cascade event]
    B -->|No| D{Tension > 0.8?}
    D -->|Yes, suppress| E[Decay tension, skip]
    D -->|No| F[Calculate event chance]

    F --> G[Base: 30%]
    G --> H{Tension < 0.2?}
    H -->|Yes| I[Force: 100%]
    H -->|No| J{HP < 30%?}
    J -->|Yes| K[Mercy: chance * 0.5]
    J -->|No| L{Cursed flag?}
    L -->|Yes| M[Boost: chance * 1.5]
    L -->|No| N[Use base chance]

    I --> O[Roll against chance]
    K --> O
    M --> O
    N --> O

    O -->|No event| E
    O -->|Event!| P[Filter eligible events]
    P --> Q[Check room tags, prerequisites, cooldowns, streaks]
    Q --> R[Weighted random selection]
    R --> S[Apply consequences]
    S --> T[Set cooldown]
    T --> U[Inject cascades with delay]
    U --> V[Update tension + record tags]
    C --> S

    style E fill:#1a1a1a,stroke:#555
    style V fill:#4a3a0a,stroke:#c4a44a
```

```
Tension Scale:

0.0 ─── 0.2 ──── 0.5 ──── 0.8 ─── 1.0
 │       │        │        │       │
 │  FORCE│  NORMAL│SUPPRESS│       │
 │ events│  chance│ events │       │
 └───────┴────────┴────────┘       │
                                   │
  Mercy weighting when HP < 30%    │
  Severity 4+ events get 0.3x     │
  Severity 3  events get 0.6x     │
                                   │
  Escalation when tension < 0.3    │
  Severity 3+ events get 2.0x ────┘
```

## Cascade Chain Example

```mermaid
flowchart LR
    A["Poison Dart Trap
    severity: 3
    -5 HP, set flag: poisoned"] -->|delay: 3 turns, boost: 3.0x| B["Poison Spreads
    severity: 3
    -10 HP
    requires: poisoned flag"]

    C["Whispers in the Dark
    severity: 2
    set flag: unnerved"] -->|delay: 4 turns, boost: 2.5x| D["Shadow Manifestation
    severity: 4
    -15 HP
    requires: unnerved flag"]

    style A fill:#4a3a0a,stroke:#c4a44a
    style B fill:#4a1a0a,stroke:#cc4444
    style C fill:#2a2a3a,stroke:#8888cc
    style D fill:#4a0a0a,stroke:#ff4444
```

## Two-Phase LLM Integration

```mermaid
flowchart LR
    subgraph Phase1["Phase 1: Seeding (at game start + on-the-fly)"]
        direction TB
        S1[Seeder.generate_skeleton] --> V1[Validate DungeonSkeleton]
        V1 --> ROOMS[Convert to Room objects]
        ROOMS --> S2[Seeder.detail_room — on first visit]
        S2 --> V2[Validate RoomDetail]
        V2 --> MERGE[Merge items, NPCs, events, secrets into GameState]
    end

    subgraph Phase2["Phase 2: Runtime (fast narration)"]
        direction TB
        ENG[Engine produces ActionResult] --> CTX[Build context packet]
        CTX --> LLM2[LLM raw text: narrate in 2-3 sentences]
        LLM2 --> UI[Display in NarrativeLog]
        FREE[Player free text] --> SEC[LLM judges secrets, DM responds]
        SEC --> UI
    end

    Phase1 --> Phase2

    style Phase1 fill:#1a1a2e,stroke:#66a
    style Phase2 fill:#0d1b0d,stroke:#4a4
```

### Phase 1: Seeding

The seeder uses a **hybrid approach** — a dungeon skeleton is generated at game start, and individual rooms are detailed on-the-fly as the player explores them.

**At game start (`Seeder.generate_skeleton`):**
- LLM generates a `DungeonSkeleton`: 14 rooms with names, tags, connections, and flags for NPC/item/locked door/hidden passage presence.
- The skeleton is validated against the `DungeonSkeleton` Pydantic schema. JSON normalization handles quirks from different models (numeric IDs, dict-style connections, missing fields).
- Skeleton rooms are converted to basic `Room` objects with exits but no content.
- The starting room is detailed immediately so the player has something to see.

**On first room visit (`Seeder.detail_room`):**
- LLM generates a `RoomDetail`: description, items, NPC, events, and secrets.
- Each generated entity is converted from its simplified schema (`GeneratedItem`, `GeneratedNPC`, `GeneratedEvent`, `GeneratedSecret`) to the full engine schema (`Item`, `NPC`, `Event`, `RoomSecret`).
- If no events come with the room detail, a separate `generate_event_pool` call creates 3 events tagged to the room.
- All new content is merged into the live `GameState`.

**Graceful degradation:** if the LLM is unavailable or generation fails at any point, the game falls back to the hand-authored test dungeon in `data/rooms/`, `data/items/`, `data/npcs/`, `data/events/`.

### Phase 2: Runtime Narration

The narrator handles all runtime LLM calls for flavor text. Each call is a single focused task — one call, one job. Narration types:

| Type | Method | Trigger | Max Tokens |
|------|--------|---------|------------|
| Room entry | `narrate_room` | Player enters room | 200 |
| Combat round | `narrate_combat_round` | After mechanical combat results | 40 |
| Event trigger | `narrate_event` | Event engine fires | 200 |
| Death | `narrate_death` | Player HP reaches 0 | 200 |
| Free text response | `narrate_free_text` | Player types non-numeric input | 120 |
| DM interjection | `narrate_interjection` | Random chance after actions | 40 |

## LLM Backend System

The narrator never talks to a specific LLM provider directly. All communication goes through the `LLMBackend` protocol.

### LLMBackend Protocol

```python
class LLMBackend(Protocol):
    def chat(self, model, messages, temperature, max_tokens) -> str: ...
    def chat_json(self, model, messages, schema, temperature, max_tokens) -> dict: ...
    def list_models(self) -> list[str]: ...
    def is_available(self) -> bool: ...
```

### OllamaBackend

Local LLM inference via the Ollama Python client. Uses `format=schema` for structured JSON output (constrained decoding). Suitable for models like Qwen3-14B-Q4_K_M running on local GPU.

### OpenRouterBackend

Cloud LLM via OpenRouter's OpenAI-compatible API. Uses `response_format: {"type": "json_object"}` plus a system prompt instruction for JSON output. Strips markdown code fences from responses when present. Sends `X-OpenRouter-Title: Catacombs` for tracking.

A curated list of models good for creative writing/RP is maintained in `OPENROUTER_MODELS`, but the settings screen fetches the full live model list from the API.

### Settings Screen

`SettingsScreen` in `ui/screens.py` provides an in-game UI for:
- Selecting backend (Ollama or OpenRouter)
- Choosing model with typeahead search (fetches live model lists from the selected backend)
- Entering API key (only shown for OpenRouter)
- Testing connection and running a test narration prompt
- Saving to `data/settings.json`

### Graceful Degradation

The game is **fully playable without any LLM**. The degradation path:

1. At startup, `Narrator.available` is set by calling `backend.is_available()`.
2. If unavailable: the `LoadingScreen` shows a warning, then loads the static test dungeon from `data/` instead of generating one.
3. At runtime: `_call_text` returns empty string on failure, and each narration method has a fallback (raw `description_prompt`, mechanical summary, etc.).
4. Free text input simply echoes back without DM response when the narrator is offline.

The narrator is an enhancement layer, never a dependency.

## Narrator System Design

The narrator is the layer that turns mechanical game results into storytelling. It wraps every `ActionResult`, `CombatResult`, and `Event` in LLM-generated prose that makes the game feel alive.

### The Narration Pipeline

```mermaid
flowchart TD
    A[Engine produces result] --> B[Narrator builds context packet]
    B --> E[Build LLM prompt]

    E --> F["DM Persona (system prompt)
    loaded from dm_persona.md"]
    E --> G["Prompt Template
    (narrate_room.txt, narrate_combat.txt, etc.)"]
    E --> H["Context Injection
    player state, room, tension, flags"]
    E --> I["Anti-Repetition
    last 5 narrations as exclusion list"]
    E --> J["Variety Seed
    random sensory angle hint"]

    F & G & H & I & J --> K[Single LLM call via LLMBackend]
    K --> L{Response OK?}
    L -->|Yes| M[Add to history, display in NarrativeLog]
    L -->|Timeout/Error| N[Fall back to description_prompt]

    style F fill:#2a1a0a,stroke:#c4a44a
    style N fill:#1a1a1a,stroke:#555,stroke-dasharray: 5 5
```

### DM Persona System

The narrator's personality is a **swappable file** at `data/templates/dm_persona.md`. This is the LLM's system prompt. Swap this file, swap the DM entirely.

The default persona is a dry, understated dungeon master — experienced, terse, sensory, never sycophantic. Key traits:
- Second person, present tense, 1-3 sentences max
- Sensory and physical detail, not purple prose
- Dark humor through observation, not jokes
- Drops environmental hints without spoiling secrets
- Never reveals game mechanics, never breaks the fourth wall

Example personas that could be swapped in:
- **Sardonic bastard** — enjoys your suffering, dark humor, backhanded compliments
- **Atmospheric poet** — vivid imagery, terse prose, takes the world seriously
- **Chaotic gremlin** — unhinged energy, fourth-wall breaks
- **Classic DM** — straightforward, descriptive, traditional fantasy voice

The persona file is prose instructions, not a rigid template. Users can edit it directly.

### Narration Templates

Templates live in `data/templates/` as `.txt` files with `{placeholder}` formatting:

| Template File | Purpose | Key Placeholders |
|---------------|---------|-----------------|
| `narrate_room.txt` | Room entry/revisit narration | `room_name`, `description`, `tags`, `first_visit`, `items`, `npcs`, `exits`, `player_context`, `variety_seed`, `anti_repeat_block` |
| `narrate_combat.txt` | Individual combat action flavor | `action_summary`, `attacker_name`, `defender_name`, `weapon`, `hit_or_miss`, `damage`, `killed`, `round_number` |
| `narrate_event.txt` | Event trigger narration | `event_title`, `description`, `severity`, `consequences`, `room_name` |
| `narrate_death.txt` | Player death narration | `cause`, `room_name`, `turns`, `player_name` |
| `dungeon_skeleton.txt` | Seeding: dungeon layout generation | `room_count`, `theme` |
| `room_detail.txt` | Seeding: individual room detail | `room_name`, `room_tags`, `connections`, `has_npc`, `has_items` |
| `event_pool.txt` | Seeding: room event generation | `room_name`, `room_tags`, `count` |
| `variety_seeds.txt` | Pool of sensory angle hints | One per line, randomly selected |

### Why It Never Repeats

Three mechanisms prevent repetitive narration:

**1. Context injection** — the LLM gets full game state with every call. Same event at different HP/tension/room/equipment = different narration naturally.

**2. Variety seeds** — a random sensory angle hint from a pool (`"focus on what the player hears"`, `"make it visceral and physical"`, `"focus on a small telling detail"`, etc.) nudges the LLM to approach the same event differently each time.

**3. Anti-repetition history** — the last 5 narrations (truncated to 80 chars) are included in the prompt with an explicit instruction: "Do NOT reuse similar phrasing." The full history deque holds 15 entries.

### Tension-Aware Intensity

The narrator adapts to the pacing controller's tension level:

```
Tension < 0.3  →  Casual, observational. The DM is relaxed.
Tension 0.3-0.7  →  Sharper. Details become ominous.
Tension > 0.7  →  Urgent, visceral. Short sentences.
HP < 25%  →  The DM warns you. Wounds, fatigue, desperation.
Death  →  Memorable. Always fresh (never cached).
```

### DM Interjections

After most non-combat actions, there is a random chance of the DM adding a brief atmospheric observation — a sound, a smell, a feeling. This is handled by `narrate_interjection`.

- **Base chance:** 20% per action
- **Boosted to 40%** when the current room has undiscovered secrets
- When secrets exist, the interjection is seeded with one of the secret hints, causing the DM to naturally reference the environmental detail without revealing the secret directly

Example: if a room has a secret triggered by investigating the eastern wall, the DM might interject with "The air moves differently near the eastern wall." The player must then type free text to investigate.

### Combat Round Flavor

After the mechanical results of a combat round are displayed, the narrator adds a single short atmospheric line via `narrate_combat_round`. This is capped at 12 words and 40 tokens — an observation or wry comment, not a recap.

### Free Text Processing

When the player types non-numeric input (free text), the narrator handles it via `narrate_free_text`. This is the most complex narration call because it also handles secret discovery. See the Room Secrets System section below.

## Room Secrets System

Rooms can contain hidden discoverables that are found through free text interaction, not mechanical actions. This system creates emergent exploration where the player has to pay attention to DM hints and investigate using natural language.

### RoomSecret Schema

```python
class RoomSecret(BaseModel):
    id: str
    trigger_concept: str       # "investigating the eastern wall"
    hint: str                  # DM drops this in interjections
    discovery_narration: str   # shown when discovered
    reward_type: str           # "item", "flag", "heal", "reveal_exit", "lore"
    reward_item_id: str?       # for item rewards
    reward_flag: str?          # for flag rewards
    reward_hp: int             # for heal rewards
    reward_exit_direction: str? # for reveal_exit rewards
    discovered: bool           # tracks if already found
    stat_check: str?           # optional stat check, e.g. "wisdom"
    stat_dc: int               # DC for the stat check (default 10)
```

### Discovery Flow

```mermaid
flowchart TD
    A[Player types free text] --> B[Narrator.narrate_free_text called]
    B --> C[Build prompt with room context + undiscovered secrets]
    C --> D["LLM judges: does the player's action
    logically uncover a secret?"]
    D --> E{LLM includes SECRET tag?}
    E -->|No| F[Display DM response only]
    E -->|Yes| G["Parse [SECRET:id] from response"]
    G --> H[Engine.discover_secret called]
    H --> I{Stat check required?}
    I -->|Yes| J{Roll stat check}
    J -->|Pass| K[Apply reward]
    J -->|Fail| L["Display: 'You sense something here
    but can't quite reach it'"]
    I -->|No| K
    K --> M{Reward type?}
    M -->|heal| N[Restore HP]
    M -->|item| O[Add item to inventory]
    M -->|flag| P[Set player flag]
    M -->|reveal_exit| Q[Unhide an exit]
    M -->|lore| R[Display discovery narration only]

    style G fill:#4a3a0a,stroke:#c4a44a
    style K fill:#0d4d0d,stroke:#4a4
```

### The `[SECRET:id]` Tag System

The LLM is given the list of undiscovered secrets in the room (trigger concepts and discovery narrations) as hidden context in the prompt. It is instructed:

- If the player's action would logically uncover a secret, include `[SECRET:secret_id]` at the END of the response
- Only trigger a secret if the player's action clearly relates to the trigger concept
- Do NOT hint that secrets exist in the response text

The narrator then parses the tag out with a regex, strips it from the display text, and passes the secret ID to `engine.discover_secret()` which handles the mechanical reward.

### Directed Hints Through Interjections

The DM interjection system (see above) is the primary mechanism for guiding players toward secrets. When a room has undiscovered secrets, the `narrate_interjection` call receives the secret hints and subtly references one of them in its environmental observation. The player must connect the hint to an action via free text.

### Stat Check Failures

If a secret has a `stat_check` and the player fails the roll, they get a message acknowledging that something is there but they cannot access it. The secret remains undiscovered and can be attempted again on a future free text interaction.

## File Structure

```
ai-dungeon/
├── CLAUDE.md               # Design spec and coding guidelines
├── ARCHITECTURE.md          # This file
├── main.py                  # Entry point — launches GameApp
├── .gitignore               # Ignores settings.json, apikey.txt, __pycache__, etc.
│
├── schemas.py               # All Pydantic models (single source of truth)
├── engine.py                # GameEngine — deterministic core, state, dice, actions, secret discovery
├── combat.py                # CombatManager — initiative, attacks, enemy AI, loot
├── events.py                # EventEngine + PacingController — event selection, cascades
├── world.py                 # WorldManager — load/query rooms, items, NPCs from JSON
├── narrator.py              # Narrator — LLM narration, context building, free text + secrets
├── seeder.py                # Seeder — dungeon skeleton gen + on-the-fly room detailing
├── llm_backend.py           # LLMBackend protocol, OllamaBackend, OpenRouterBackend
│
├── ui/
│   ├── app.py               # GameApp(App) — bridges Textual UI to engine + narrator
│   ├── screens.py           # Title, Settings, CharacterCreation, Loading, Game, GameOver, Inventory
│   ├── widgets.py           # StatsBar, NarrativeLog, ActionPanel, PerfMonitor
│   └── styles.tcss          # Dark fantasy Textual CSS theme
│
├── data/
│   ├── settings.json        # Backend/model/API key config (gitignored)
│   ├── rooms/               # Static room definitions (JSON) — test dungeon fallback
│   ├── items/               # Static item definitions (JSON) — starting items
│   ├── npcs/                # Static NPC definitions (JSON) — test NPCs
│   ├── events/              # Static event pool definitions (JSON) — test events
│   └── templates/           # LLM prompt templates + DM persona
│       ├── dm_persona.md    # DM personality system prompt (swappable)
│       ├── dungeon_skeleton.txt
│       ├── room_detail.txt
│       ├── event_pool.txt
│       ├── narrate_room.txt
│       ├── narrate_combat.txt
│       ├── narrate_event.txt
│       ├── narrate_death.txt
│       └── variety_seeds.txt
│
├── knowledge/               # Local reference docs (Textual docs, etc. — gitignored)
│
└── saves/                   # Game state saves (JSON — gitignored)
```

## Design Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| World structure | Node graph | Rooms as nodes with directional exits. Classic, easy to reason about, works well with pre-generated content pools. |
| Stats | Classic 6 (STR/DEX/CON/INT/WIS/CHA) | Familiar D&D-style. Each stat has clear mechanical uses via modifiers `(stat-10)//2`. |
| Combat | Turn-based tactical | Initiative (DEX+d20), action economy (attack/defend/item/flee). Deep enough to be engaging. |
| Progression | Roguelike (no levels) | No XP, no leveling. Power from items found during the run. Death = restart. Stats set at character creation. |
| Player input | Hybrid | Menu choices for mechanical actions, free text for RP/exploration/secret discovery (LLM-processed). |
| Genre | Dark fantasy | Grim, dangerous, morally grey. Defined by content pools + DM persona. |
| RNG | Deterministic | `random.Random(seed)` — same seed = same mechanical outcomes. Replayable. |
| TUI | Textual | Panel-based layout with Rich rendering. Stats bar (top), narrative log (center), action panel + input (bottom). |
| LLM role | Narrator only | Engine decides WHAT happens, LLM decides HOW it's described. LLM never makes mechanical decisions. |
| LLM backend | Backend-agnostic | `LLMBackend` protocol with Ollama (local) and OpenRouter (cloud) implementations. New backends just implement 4 methods. |
| DM personality | Configurable via swappable `dm_persona.md` | Persona is a prose file users can edit directly. Swap the file, swap the DM. |
| World generation | Hybrid (skeleton at start, detail on-the-fly) | Skeleton gives structure quickly. Room detail on first visit avoids wasting LLM calls on rooms the player never reaches. |
| Secret discovery | LLM judges player free text against trigger concepts | The `[SECRET:id]` tag system lets the LLM decide if the player's action matches, while the engine handles all mechanical rewards. |
| Degradation | Full fallback to static content | Game is playable without any LLM. Static test dungeon in `data/` serves as fallback if generation fails. |

## Known Issues

| Issue | Severity | Details |
|-------|----------|---------|
| UI bottom edge clipping | Medium | Input widget and action panel get clipped at the bottom of smaller terminals. Mostly mitigated by current layout but not fully solved. Needs deeper investigation of Textual's layout/docking system. |
| Character creation manual input | Low | Direct typing into stat value fields was glitchy (values jumping, losing focus). Disabled — code removed, using +/- buttons and Roll Random only. |
| LLM JSON normalization is fragile | Medium | Different LLM models return structured JSON in wildly different formats. `_normalize_skeleton` in `narrator.py` handles many quirks (numeric IDs, dict-style connections, missing fields, extra keys), but new models may introduce new formats that break parsing. The retry loop helps, but this remains a source of failures during seeding. |

---

## Roadmap

Progressive build order. Each milestone builds on the previous one.

### Milestone 1: Core Engine (DONE)
> *The skeleton works. You can move, fight, pick up items, and die.*

- [x] Pydantic schemas for all data models (`schemas.py`)
- [x] Deterministic game engine with seeded RNG (`engine.py`)
- [x] Turn-based tactical combat with initiative + action economy (`combat.py`)
- [x] Event engine with pacing controller and cascade system (`events.py`)
- [x] World manager — load rooms/items/NPCs from JSON (`world.py`)
- [x] Test data: 6-room dungeon, 7 items, 3 NPCs, 6 events with cascade chains
- [x] Textual TUI with panel-based layout (`ui/`)
- [x] Character creation screen with point-buy stats
- [x] Save/load engine support (serialization works, no UI yet)
- [x] Deterministic replayability verified (same seed = same outcomes)

### Milestone 2: Playable Game Loop (MOSTLY DONE)
> *The game is actually fun to play. Core loop works, polish items remain.*

- [x] **Equip UI** — interactive inventory screen with equip/unequip/use/drop
- [x] **Multiple enemies** — target selection in combat when multiple hostiles present
- [x] **Loading screen** — progress bar and log during dungeon generation
- [x] **Performance monitor** — GPU/VRAM/LLM timing overlay (F3 toggle)
- [ ] **Fix UI layout issues** — resolve remaining bottom clipping at small terminal sizes
- [ ] **Save/Load UI** — add "Load Game" to title screen, save button/hotkey during gameplay
- [ ] **Deeper combat** — AOE abilities, status-inflicting attacks, varied enemy AI
- [ ] **NPC interaction** — basic dialogue trees, barter/trade system
- [ ] **More static content** — expand test dungeon for better offline fallback
- [ ] **Balance pass** — tune HP values, damage ranges, event probabilities, pacing thresholds

### Milestone 3: LLM Narrator Integration (DONE)
> *The dungeon master wakes up. The game stops feeling like a spreadsheet and starts feeling like a story.*

- [x] **Narrator module** (`narrator.py`) — backend-agnostic LLM wrapper with context building, variety seeds, anti-repetition history
- [x] **DM persona file** (`data/templates/dm_persona.md`) — default personality as swappable system prompt
- [x] **Prompt templates** — all template files for narration and generation
- [x] **Variety seeds pool** (`data/templates/variety_seeds.txt`) — sensory angle hints
- [x] **Context injection** — full player state, room, tension, recent history in every prompt
- [x] **Hook into UI** — all narration points in `ui/app.py` use narrator calls
- [x] **Graceful degradation** — falls back to `description_prompt` on LLM failure
- [x] **Tension-aware intensity** — narrator adapts tone to tension level and player HP ratio
- [x] **Death narrations** — always fresh, never cached
- [x] **Free text processing** — DM responds to player RP/exploration via `narrate_free_text`
- [x] **DM interjections** — atmospheric one-liners between actions, secret-directed hints
- [x] **Combat round flavor** — one-liner DM observations after mechanical combat results

### Milestone 4: LLM Content Seeding (DONE)
> *The dungeon master writes the adventure before you play it. Every run has unique content.*

- [x] **Seeder framework** (`seeder.py`) — LLM generation with JSON schema validation, retry on failure
- [x] **Dungeon skeleton generation** — room graph with names, tags, connections, content flags
- [x] **On-the-fly room detailing** — description, items, NPCs, events, secrets generated on first visit
- [x] **Event pool generation** — room-specific events created when rooms are detailed
- [x] **JSON normalization** — `_normalize_skeleton` handles varied LLM output formats
- [x] **Conversion pipeline** — `GeneratedItem`/`GeneratedNPC`/`GeneratedEvent`/`GeneratedSecret` to full engine schemas
- [x] **Fallback to static dungeon** — if LLM generation fails, loads hand-authored test data
- [x] **Loading screen with progress** — shows each room name, generation status, and timing

### Milestone 5: Polish & Depth (IN PROGRESS)
> *The game is genuinely good. You'd recommend it to someone.*

- [x] **Room secrets system** — hidden discoverables found through free text, LLM-judged triggers, `[SECRET:id]` tags
- [x] **Settings screen** — in-game backend/model/API key configuration with connection testing
- [x] **LLM backend abstraction** — `LLMBackend` protocol with Ollama + OpenRouter implementations
- [ ] **Quest system** — multi-step objectives with journal tracking, quest-giving NPCs, rewards
- [ ] **Status effect depth** — burning, frozen, blinded, blessed, cursed — each with mechanical + narrative impact
- [ ] **Environmental storytelling** — rooms remember what happened in them (blood stains after combat, opened chests)
- [ ] **Sound design** — terminal bell/beep for critical hits, ambient text effects for atmosphere
- [ ] **Run history** — persistent graveyard of past characters with their stats and cause of death
- [ ] **Difficulty modes** — adjust stat totals, enemy scaling, event severity, pacing thresholds
- [ ] **Content packs** — make genre/setting swappable (swap `data/` folder + system prompt = different game)
- [ ] **Tutorial run** — guided first run that teaches mechanics without breaking immersion
- [ ] **Accessibility** — screen reader support, colorblind-safe palette, configurable text speed
