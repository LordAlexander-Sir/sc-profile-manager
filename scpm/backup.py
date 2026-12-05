"""Backup and restore of control profiles, outside the USER folder.

Layout on disk:
    <data>\\Backups\\<CHANNEL>\\<YYYY-MM-DD_HHMMSS>[_label]\\
        manifest.json
        mappings\\layout_*.xml          (exported profiles)
        profile\\actionmaps.xml         (the active bindings the game loads)
        profile\\attributes.xml         (graphics and game settings, optional)
        characters\\*.chf                (custom characters, optional)

Restores put controls and characters back as files. Graphics and game
settings are never copied over whole: see gamesettings.py.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import gamesettings
from .game import GameChannel, require_game_closed

AUTO_DIR = "_auto"   # safety copies made before every write / restore


@dataclass
class BackupSet:
    path: Path
    manifest: dict

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def created(self) -> str:
        return self.manifest.get("created", "")

    @property
    def label(self) -> str:
        return self.manifest.get("label", "")

    @property
    def files(self) -> list[str]:
        return self.manifest.get("files", [])


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _safe_label(label: str) -> str:
    return re.sub(r"[^A-Za-z0-9 _.-]+", "", label).strip().replace(" ", "_")[:40]


def collect_sources(ch: GameChannel) -> dict[str, Path]:
    """relative-path-in-backup -> live file"""
    files: dict[str, Path] = {}
    for p in ch.exported_profiles():
        files[f"mappings/{p.name}"] = p
    if ch.actionmaps.exists():
        files["profile/actionmaps.xml"] = ch.actionmaps
    if ch.attributes.exists():
        files[SETTINGS] = ch.attributes
    for p in ch.custom_characters():
        files[f"characters/{p.name}"] = p
    return files


SETTINGS = "profile/attributes.xml"


def group_of(rel: str) -> str:
    """controls, settings or characters"""
    if rel == SETTINGS:
        return "settings"
    if rel.startswith("characters/"):
        return "characters"
    return "controls"


def summary(rels: list[str]) -> str:
    """'4 controls files, graphics settings, 2 characters'"""
    n = {g: sum(group_of(r) == g for r in rels) for g in ("controls", "settings", "characters")}
    parts = []
    if n["controls"]:
        parts.append(f"{n['controls']} controls file{'s' if n['controls'] != 1 else ''}")
    if n["settings"]:
        parts.append("graphics/game settings")
    if n["characters"]:
        parts.append(f"{n['characters']} character{'s' if n['characters'] != 1 else ''}")
    return ", ".join(parts) or "empty"


def target_for(ch: GameChannel, rel: str) -> Path:
    kind, name = rel.split("/", 1)
    if kind == "mappings":
        return ch.mappings_dir / name
    if kind == "characters":
        return ch.characters_dir / name
    return ch.profile_dir / name


def rel_for(ch: GameChannel, p: Path) -> str:
    for kind, d in (("mappings", ch.mappings_dir), ("characters", ch.characters_dir)):
        try:
            p.relative_to(d)
            return f"{kind}/{p.name}"
        except ValueError:
            pass
    return f"profile/{p.name}"


def channel_backup_root(backups_dir: Path, ch: GameChannel) -> Path:
    return Path(backups_dir) / ch.name


def list_backups(backups_dir: Path, ch: GameChannel, include_auto: bool = False) -> list[BackupSet]:
    root = channel_backup_root(backups_dir, ch)
    dirs = []
    if root.exists():
        dirs += [d for d in root.iterdir() if d.is_dir() and d.name != AUTO_DIR]
    if include_auto and (root / AUTO_DIR).exists():
        dirs += [d for d in (root / AUTO_DIR).iterdir() if d.is_dir()]
    out = []
    for d in dirs:
        m = d / "manifest.json"
        try:
            manifest = json.loads(m.read_text(encoding="utf-8")) if m.exists() else {}
        except Exception:
            manifest = {}
        out.append(BackupSet(d, manifest))
    out.sort(key=lambda b: b.created or b.name, reverse=True)
    return out


def _write_set(dest: Path, files: dict[str, Path], ch: GameChannel, label: str, kind: str) -> BackupSet:
    dest.mkdir(parents=True, exist_ok=False)
    hashes = {}
    for rel, src in files.items():
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, out)
        hashes[rel] = _sha(out)
    manifest = {
        "created": datetime.now().isoformat(timespec="seconds"),
        "label": label,
        "kind": kind,
        "channel": ch.name,
        "build": ch.build_id(),
        "source": str(ch.root),
        "files": sorted(files),
        "sha256": hashes,
    }
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return BackupSet(dest, manifest)


def _new_dir(root: Path, label: str) -> Path:
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    name = stamp + (f"_{_safe_label(label)}" if label else "")
    d = root / name
    i = 2
    while d.exists():
        d = root / f"{name}_{i}"
        i += 1
    return d


def create_backup(backups_dir: Path, ch: GameChannel, label: str = "") -> BackupSet:
    files = collect_sources(ch)
    if not files:
        raise FileNotFoundError(
            f"No control files found under {ch.client_dir}. "
            "Export a profile in game (Options > Keybindings > Control Profiles > Save) first.")
    return _write_set(_new_dir(channel_backup_root(backups_dir, ch), label), files, ch, label, "manual")


def needs_backup(backups_dir: Path, ch: GameChannel) -> bool:
    """True when the live files differ from the newest manual/startup backup."""
    files = collect_sources(ch)
    if not files:
        return False
    sets = list_backups(backups_dir, ch)
    if not sets:
        return True
    last = sets[0].manifest.get("sha256", {})
    for rel, src in files.items():
        if last.get(rel) != _sha(src):
            return True
    return False


def safety_copy(backups_dir: Path, ch: GameChannel, paths: list[Path], reason: str, keep: int = 30) -> BackupSet | None:
    """Copy specific live files aside before we overwrite them."""
    files = {}
    for p in paths:
        p = Path(p)
        if p.exists():
            files[rel_for(ch, p)] = p
    if not files:
        return None
    root = channel_backup_root(backups_dir, ch) / AUTO_DIR
    bs = _write_set(_new_dir(root, reason), files, ch, reason, "auto")
    _prune(root, keep)
    return bs


def _prune(root: Path, keep: int) -> None:
    dirs = sorted((d for d in root.iterdir() if d.is_dir()), key=lambda d: d.name, reverse=True)
    for d in dirs[keep:]:
        shutil.rmtree(d, ignore_errors=True)


def _set_files(bs: BackupSet) -> list[str]:
    rels = list(bs.files)
    if not rels:      # hand-made or very old set without a manifest
        rels = [str(p.relative_to(bs.path)).replace("\\", "/")
                for p in bs.path.rglob("*") if p.is_file() and p.name != "manifest.json"]
    return [r for r in rels if (bs.path / r).exists()]


def restore_preview(ch: GameChannel, bs: BackupSet) -> dict:
    """What a restore of this set would do, group by group, before anything is written."""
    rels = _set_files(bs)
    controls = [r for r in rels if group_of(r) == "controls"]
    chars = []
    for r in rels:
        if group_of(r) != "characters":
            continue
        tgt = target_for(ch, r)
        if not tgt.exists():
            status = "missing"
        elif _sha(tgt) == _sha(bs.path / r):
            status = "same"
        else:
            status = "different"
        chars.append({"rel": r, "name": Path(r).stem, "status": status, "recommended": status == "missing"})
    settings = None
    if SETTINGS in rels:
        cur = ch.attributes if ch.attributes.exists() else None
        rows = gamesettings.compare(bs.path / SETTINGS, cur)
        settings = {"current_exists": cur is not None, "rows": [r.to_dict() for r in rows]}
    build_then, build_now = bs.manifest.get("build", ""), ch.build_id()
    return {"controls": controls, "characters": chars, "settings": settings,
            "build_backup": build_then, "build_now": build_now,
            "same_build": bool(build_then) and build_then == build_now}


def restore_selected(backups_dir: Path, ch: GameChannel, bs: BackupSet, controls: bool = True,
                     settings: list[str] | None = None, characters: list[str] | None = None,
                     keep_auto: int = 30) -> dict:
    """Put back the picked parts of a backup.

    controls    True to restore every bindings file in the set
    settings    names of the graphics/game settings to take from the backup; they are
                written into the game's own current attributes.xml, never over it.
                Needs that file to exist (start the game once after a wipe).
    characters  backup paths (characters/x.chf) to copy back
    Everything that is about to change is copied aside first."""
    require_game_closed()
    rels = _set_files(bs)
    copy = [r for r in rels if (controls and group_of(r) == "controls")
            or (group_of(r) == "characters" and r in (characters or []))]
    want_settings = bool(settings) and SETTINGS in rels
    if want_settings and not ch.attributes.exists():
        raise FileNotFoundError(
            "The game has no graphics settings file yet, so there is nothing to compare your backup "
            "with. Start Star Citizen once, get to the main menu, quit, and then restore the settings.")
    touched = [target_for(ch, r) for r in copy] + ([ch.attributes] if want_settings else [])
    safety_copy(backups_dir, ch, [t for t in touched if t.exists()], "before_restore", keep_auto)
    written = []
    for rel in copy:
        tgt = target_for(ch, rel)
        tgt.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(bs.path / rel, tgt)
        written.append(tgt)
    n_settings = 0
    if want_settings:
        n_settings = gamesettings.merge(ch.attributes, bs.path / SETTINGS, settings)
    return {"written": written, "controls": sum(group_of(r) == "controls" for r in copy),
            "characters": sum(group_of(r) == "characters" for r in copy), "settings": n_settings}


def restore_backup(backups_dir: Path, ch: GameChannel, bs: BackupSet,
                   only: list[str] | None = None, keep_auto: int = 30) -> list[Path]:
    """Restore with the recommended choices: all controls, characters the game no longer
    has, and the graphics/game settings that passed the checks (when the game has a
    settings file to check them against)."""
    pv = restore_preview(ch, bs)
    keep = (lambda r: only is None or r in only)
    chars = [c["rel"] for c in pv["characters"] if c["recommended"] and keep(c["rel"])]
    names = None
    if pv["settings"] and pv["settings"]["current_exists"] and keep(SETTINGS):
        names = [r["name"] for r in pv["settings"]["rows"] if r["recommended"]]
    res = restore_selected(backups_dir, ch, bs, controls=any(keep(r) for r in pv["controls"]),
                           settings=names, characters=chars, keep_auto=keep_auto)
    out = list(res["written"])
    if res["settings"]:
        out.append(ch.attributes)
    return out
