"""Textual screens for the game TUI."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from textual import on
from textual.app import ComposeResult
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.screen import Screen, ModalScreen
from textual.suggester import SuggestFromList
from textual.widgets import Button, DataTable, Footer, Input, LoadingIndicator, RichLog, Select, Static

from llm_backend import create_backend, OpenRouterBackend, OPENROUTER_MODELS
from schemas import Action, ActionType, NarratorConfig, Stats
from ui.widgets import ActionPanel, NarrativeLog, PerfMonitor, StatsBar

SETTINGS_PATH = Path(__file__).parent.parent / "data" / "settings.json"


# ---------------------------------------------------------------------------
# Title Screen
# ---------------------------------------------------------------------------

TITLE_ART = r"""
   ▄████▄   ▄▄▄     ▄▄▄█████▓ ▄▄▄       ▄████▄   ▒█████   ███▄ ▄███▓▄▄▄▄
  ▒██▀ ▀█  ▒████▄   ▓  ██▒ ▓▒▒████▄    ▒██▀ ▀█  ▒██▒  ██▒▓██▒▀█▀ ██▒▓█████▄
  ▒▓█    ▄ ▒██  ▀█▄ ▒ ▓██░ ▒░▒██  ▀█▄  ▒▓█    ▄ ▒██░  ██▒▓██    ▓██░▒██▒ ▄██
  ▒▓▓▄ ▄██▒░██▄▄▄▄██░ ▓██▓ ░ ░██▄▄▄▄██ ▒▓▓▄ ▄██▒▒██   ██░▒██    ▒██ ▒██░█▀
  ▒ ▓███▀ ░ ▓█   ▓██▒ ▒██▒ ░  ▓█   ▓██▒▒ ▓███▀ ░░ ████▓▒░▒██▒   ░██▒░▓█  ▀█▓
  ░ ░▒ ▒  ░ ▒▒   ▓▒█░ ▒ ░░    ▒▒   ▓▒█░░ ░▒ ▒  ░░ ▒░▒░▒░░ ▒░   ░  ░░▒▓███▀▒
    ░  ▒     ▒   ▒▒ ░   ░      ▒   ▒▒ ░  ░  ▒    ░ ▒ ▒░░  ░      ░▒░▒   ░
  ░          ░   ▒    ░        ░   ▒   ░       ░ ░ ░ ▒ ░      ░  ░ ░    ░
  ░ ░            ░  ░              ░  ░░ ░         ░ ░       ░    ░
"""


class TitleScreen(Screen):
    def compose(self) -> ComposeResult:
        with Container(id="title-container"):
            yield Static(TITLE_ART, id="game-title")
            yield Static("A Dark Fantasy Roguelike", id="title-subtitle")
            with Vertical(id="title-menu"):
                yield Button("New Game", id="btn-new-game", variant="default")
                yield Button("Load Game", id="btn-load-game", variant="default")
                yield Button("Settings", id="btn-settings", variant="default")
                yield Button("Quit", id="btn-quit", variant="default")

    @on(Button.Pressed, "#btn-new-game")
    def start_new_game(self) -> None:
        self.app.push_screen(CharacterCreationScreen())

    @on(Button.Pressed, "#btn-load-game")
    def open_load(self) -> None:
        self.app.push_screen(SaveLoadScreen(mode="load"))

    @on(Button.Pressed, "#btn-settings")
    def open_settings(self) -> None:
        self.app.push_screen(SettingsScreen())

    @on(Button.Pressed, "#btn-quit")
    def quit_game(self) -> None:
        self.app.exit()


# ---------------------------------------------------------------------------
# Character Creation
# ---------------------------------------------------------------------------

STAT_NAMES = ["strength", "dexterity", "constitution", "intelligence", "wisdom", "charisma"]
STAT_LABELS = {"strength": "STR", "dexterity": "DEX", "constitution": "CON",
               "intelligence": "INT", "wisdom": "WIS", "charisma": "CHA"}
TOTAL_POINTS = 72  # 6 stats * 12 average


class CharacterCreationScreen(Screen):
    stat_values: dict[str, int] = {}

    def compose(self) -> ComposeResult:
        self.stat_values = {s: 10 for s in STAT_NAMES}

        with Container(id="creation-container"):
            yield Static("⚔ Create Your Character ⚔", id="creation-title")
            with Container(id="name-input"):
                yield Input(placeholder="Enter your name...", id="char-name")
            yield Static(f"Points remaining: {self._points_remaining()}", id="stat-points-remaining")

            for stat in STAT_NAMES:
                with Horizontal(classes="stat-row"):
                    yield Static(f"{STAT_LABELS[stat]}:", classes="stat-label")
                    yield Button("−", id=f"dec-{stat}", classes="stat-btn")
                    yield Button("+", id=f"inc-{stat}", classes="stat-btn")
                    yield Static(f"{self.stat_values[stat]}", id=f"val-{stat}", classes="stat-value")
                    yield Static(f"({self._mod_str(self.stat_values[stat])})", id=f"mod-{stat}", classes="stat-mod")
                    # NOTE: Manual Input for stat values disabled — was glitchy
                    # with direct typing. Keeping +/- buttons only for now.

            with Horizontal(id="creation-buttons"):
                yield Button("Roll Random", id="btn-roll-random")
                yield Button("Start Adventure", id="btn-start")

    def _points_remaining(self) -> int:
        return TOTAL_POINTS - sum(self.stat_values.values())

    def _mod_str(self, value: int) -> str:
        mod = (value - 10) // 2
        return f"+{mod}" if mod >= 0 else str(mod)

    def _refresh_stats(self) -> None:
        for stat in STAT_NAMES:
            val_widget = self.query_one(f"#val-{stat}", Static)
            mod_widget = self.query_one(f"#mod-{stat}", Static)
            val_widget.update(str(self.stat_values[stat]))
            mod_widget.update(f"({self._mod_str(self.stat_values[stat])})")
        pts = self.query_one("#stat-points-remaining", Static)
        pts.update(f"Points remaining: {self._points_remaining()}")

    @on(Button.Pressed)
    def handle_button(self, event: Button.Pressed) -> None:
        btn_id = event.button.id or ""

        if btn_id.startswith("inc-"):
            stat = btn_id[4:]
            if self._points_remaining() > 0 and self.stat_values[stat] < 18:
                self.stat_values[stat] += 1
                self._refresh_stats()

        elif btn_id.startswith("dec-"):
            stat = btn_id[4:]
            if self.stat_values[stat] > 3:
                self.stat_values[stat] -= 1
                self._refresh_stats()

        elif btn_id == "btn-roll-random":
            import random
            for stat in STAT_NAMES:
                self.stat_values[stat] = random.randint(8, 16)
            # Adjust to hit total points
            diff = TOTAL_POINTS - sum(self.stat_values.values())
            while diff != 0:
                stat = random.choice(STAT_NAMES)
                if diff > 0 and self.stat_values[stat] < 18:
                    self.stat_values[stat] += 1
                    diff -= 1
                elif diff < 0 and self.stat_values[stat] > 3:
                    self.stat_values[stat] -= 1
                    diff += 1
            self._refresh_stats()

        elif btn_id == "btn-start":
            # Validate points
            if self._points_remaining() != 0:
                pts = self.query_one("#stat-points-remaining", Static)
                pts.update(f"[#cc4444]Distribute all points before starting! ({self._points_remaining()} remaining)[/]")
                return
            name_input = self.query_one("#char-name", Input)
            name = name_input.value.strip() or "Adventurer"
            stats = Stats(**self.stat_values)
            self.app.start_game(name, stats)  # type: ignore


# ---------------------------------------------------------------------------
# Game Screen
# ---------------------------------------------------------------------------

class GameScreen(Screen):
    BINDINGS = [
        ("f3", "toggle_perf", "Perf Monitor"),
        ("i", "show_inventory", "Inventory"),
        ("s", "save_game", "Save"),
        ("escape", "quit_game", "Quit"),
    ]

    def compose(self) -> ComposeResult:
        yield StatsBar(id="stats-bar")
        yield PerfMonitor(id="perf-monitor")
        yield NarrativeLog(id="narrative-log", highlight=True, markup=True, wrap=True)
        yield ActionPanel(id="action-panel")
        yield Input(
            placeholder="Enter action number or type freely...",
            id="player-input",
        )
        yield Footer()

    def on_mount(self) -> None:
        perf = self.query_one("#perf-monitor", PerfMonitor)
        perf.display = False

        # Border titles on panels
        stats = self.query_one("#stats-bar", StatsBar)
        stats.border_title = "Status"

        action = self.query_one("#action-panel", ActionPanel)
        action.border_title = "Actions"

        log = self.query_one("#narrative-log", NarrativeLog)
        log.border_title = "Chronicle"

        inp = self.query_one("#player-input", Input)
        inp.focus()
        self.app.on_game_screen_ready()  # type: ignore

    def action_toggle_perf(self) -> None:
        perf = self.query_one("#perf-monitor", PerfMonitor)
        perf.display = not perf.display
        if perf.display:
            perf.refresh_stats()

    def action_show_inventory(self) -> None:
        self.app._show_inventory()  # type: ignore

    def action_save_game(self) -> None:
        self.app._open_save_screen()  # type: ignore

    def action_quit_game(self) -> None:
        self.app.exit()

    @on(Input.Submitted, "#player-input")
    def handle_input(self, event: Input.Submitted) -> None:
        value = event.value.strip()
        if not value:
            return
        event.input.clear()
        self.app.handle_player_input(value)  # type: ignore


# ---------------------------------------------------------------------------
# Settings Screen
# ---------------------------------------------------------------------------

def _load_settings() -> NarratorConfig:
    if SETTINGS_PATH.exists():
        data = json.loads(SETTINGS_PATH.read_text())
        return NarratorConfig.model_validate(data)
    return NarratorConfig()


def _save_settings(config: NarratorConfig) -> None:
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps(config.model_dump(), indent=2))


def _read_slot_metadata(slot: int, saves_dir: Path) -> dict | None:
    """Return metadata for a save slot, or None if empty.

    On successful read: returns {'name', 'room_name', 'turn_number',
    'timestamp', 'corrupt': False}.
    On parse failure: returns a dict with 'corrupt': True (so callers can
    still show something in the UI).
    On missing file: returns None.
    """
    path = saves_dir / f"slot_{slot}.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
        player = data.get("player", {}) or {}
        rooms = data.get("rooms", {}) or {}
        pos = player.get("position", "")
        room_name = rooms.get(pos, {}).get("name", "Unknown")
        mtime = datetime.fromtimestamp(path.stat().st_mtime)
        return {
            "name": player.get("name", "?"),
            "room_name": room_name,
            "turn_number": data.get("turn_number", 0),
            "timestamp": mtime.strftime("%Y-%m-%d %H:%M"),
            "corrupt": False,
        }
    except (json.JSONDecodeError, OSError, KeyError, TypeError, AttributeError):
        try:
            mtime = datetime.fromtimestamp(path.stat().st_mtime)
            return {
                "name": "<corrupt>",
                "room_name": "—",
                "turn_number": 0,
                "timestamp": mtime.strftime("%Y-%m-%d %H:%M"),
                "corrupt": True,
            }
        except OSError:
            return None


class SettingsScreen(Screen):
    _model_list: list[str] = []

    def compose(self) -> ComposeResult:
        self._config = _load_settings()

        with VerticalScroll(id="settings-container"):
            yield Static("Settings", id="settings-title")

            # Backend selector
            yield Static("Backend:", classes="settings-label")
            yield Select(
                [(name, name) for name in ["ollama", "openrouter"]],
                value=self._config.backend,
                id="backend-select",
            )

            # Model input with typeahead suggestions
            yield Static("Model (type to search):", classes="settings-label")
            yield Input(
                value=self._config.model,
                placeholder="Start typing to search models...",
                id="model-input",
            )
            yield Static("", id="model-hint")

            # API key (for OpenRouter)
            yield Static("OpenRouter API Key (paste with Ctrl+V):", id="apikey-label", classes="settings-label")
            yield Input(
                value=self._config.api_key,
                placeholder="sk-or-v1-...",
                id="apikey-input",
            )

            # Status / test output
            yield Static("", id="settings-status")
            yield Static("", id="test-prompt-output")

            # Buttons
            yield Button("Test Connection", id="btn-test", classes="settings-btn")
            yield Button("Test Prompt", id="btn-test-prompt", classes="settings-btn")
            yield Button("Save Settings", id="btn-save", classes="settings-btn")
            yield Button("Back", id="btn-back", classes="settings-btn")

    def on_mount(self) -> None:
        self._refresh_models()
        self._update_apikey_visibility()

    def _refresh_models(self) -> None:
        """Fetch available models and set up typeahead suggestions."""
        backend_type = self._config.backend
        model_input = self.query_one("#model-input", Input)
        hint = self.query_one("#model-hint", Static)

        if backend_type == "ollama":
            backend = create_backend("ollama")
            self._model_list = backend.list_models()
            if not self._model_list:
                self._model_list = ["qwen3:14b-q4_K_M", "qwen3:8b-q4_K_M"]
            hint.update(f"[#555555]{len(self._model_list)} local model(s)[/]")
        else:
            # Fetch live model list from OpenRouter
            hint.update("[#555555]Fetching models from OpenRouter...[/]")
            self._model_list = self._fetch_openrouter_models()
            hint.update(f"[#555555]{len(self._model_list)} model(s) available — type to filter[/]")

        # Set up suggester
        model_input.suggester = SuggestFromList(self._model_list, case_sensitive=False)

        # Keep current value if it's valid
        if self._config.model and self._config.model in self._model_list:
            model_input.value = self._config.model

    def _fetch_openrouter_models(self) -> list[str]:
        """Fetch the full model list from OpenRouter's API."""
        try:
            import httpx
            resp = httpx.get(
                "https://openrouter.ai/api/v1/models",
                headers={"Authorization": f"Bearer {self._config.api_key}"} if self._config.api_key else {},
                timeout=10.0,
            )
            if resp.status_code == 200:
                data = resp.json()
                models = [m["id"] for m in data.get("data", []) if m.get("id")]
                # Sort: put well-known providers first
                priority = ["anthropic/", "openai/", "google/", "meta-llama/", "qwen/", "mistralai/", "deepseek/"]
                def sort_key(m: str) -> tuple[int, str]:
                    for i, prefix in enumerate(priority):
                        if m.startswith(prefix):
                            return (i, m)
                    return (len(priority), m)
                models.sort(key=sort_key)
                return models
        except Exception:
            pass
        # Fallback to curated list
        return list(OPENROUTER_MODELS)

    def _update_apikey_visibility(self) -> None:
        apikey_label = self.query_one("#apikey-label", Static)
        apikey_input = self.query_one("#apikey-input", Input)
        show = self._config.backend == "openrouter"
        apikey_label.display = show
        apikey_input.display = show

    @on(Select.Changed, "#backend-select")
    def backend_changed(self, event: Select.Changed) -> None:
        if event.value and event.value != Select.BLANK:
            self._config.backend = str(event.value)
            self._refresh_models()
            self._update_apikey_visibility()

    @on(Input.Changed, "#model-input")
    def model_input_changed(self, event: Input.Changed) -> None:
        self._config.model = event.value

    @on(Input.Changed, "#apikey-input")
    def apikey_changed(self, event: Input.Changed) -> None:
        self._config.api_key = event.value

    @on(Button.Pressed, "#btn-test")
    def test_connection(self) -> None:
        status = self.query_one("#settings-status", Static)
        status.update("[#c4a44a]Testing...[/]")

        backend = create_backend(self._config.backend, self._config.api_key)
        if backend.is_available():
            models = backend.list_models()
            status.update(f"[#44aa44]Connected! {len(models)} model(s) available.[/]")
        else:
            status.update("[#cc4444]Connection failed. Check your setup.[/]")

    @on(Button.Pressed, "#btn-test-prompt")
    def test_prompt(self) -> None:
        status = self.query_one("#settings-status", Static)
        output = self.query_one("#test-prompt-output", Static)
        status.update("[#c4a44a]Sending test prompt...[/]")
        output.update("")

        backend = create_backend(self._config.backend, self._config.api_key)
        if not backend.is_available():
            status.update("[#cc4444]Backend not available.[/]")
            return

        try:
            import time
            t0 = time.monotonic()
            result = backend.chat(
                model=self._config.model,
                messages=[
                    {"role": "system", "content": "You are a dark fantasy dungeon master. Second person, present tense. 2 sentences max."},
                    {"role": "user", "content": "Describe a torch-lit stone corridor in a dungeon."},
                ],
                temperature=0.9,
                max_tokens=150,
            )
            elapsed = (time.monotonic() - t0) * 1000
            status.update(f"[#44aa44]Response in {elapsed:.0f}ms[/]")
            output.update(f"[italic #aaaaaa]{result}[/]")
        except Exception as e:
            status.update(f"[#cc4444]Prompt failed: {e}[/]")

    @on(Button.Pressed, "#btn-save")
    def save_settings(self) -> None:
        _save_settings(self._config)
        status = self.query_one("#settings-status", Static)
        status.update("[#44aa44]Settings saved.[/]")

    @on(Button.Pressed, "#btn-back")
    def go_back(self) -> None:
        self.app.pop_screen()


# ---------------------------------------------------------------------------
# Loading Screen
# ---------------------------------------------------------------------------

class LoadingScreen(Screen):
    _start_time: float = 0.0

    def compose(self) -> ComposeResult:
        import time
        self._start_time = time.monotonic()
        with Container(id="loading-container"):
            yield Static("⚔ Forging the Dungeon ⚔", id="loading-title")
            yield Static("Preparing...", id="loading-status")
            yield Static("[#333333]" + "░" * 40 + "[/]", id="loading-bar")
            yield LoadingIndicator(id="loading-spinner")
            yield RichLog(id="loading-log", markup=True, wrap=True)

    def update_status(self, text: str, progress: float = 0.0) -> None:
        """Update the loading status, progress bar, and append to the log."""
        try:
            import time
            elapsed = time.monotonic() - self._start_time
            status = self.query_one("#loading-status", Static)
            bar = self.query_one("#loading-bar", Static)
            log = self.query_one("#loading-log", RichLog)
            status.update(f"[#aaaaaa]{text}[/]  [#555555]({elapsed:.0f}s)[/]")
            filled = int(progress * 40)
            bar.update(
                f"[#c4a44a]{'█' * filled}[/][#333333]{'░' * (40 - filled)}[/]"
                f" [#888888]{int(progress * 100)}%[/]"
            )
            from rich.text import Text
            log.write(Text(f"  [{elapsed:.1f}s] {text}", style="#666666"))
        except Exception:
            pass  # Screen might not be mounted yet


# ---------------------------------------------------------------------------
# Game Over Screen
# ---------------------------------------------------------------------------

class GameOverScreen(Screen):
    def __init__(self, turns: int, cause: str = "death") -> None:
        super().__init__()
        self.turns = turns
        self.cause = cause

    def compose(self) -> ComposeResult:
        with Container(id="gameover-container"):
            yield Static("☠ YOU HAVE PERISHED ☠", id="gameover-title")
            yield Static(
                f"You survived [bold]{self.turns}[/] turns before meeting your end.\n\n"
                f"Cause: [bold #cc4444]{self.cause}[/]",
                id="gameover-summary",
            )
            with Horizontal(id="gameover-buttons"):
                yield Button("New Game", id="btn-gameover-new")
                yield Button("Quit", id="btn-gameover-quit")

    @on(Button.Pressed, "#btn-gameover-new")
    def new_game(self) -> None:
        self.app.pop_screen()
        self.app.pop_screen()
        self.app.push_screen(CharacterCreationScreen())

    @on(Button.Pressed, "#btn-gameover-quit")
    def quit_game(self) -> None:
        self.app.exit()


# ---------------------------------------------------------------------------
# Inventory Modal
# ---------------------------------------------------------------------------

class InventoryScreen(ModalScreen):
    """Interactive inventory — select items to equip, use, or drop."""

    def __init__(self, items_data: list[dict]) -> None:
        super().__init__()
        self.items_data = items_data

    def compose(self) -> ComposeResult:
        with Container(id="inventory-modal"):
            with Container(id="inventory-container"):
                yield Static("⚔ Inventory ⚔", id="inventory-title")
                yield DataTable(id="inventory-table", cursor_type="row")
                yield Static("", id="inventory-actions-hint")
                yield Button("Equip / Unequip", id="inv-equip", classes="inv-btn")
                yield Button("Use Item", id="inv-use", classes="inv-btn")
                yield Button("Drop Item", id="inv-drop", classes="inv-btn")
                yield Button("Close [Esc]", id="inv-close", classes="inv-btn")

    def on_mount(self) -> None:
        table = self.query_one("#inventory-table", DataTable)
        table.add_columns("Item", "Type", "Wt", "Status")
        for item in self.items_data:
            table.add_row(
                item.get("name", "?"),
                item.get("type", "?"),
                f"{item.get('weight', 0):.1f}",
                item.get("status", ""),
                key=item.get("item_id", ""),
            )
        self._update_hint()

    def _selected_item(self) -> dict | None:
        table = self.query_one("#inventory-table", DataTable)
        if table.cursor_row is not None and 0 <= table.cursor_row < len(self.items_data):
            return self.items_data[table.cursor_row]
        return None

    def _update_hint(self) -> None:
        hint = self.query_one("#inventory-actions-hint", Static)
        item = self._selected_item()
        if not item:
            hint.update("[#555555]Select an item with arrow keys[/]")
            return
        actions = []
        itype = item.get("type", "")
        status = item.get("status", "")
        if itype in ("weapon", "armor") and "equipped" not in status:
            actions.append("[#c4a44a]Equip[/]")
        if itype in ("weapon", "armor") and "equipped" in status:
            actions.append("[#c4a44a]Unequip[/]")
        if itype == "consumable":
            actions.append("[#44aa44]Use[/]")
        actions.append("[#888888]Drop[/]")
        hint.update(f"  {item['name']}: {' | '.join(actions)}")

    @on(DataTable.RowHighlighted)
    def cursor_moved(self) -> None:
        self._update_hint()

    @on(Button.Pressed, "#inv-equip")
    def equip_item(self) -> None:
        item = self._selected_item()
        if not item:
            return
        item_id = item.get("item_id", "")
        status = item.get("status", "")
        if "equipped" in status:
            # Unequip
            slot = "weapon" if "weapon" in status else "armor"
            self.app.engine.process_action(  # type: ignore
                Action(action_type=ActionType.UNEQUIP, label="", target=slot)
            )
        else:
            self.app.engine.process_action(  # type: ignore
                Action(action_type=ActionType.EQUIP, label="", target=item_id)
            )
        self.dismiss()
        self.app.notify("Equipment updated", severity="information")  # type: ignore

    @on(Button.Pressed, "#inv-use")
    def use_item(self) -> None:
        item = self._selected_item()
        if not item or item.get("type") != "consumable":
            return
        item_id = item.get("item_id", "")
        self.app.engine.process_action(  # type: ignore
            Action(action_type=ActionType.USE_ITEM, label="", target=item_id)
        )
        self.dismiss()
        self.app.notify(f"Used {item['name']}", severity="information")  # type: ignore

    @on(Button.Pressed, "#inv-drop")
    def drop_item(self) -> None:
        item = self._selected_item()
        if not item:
            return
        item_id = item.get("item_id", "")
        self.app.engine.process_action(  # type: ignore
            Action(action_type=ActionType.DROP, label="", target=item_id)
        )
        self.dismiss()
        self.app.notify(f"Dropped {item['name']}", severity="information")  # type: ignore

    @on(Button.Pressed, "#inv-close")
    def close_modal(self) -> None:
        self.dismiss()

    def key_escape(self) -> None:
        self.dismiss()


# ---------------------------------------------------------------------------
# Save / Load Modal
# ---------------------------------------------------------------------------

class SaveLoadScreen(ModalScreen):
    """Save or load game — 3 slots, metadata-driven display.

    mode="save": opened from GameScreen via `s` key. Writes state to a slot.
    mode="load": opened from TitleScreen via "Load Game" button. Reads state.
    """

    BINDINGS = [("escape", "close", "Close")]

    SLOT_COUNT = 3
    SAVES_DIR = Path(__file__).parent.parent / "saves"

    def __init__(self, mode: str) -> None:
        super().__init__()
        assert mode in ("save", "load"), f"Invalid mode: {mode}"
        self.mode = mode
        self._pending_overwrite_slot: int | None = None

    def compose(self) -> ComposeResult:
        with Container(id="saveload-modal"):
            with Container(id="saveload-container"):
                title = "⚔ Save Game ⚔" if self.mode == "save" else "⚔ Load Game ⚔"
                subtitle = (
                    "Select a slot to save your current game."
                    if self.mode == "save"
                    else "Select a slot to restore a saved game."
                )
                yield Static(title, id="saveload-title")
                yield Static(subtitle, id="saveload-subtitle")
                with Vertical(id="saveload-slots"):
                    for slot in range(1, self.SLOT_COUNT + 1):
                        yield Button(
                            "",
                            id=f"slot-{slot}",
                            classes="slot-btn",
                        )
                yield Static("", id="saveload-status")
                yield Button("Back [Esc]", id="saveload-back", classes="saveload-btn")

    def on_mount(self) -> None:
        self._refresh_slots()

    def _refresh_slots(self) -> None:
        for slot in range(1, self.SLOT_COUNT + 1):
            btn = self.query_one(f"#slot-{slot}", Button)
            btn.label = self._format_slot_label(slot)

    def _format_slot_label(self, slot: int) -> str:
        meta = _read_slot_metadata(slot, self.SAVES_DIR)
        if meta is None:
            hint = "(Press to save here)" if self.mode == "save" else "—"
            return f"[bold]Slot {slot}[/] — [#666666]Empty[/]\n  [#444444]{hint}[/]"
        if meta["corrupt"]:
            return (
                f"[bold]Slot {slot}[/] — [#cc4444]<corrupt>[/]\n"
                f"  [#666666]{meta['timestamp']}[/]"
            )
        return (
            f"[bold]Slot {slot}[/] — [#c4a44a]{meta['name']}[/]\n"
            f"  [#aaaaaa]{meta['room_name']} · Turn {meta['turn_number']}[/]  "
            f"[#666666]{meta['timestamp']}[/]"
        )

    @on(Button.Pressed, ".slot-btn")
    def slot_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id or ""
        if not btn_id.startswith("slot-"):
            return
        try:
            slot = int(btn_id.split("-")[1])
        except (IndexError, ValueError):
            return

        meta = _read_slot_metadata(slot, self.SAVES_DIR)
        status = self.query_one("#saveload-status", Static)

        if self.mode == "save":
            if meta is None or meta.get("corrupt"):
                # Empty or corrupt — overwrite immediately
                self._pending_overwrite_slot = None
                self._do_save(slot)
            elif self._pending_overwrite_slot == slot:
                # Second press on the same slot — commit the overwrite
                self._pending_overwrite_slot = None
                self._do_save(slot)
            else:
                # First press on an occupied slot — arm the confirmation
                self._pending_overwrite_slot = slot
                status.update(
                    f"[#cc8844]Slot {slot} has a save. "
                    f"Press Slot {slot} again to overwrite, or pick another slot.[/]"
                )
        else:  # load mode
            self._pending_overwrite_slot = None
            if meta is None:
                status.update("[#666666]That slot is empty.[/]")
                return
            if meta.get("corrupt"):
                status.update("[#cc4444]That save is corrupt and can't be loaded.[/]")
                return
            self._do_load(slot)

    def _do_save(self, slot: int) -> None:
        status = self.query_one("#saveload-status", Static)
        try:
            self.app._save_to_slot(slot)  # type: ignore
        except Exception as e:
            status.update(f"[#cc4444]Save failed: {e}[/]")
            return
        status.update(f"[#44aa44]Saved to slot {slot}.[/]")
        self._refresh_slots()
        self.app.notify(f"Game saved to slot {slot}", severity="information")

    def _do_load(self, slot: int) -> None:
        # Dismiss the modal first; app method handles screen transitions.
        self.dismiss()
        self.app._load_from_slot(slot)  # type: ignore

    @on(Button.Pressed, "#saveload-back")
    def go_back(self) -> None:
        self.dismiss()

    def action_close(self) -> None:
        self.dismiss()


# ---------------------------------------------------------------------------
# Dialogue Modal — NPC conversation
# ---------------------------------------------------------------------------


class DialogueScreen(ModalScreen):
    """Modal multi-turn NPC conversation.

    One TALK action opens this modal. The player can ask multiple questions
    in sequence — each question costs 0 game turns (the TALK action that
    opened the modal already ticked the engine clock once for the whole
    conversation). Esc or the "Leave conversation" button dismisses.

    The modal's input drives a single async LLM call per question via the
    app's `handle_dialogue_question` method. While the LLM is in flight the
    input is disabled and a loading indicator appears in the conversation
    log; on response, the input is re-enabled and refocused for the next
    question.

    Designed to NOT crash if the LLM is unavailable — `respond_as_npc`
    falls back to a hand-authored canned shrug per disposition tier.
    """

    def __init__(self, npc_id: str, npc_name: str, disposition_word: str) -> None:
        super().__init__()
        self.npc_id = npc_id
        self.npc_name = npc_name
        self.disposition_word = disposition_word
        self._loading = False

    def compose(self) -> ComposeResult:
        with Container(id="dialogue-modal"):
            with Container(id="dialogue-container"):
                yield Static(
                    f"⚱ Speaking with [b]{self.npc_name}[/] [#888]({self.disposition_word})[/] ⚱",
                    id="dialogue-title",
                )
                yield RichLog(id="dialogue-log", wrap=True, markup=True, auto_scroll=True)
                yield Input(
                    placeholder=f"Ask {self.npc_name} something... (Esc to leave)",
                    id="dialogue-input",
                )
                yield Button("Leave conversation [Esc]", id="dialogue-leave", classes="dlg-btn")

    def on_mount(self) -> None:
        log = self.query_one("#dialogue-log", RichLog)
        log.write(f"[#888888]You approach {self.npc_name}.[/]")
        log.write(f"[#666666]({self.npc_name} watches you.)[/]")
        self.query_one("#dialogue-input", Input).focus()

    @on(Input.Submitted, "#dialogue-input")
    def on_question(self, event: Input.Submitted) -> None:
        question = event.value.strip()
        if not question or self._loading:
            return
        event.input.clear()
        self._loading = True
        log = self.query_one("#dialogue-log", RichLog)
        log.write(f"[#c4a44a]> {question}[/]")
        log.write(f"[#555555]  ({self.npc_name} thinks...)[/]")
        # Disable input while LLM call is in flight to prevent double-submit
        input_widget = self.query_one("#dialogue-input", Input)
        input_widget.disabled = True
        # Run the LLM call in a worker thread so the modal doesn't freeze
        self.run_worker(
            lambda: self._fetch_response_sync(question),
            thread=True,
            exclusive=True,
        )

    def _fetch_response_sync(self, question: str) -> None:
        """Worker-thread body. Calls the app's dialogue handler (sync) and
        schedules the UI update on the main thread via call_from_thread."""
        try:
            response = self.app.handle_dialogue_question(self.npc_id, question)  # type: ignore
        except Exception as e:
            response = f"({self.npc_name} stares at you. Something went wrong: {e})"
        self.app.call_from_thread(self._show_response, response)

    def _show_response(self, response: str) -> None:
        """Main-thread callback: append the NPC response and re-enable input."""
        log = self.query_one("#dialogue-log", RichLog)
        log.write(f"[#dde8ee]{self.npc_name}:[/] {response}")
        self._loading = False
        input_widget = self.query_one("#dialogue-input", Input)
        input_widget.disabled = False
        input_widget.focus()

    @on(Button.Pressed, "#dialogue-leave")
    def leave_conversation(self) -> None:
        self.dismiss()

    def key_escape(self) -> None:
        # Don't bail out mid-LLM-call — let the response land first.
        if self._loading:
            return
        self.dismiss()
