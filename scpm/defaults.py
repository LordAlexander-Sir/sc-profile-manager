"""Patch check: pull defaultProfile.xml out of Data.p4k, keep a snapshot per
game build, and report what a patch changed in the default bindings.

Extraction order:
  1. read the entry straight from Data.p4k (works when the entry is stored,
     deflated, or zstd-compressed and `zstandard` is installed / Python 3.14+)
  2. otherwise run unp4k.exe if its path is set in Settings
  3. or the user picks a defaultProfile.xml they extracted themselves
"""
from __future__ import annotations

import difflib
import json
import shutil
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import cryxml
from .game import GameChannel

ENTRY_NAMES = [b"Data\\Libs\\Config\\defaultProfile.xml", b"Data/Libs/Config/defaultProfile.xml"]
DEVICE_ATTRS = {"keyboard": "kb", "mouse": "mo", "joystick": "js", "gamepad": "gp"}


class ExtractError(RuntimeError):
    pass


# --------------------------------------------------------------------------
# Data.p4k reading
# --------------------------------------------------------------------------
def _zstd_decompress(data: bytes, size: int) -> bytes:
    try:
        from compression import zstd  # Python 3.14+
        return zstd.decompress(data)
    except ImportError:
        pass
    try:
        import zstandard
        return zstandard.ZstdDecompressor().decompress(data, max_output_size=max(size, 1))
    except ImportError:
        raise ExtractError("entry is zstd-compressed; install it with:  py -m pip install zstandard")


def _find_eocd(f, filesize: int) -> tuple[int, int]:
    """Return (central_dir_offset, central_dir_size)."""
    tail = min(filesize, 1 << 20)
    f.seek(filesize - tail)
    buf = f.read(tail)
    loc = buf.rfind(b"PK\x06\x07")       # zip64 end-of-central-dir locator
    if loc >= 0:
        (eocd64_off,) = struct.unpack_from("<Q", buf, loc + 8)
        f.seek(eocd64_off)
        rec = f.read(56)
        if rec[:4] == b"PK\x06\x06":
            cd_size, cd_off = struct.unpack_from("<QQ", rec, 40)
            return cd_off, cd_size
    e = buf.rfind(b"PK\x05\x06")
    if e < 0:
        raise ExtractError("Data.p4k: end of central directory not found")
    cd_size, cd_off = struct.unpack_from("<II", buf, e + 12)
    return cd_off, cd_size


def read_p4k_entry(p4k: Path, names: list[bytes] = ENTRY_NAMES, xml: bool = True) -> bytes:
    """Read one file out of Data.p4k. `names` are the accepted entry paths."""
    size = p4k.stat().st_size
    with open(p4k, "rb") as f:
        cd_off, cd_size = _find_eocd(f, size)
        f.seek(cd_off)
        cd = f.read(cd_size)
        low = cd.lower()
        pos = -1
        for n in names:
            pos = low.find(n.lower())
            if pos >= 0:
                break
        if pos < 0:
            short = names[0].decode().replace("\\", "/").rsplit("/", 1)[-1]
            raise ExtractError(f"{short} not found in Data.p4k")
        ent = pos - 46
        method = struct.unpack_from("<H", cd, ent + 10)[0]
        csize, usize, nlen, xlen = struct.unpack_from("<IIHH", cd, ent + 20)
        (lho,) = struct.unpack_from("<I", cd, ent + 42)
        extra = cd[ent + 46 + nlen: ent + 46 + nlen + xlen]
        i = 0
        while i + 4 <= len(extra):
            hid, hlen = struct.unpack_from("<HH", extra, i)
            if hid == 0x0001:  # zip64: fields present only where the 32-bit one is 0xFFFFFFFF
                vals = list(struct.unpack_from(f"<{hlen // 8}Q", extra, i + 4))
                if usize == 0xFFFFFFFF and vals:
                    usize = vals.pop(0)
                if csize == 0xFFFFFFFF and vals:
                    csize = vals.pop(0)
                if lho == 0xFFFFFFFF and vals:
                    lho = vals.pop(0)
            i += 4 + hlen
        f.seek(lho)
        local = f.read(30)
        lnlen, lxlen = struct.unpack_from("<HH", local, 26)
        f.seek(lho + 30 + lnlen + lxlen)
        raw = f.read(csize)
    if method == 0:
        data = raw
    elif method == 8:
        data = zlib.decompress(raw, -15)
    elif method == 100:
        data = _zstd_decompress(raw, usize)
    else:
        raise ExtractError(f"unsupported compression method {method}")
    if xml and not (cryxml.is_cryxml(data) or data.lstrip()[:1] == b"<"):
        raise ExtractError("entry looks encrypted or unreadable")
    return data


def extract_with_unp4k(p4k: Path, unp4k: Path, filename: str = "defaultProfile.xml",
                       prefer: str = "") -> bytes:
    if not Path(unp4k).exists():
        raise ExtractError(f"unp4k not found at {unp4k}")
    tmp = Path(tempfile.mkdtemp(prefix="scpm_"))
    try:
        subprocess.run([str(unp4k), str(p4k), filename], cwd=tmp,
                       capture_output=True, timeout=1800,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        hits = [p for p in tmp.rglob("*") if p.name.lower() == filename.lower()]
        hits.sort(key=lambda p: prefer.lower() not in str(p).lower())
        if not hits:
            raise ExtractError(f"unp4k ran but did not produce {filename}")
        return hits[0].read_bytes()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def extract_default_profile(ch: GameChannel, unp4k_path: str = "") -> bytes:
    errors = []
    if ch.data_p4k.exists():
        try:
            return read_p4k_entry(ch.data_p4k)
        except Exception as e:  # noqa: BLE001
            errors.append(f"direct read: {e}")
    else:
        errors.append(f"{ch.data_p4k} not found")
    if unp4k_path:
        try:
            return extract_with_unp4k(ch.data_p4k, Path(unp4k_path))
        except Exception as e:  # noqa: BLE001
            errors.append(f"unp4k: {e}")
    else:
        errors.append("unp4k path not set in Settings")
    raise ExtractError("; ".join(errors))


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------
def to_element(data: bytes) -> ET.Element:
    if cryxml.is_cryxml(data):
        return cryxml.to_element(data)
    return ET.fromstring(data)


def _device_value(action: ET.Element, attr: str) -> str:
    v = action.get(attr)
    if v is not None:
        return v.strip()
    child = action.find(attr)
    if child is not None:
        vals = [c.get("input", "").strip() for c in child.iter("inputdata")]
        if child.get("input"):
            vals.insert(0, child.get("input").strip())
        return ", ".join(v for v in vals if v)
    return ""


def parse_defaults(data: bytes) -> dict[str, dict]:
    root = to_element(data)
    actions: dict[str, dict] = {}
    for am in root.iter("actionmap"):
        mname = am.get("name", "")
        for ac in am.findall("action"):
            key = f"{mname}/{ac.get('name', '')}"
            entry = {short: _device_value(ac, attr) for attr, short in DEVICE_ATTRS.items()}
            entry["label"] = ac.get("UILabel", "")
            entry["desc"] = ac.get("UIDescription", "")
            entry["category"] = am.get("UICategory", "") or am.get("UILabel", "")
            entry["map_label"] = am.get("UILabel", "")
            actions[key] = entry
    return actions


# --------------------------------------------------------------------------
# Snapshots
# --------------------------------------------------------------------------
@dataclass
class Snapshot:
    build: str
    created: str
    actions: dict[str, dict]


def snap_dir(defaults_dir: Path, ch: GameChannel) -> Path:
    return Path(defaults_dir) / ch.name


def save_snapshot(defaults_dir: Path, ch: GameChannel, build: str, raw: bytes) -> Snapshot:
    d = snap_dir(defaults_dir, ch)
    d.mkdir(parents=True, exist_ok=True)
    actions = parse_defaults(raw)
    snap = Snapshot(build, datetime.now().isoformat(timespec="seconds"), actions)
    (d / f"{build}.json").write_text(json.dumps(snap.__dict__, indent=1), encoding="utf-8")
    el = to_element(raw)
    ET.indent(el)
    (d / f"{build}_defaultProfile.xml").write_text(ET.tostring(el, encoding="unicode"), encoding="utf-8")
    return snap


def list_snapshots(defaults_dir: Path, ch: GameChannel) -> list[Snapshot]:
    d = snap_dir(defaults_dir, ch)
    out = []
    if d.exists():
        for p in d.glob("*.json"):
            if p.name.startswith("report_"):
                continue
            try:
                out.append(Snapshot(**json.loads(p.read_text(encoding="utf-8"))))
            except Exception:
                pass
    out.sort(key=lambda s: s.created)
    return out


def latest_snapshot(defaults_dir: Path, ch: GameChannel) -> Snapshot | None:
    s = list_snapshots(defaults_dir, ch)
    return s[-1] if s else None


# --------------------------------------------------------------------------
# Diff
# --------------------------------------------------------------------------
@dataclass
class PatchReport:
    old_build: str
    new_build: str
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    renamed: dict[str, str] = field(default_factory=dict)      # old -> new
    changed: dict[str, dict] = field(default_factory=dict)     # key -> {dev: (old, new)}
    broken: dict[str, list[str]] = field(default_factory=dict) # profile -> [action keys]

    @property
    def has_changes(self) -> bool:
        return bool(self.added or self.removed or self.renamed or self.changed)

    def to_text(self) -> str:
        L = [f"Default bindings: {self.old_build}  ->  {self.new_build}", ""]
        if not self.has_changes:
            L.append("No changes to default actions or keys.")
        if self.renamed:
            L.append(f"Likely renamed ({len(self.renamed)}):")
            L += [f"  {o}  ->  {n}" for o, n in sorted(self.renamed.items())]
            L.append("")
        if self.added:
            L.append(f"New actions ({len(self.added)}):")
            L += [f"  + {a}" for a in sorted(self.added)]
            L.append("")
        if self.removed:
            L.append(f"Removed actions ({len(self.removed)}):")
            L += [f"  - {a}" for a in sorted(self.removed)]
            L.append("")
        if self.changed:
            L.append(f"Changed default keys ({len(self.changed)}):")
            for k, devs in sorted(self.changed.items()):
                parts = [f"{d}: '{o}' -> '{n}'" for d, (o, n) in devs.items()]
                L.append(f"  * {k}   " + "; ".join(parts))
            L.append("")
        if self.broken:
            L.append("YOUR PROFILES - bindings on actions that no longer exist:")
            for prof, keys in self.broken.items():
                L.append(f"  {prof}:")
                for k in keys:
                    hint = f"   (renamed to {self.renamed[k]}?)" if k in self.renamed else ""
                    L.append(f"    ! {k}{hint}")
            L.append("")
        return "\n".join(L)


def diff(old: Snapshot, new: Snapshot) -> PatchReport:
    r = PatchReport(old.build, new.build)
    ok, nk = set(old.actions), set(new.actions)
    added, removed = sorted(nk - ok), sorted(ok - nk)

    # pair removed/added actions that look like renames
    unmatched_new = set(added)
    for o in removed:
        o_map, o_name = o.split("/", 1)
        o_lab = old.actions[o].get("label")
        best, best_score = None, 0.0
        for n in unmatched_new:
            n_map, n_name = n.split("/", 1)
            if o_lab and o_lab == new.actions[n].get("label"):
                score = 1.0
            else:
                score = difflib.SequenceMatcher(None, o_name, n_name).ratio()
                if o_map != n_map:
                    score -= 0.15
            if score > best_score:
                best, best_score = n, score
        if best and best_score >= 0.8:
            r.renamed[o] = best
            unmatched_new.discard(best)
    r.added = sorted(unmatched_new)
    r.removed = [o for o in removed if o not in r.renamed]

    for k in sorted(ok & nk):
        devs = {}
        for d in DEVICE_ATTRS.values():
            a, b = old.actions[k].get(d, ""), new.actions[k].get(d, "")
            if a != b:
                devs[d] = (a, b)
        if devs:
            r.changed[k] = devs
    return r


def check_profiles(report: PatchReport, new: Snapshot, profiles: list) -> None:
    """Fill report.broken with custom bindings that point at missing actions."""
    for prof in profiles:
        missing = []
        for (am, ac), b in prof.bindings().items():
            key = f"{am}/{ac}"
            if key not in new.actions and any(v for v in b.inputs.values()):
                missing.append(key)
        if missing:
            report.broken[prof.path.name] = sorted(missing)


def suggest_replacement(key: str, actions: dict[str, dict], renamed: dict[str, str] | None = None):
    """Best guess at what a missing action became in the current game.
    Returns (new_key, reason) or (None, "")."""
    if renamed and renamed.get(key) in actions:
        return renamed[key], "renamed in the last update"
    o_map, o_name = key.split("/", 1)
    same_name = [k for k in actions if k.split("/", 1)[1] == o_name]
    if same_name:
        return same_name[0], "moved to another group"
    best, best_score = None, 0.0
    for k in actions:
        n_map, n_name = k.split("/", 1)
        score = difflib.SequenceMatcher(None, o_name, n_name).ratio() + (0.08 if n_map == o_map else 0)
        if score > best_score:
            best, best_score = k, score
    if best and best_score >= 0.88:
        return best, "similar name"
    return None, ""


def remove_actions(profile, keys) -> int:
    """Drop the profile's bindings for these actions (the game ignores them anyway)."""
    removed = 0
    for key in keys:
        o_map, o_act = key.split("/", 1)
        am = next((e for e in profile.container.findall("actionmap") if e.get("name") == o_map), None)
        el = next((e for e in am.findall("action") if e.get("name") == o_act), None) if am is not None else None
        if el is None:
            continue
        am.remove(el)
        if not list(am):
            profile.container.remove(am)
        removed += 1
    if removed:
        profile.dirty = True
    return removed


def apply_renames(profile, renames: dict[str, str]) -> int:
    """Move bindings from renamed actions onto their new names. Returns count."""
    moved = 0
    for old, new in renames.items():
        o_map, o_act = old.split("/", 1)
        n_map, n_act = new.split("/", 1)
        src_am = next((e for e in profile.container.findall("actionmap") if e.get("name") == o_map), None)
        if src_am is None:
            continue
        src = next((e for e in src_am.findall("action") if e.get("name") == o_act), None)
        if src is None:
            continue
        dst = profile._action_el(n_map, n_act, create=True)
        dev = lambda e: (e.get("input") or "").strip().split("_", 1)[0]
        for rb in list(src):
            for same in [e for e in dst if e.tag == rb.tag and dev(e) and dev(e) == dev(rb)]:
                dst.remove(same)            # the moved binding replaces one on the same device
            dst.append(rb)
        src_am.remove(src)
        if not list(src_am):
            profile.container.remove(src_am)
        moved += 1
    if moved:
        profile.dirty = True
    return moved


def save_report(defaults_dir: Path, ch: GameChannel, report: PatchReport) -> Path:
    d = snap_dir(defaults_dir, ch)
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"report_{report.old_build}_to_{report.new_build}.txt"
    p.write_text(report.to_text(), encoding="utf-8")
    return p


def run_patch_check(defaults_dir: Path, ch: GameChannel, unp4k_path: str = "",
                    profiles: list | None = None, raw: bytes | None = None,
                    force: bool = False) -> tuple[PatchReport | None, Snapshot]:
    """Snapshot the current build's defaults and diff against the previous
    snapshot. Returns (report or None if this is the first snapshot, snapshot)."""
    build = ch.build_id()
    prev = latest_snapshot(defaults_dir, ch)
    if prev and prev.build == build and not force and raw is None:
        return None, prev
    if raw is None:
        raw = extract_default_profile(ch, unp4k_path)
    if prev and prev.build == build:
        build = f"{build}_{datetime.now().strftime('%H%M%S')}"
    new = save_snapshot(defaults_dir, ch, build, raw)
    if prev is None:
        return None, new
    rep = diff(prev, new)
    if profiles:
        check_profiles(rep, new, profiles)
    save_report(defaults_dir, ch, rep)
    return rep, new
