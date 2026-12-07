"""Community mods: install and keep up to date files like StarStrings.

Star Citizen lets players replace its text through a loose
    <channel>\\data\\Localization\\<language>\\global.ini
plus a  g_language = <language>  line in  <channel>\\user.cfg . Community
packs such as StarStrings (github.com/MrKraken/StarStrings) publish that as a
zip on a GitHub release, and the game needs the matching new file after every
patch, or text goes blank.

This module knows a small catalogue of such packs (scpm/data/mods.json plus
the user's own Mods\\mods.json), asks GitHub for the newest release of each,
and installs only what the game reads this way:
    * files under Data/Localization/ in the zip
    * the language lines of the zip's user.cfg (g_language, g_languageAudio),
      merged into the existing user.cfg, never written over it.
Anything else in a zip is ignored. Writes need the game closed. A file the app
did not put there is copied aside before it is replaced, and Remove puts it
back. What is installed, and the downloaded zip, are kept in
<data>\\Mods so a reinstall needs no download.
"""
from __future__ import annotations

import fnmatch
import hashlib
import io
import json
import re
import shutil
import threading
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath

from . import __version__
from .game import GameChannel, require_game_closed

API = "https://api.github.com"
CATALOG = Path(__file__).parent / "data" / "mods.json"
CFG_KEYS = {"g_language", "g_languageaudio"}       # the only user.cfg lines a mod may set
MAX_TOTAL = 200 * 1024 * 1024                       # unpacked size limit for one mod
MAX_DOWNLOAD = 100 * 1024 * 1024
PTU_LIKE = {"PTU", "EPTU", "TECH-PREVIEW"}
REPO_RE = re.compile(r"^(?:https?://github\.com/)?([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")


class ModError(Exception):
    """A problem to show the user as it is."""


# ------------------------------------------------------------------ GitHub
def _get(url: str, accept: str = "application/vnd.github+json", limit: int = 5 * 1024 * 1024) -> bytes:
    req = urllib.request.Request(url, headers={"Accept": accept,
                                               "User-Agent": f"SC-Profile-Manager/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:   # noqa: S310 (https only, fixed host)
            data = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise ModError("GitHub has no such release (404).") from e
        if e.code == 403:
            raise ModError("GitHub refused the request (403). It allows 60 checks an hour "
                           "without an account; try again later.") from e
        raise ModError(f"GitHub answered {e.code}.") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ModError(f"Could not reach GitHub: {getattr(e, 'reason', e)}") from e
    if len(data) > limit:
        raise ModError("The download is larger than this app accepts.")
    return data


HTTP_GET = _get        # tests swap this out


@dataclass
class Release:
    repo: str
    tag: str
    id: int
    name: str
    published: str
    html_url: str
    asset_name: str
    asset_size: int
    asset_url: str
    asset_updated: str
    digest: str = ""            # "sha256:..." when GitHub gives one

    @property
    def key(self) -> str:
        """Changes whenever the pack is rebuilt (StarStrings re-uses its tag)."""
        return f"{self.id}:{self.asset_updated}"

    @property
    def label(self) -> str:
        m = re.search(r"release-(\d{4}-\d{2}-\d{2})-([0-9a-f]+)", self.name or "")
        if m:
            return f"{m.group(1)} ({m.group(2)})"
        return (self.name or self.tag or "")[:60] or self.published[:10]

    def to_dict(self) -> dict:
        return dict(self.__dict__, key=self.key, label=self.label)


def fetch_release(repo: str, tag: str = "", asset_glob: str = "*.zip") -> Release:
    path = f"/repos/{repo}/releases/tags/{tag}" if tag else f"/repos/{repo}/releases/latest"
    data = json.loads(HTTP_GET(API + path))
    assets = [a for a in data.get("assets", []) if fnmatch.fnmatch(a.get("name", "").lower(), asset_glob.lower())]
    if not assets:
        raise ModError(f"The newest release of {repo} has no file matching {asset_glob}.")
    a = assets[0]
    return Release(repo=repo, tag=data.get("tag_name", tag), id=int(data.get("id", 0)), name=data.get("name") or "",
                   published=data.get("published_at") or "", html_url=data.get("html_url") or "",
                   asset_name=a["name"], asset_size=int(a.get("size", 0)), asset_url=a["browser_download_url"],
                   asset_updated=a.get("updated_at") or "", digest=a.get("digest") or "")


def download(rel: Release) -> bytes:
    if not rel.asset_url.startswith("https://"):
        raise ModError("Refusing a download that is not https.")
    data = HTTP_GET(rel.asset_url, accept="application/octet-stream", limit=MAX_DOWNLOAD)
    if rel.digest.startswith("sha256:"):
        if hashlib.sha256(data).hexdigest() != rel.digest.split(":", 1)[1].lower():
            raise ModError("The download does not match the checksum GitHub lists for it. Try again.")
    return data


# ------------------------------------------------------------------ catalogue
@dataclass
class ModSpec:
    id: str
    name: str
    repo: str
    author: str = ""
    about: str = ""
    url: str = ""
    asset: str = "*.zip"
    tags: dict = field(default_factory=dict)       # channel -> release tag; missing = newest release
    ptu_note: str = ""
    user: bool = False                              # added by the user (can be taken off the list)

    def tag_for(self, channel: str) -> str:
        ch = channel.upper()
        if ch in self.tags:
            return self.tags[ch]
        if ch in PTU_LIKE and "PTU" in self.tags:
            return self.tags["PTU"]
        return self.tags.get("LIVE", "")

    def asset_for(self, channel: str) -> str:
        if isinstance(self.asset, dict):
            ch = channel.upper()
            return self.asset.get(ch) or (self.asset.get("PTU") if ch in PTU_LIKE else None) \
                or self.asset.get("LIVE") or "*.zip"
        return self.asset

    def to_dict(self) -> dict:
        return dict(self.__dict__, url=self.url or f"https://github.com/{self.repo}")


def _specs(raw, user: bool) -> list[ModSpec]:
    out = []
    for m in raw if isinstance(raw, list) else raw.get("mods", []):
        try:
            out.append(ModSpec(**{k: v for k, v in m.items() if k in ModSpec.__dataclass_fields__}, user=user))
        except TypeError:
            continue
    return out


def parse_repo(text: str) -> str:
    m = REPO_RE.match((text or "").strip())
    if not m:
        raise ModError("Give the GitHub page of the mod, like https://github.com/MrKraken/StarStrings")
    return f"{m.group(1)}/{m.group(2)}"


# ------------------------------------------------------------------ zip contents
@dataclass
class Payload:
    files: dict[str, bytes]          # "data/Localization/english/global.ini" -> bytes
    cfg: dict[str, str]              # "g_language" -> "english"
    skipped_cfg: list[str]
    made_for: str = ""               # game build the pack says it was made for


def _clean(name: str) -> PurePosixPath | None:
    p = PurePosixPath(name.replace("\\", "/"))
    parts = [x for x in p.parts if x not in ("", ".")]
    if not parts or any(x == ".." or ":" in x for x in parts) or name.startswith(("/", "\\")):
        return None
    return PurePosixPath(*parts)


def parse_cfg(text: str) -> list[tuple[str, str]]:
    out = []
    for line in text.splitlines():
        s = line.strip().lstrip("﻿")
        if not s or s.startswith((";", "--", "#", "//")) or "=" not in s:
            continue
        k, v = s.split("=", 1)
        out.append((k.strip(), v.strip()))
    return out


def read_zip(data: bytes) -> Payload:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ModError("The download is not a zip file.") from e
    entries = [(i, _clean(i.filename)) for i in z.infolist() if not i.is_dir()]
    entries = [(i, p) for i, p in entries if p is not None]
    # Zips that wrap everything in one top folder: look inside it.
    tops = {p.parts[0].lower() for _, p in entries if len(p.parts) > 1}
    if not any(p.parts[0].lower() == "data" for _, p in entries) and len(tops) == 1 \
            and all(len(p.parts) > 1 for _, p in entries):
        entries = [(i, PurePosixPath(*p.parts[1:])) for i, p in entries]
    files: dict[str, bytes] = {}
    cfg: dict[str, str] = {}
    skipped: list[str] = []
    made_for = ""
    total = 0
    for info, p in entries:
        low = [x.lower() for x in p.parts]
        if len(low) >= 3 and low[0] == "data" and low[1] == "localization":
            total += info.file_size
            if total > MAX_TOTAL:
                raise ModError("The zip unpacks to more than this app accepts.")
            files["data/" + "/".join(p.parts[1:])] = z.read(info)
        elif low == ["user.cfg"]:
            for k, v in parse_cfg(z.read(info).decode("utf-8", "replace")):
                if k.lower() in CFG_KEYS:
                    cfg[k] = v
                else:
                    skipped.append(f"{k} = {v}")
        elif len(low) == 1 and low[0].startswith("readme") and info.file_size < 1_000_000:
            m = re.search(r"Build:\s*([A-Za-z0-9_.\-]+)", z.read(info).decode("utf-8", "replace"))
            if m:
                made_for = m.group(1)
    if not files:
        raise ModError("This zip has no Data/Localization files, so it is not a text pack this app can install.")
    return Payload(files, cfg, skipped, made_for)


# ------------------------------------------------------------------ user.cfg
def cfg_path(ch: GameChannel) -> Path:
    for name in ("user.cfg", "USER.cfg", "User.cfg"):
        if (ch.root / name).exists():
            return ch.root / name
    return ch.root / "user.cfg"


def cfg_get(text: str, key: str) -> str | None:
    val = None
    for k, v in parse_cfg(text):
        if k.lower() == key.lower():
            val = v
    return val


def cfg_set(text: str, key: str, value: str | None) -> str:
    """Set (or with None, remove) one key; every other line stays as it was."""
    lines = text.splitlines()
    out, done = [], False
    for line in lines:
        s = line.strip().lstrip("﻿")
        k = s.split("=", 1)[0].strip() if "=" in s and not s.startswith((";", "--", "#", "//")) else None
        if k is not None and k.lower() == key.lower():
            if value is not None and not done:
                out.append(f"{key} = {value}")
                done = True
            continue
        out.append(line)
    if value is not None and not done:
        while out and not out[-1].strip():
            out.pop()
        out.append(f"{key} = {value}")
    return "\n".join(out) + ("\n" if out else "")


# ------------------------------------------------------------------ state on disk
def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _write(p: Path, data: bytes):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".scpm-tmp")
    tmp.write_bytes(data)
    tmp.replace(p)


def _target(ch: GameChannel, rel: str) -> Path:
    parts = PurePosixPath(rel).parts
    base = ch.root
    # Use the folder spelling already on disk (Data vs data) where there is one.
    for part in parts[:-1]:
        nxt = base / part
        if not nxt.exists() and base.exists():
            hit = next((c for c in base.iterdir() if c.name.lower() == part.lower()), None)
            nxt = hit or nxt
        base = nxt
    return base / parts[-1]


def game_build(ch: GameChannel) -> dict:
    p = ch.root / "build_manifest.id"
    try:
        d = json.loads(p.read_text(encoding="utf-8")).get("Data", {})
    except Exception:
        return {}
    return {"branch": str(d.get("Branch", "")), "change": str(d.get("RequestedP4ChangeNum", "") or ""),
            "build_id": str(d.get("BuildId", "") or ""), "version": str(d.get("Version", "") or "")}


def build_matches(made_for: str, gb: dict) -> bool | None:
    """True/False when both sides name a build number, None when we cannot tell."""
    nums = re.findall(r"\d{6,}", made_for or "")
    have = {gb.get("change", ""), gb.get("build_id", "")} - {""}
    if not nums or not have:
        return None
    return nums[-1] in have


class ModManager:
    def __init__(self, data_dir: Path):
        self.root = Path(data_dir) / "Mods"
        self._lock = threading.RLock()
        self._cache: dict[tuple[str, str, str], tuple[float, Release | str]] = {}

    # ---- catalogue
    @property
    def user_catalog(self) -> Path:
        return self.root / "mods.json"

    def catalog(self) -> list[ModSpec]:
        out = _specs(json.loads(CATALOG.read_text(encoding="utf-8")), user=False)
        if self.user_catalog.exists():
            try:
                ids = {m.id for m in out}
                out += [m for m in _specs(json.loads(self.user_catalog.read_text(encoding="utf-8")), user=True)
                        if m.id not in ids]
            except Exception:
                pass
        return out

    def spec(self, mod_id: str) -> ModSpec:
        m = next((m for m in self.catalog() if m.id == mod_id), None)
        if not m:
            raise ModError("That mod is no longer on the list.")
        return m

    def add_user_mod(self, repo: str, rel: Release) -> ModSpec:
        mid = repo.lower().replace("/", "-")
        if any(m.id == mid or m.repo.lower() == repo.lower() for m in self.catalog()):
            raise ModError(f"{repo} is already on the list.")
        raw = []
        if self.user_catalog.exists():
            try:
                raw = json.loads(self.user_catalog.read_text(encoding="utf-8"))
            except Exception:
                raw = []
        spec = {"id": mid, "name": repo.split("/")[1], "author": repo.split("/")[0], "repo": repo,
                "asset": "*.zip", "about": "Added by you from GitHub."}
        raw.append(spec)
        self.root.mkdir(parents=True, exist_ok=True)
        self.user_catalog.write_text(json.dumps(raw, indent=2), encoding="utf-8")
        return self.spec(mid)

    def remove_user_mod(self, mod_id: str):
        raw = json.loads(self.user_catalog.read_text(encoding="utf-8")) if self.user_catalog.exists() else []
        self.user_catalog.write_text(json.dumps([m for m in raw if m.get("id") != mod_id], indent=2), encoding="utf-8")

    # ---- installed state
    @property
    def state_file(self) -> Path:
        return self.root / "installed.json"

    def state(self) -> dict:
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_state(self, st: dict):
        self.root.mkdir(parents=True, exist_ok=True)
        _write(self.state_file, json.dumps(st, indent=2).encode())

    def installed(self, ch: GameChannel, mod_id: str) -> dict | None:
        return self.state().get(ch.name.upper(), {}).get(mod_id)

    def cache_dir(self, mod_id: str, ch: GameChannel) -> Path:
        return self.root / mod_id / ch.name.upper()

    # ---- GitHub, with a short cache (60 unauthenticated calls an hour)
    def latest(self, spec: ModSpec, channel: str, force: bool = False, max_age: float = 600) -> Release:
        key = (spec.repo, spec.tag_for(channel), spec.asset_for(channel))
        hit = self._cache.get(key)
        if hit and not force and time.time() - hit[0] < max_age:
            if isinstance(hit[1], str):
                raise ModError(hit[1])
            return hit[1]
        try:
            rel = fetch_release(*key)
        except ModError as e:
            self._cache[key] = (time.time(), str(e))
            raise
        self._cache[key] = (time.time(), rel)
        return rel

    def known_latest(self, spec: ModSpec, channel: str) -> Release | None:
        hit = self._cache.get((spec.repo, spec.tag_for(channel), spec.asset_for(channel)))
        return hit[1] if hit and isinstance(hit[1], Release) else None

    # ---- what is on disk now
    def status(self, ch: GameChannel, spec: ModSpec) -> dict:
        inst = self.installed(ch, spec.id)
        out = {"state": "not_installed", "problems": []}
        if not inst:
            return out
        problems = []
        for rel, sha in inst.get("files", {}).items():
            p = _target(ch, rel)
            if not p.exists():
                problems.append(f"{rel} is missing (a game update or file check may have removed it)")
            elif _sha(p.read_bytes()) != sha:
                problems.append(f"{rel} was changed by something else")
        if inst.get("cfg"):
            txt = cfg_path(ch).read_text(encoding="utf-8", errors="replace") if cfg_path(ch).exists() else ""
            for k, rec in inst["cfg"].items():
                if (cfg_get(txt, k) or "").lower() != str(rec.get("value", "")).lower():
                    problems.append(f"user.cfg no longer says {k} = {rec.get('value')}")
        out["problems"] = problems
        out["state"] = "ok" if not problems else ("missing" if all("missing" in p for p in problems) else "changed")
        return out

    # ---- install / remove
    def install(self, ch: GameChannel, spec: ModSpec, rel: Release | None, data: bytes | None = None) -> dict:
        """Download (or take from the cache when rel is None) and install one mod into a channel."""
        require_game_closed()
        if not ch.root.exists():
            raise ModError(f"No {ch.name} folder at {ch.root}.")
        with self._lock:
            cache = self.cache_dir(spec.id, ch)
            meta_file = cache / "release.json"
            if data is None and rel is None:
                if not meta_file.exists():
                    raise ModError("Nothing downloaded yet. Check for updates first.")
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
                rel = Release(**{k: v for k, v in meta.items() if k in Release.__dataclass_fields__})
                data = (cache / rel.asset_name).read_bytes()
            elif data is None:
                data = download(rel)
            payload = read_zip(data)
            st = self.state()
            chs = st.setdefault(ch.name.upper(), {})
            prev = chs.get(spec.id) or {}
            # Another pack that writes the same file is replaced: its record goes.
            others = [mid for mid, r in chs.items() if mid != spec.id
                      and set(r.get("files", {})) & set(payload.files)]
            ours = {}
            for mid in [spec.id, *others]:
                ours.update(chs.get(mid, {}).get("files", {}))
            stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
            aside = self.root / "_replaced" / ch.name.upper() / stamp
            replaced = dict(prev.get("replaced", {}))
            for mid in others:
                replaced.update(chs[mid].get("replaced", {}))
            written = {}
            for rel_path, blob in payload.files.items():
                p = _target(ch, rel_path)
                if p.exists():
                    cur = p.read_bytes()
                    if ours.get(rel_path) != _sha(cur) and rel_path not in replaced:
                        _write(aside / rel_path, cur)       # not ours: keep it to put back on Remove
                        replaced[rel_path] = str(aside / rel_path)
                _write(p, blob)
                written[rel_path] = _sha(blob)
            # files the old version had that the new one does not
            for rel_path in set(prev.get("files", {})) - set(written):
                p = _target(ch, rel_path)
                if p.exists() and _sha(p.read_bytes()) == prev["files"][rel_path]:
                    p.unlink()
            cfg_rec = dict(prev.get("cfg", {}))
            for mid in others:
                for k, r in chs[mid].get("cfg", {}).items():
                    cfg_rec.setdefault(k, r)
            if payload.cfg:
                cp = cfg_path(ch)
                txt = cp.read_text(encoding="utf-8", errors="replace") if cp.exists() else ""
                if cp.exists():
                    _write(aside / "user.cfg", cp.read_bytes())
                new = txt
                for k, v in payload.cfg.items():
                    cur = cfg_get(new, k)
                    if k.lower() not in {x.lower() for x in cfg_rec}:
                        cfg_rec[k] = {"value": v, "previous": cur}
                    else:
                        cfg_rec[next(x for x in cfg_rec if x.lower() == k.lower())]["value"] = v
                    if (cur or "").lower() != v.lower():
                        new = cfg_set(new, k, v)
                if new != txt:
                    _write(cp, new.encode("utf-8"))
            for mid in others:
                chs.pop(mid, None)
            chs[spec.id] = {"key": rel.key, "label": rel.label, "release": rel.name, "tag": rel.tag,
                            "published": rel.published, "installed": datetime.now().isoformat(timespec="seconds"),
                            "files": written, "cfg": cfg_rec, "replaced": replaced, "made_for": payload.made_for}
            self._save_state(st)
            cache.mkdir(parents=True, exist_ok=True)
            if not (cache / rel.asset_name).exists() or (cache / rel.asset_name).read_bytes() != data:
                for old in cache.glob("*.zip"):
                    old.unlink()
                _write(cache / rel.asset_name, data)
            _write(meta_file, json.dumps(rel.__dict__, indent=2).encode())
            return {"files": list(written), "cfg": payload.cfg, "skipped_cfg": payload.skipped_cfg,
                    "made_for": payload.made_for, "replaced_others": others, "label": rel.label}

    def remove(self, ch: GameChannel, spec: ModSpec, restore: bool = False) -> dict:
        """Take a pack out. The files it replaced stay in Mods\\_replaced and are only put
        back with restore=True: often they are an older copy of a pack, which would break
        text again (seen 2026-12 on PTU with a stale StarStrings)."""
        require_game_closed()
        with self._lock:
            st = self.state()
            chs = st.get(ch.name.upper(), {})
            inst = chs.get(spec.id)
            if not inst:
                raise ModError(f"{spec.name} is not installed in {ch.name}.")
            removed, kept, restored = [], [], []
            for rel_path, sha in inst.get("files", {}).items():
                p = _target(ch, rel_path)
                if p.exists():
                    if _sha(p.read_bytes()) == sha:
                        p.unlink()
                        removed.append(rel_path)
                    else:
                        kept.append(rel_path)
                        continue
                src = inst.get("replaced", {}).get(rel_path) if restore else None
                if src and Path(src).exists():
                    _write(p, Path(src).read_bytes())
                    restored.append(rel_path)
                else:
                    self._prune_dirs(ch, p.parent)
            if inst.get("cfg"):
                cp = cfg_path(ch)
                if cp.exists():
                    txt = cp.read_text(encoding="utf-8", errors="replace")
                    new = txt
                    for k, rec in inst["cfg"].items():
                        if (cfg_get(new, k) or "").lower() == str(rec.get("value", "")).lower():
                            new = cfg_set(new, k, rec.get("previous"))
                    if new != txt:
                        _write(cp, new.encode("utf-8"))
            chs.pop(spec.id, None)
            self._save_state(st)
            set_aside = [] if restore else [r for r, src in inst.get("replaced", {}).items() if Path(src).exists()]
            return {"removed": removed, "kept": kept, "restored": restored, "set_aside": set_aside}

    # ---- text files nobody installed through the app (e.g. an old pack copied in by hand)
    def _loc_dir(self, ch: GameChannel) -> Path:
        return _target(ch, "data/Localization/x").parent

    def leftovers(self, ch: GameChannel) -> list[dict]:
        root = self._loc_dir(ch)
        if not root.exists():
            return []
        ours = set()
        for rec in self.state().get(ch.name.upper(), {}).values():
            ours.update(r.lower() for r in rec.get("files", {}))
        out = []
        for p in sorted(root.rglob("*")):
            if not p.is_file():
                continue
            rel = "data/Localization/" + p.relative_to(root).as_posix()
            if rel.lower() in ours:
                continue
            st = p.stat()
            out.append({"path": rel, "size": st.st_size,
                        "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")})
        return out

    def clear_leftovers(self, ch: GameChannel) -> list[str]:
        """Move text files the app did not install out of the game folder (kept in Mods\\_replaced)."""
        require_game_closed()
        with self._lock:
            items = self.leftovers(ch)
            aside = self.root / "_replaced" / ch.name.upper() / (datetime.now().strftime("%Y-%m-%d_%H%M%S") + "_leftover")
            moved = []
            for it in items:
                p = _target(ch, it["path"])
                _write(aside / it["path"], p.read_bytes())
                p.unlink()
                self._prune_dirs(ch, p.parent)
                moved.append(it["path"])
            return moved

    def _prune_dirs(self, ch: GameChannel, d: Path):
        stop = _target(ch, "data/x").parent
        while d != stop and stop in d.parents:
            try:
                d.rmdir()
            except OSError:
                return
            d = d.parent
