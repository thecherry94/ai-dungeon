---
description: Verify all modules import cleanly and run quick integration checks
---

Run a full sanity check on the Catacombs codebase without launching the TUI. This catches import errors, schema changes that break serialization, and obvious runtime bugs.

**Steps:**

1. **Import check** — verify every module loads without errors:
   ```bash
   python -c "import schemas, engine, combat, events, narrator, seeder, llm_backend, world, world_validator; from ui.app import GameApp; from ui.screens import TitleScreen, GameScreen, SaveLoadScreen, InventoryScreen, SettingsScreen; print('all imports OK')"
   ```

2. **Schema round-trip** — build a minimal game state, save it, load it, verify fields survive:
   ```python
   from engine import GameEngine
   from schemas import Stats, Room, Exit
   import tempfile, json
   from pathlib import Path

   stats = Stats(strength=14, dexterity=12, constitution=10, intelligence=10, wisdom=16, charisma=8)
   engine = GameEngine(seed=42)
   room = Room(id='test', name='Test Room', exits=[])
   engine.new_game(player_name='Tester', stats=stats, rooms={'test': room}, items={}, npcs={}, start_room='test', starting_items=[])

   with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
       engine.save(f.name)
       engine2 = GameEngine(seed=0)
       engine2.load(f.name)
       assert engine2.state.player.name == 'Tester'
       print('save/load round-trip OK')
   ```

3. **Fallback world** — ensure the static fallback dungeon still loads:
   ```python
   from world import WorldManager
   from pathlib import Path
   wm = WorldManager()
   wm.load_rooms(Path('data/rooms'))
   wm.load_items(Path('data/items'))
   wm.load_npcs(Path('data/npcs'))
   print(f'fallback OK: {len(wm.rooms)} rooms, {len(wm.items)} items, {len(wm.npcs)} npcs')
   ```

4. **Template files** — verify all expected templates exist:
   ```bash
   ls data/templates/*.txt data/templates/*.md
   ```

5. **Pytest suite** — run the full project test suite (fast tests only; `slow`-marked tests require Ollama and are skipped by default):
   ```bash
   python -m pytest tests/ -q
   ```
   Expected: all green. Pytest exits non-zero on any failure. Add `-m slow` to run the LLM-dependent tests on demand.

6. Report any failures with the exact error and suggest a fix.
