"""What a server can load, sorted into the groups people look for: stock maps, mods, ReclaimerForge downloads, the
content folder, Halo 3 and Matchmaking variants, saved and Workshop variants. From ibigs/oni-rcon, by RifleJock.

The server's `maps` and `modes` replies only say map, mode or variant; the reference says where each one came from:
  {"kind": "map", "name": "Valhalla", "reference": "riverworld"}                          a base map (stock or a mod)
  {"kind": "mode", "name": "Slayer", "reference": "Slayer"}                               a base game type
  {"kind": "variant", "reference": "Game Modes/Forge/rf-d70540eb57f22df48390.json"}       a file in the content folder
  {"kind": "variant", "reference": "default_guardian_012.mvar"}                          Halo 3 / Matchmaking, built in
  {"kind": "variant", "name": "MLG Guardian", "reference": "MLG Guardian"}                saved in MCC, or Workshop
Nothing here talks to a server or to Forge: it's given what they said and returns rows to show.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from . import fuzzy
from .forge import pick
from .state import norm, refs_of

# Halo 3's multiplayer maps, by the engine name the server references them with
STOCK_MAPS = {
    "armory": "Rat's Nest", "bunkerworld": "Standoff", "chill": "Narrows", "chillout": "Cold Storage",
    "construct": "Construct", "cyberdyne": "The Pit", "deadlock": "High Ground", "descent": "Assembly",
    "docks": "Longshore", "fortress": "Citadel", "ghosttown": "Ghost Town", "guardian": "Guardian",
    "isolation": "Isolation", "lockout": "Blackout", "midship": "Heretic", "riverworld": "Valhalla",
    "salvation": "Epitaph", "sandbox": "Sandbox", "shrine": "Sandtrap", "sidewinder": "Avalanche",
    "snowbound": "Snowbound", "spacecamp": "Orbital", "warehouse": "Foundry", "zanzibar": "Last Resort",
    "s3d_edge": "Edge", "s3d_turf": "Icebox", "s3d_waterfall": "Waterfall",
}

STOCK_NAMES = {norm(v) for v in STOCK_MAPS.values()}

MAP_GROUPS = [("stock", "Stock maps"), ("mods", "Mod maps"), ("forge", "ReclaimerForge downloads"),
              ("folder", "Your content folder"), ("builtin", "Halo 3 & Matchmaking variants"),
              ("saved", "Saved & Workshop variants")]
MODE_GROUPS = [("stock", "Base game types"), ("forge", "ReclaimerForge downloads"),
               ("folder", "Your content folder"), ("builtin", "Halo 3 & Matchmaking variants"),
               ("saved", "Saved & Workshop variants")]
GROUP_HELP = {
    "stock": "Halo 3's own multiplayer maps and game types.",
    "mods": "Custom .map packages in the content folder's Mods, or installed from the Workshop.",
    "forge": "Installed from ReclaimerForge (F6, or uploaded into a Forge folder).",
    "folder": "Files you put in the content folder yourself.",
    "builtin": "Variants that ship with Halo 3 and MCC Matchmaking.",
    "saved": "Variants saved in MCC, and Workshop variants.",
}

# the browser's column buttons: click one to order by it, again to turn the order round
SORTS = [("name", "NAME"), ("recent", "INSTALLED")]
HIGH_FIRST = {"recent"}  # first click: newest


@dataclass
class Item:
    """One thing the server can load."""
    name: str
    reference: str
    group: str
    folder: str = ""  # a subfolder inside its group, for files: "UFM Encompass"
    kind: str = ""  # map, mode or variant, as the server said
    detail: str = ""  # what's shown dimmed after the name
    forge: dict | None = None  # the forge-state.json entry, when it was installed from ReclaimerForge
    installed_at: str = ""
    stem: str = field(default="", repr=False)

    def words(self) -> str:
        """Everything the filter matches against."""
        f = self.forge or {}
        return " ".join([self.name, self.reference, self.folder, self.detail, str(f.get("title") or ""),
                         str(f.get("author") or "")]).lower()


def is_path(ref: str) -> bool:
    return ref.replace("\\", "/").split("/", 1)[0].lower() in ("maps", "game modes", "mods", "playlists")


def stem_of(ref: str) -> str:
    return norm(PurePosixPath(ref.replace("\\", "/")).stem) if ref else ""


def forge_index(installed: dict[str, dict]) -> dict[str, dict[str, dict]]:
    """Every name an installed Forge listing goes by, to its forge-state entry: "files" by the names of the files it
    put in the content folder (rf-<sha>), "names" by its title and the manifest's reference as well."""
    out: dict[str, dict[str, dict]] = {"files": {}, "names": {}}
    for lid, e in installed.items():
        e = {**e, "listing_id": e.get("listing_id") or lid}
        for f in e.get("files") or []:
            if n := stem_of(str(f.get("path") or "")):
                out["files"].setdefault(n, e)
        for n in refs_of(e):
            out["names"].setdefault(n, e)
    return out


def forge_entry(e: dict, index: dict[str, dict[str, dict]]) -> dict | None:
    """The installed Forge listing a server entry is, if it is one. A file in the content folder is one only by its
    own file name: another file with the same title is someone else's copy."""
    ref, name = str(pick(e, "reference", default="")), str(pick(e, "name", default=""))
    if is_path(ref):
        return index["files"].get(stem_of(ref))
    for n in (stem_of(ref), norm(ref), norm(name)):
        if n and (hit := index["files"].get(n) or index["names"].get(n)):
            return hit
    return None


def classify(e: dict, index: dict[str, dict]) -> Item:
    """A `maps` or `modes` entry as an Item in its group."""
    kind = str(e.get("kind") or "")
    ref = str(pick(e, "reference", "name", default=""))
    name = str(pick(e, "name", "reference", default="?")).strip() or ref
    hit = forge_entry(e, index)
    folder, detail = "", ""
    if kind == "map":
        group = "stock" if ref.lower() in STOCK_MAPS or norm(name) in STOCK_NAMES else "mods"
        detail = ref
    elif kind == "mode":
        group = "stock"
    elif is_path(ref):
        parts = ref.replace("\\", "/").split("/")
        inside = parts[1:-1]
        if inside and inside[0].lower() in ("forge", "reclaimerforge", "forge subscriptions") or hit:
            group, inside = "forge", inside[1:] if inside and inside[0].lower().startswith(("forge", "reclaimer")) \
                else inside
        else:
            group = "folder"
        folder = "/".join(p for p in inside if not re.fullmatch(r"[0-9a-f-]{8,}", p))  # not a version's own folder
        detail = parts[-1]
    elif ref.lower().endswith((".mvar", ".bin", ".json")):
        group, detail = "builtin", ref
    else:
        group = "forge" if hit else "saved"
    if hit and group != "forge":
        group = "forge"
    if not hit and e.get("group") in ("folder", "builtin", "saved"):  # said by whoever read the file (local_content)
        group = e["group"]
    item = Item(name, ref, group, folder, kind, detail, hit, stem=stem_of(ref))
    if hit:
        item.installed_at = str(hit.get("installed_at") or "")
        item.detail = " · ".join(x for x in (f"v{hit['version']}" if hit.get("version") else "",
                                             str(hit.get("author") or "")) if x)
    return item


def sort_value(how: str, i: Item):
    """What an item is ordered by, or None when it doesn't say (those go last, by name, either way round)."""
    if how == "recent":
        return i.installed_at or None
    return i.name.casefold()


def ordered(rows: list[Item], how: str = "name", flip: bool = False) -> list[Item]:
    known = [i for i in rows if sort_value(how, i) is not None]
    rest = sorted((i for i in rows if sort_value(how, i) is None), key=lambda i: i.name.casefold())
    known.sort(key=lambda i: (sort_value(how, i), i.name.casefold()), reverse=(how in HIGH_FIRST) != flip)
    return known + rest


def arrange(items: list[Item], what: str, how: str = "name", text: str = "",
            flip: bool = False) -> list[tuple[str, str, list[Item]]]:
    """(group key, group title, items) in the order shown, filtered by text (every word must match) and ordered.
    Approximate matches show only when nothing matches as typed: Enter takes the first row, and a typo's guess in an
    earlier group mustn't beat the exact name in a later one. Empty groups are left out."""
    scores = {id(i): fuzzy.score(text, i.words()) for i in items}
    slips = 0 if 0 in scores.values() else 99
    groups = MAP_GROUPS if what == "maps" else MODE_GROUPS
    out = []
    for key, title in groups:
        rows = ordered([i for i in items if i.group == key and (s := scores[id(i)]) is not None and s <= slips], how, flip)
        if rows:
            out.append((key, title, rows))
    return out


def items_for(entries: list[dict], installed: dict[str, dict]) -> list[Item]:
    index = forge_index(installed)
    return [classify(e, index) for e in entries if isinstance(e, dict)]
