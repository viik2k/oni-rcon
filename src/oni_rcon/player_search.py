"""Ctrl+F: find a player on any connected server, as the desktop's search.ts does. From ibigs/oni-rcon's
player_search.py, by RifleJock. Every term must match the same player; names tolerate a small typo (4+ characters)
and rank after exact matches; tags and IDs are never fuzzy."""
from __future__ import annotations

import re
import shlex
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, DataTable, Input, Static

from .app import Dialog, pick, redact_text, target_of, team_of
from .art import DIM

FIELDS = ("name", "tag", "clan", "team", "id", "server", "node", "port")


@dataclass(frozen=True)
class Found:
    index: int  # the station
    key: str  # the player's row on F1 (target_of)
    name: str
    tag: str
    clan: str
    team: str
    id: str
    server: str
    node: str
    port: str


def normalized(value) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).casefold()


def filter_terms(query: str) -> list[str]:
    """The query's terms; "quotes" keep a phrase together, and one still being typed doesn't stop the filter."""
    try:
        return shlex.split(normalized(query))
    except ValueError:
        return normalized(query).replace('"', "").replace("'", "").split()


@lru_cache(maxsize=4096)
def name_distance(term: str, name: str) -> int | None:
    """A small bounded edit distance (one adjacent swap counts as one) from the term to the name or to a word of it;
    None when it is more than 1 away (2 for terms of 8+), or the term is under 4 characters."""
    if not 4 <= len(term) <= 64:
        return None
    limit = 1 if len(term) < 8 else 2
    best = limit + 1
    for candidate in {name, *re.findall(r"\w+", name)}:
        if len(candidate) > 64 or abs(len(term) - len(candidate)) > limit:
            continue
        prevprev: list[int] = []
        prev = list(range(len(candidate) + 1))
        for i, left in enumerate(term, 1):
            row = [i]
            for j, right in enumerate(candidate, 1):
                cost = min(row[-1] + 1, prev[j] + 1, prev[j - 1] + (left != right))
                if i > 1 and j > 1 and left == candidate[j - 2] and term[i - 2] == right:
                    cost = min(cost, prevprev[j - 2] + 1)
                row.append(cost)
            prevprev, prev = prev, row
        best = min(best, prev[-1])
    return best if best <= limit else None


def score(term: str, fields: dict[str, str]) -> int | None:
    """0 for an exact or substring match, the edit distance for an approximate name, None for no match."""
    field, sep, value = term.partition(":")
    if sep and field in fields:
        if value and value in fields[field]:
            return 0
        return name_distance(value, fields["name"]) if field == "name" else None
    if term.startswith("@"):
        return 0 if term[1:] and term[1:] == fields["tag"] else None
    if any(term in v for v in fields.values()):
        return 0
    return None if sep else name_distance(term, fields["name"])


def ranked_players(everyone: list[Found], query: str = "") -> list[tuple[Found, int]]:
    """Every player matching all the terms, exact matches first, then by name. A score above 0 is an approximate name."""
    terms, q = filter_terms(query), normalized(query)
    out = []
    for player in everyone:
        fields = {k: normalized(getattr(player, k)) for k in FIELDS}
        scores = [score(t, fields) for t in terms]
        if all(s is not None for s in scores):
            out.append((player, sum(scores)))
    return sorted(out, key=lambda pair: (pair[1], normalized(pair[0].name) != q, normalized(pair[0].name),
                                         normalized(pair[0].tag), pair[0].node, pair[0].port, pair[0].id))


def everyone(stations) -> list[Found]:
    """Everyone on the stations that are connected."""
    return [Found(index=st.index, key=target_of(p), name=str(pick(p, "name", default="?")),
                  tag=str(pick(p, "service_tag", "tag", default="") or ""),
                  clan=str(pick(p, "clan_tag", "clan", default="") or ""), team=team_of(p),
                  id=str(pick(p, "player_id", "id", default="") or ""), server=st.label,
                  node=st.server.url or st.server.host, port=str(st.server.port))
            for st in stations if st.online for p in st.players if isinstance(p, dict)]


class PlayerSearch(Dialog):
    """Type to filter; Enter (or OPEN) takes you to the player's server with them selected on F1."""
    BINDINGS = [Binding("escape", "dismiss(None)", show=False), Binding("down", "focus_results", show=False)]
    DEFAULT_CSS = """
    PlayerSearch .dialog { width: 94%; max-width: 150; height: 85%; }
    PlayerSearch #find-q { margin: 1 0; }
    PlayerSearch #find-results { height: 1fr; min-height: 4; }
    PlayerSearch #find-note { height: auto; color: $text-muted; }
    """

    def __init__(self, stations, redact: bool = True):
        super().__init__()
        self.stations, self.redact = stations, redact
        self.results: dict[str, Found] = {}

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(Text("FIND A PLAYER · EVERY CONNECTED SERVER"), classes="dialog-title")
            yield Input(placeholder="a name, @tag, clan:, team:, id:, server:, node: or port:", id="find-q",
                        max_length=128)
            yield DataTable(id="find-results", cursor_type="row", zebra_stripes=True)
            yield Static(id="find-note")
            with Horizontal(classes="dialog-buttons"):
                yield Button("CLOSE", id="find-close")
                yield Button("OPEN", id="find-open", variant="primary")
            yield self.keys("Esc close", "↓ results", "Enter open their server")

    def on_mount(self) -> None:
        super().on_mount()
        self.query_one("#find-results", DataTable).add_columns("Player", "Tag", "Clan", "Team", "Server", "Player ID",
                                                               "Match")
        self.query_one("#find-q", Input).focus()
        self.show()
        self.set_interval(2, self.show)  # rosters change while it's open

    def show(self) -> None:
        if not self.is_mounted:
            return
        table = self.query_one("#find-results", DataTable)
        keep = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value if table.row_count else None
        ranked = ranked_players(everyone(self.stations), self.query_one("#find-q", Input).value)
        self.results = {f"{p.index}:{p.key}": p for p, _ in ranked}
        table.clear()
        for (p, s), key in zip(ranked, self.results):
            ident = redact_text(p.id[:8] + "…", self.redact) if len(p.id) > 8 else redact_text(p.id, self.redact)
            table.add_row(Text(p.name), Text(p.tag or "—"), Text(p.clan or "—"), Text(p.team or "—"), Text(p.server),
                          Text(ident or "—", DIM), Text("approximate name" if s else "exact", DIM), key=key)
        if keep in self.results:
            table.move_cursor(row=list(self.results).index(keep))
        self.query_one("#find-open", Button).disabled = not self.results
        online = sum(st.online for st in self.stations)
        note = f"{len(self.results)} matching · {online}/{len(self.stations)} servers connected"
        if approximate := sum(s > 0 for _, s in ranked):
            note += f" · {approximate} by an approximate name"
        note += (". Every word must match the same player; names forgive a small typo (4+ letters); "
                 "@Z74 is an exact tag; \"quotes\" keep a phrase together.")
        self.query_one("#find-note", Static).update(Text(note))

    @on(Input.Changed, "#find-q")
    def _typed(self, event: Input.Changed) -> None:
        event.stop()
        self.show()

    @on(Input.Submitted, "#find-q")
    def _submitted(self, event: Input.Submitted) -> None:
        event.stop()
        if len(self.results) == 1:
            self.choose()
        else:
            self.action_focus_results()

    def action_focus_results(self) -> None:
        self.query_one("#find-results", DataTable).focus()

    def choose(self) -> None:
        table = self.query_one("#find-results", DataTable)
        if table.row_count:
            self.dismiss(self.results.get(table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value))

    @on(DataTable.RowSelected, "#find-results")
    def _selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        self.choose()

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "find-open":
            self.choose()
        else:
            self.dismiss(None)
