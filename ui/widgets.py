"""Custom Textual widgets for the game TUI."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.text import Text
from textual.widgets import Input, RichLog, Static

if TYPE_CHECKING:
    from schemas import Action, PlayerState, GameState


class StatsBar(Static):
    """Top panel showing HP, stats, equipment, and status effects."""

    def render_player(self, state: GameState) -> None:
        player = state.player
        room = state.rooms.get(player.position)
        room_name = room.name if room else "Unknown"

        # HP bar
        hp_ratio = player.hp / player.max_hp if player.max_hp > 0 else 0
        bar_width = 20
        filled = int(hp_ratio * bar_width)
        if hp_ratio > 0.6:
            hp_color = "green"
        elif hp_ratio > 0.3:
            hp_color = "yellow"
        else:
            hp_color = "red"

        bar = f"[{hp_color}]{'█' * filled}[/][#333333]{'░' * (bar_width - filled)}[/]"

        # Stats line
        s = player.stats
        stats_str = (
            f"[#888888]STR:[/][#c4a44a]{s.strength:>2}[/]  "
            f"[#888888]DEX:[/][#c4a44a]{s.dexterity:>2}[/]  "
            f"[#888888]CON:[/][#c4a44a]{s.constitution:>2}[/]  "
            f"[#888888]INT:[/][#c4a44a]{s.intelligence:>2}[/]  "
            f"[#888888]WIS:[/][#c4a44a]{s.wisdom:>2}[/]  "
            f"[#888888]CHA:[/][#c4a44a]{s.charisma:>2}[/]"
        )

        # Equipment
        weapon_name = "Unarmed"
        if player.equipped_weapon:
            from schemas import Item
            item = state.items.get(player.equipped_weapon)
            if item:
                weapon_name = item.name

        armor_name = "None"
        if player.equipped_armor:
            item = state.items.get(player.equipped_armor)
            if item:
                armor_name = item.name

        # Status effects
        effects = ""
        if player.active_effects:
            effect_strs = [f"[#ff6666]{e.name}({e.duration_turns}t)[/]" for e in player.active_effects]
            effects = f"  │  {' '.join(effect_strs)}"

        content = (
            f"[bold #c4a44a]≡ {room_name}[/]  │  "
            f"HP: {bar} [{'red' if hp_ratio < 0.3 else '#aaaaaa'}]{player.hp}/{player.max_hp}[/]  │  "
            f"AC:[#c4a44a]{player.ac}[/]  │  "
            f"⚔ {weapon_name}  🛡 {armor_name}{effects}\n"
            f"{stats_str}"
        )
        self.update(content)


class NarrativeLog(RichLog):
    """Scrolling narrative text area in the center panel."""

    def narrate(self, text: str, style: str = "") -> None:
        """Add narrative text with optional styling."""
        if style:
            self.write(Text(text, style=style))
        else:
            self.write(Text(text))

    def narrate_combat(self, text: str) -> None:
        self.write(Text(f"⚔ {text}", style="bold #cc4444"))

    def narrate_event(self, text: str) -> None:
        self.write(Text(f"✦ {text}", style="italic #c4a44a"))

    def narrate_system(self, text: str) -> None:
        self.write(Text(text, style="#666666"))

    def narrate_success(self, text: str) -> None:
        self.write(Text(f"✓ {text}", style="#44aa44"))

    def narrate_failure(self, text: str) -> None:
        self.write(Text(f"✗ {text}", style="#aa4444"))

    def narrate_loot(self, text: str) -> None:
        self.write(Text(f"◆ {text}", style="#c4a44a"))


class ActionPanel(Static):
    """Bottom panel showing numbered action choices."""

    def render_actions(self, actions: list[Action]) -> None:
        if not actions:
            self.update("[#666666]No actions available.[/]")
            return

        lines: list[str] = []
        for i, action in enumerate(actions, 1):
            lines.append(f"  [bold #c4a44a][{i}][/] {action.label}")

        self.update("\n".join(lines))

    def render_combat_status(self, actions: list[Action], enemies_info: str) -> None:
        lines = [f"[bold #cc4444]── COMBAT ──[/]  {enemies_info}", ""]
        for i, action in enumerate(actions, 1):
            lines.append(f"  [bold #c4a44a][{i}][/] {action.label}")
        self.update("\n".join(lines))


class PerfMonitor(Static):
    """Optional GPU/LLM performance overlay. Toggle with F3."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._nvml_available = False
        self._handle = None
        self.llm_last_ms: float = 0
        self.llm_calls: int = 0
        self.llm_total_ms: float = 0
        try:
            import pynvml
            pynvml.nvmlInit()
            self._handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            self._nvml_available = True
        except Exception:
            pass

    def refresh_stats(self) -> None:
        if not self._nvml_available or not self._handle:
            self.update("[#666666]GPU monitoring unavailable[/]")
            return

        import pynvml
        try:
            mem = pynvml.nvmlDeviceGetMemoryInfo(self._handle)
            util = pynvml.nvmlDeviceGetUtilizationRates(self._handle)
            temp = pynvml.nvmlDeviceGetTemperature(self._handle, 0)

            vram_used = mem.used // (1024 ** 2)
            vram_total = mem.total // (1024 ** 2)
            vram_pct = (mem.used / mem.total) * 100 if mem.total > 0 else 0

            # VRAM bar
            bar_w = 15
            filled = int(vram_pct / 100 * bar_w)
            if vram_pct > 90:
                color = "#cc4444"
            elif vram_pct > 70:
                color = "#c4a44a"
            else:
                color = "#44aa44"
            vram_bar = f"[{color}]{'█' * filled}[/][#333333]{'░' * (bar_w - filled)}[/]"

            # LLM timing
            avg_ms = self.llm_total_ms / self.llm_calls if self.llm_calls > 0 else 0

            self.update(
                f"[#555555]GPU:[/] {util.gpu:>3}%  "
                f"[#555555]VRAM:[/] {vram_bar} {vram_used}/{vram_total}MB  "
                f"[#555555]Temp:[/] {temp}°C  "
                f"[#555555]LLM:[/] {self.llm_last_ms:.0f}ms "
                f"[#555555](avg {avg_ms:.0f}ms, {self.llm_calls} calls)[/]"
            )
        except Exception:
            self.update("[#666666]GPU read error[/]")

    def record_llm_call(self, duration_ms: float) -> None:
        self.llm_last_ms = duration_ms
        self.llm_calls += 1
        self.llm_total_ms += duration_ms


## GameInput widget removed — replaced with a direct Input in GameScreen.compose()
