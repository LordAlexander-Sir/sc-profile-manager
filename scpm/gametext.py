"""The game's own names and descriptions for actions.

Star Citizen's defaultProfile.xml labels every action with a localisation key
(UILabel="@ui_CIStrafeForward", UIDescription="@ui_CIStrafeForwardDesc").
The English text for those keys is in Data\\Localization\\english\\global.ini
inside Data.p4k. We pull out only the keys the bindings need and keep them
next to the default-binding snapshots, so it survives a USER wipe and works
offline afterwards.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import defaults
from .game import GameChannel

ENTRY_NAMES = [b"Data\\Localization\\english\\global.ini", b"Data/Localization/english/global.ini"]


def parse_ini(data: bytes) -> dict[str, str]:
    """global.ini lines are  key=value  or  key,P=value . Keys are matched
    case-insensitively, so they are stored lower-case."""
    text = data.decode("utf-8-sig", errors="replace")
    out: dict[str, str] = {}
    for line in text.splitlines():
        if "=" not in line or line.lstrip().startswith(("#", ";")):
            continue
        k, v = line.split("=", 1)
        k = k.split(",", 1)[0].strip().lower()
        if k:
            out[k] = v.strip().replace("\\n", "\n")
    return out


def wanted_keys(actions: dict[str, dict]) -> set[str]:
    keys: set[str] = set()
    for e in actions.values():
        for f in ("label", "desc", "category", "map_label"):
            v = (e.get(f) or "").strip()
            if v.startswith("@"):
                keys.add(v[1:].lower())
        lab = (e.get("label") or "").strip()
        if lab.startswith("@") and not e.get("desc"):
            keys.add(lab[1:].lower() + "desc")      # usual naming when UIDescription is absent
    return keys


def extract(ch: GameChannel, unp4k_path: str = "") -> bytes:
    errors = []
    if ch.data_p4k.exists():
        try:
            return defaults.read_p4k_entry(ch.data_p4k, ENTRY_NAMES, xml=False)
        except Exception as e:  # noqa: BLE001
            errors.append(f"direct read: {e}")
    else:
        errors.append(f"{ch.data_p4k} not found")
    if unp4k_path:
        try:
            return defaults.extract_with_unp4k(ch.data_p4k, Path(unp4k_path), "global.ini", prefer="english")
        except Exception as e:  # noqa: BLE001
            errors.append(f"unp4k: {e}")
    raise defaults.ExtractError("; ".join(errors))


def text_file(defaults_dir: Path, ch: GameChannel) -> Path:
    return defaults.snap_dir(defaults_dir, ch) / "game_text.json"


def load(defaults_dir: Path, ch: GameChannel) -> tuple[str, dict[str, str]]:
    """Returns (build the text came from, {lower-case key: text})."""
    p = text_file(defaults_dir, ch)
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d.get("build", ""), d.get("text", {})
    except Exception:
        return "", {}


def refresh(defaults_dir: Path, ch: GameChannel, snapshot, unp4k_path: str = "",
            raw: bytes | None = None) -> dict[str, str]:
    """Extract the text for the snapshot's actions and save it."""
    if raw is None:
        raw = extract(ch, unp4k_path)
    allt = parse_ini(raw)
    keep = {k: allt[k] for k in wanted_keys(snapshot.actions) if k in allt}
    p = text_file(defaults_dir, ch)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"build": snapshot.build, "text": keep}, indent=1, ensure_ascii=False),
                 encoding="utf-8")
    return keep
