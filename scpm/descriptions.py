"""What each action, option and app setting does, in plain words.

Text comes from three places, best first:
  1. your own notes: <data folder>\\descriptions.json   (same layout as below)
  2. this app's curated help: scpm/data/descriptions.json
  3. the game's own labels/descriptions (see gametext.py)
and, when nothing else is known, a tidied-up version of the internal name.
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

DEVICE_NAMES = {"kb": "Keyboard", "mo": "Mouse", "js": "Joystick", "gp": "Gamepad"}


@dataclass
class HelpEntry:
    title: str
    summary: str
    details: str = ""
    facts: list[tuple[str, str]] = field(default_factory=list)   # (label, value) lines under More

    @property
    def has_more(self) -> bool:
        return bool(self.details or self.facts)


def _data_file() -> Path:
    here = Path(__file__).parent / "data" / "descriptions.json"
    if here.exists():
        return here
    base = Path(getattr(sys, "_MEIPASS", ""))          # PyInstaller one-file build
    return base / "scpm" / "data" / "descriptions.json"


def _read(p: Path | None) -> dict:
    if not p:
        return {}
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return {}


def _merge(a: dict, b: dict) -> dict:
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in a.items()}
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


# Used when the game's own section names are not loaded. Order = order shown.
CATEGORIES = [
    ("Flight", ("spaceship_movement", "spaceship_quantum", "spaceship_docking", "ifcs")),
    ("Weapons & combat", ("spaceship_weapons", "spaceship_missiles", "spaceship_defensive",
                          "spaceship_auto_weapons", "spaceship_targeting", "spaceship_target")),
    ("Ship systems", ("spaceship_power", "spaceship_general", "spaceship_hud", "spaceship_view",
                      "spaceship_radar", "spaceship_scanning", "spaceship_ping", "seat_", "lights_")),
    ("Mining & salvage", ("spaceship_mining", "spaceship_salvage", "mining", "salvage", "tractor_beam")),
    ("Turrets", ("turret",)),
    ("Ground vehicles", ("vehicle",)),
    ("On foot", ("player", "prone", "incapacitated")),
    ("EVA", ("zero_gravity", "eva")),
    ("Camera", ("view_", "flycam", "spectator", "camera")),
    ("Menus & mobiGlas", ("mapui", "mobiglas", "ui_", "stopwatch", "character_customizer", "default")),
]


def _norm(name: str) -> str:
    return re.sub(r"[^a-z]", "", (name or "").lower())


# The game's own top-level sections -> the app's sections
GAME_CATEGORY = {"flight": "Ship systems", "spaceship": "Ship systems", "ship": "Ship systems",
                 "onfoot": "On foot", "fps": "On foot", "vehicle": "Ground vehicles", "vehicles": "Ground vehicles",
                 "groundvehicle": "Ground vehicles", "eva": "EVA", "turret": "Turrets", "turrets": "Turrets",
                 "camera": "Camera", "mining": "Mining & salvage", "salvage": "Mining & salvage"}


def fallback_category(amap: str) -> str:
    a = amap.lower()
    best, best_len = "Other", 0
    for name, prefixes in CATEGORIES:
        for p in prefixes:
            if a.startswith(p) and len(p) > best_len:
                best, best_len = name, len(p)
    if best == "Other" and a.startswith("spaceship"):
        best = "Ship systems"
    return best


def category_order(name: str) -> tuple:
    names = [n for n, _ in CATEGORIES]
    return (names.index(name) if name in names else len(names), name.lower())


class HelpDB:
    def __init__(self, curated: dict | None = None, user: dict | None = None):
        self.data = _merge(curated or {}, user or {})
        self.words: dict[str, str] = self.data.get("words", {})
        self.actions_cur: dict[str, dict] = self.data.get("actions", {})
        self.maps_cur: dict[str, dict] = self.data.get("maps", {})
        self.topics: dict[str, dict] = self.data.get("topics", {})
        self.defaults: dict[str, dict] = {}     # "map/action" -> snapshot entry
        self.text: dict[str, str] = {}          # lower-case loc key -> English text
        self.map_labels: dict[str, str] = {}    # action map -> its loc key
        self.game_text_status = "not loaded"

    @classmethod
    def load(cls, user_file: Path | None = None) -> "HelpDB":
        return cls(_read(_data_file()), _read(user_file))

    def set_game(self, snapshot=None, text: dict[str, str] | None = None, status: str = "") -> None:
        self.defaults = dict(snapshot.actions) if snapshot else {}
        self.map_labels = {k.split("/", 1)[0]: e["map_label"] for k, e in self.defaults.items()
                           if e.get("map_label")}
        self.text = dict(text or {})
        self.game_text_status = status or (f"{len(self.text)} game texts loaded" if self.text else "not loaded")

    # ---------------------------------------------------------------- helpers
    def humanize(self, name: str) -> str:
        parts = [p for p in re.split(r"[_\s]+", name) if p]
        out = []
        for p in parts:
            w = self.words.get(p.lower(), p)
            if w:
                out.append(w)
        s = " ".join(out) or name
        return s[:1].upper() + s[1:]

    def loc(self, key: str) -> str:
        key = (key or "").strip()
        if not key.startswith("@"):
            return ""
        return self.text.get(key[1:].lower(), "")

    def _cur_action(self, amap: str, action: str) -> dict:
        return self.actions_cur.get(f"{amap}/{action}") or self.actions_cur.get(action) or {}

    # ------------------------------------------------------------- lookups
    def map_title(self, amap: str) -> str:
        cur = self.maps_cur.get(amap, {})
        if cur.get("title"):
            return cur["title"]
        return self.loc(self.map_labels.get(amap, "")) or self.humanize(amap)

    def category(self, amap: str) -> str:
        """The top-level section an action map sits under, like the game's keybinding menu."""
        cur = self.maps_cur.get(amap, {})
        if cur.get("category"):
            return cur["category"]
        # Always the app's own sections: the game's are too coarse (one FLIGHT section
        # holds ~250 actions) and only some action maps have one. The game's section
        # only helps place a map the app does not know.
        mine = fallback_category(amap)
        if mine != "Other":
            return mine
        for k, d in self.defaults.items():
            if k.startswith(amap + "/"):
                return GAME_CATEGORY.get(_norm(self.loc(d.get("category", ""))), mine)
        return mine

    def action_title(self, amap: str, action: str) -> str:
        d = self.defaults.get(f"{amap}/{action}", {})
        return (self.loc(d.get("label", "")) or self._cur_action(amap, action).get("title")
                or self.humanize(action))

    def action_summary(self, amap: str, action: str) -> str:
        return self.action(amap, action).summary

    def action(self, amap: str, action: str, current: dict[str, str] | None = None) -> HelpEntry:
        key = f"{amap}/{action}"
        d = self.defaults.get(key, {})
        cur = self._cur_action(amap, action)
        title = self.action_title(amap, action)
        game_desc = self.loc(d.get("desc", "")) or self.loc((d.get("label", "") + "Desc") if d.get("label") else "")
        summary = cur.get("summary") or game_desc
        if not summary:
            summary = f"{title}." if d else f"{title}. (No description yet: not in the game's current defaults.)"
        details = cur.get("details", "")
        facts: list[tuple[str, str]] = []
        if game_desc and game_desc != summary:
            facts.append(("Game says", game_desc))
        cat = self.loc(d.get("category", ""))
        facts.append(("Where in game", f"Options > Keybindings > {cat or self.map_title(amap)}"
                                       + (f" > {self.loc(d.get('label', ''))}" if self.loc(d.get("label", "")) else "")))
        if d:
            dflt = ", ".join(f"{DEVICE_NAMES[k]} {v}" for k, v in d.items()
                             if k in DEVICE_NAMES and v and v.strip())
            facts.append(("Game default", dflt or "not bound by default"))
        if current:
            mine = ", ".join(f"{dev} {val or '(unbound)'}" for dev, val in current.items())
            facts.append(("Your profile", mine))
        facts.append(("Group", self.map_title(amap)))
        facts.append(("Game ID", f"{amap} / {action}"))
        return HelpEntry(title, summary, details, facts)

    def map_entry(self, amap: str) -> HelpEntry:
        cur = self.maps_cur.get(amap, {})
        return HelpEntry(self.map_title(amap), cur.get("summary") or f"Controls in the {self.map_title(amap)} group.",
                         cur.get("details", ""), [("Game ID", amap)])

    def topic(self, key: str, title: str = "") -> HelpEntry:
        t = self.topics.get(key) or {}
        return HelpEntry(t.get("title") or title or self.humanize(key.split(".", 1)[-1]),
                         t.get("summary", "No description yet."), t.get("details", ""))

    def search_text(self, amap: str, action: str) -> str:
        return " ".join((self.action_title(amap, action), self.action_summary(amap, action),
                         self.map_title(amap))).lower()
