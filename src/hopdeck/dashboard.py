"""The live dashboard that opens when you run `hop` on its own."""

from __future__ import annotations

from collections.abc import Callable
from typing import ClassVar

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal
from textual.theme import Theme
from textual.widgets import DataTable, Footer, Input, RichLog, Static

from hopdeck import look, ssh, status
from hopdeck.errors import HopdeckError
from hopdeck.inventory import Host, Inventory

REFRESH_SECONDS = 30
COLUMNS = ("", "Host", "Address", "System", "Load", "Memory", "Disk", "Up", "Tags")

THEME = Theme(
    name="hopdeck",
    primary=look.VIOLET,
    secondary=look.CYAN,
    accent=look.CYAN,
    success=look.GREEN,
    warning=look.AMBER,
    error=look.RED,
    foreground="#e6e9f2",
    background="#0d1017",
    surface="#131722",
    panel="#1b2030",
    dark=True,
)


class HostTable(DataTable[Text | str]):
    BINDINGS: ClassVar[list[BindingType]] = [Binding("enter", "app.connect", "Connect")]


class Dashboard(App[None]):
    TITLE = "Hopdeck"
    CSS = """
    #top { height: 4; padding: 1 2 0 2; }
    #logo { width: auto; }
    #summary { width: 1fr; text-align: right; }
    #hosts { height: 1fr; margin: 1 1 0 1; background: $background; }
    #hosts > .datatable--header { background: $background; color: $foreground 60%; }
    #hosts > .datatable--cursor { background: $primary 25%; color: $foreground; }
    #output { height: 40%; margin: 1 1 0 1; padding: 0 1; border-top: solid $panel; display: none;
        background: $surface; overflow-y: auto; scrollbar-size-vertical: 1; }
    #ask { margin: 0 1; border: round $primary; display: none; }
    #empty { height: 1fr; content-align: center middle; display: none; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("space", "mark", "Mark"),
        Binding("x", "ask('run')", "Run command"),
        Binding("slash", "ask('filter')", "Filter", key_display="/"),
        Binding("r", "refresh", "Refresh"),
        Binding("escape", "close", "Back", show=False),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self, connect: Callable[[Host], int]) -> None:
        super().__init__()
        self._connect = connect
        self._hosts: dict[str, Host] = {}
        self._results: dict[str, ssh.Result] = {}
        self._marked: set[str] = set()
        self._filter = ""
        self._asking = ""
        self._checking = False

    def compose(self) -> ComposeResult:
        with Horizontal(id="top"):
            yield Static(look.logo(), id="logo")
            yield Static(id="summary")
        # Keep each cell's own color in the highlighted row, so warnings stay visible.
        yield HostTable(id="hosts", cursor_type="row", cursor_foreground_priority="renderable")
        yield Static(
            "No hosts yet.\n\nQuit with q, then run:\n"
            "hop add web deploy@203.0.113.10\n\nor bring in your SSH config with:\nhop import",
            id="empty",
        )
        yield RichLog(id="output", wrap=True)
        yield Input(id="ask")
        yield Footer()

    def on_mount(self) -> None:
        self.register_theme(THEME)
        self.theme = "hopdeck"
        for heading in COLUMNS:
            self._table.add_column(heading, key=heading)
        self._table.focus()
        self.action_refresh()
        self.set_interval(REFRESH_SECONDS, self.action_refresh)

    @property
    def _table(self) -> HostTable:
        return self.query_one("#hosts", HostTable)

    def action_refresh(self) -> None:
        try:
            self._hosts = {host.name: host for host in Inventory()}
        except HopdeckError as error:
            self.notify(str(error), severity="error")
            return
        self._marked &= self._hosts.keys()
        self._draw()
        if self._hosts and not self._checking:
            self._checking = True
            self._check(list(self._hosts.values()))

    @work(thread=True, group="check")
    def _check(self, hosts: list[Host]) -> None:
        try:
            for result in ssh.on_all(hosts, status.check):
                self.call_from_thread(self._checked, result)
        finally:
            self._checking = False

    def _checked(self, result: ssh.Result) -> None:
        name = result.host.name
        self._results[name] = result
        if name in self._hosts and name in self._table.rows:
            for heading, cell in zip(COLUMNS, self._row(self._hosts[name]), strict=True):
                self._table.update_cell(name, heading, cell, update_width=True)
        self._summarize()

    def _draw(self) -> None:
        table = self._table
        current = self._current_name()
        table.clear()
        for host in self._visible():
            table.add_row(*self._row(host), key=host.name)
        if current is not None and current in table.rows:
            table.move_cursor(row=table.get_row_index(current))
        table.display = bool(self._hosts)
        self.query_one("#empty").display = not self._hosts
        self._summarize()

    def _visible(self) -> list[Host]:
        words = self._filter.lower().split()
        return [
            host
            for host in self._hosts.values()
            if all(
                word in f"{host.name} {host.label} {' '.join(f'@{t}' for t in host.tags)}".lower()
                for word in words
            )
        ]

    def _row(self, host: Host) -> list[Text | str]:
        marked = host.name in self._marked
        name = Text(f"{'✓ ' if marked else ''}{host.name}", style=look.CYAN if marked else "bold")
        address = Text(host.label, style=look.MUTED)
        result = self._results.get(host.name)
        if result is None:
            dot, system = Text("○", style=look.MUTED), Text("checking", style=look.MUTED)
            return [dot, name, address, system, "", "", "", "", look.tags(host.tags)]
        if not result.ok:
            dot, system = Text("●", style=look.RED), Text("offline", style=look.RED)
            return [dot, name, address, system, "", "", "", "", look.tags(host.tags)]
        health = status.parse(result.stdout)
        return [
            Text("●", style=look.GREEN),
            name,
            address,
            Text(health.os or "–"),
            look.meter(health.load),
            look.meter(health.memory),
            look.meter(health.disk),
            look.duration(health.uptime),
            look.tags(host.tags),
        ]

    def _summarize(self) -> None:
        known = [self._results[name] for name in self._hosts if name in self._results]
        online = sum(result.ok for result in known)
        offline = len(known) - online
        text = Text(f"{online} online", style=look.GREEN)
        if offline:
            text.append(f"   {offline} offline", style=look.RED)
        waiting = len(self._hosts) - len(known)
        if waiting:
            text.append(f"   {waiting} checking", style=look.MUTED)
        detail = self._detail()
        if self._marked:
            text.append(f"\n{len(self._marked)} marked", style=look.CYAN)
        elif detail:
            text.append(f"\n{detail}", style=look.AMBER)
        elif self._filter:
            text.append(f"\nFilter: {self._filter}", style=look.MUTED)
        self.query_one("#summary", Static).update(text)

    def _detail(self) -> str | None:
        """Why the highlighted host is offline."""
        result = self._results.get(self._current_name() or "")
        return result.error if result and not result.ok else None

    def _current_name(self) -> str | None:
        table = self._table
        if not table.row_count or not table.is_valid_row_index(table.cursor_row):
            return None
        return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value

    def _targets(self) -> list[Host]:
        names = self._marked or {self._current_name() or ""}
        return [host for name, host in self._hosts.items() if name in names]

    @on(DataTable.RowHighlighted)
    def _moved(self) -> None:
        self._summarize()

    def action_connect(self) -> None:
        name = self._current_name()
        if name is None:
            return
        try:
            with self.suspend():
                code = self._connect(self._hosts[name])
                if code == ssh.SSH_FAILED:
                    input("Press Enter to go back to Hopdeck. ")
        except HopdeckError as error:
            self.notify(str(error), severity="error", timeout=10)
        except (KeyboardInterrupt, EOFError):
            pass
        self.action_refresh()

    def action_mark(self) -> None:
        name = self._current_name()
        if name is None:
            return
        self._marked ^= {name}
        self._table.update_cell(name, "Host", self._row(self._hosts[name])[1], update_width=True)
        self._table.action_cursor_down()
        self._summarize()

    def action_ask(self, purpose: str) -> None:
        targets = self._targets()
        if purpose == "run" and not targets:
            return
        self._asking = purpose
        ask = self.query_one("#ask", Input)
        ask.value = self._filter if purpose == "filter" else ""
        names = ", ".join(host.name for host in targets)
        ask.placeholder = (
            "Name, address or @tag" if purpose == "filter" else f"Command to run on {names}"
        )
        ask.display = True
        ask.focus()

    @on(Input.Changed, "#ask")
    def _typing(self, event: Input.Changed) -> None:
        if self._asking == "filter":
            self._filter = event.value
            self._draw()

    @on(Input.Submitted, "#ask")
    def _submitted(self, event: Input.Submitted) -> None:
        command = event.value.strip()
        purpose = self._asking
        self._close_ask()
        if purpose == "run" and command:
            output = self.query_one("#output", RichLog)
            output.clear()
            output.display = True
            output.write(look.gradient(f"$ {command}"))
            self._run_command(self._targets(), command)

    @work(thread=True, group="run")
    def _run_command(self, hosts: list[Host], command: str) -> None:
        for result in ssh.run_on_all(hosts, command):
            self.call_from_thread(self._ran, result)

    def _ran(self, result: ssh.Result) -> None:
        output = self.query_one("#output", RichLog)
        heading = Text("● ", style=look.GREEN if result.ok else look.RED)
        heading.append(result.host.name, style="bold")
        if result.error or result.code:
            heading.append(f"  {result.error or f'exit code {result.code}'}", style=look.RED)
        output.write(heading)
        for text in (result.stdout, "" if result.error else result.stderr):
            if text.strip():
                output.write(Text.from_ansi(text.rstrip()))

    def _close_ask(self) -> None:
        self._asking = ""
        self.query_one("#ask").display = False
        self._table.focus()

    def action_close(self) -> None:
        """Close the top-most thing: the question, the output, the marks, then the filter."""
        output = self.query_one("#output")
        if self._asking:
            if self._asking == "filter":
                self._filter = ""
            self._close_ask()
        elif output.display:
            output.display = False
            return
        elif self._marked:
            self._marked.clear()
        else:
            self._filter = ""
        self._draw()
