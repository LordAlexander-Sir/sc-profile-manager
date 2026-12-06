"""Copy controls, characters and settings from one installed channel to another
(LIVE -> PTU, LIVE -> HOTFIX, PTU -> LIVE ...).

The target channel is often an old install that was just updated in the
launcher, so it can hold bindings from a much older game version, or the two
channels can be on different game builds. So a copy:

  * shows what each side has (game version, when the game was updated, when the
    bindings last changed) before anything is written;
  * copies controls files and characters as files, but only the ones picked;
  * checks every binding against the actions the *target* game build has
    (its defaultProfile.xml snapshot from the patch check) and, when asked,
    moves bindings of renamed actions onto their new names;
  * never copies attributes.xml whole: picked graphics/game settings are merged
    into the target's own file (see gamesettings.py), like a restore;
  * makes an _auto safety copy of everything in the target it is about to
    replace, and refuses to write while the game runs.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path

from . import backup, defaults, gamesettings
from .game import GameChannel, require_game_closed
from .profile import Profile


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _when(p: Path) -> str:
    try:
        return datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="minutes")
    except OSError:
        return ""


def game_version(ch: GameChannel) -> dict:
    """{'version': '4.4.0', 'change': '9612345', 'updated': ISO time the game files were last updated}"""
    out = {"version": "", "change": "", "updated": ""}
    man = ch.root / "build_manifest.id"
    if man.exists():
        out["updated"] = _when(man)
        try:
            data = json.loads(man.read_text(encoding="utf-8")).get("Data", {})
            branch = str(data.get("Branch", ""))
            out["version"] = branch.rsplit("-", 1)[-1] if branch else str(data.get("Version", ""))
            out["change"] = str(data.get("RequestedP4ChangeNum", "") or "")
        except Exception:  # noqa: BLE001
            pass
    if not out["updated"] and ch.data_p4k.exists():
        out["updated"] = _when(ch.data_p4k)
    return out


def channel_info(ch: GameChannel) -> dict:
    """What a channel holds, for the side-by-side view."""
    v = game_version(ch)
    return {"name": ch.name, "build": ch.build_id(), **v,
            "has_bindings": ch.actionmaps.exists(),
            "bindings_changed": _when(ch.actionmaps) if ch.actionmaps.exists() else "",
            "exports": [p.name for p in ch.exported_profiles()],
            "characters": len(ch.custom_characters()),
            "has_settings": ch.attributes.exists(),
            "settings_changed": _when(ch.attributes) if ch.attributes.exists() else ""}


def bound_count(p: Path) -> int:
    """How many actions a controls file binds to something (0 when unreadable)."""
    try:
        return sum(1 for b in Profile(p).bindings().values() if any(v for v in b.inputs.values()))
    except Exception:  # noqa: BLE001
        return 0


def _file_row(src: Path, dst: Path, rel: str, name: str, active: bool) -> dict:
    """One controls file. The game rewrites actionmaps.xml every time it closes, so a newer
    date in the target only counts when the target also holds a real set of bindings: a
    channel that was just launched once has a near-empty file that is newer but not wanted."""
    st = _status(src, dst)
    n_src = bound_count(src)
    n_dst = bound_count(dst) if dst.exists() else 0
    newer = st == "different" and dst.stat().st_mtime > src.stat().st_mtime
    sparse = st == "different" and n_dst < max(1, n_src) * 0.5
    return {"rel": rel, "name": name, "active": active, "status": st,
            "src_changed": _when(src), "dst_changed": _when(dst) if dst.exists() else "",
            "src_bound": n_src, "dst_bound": n_dst, "target_newer": newer and not sparse,
            "target_sparse": sparse,
            "recommended": st == "missing" or (st == "different" and (sparse or not newer))}


def _status(src: Path, dst: Path) -> str:
    if not dst.exists():
        return "missing"
    return "same" if _sha(src) == _sha(dst) else "different"


def _target_actions(defaults_dir: Path, dst: GameChannel) -> tuple[defaults.Snapshot | None, bool]:
    """The target's default actions, and whether that snapshot is for its current build."""
    snap = defaults.latest_snapshot(defaults_dir, dst)
    if not snap:
        return None, False
    cur = dst.build_id()
    return snap, snap.build == cur or snap.build.startswith(cur + "_")


def check_actions(src_file: Path, defaults_dir: Path, src: GameChannel, dst: GameChannel) -> dict:
    """Bindings in src_file on actions the target build doesn't have, each with a guess
    at what it became there."""
    tsnap, current = _target_actions(defaults_dir, dst)
    if not tsnap:
        return {"ready": False, "current": False, "missing": [], "target_build": dst.build_id()}
    ssnap, _ = _target_actions(defaults_dir, src)
    renamed = defaults.diff(ssnap, tsnap).renamed if ssnap and ssnap.build != tsnap.build else {}
    try:
        prof = Profile(src_file)
    except Exception:  # noqa: BLE001
        return {"ready": True, "current": current, "missing": [], "target_build": tsnap.build}
    missing = []
    for (am, ac), b in sorted(prof.bindings().items()):
        key = f"{am}/{ac}"
        ins = [f"{d} {v}" for d, v in b.inputs.items() if v]
        if key in tsnap.actions or not ins:
            continue
        new, why = defaults.suggest_replacement(key, tsnap.actions, renamed)
        if why.startswith("renamed"):
            why = f"renamed in {dst.name}'s version"
        missing.append({"key": key, "inputs": ", ".join(ins), "suggest": new or "", "why": why})
    return {"ready": True, "current": current, "missing": missing, "target_build": tsnap.build,
            "actions": len(tsnap.actions)}


def preview(defaults_dir: Path, src: GameChannel, dst: GameChannel) -> dict:
    """Everything the copy dialog shows, before anything is written."""
    s_info, d_info = channel_info(src), channel_info(dst)
    controls = []
    if src.actionmaps.exists():
        controls.append(_file_row(src.actionmaps, dst.actionmaps, "profile/actionmaps.xml", "actionmaps.xml", True))
    for p in src.exported_profiles():
        controls.append(_file_row(p, dst.mappings_dir / p.name, f"mappings/{p.name}", p.name, False))
    chars = []
    for p in src.custom_characters():
        st = _status(p, dst.characters_dir / p.name)
        chars.append({"rel": f"characters/{p.name}", "name": p.stem, "status": st, "recommended": st == "missing"})
    settings = None
    if src.attributes.exists():
        cur = dst.attributes if dst.attributes.exists() else None
        rows = gamesettings.compare(src.attributes, cur)
        settings = {"current_exists": cur is not None, "rows": [r.to_dict() for r in rows]}
    check = check_actions(src.actionmaps, defaults_dir, src, dst) if src.actionmaps.exists() else \
        {"ready": True, "current": True, "missing": []}
    same_build = s_info["build"] == d_info["build"]
    older_game = bool(s_info["updated"] and d_info["updated"] and d_info["updated"] < s_info["updated"]
                      and not same_build)
    return {"source": s_info, "target": d_info, "same_build": same_build, "target_game_older": older_game,
            "controls": controls, "characters": chars, "settings": settings, "check": check}


def copy_selected(backups_dir: Path, defaults_dir: Path, src: GameChannel, dst: GameChannel,
                  controls: list[str] | None = None, settings: list[str] | None = None,
                  characters: list[str] | None = None, fix_renamed: bool = True,
                  keep_auto: int = 30) -> dict:
    """Copy the picked parts of src into dst.

    controls    backup-style paths: profile/actionmaps.xml, mappings/<name>.xml
    settings    names of graphics/game settings, merged into dst's own attributes.xml
    characters  characters/<name>.chf
    fix_renamed move bindings of actions the target build renamed onto the new names"""
    require_game_closed()
    if src.root.resolve() == dst.root.resolve():
        raise ValueError("Pick a different channel to copy from.")
    have = backup.collect_sources(src)
    ctl = [r for r in (controls or []) if r in have and backup.group_of(r) == "controls"]
    chr_ = [r for r in (characters or []) if r in have and backup.group_of(r) == "characters"]
    want_settings = bool(settings) and src.attributes.exists()
    if want_settings and not dst.attributes.exists():
        raise FileNotFoundError(
            f"{dst.name} has no graphics settings file yet, so there is nothing to merge into. Start "
            f"{dst.name} once, get to the main menu, quit, and then copy the settings.")
    touched = [backup.target_for(dst, r) for r in ctl + chr_] + ([dst.attributes] if want_settings else [])
    safety = backup.safety_copy(backups_dir, dst, [t for t in touched if t.exists()],
                                f"before_copy_from_{src.name}", keep_auto)
    written = []
    for rel in ctl + chr_:
        tgt = backup.target_for(dst, rel)
        tgt.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(have[rel], tgt)
        written.append(tgt)
    moved = left = 0
    if fix_renamed:
        for rel in ctl:
            res = check_actions(backup.target_for(dst, rel), defaults_dir, src, dst)
            moves = {m["key"]: m["suggest"] for m in res["missing"] if m["suggest"]}
            left += len(res["missing"]) - len(moves)
            if moves:
                prof = Profile(backup.target_for(dst, rel))
                n = defaults.apply_renames(prof, moves)
                if n:
                    prof.save()
                    moved += n
    n_settings = gamesettings.merge(dst.attributes, src.attributes, settings) if want_settings else 0
    return {"written": [str(w) for w in written],
            "controls": len(ctl), "characters": len(chr_), "settings": n_settings,
            "moved": moved, "left": left, "safety": str(safety.path) if safety else ""}
