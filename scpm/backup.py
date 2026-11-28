"""Backup and restore of control profiles, outside the USER folder.

Layout on disk:
    <data>\\Backups\\<CHANNEL>\\<YYYY-MM-DD_HHMMSS>[_label]\\
        manifest.json
        mappings\\layout_*.xml          (exported profiles)
        profile\\actionmaps.xml         (the active bindings the game loads)
        profile\\attributes.xml         (other game settings, optional)
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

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
        files["profile/attributes.xml"] = ch.attributes
    return files


def target_for(ch: GameChannel, rel: str) -> Path:
    kind, name = rel.split("/", 1)
    if kind == "mappings":
        return ch.mappings_dir / name
    return ch.profile_dir / name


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
        if not p.exists():
            continue
        try:
            p.relative_to(ch.mappings_dir)
            files[f"mappings/{p.name}"] = p
        except ValueError:
            files[f"profile/{p.name}"] = p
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


def restore_backup(backups_dir: Path, ch: GameChannel, bs: BackupSet,
                   only: list[str] | None = None, keep_auto: int = 30) -> list[Path]:
    """Copy a backup set back into the game's USER folder (recreating folders)."""
    require_game_closed()
    rels = [r for r in bs.files if only is None or r in only]
    if not rels:
        rels = [str(p.relative_to(bs.path)).replace("\\", "/")
                for p in bs.path.rglob("*.xml")]
    targets = [target_for(ch, r) for r in rels]
    safety_copy(backups_dir, ch, [t for t in targets if t.exists()], "before_restore", keep_auto)
    written = []
    for rel, tgt in zip(rels, targets):
        src = bs.path / rel
        if not src.exists():
            continue
        tgt.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, tgt)
        written.append(tgt)
    return written
