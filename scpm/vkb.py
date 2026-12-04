"""VKB devices and VKBDevCfg profiles.

VKB sticks keep their own settings (calibration, deadzones, curves, button
functions) in the stick's memory, written there by VKB's tool VKBDevCfg.
That tool's Save button writes them to a ``.cfg`` file, the only backup there
is. This module:

  * recognises VKB controllers (vendor id 231D) in the DirectInput list and
    names the two halves of a split device ("half A" / "half B") by their
    axis and hat counts, which do not depend on Windows order;
  * reads ``.cfg`` files offline to check they are intact and to show the
    device type and firmware they were saved from, and compares two of them;
  * keeps a library of those files, per device, outside the game folder;
  * finds and starts VKBDevCfg.

Nothing here talks to a stick's configuration channel. The ``.cfg`` format is
from the MIT-licensed reverse-engineering notes at
https://github.com/brewer-corp/vkbdevcfg-explained (docs/CFG-FILE-FORMAT.md),
which reproduce VKBDevCfg v0.93.89's files byte for byte.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

VKB_VID = 0x231D
BLOCK_SIZE = 0x1000
PROFILE_EXTS = {".cfg"}
REPORT_EXTS = {".fp3", ".txt", ".pdf", ".htm", ".html"}

# ---------------------------------------------------------------- devices


def vid_pid(product_guid: str) -> tuple[int, int] | None:
    """DirectInput's product GUID for a HID device is {PPPPVVVV-0000-0000-0000-504944564944}."""
    m = re.match(r"\{?([0-9A-Fa-f]{4})([0-9A-Fa-f]{4})-", product_guid or "")
    if not m or not (product_guid or "").upper().rstrip("}").endswith("504944564944"):
        return None
    return int(m.group(2), 16), int(m.group(1), 16)


def is_vkb(dev) -> bool:
    vp = vid_pid(getattr(dev, "product_guid", ""))
    return bool(vp and vp[0] == VKB_VID)


def pid_text(dev) -> str:
    vp = vid_pid(getattr(dev, "product_guid", ""))
    return f"{vp[1]:04X}" if vp else ""


def half_labels(devs) -> dict[str, str]:
    """instance_guid -> 'half A' / 'half B' / ... for devices that share one
    product (one USB stick split into several game controllers).

    The half with the most axes is A (on Nathan's L THQ: A = 8 axes, 1 hat;
    B = 1 axis, 4 hats). Ties fall back to fewer hats first, then Windows
    order, so the label is stable however Windows orders them."""
    groups: dict[str, list] = {}
    for d in devs:
        groups.setdefault(d.product_guid.upper(), []).append(d)
    out = {}
    for g in groups.values():
        if len(g) < 2:
            continue
        for i, d in enumerate(sorted(g, key=lambda d: (-d.axes, d.povs, d.order))):
            out[d.instance_guid] = f"half {chr(ord('A') + i)}"
    return out


def display_name(dev, halves: dict[str, str]) -> str:
    h = halves.get(dev.instance_guid)
    return f"{dev.name} ({h})" if h else dev.name


def layout_text(dev) -> str:
    def n(k, one, many):
        return f"{k} {one if k == 1 else many}"
    return f"{n(dev.axes, 'axis', 'axes')}, {n(dev.buttons, 'button', 'buttons')}, {n(dev.povs, 'hat', 'hats')}"


# ------------------------------------------------------------ .cfg format
CFG_KEY = bytes.fromhex("f35df531f0a8dbbcbbafcd0303713a7f")
HEADER_MAGIC = bytes.fromhex("31f55df3ce0aa20c")


def crc32_stm32(data: bytes) -> int:
    """STM32 hardware CRC: poly 0x04C11DB7, init 0xFFFFFFFF, LE words MSB first."""
    crc = 0xFFFFFFFF
    for (w,) in struct.iter_unpack("<I", data[: len(data) & ~3]):
        crc ^= w
        for _ in range(32):
            crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if crc & 0x80000000 else (crc << 1) & 0xFFFFFFFF
    return crc


def rc4(data: bytes, key: bytes) -> bytes:
    S = list(range(256))
    j = 0
    for i in range(256):
        j = (j + S[i] + key[i % len(key)]) & 0xFF
        S[i], S[j] = S[j], S[i]
    out = bytearray(data)
    i = j = 0
    for n in range(len(out)):
        i = (i + 1) & 0xFF
        j = (j + S[i]) & 0xFF
        S[i], S[j] = S[j], S[i]
        out[n] ^= S[(S[i] + S[j]) & 0xFF]
    return bytes(out)


def _cfg_key(crc_word: bytes) -> bytes:
    return CFG_KEY[:7] + crc_word + CFG_KEY[11:13]


def cfg_decrypt(data: bytes) -> tuple[bytes, bool]:
    """.cfg bytes -> (parameter block, file CRC ok)."""
    crc_word = bytes(data[:4])
    plain = rc4(data[4:], _cfg_key(crc_word))
    calc = crc32_stm32(plain)
    stored = struct.unpack("<I", crc_word)[0] if len(crc_word) == 4 else -1
    ok = (calc ^ 0xFFFFFFFF) == stored or calc == stored   # older writers skip the inversion
    return plain[:4] + crc_word + plain[4:], ok


def cfg_encrypt(block: bytes) -> bytes:
    """Parameter block -> .cfg bytes, the way VKBDevCfg's Save writes them."""
    plain = bytes(block[:4]) + bytes(block[8:])
    crc_word = struct.pack("<I", crc32_stm32(plain) ^ 0xFFFFFFFF)
    return crc_word + rc4(plain, _cfg_key(crc_word))


def firmware_text(word: int) -> str:
    """0x2189 -> '2.18.9' (VKBDevCfg shows it as v2.189)."""
    return "%x.%02x.%X" % (word >> 12, (word >> 4) & 0xFF, word & 0xF)


@dataclass
class CfgInfo:
    ok: bool = False
    kind: str = ""            # "VKBDevCfg profile" / "alternate layout" / "not a VKB profile"
    size: int = 0
    type_id: int | None = None
    firmware: str = ""
    problem: str = ""


def inspect_cfg(data: bytes) -> tuple[CfgInfo, bytes | None]:
    """Check a .cfg without a device. Returns (info, plaintext block or None)."""
    info = CfgInfo(size=len(data))
    if len(data) >= 8 and data[:8] == HEADER_MAGIC:
        info.kind = "alternate layout"
        info.problem = ("This file uses VKB's alternate 'profile' layout (other device families). "
                        "It is stored as is; the app cannot check it.")
        return info, None
    if len(data) < 16:
        info.kind = "not a VKB profile"
        info.problem = "File is too small to be a VKBDevCfg profile."
        return info, None
    block, ok = cfg_decrypt(data)
    if not ok:            # the file CRC covers the whole block; bytes 0-1 vary by device
        info.kind = "not a VKB profile"
        info.problem = ("The file's checksum does not match: it is damaged or not a profile saved "
                        "by VKBDevCfg. Save it again from VKBDevCfg.")
        return info, None
    info.ok = True
    info.kind = "VKBDevCfg profile"
    info.type_id = block[2]
    info.firmware = firmware_text(struct.unpack_from("<H", block, 8)[0])
    if len(block) != BLOCK_SIZE:
        info.problem = f"{len(block)} bytes, not the {BLOCK_SIZE} of current firmware (older device generation)."
    return info, block


# Region map of the 4096-byte block (docs/PARAMETER-BLOCK.md). Names only, used
# to say roughly what changed between two saves.
REGIONS = [
    (0x000, 0x009, "Header and firmware version"),
    (0x00A, 0x033, "Global options (timings, keyboard, mouse)"),
    (0x034, 0x03B, "POV hats 1-2"),
    (0x03C, 0x07B, "Logical axes 1-8 (deadzones, precision, invert)"),
    (0x07C, 0x0BB, "Physical axes 1-8 (sensor, calibration, filters)"),
    (0x0BC, 0x10B, "Response curves"),
    (0x10C, 0x20B, "Physical buttons (functions, shift)"),
    (0x20C, 0x30B, "Logical buttons (button numbers)"),
    (0x30C, 0x31B, "Axis-to-buttons"),
    (0x31C, 0x32B, "Virtual buttons, triggers, brakes"),
    (0x32C, 0x32F, "System address and serial"),
    (0x330, 0x3AF, "External devices (grips, modules on T-Link)"),
    (0x3B0, 0x4EF, "LEDs"),
    (0x4F0, 0x5DF, "Boolean functions"),
    (0x5E0, 0x5EF, "More global options (brightness, release time)"),
    (0x5F0, 0x619, "Encoders, POV hats 3-4"),
    (0x61A, 0x659, "Logical axes 9-16"),
    (0x65A, 0x699, "Physical axes 9-16"),
    (0x69A, 0x6B9, "Curve selection and anti-deadzone"),
    (0x6BA, 0x78F, "Boolean pulse extension"),
    (0x790, 0x7CF, "Trimmers and virtual axis sources"),
    (0x7D0, 0x7FF, "LED gauges"),
    (0x800, 0x8FF, "Physical buttons, extension"),
    (0x900, 0xAFF, "Advanced Mapping layer"),
    (0xB00, 0xDB1, "Detents"),
    (0xDB2, 0xFFF, "Unused"),
]


def region_of(offset: int) -> str:
    for s, e, name in REGIONS:
        if s <= offset <= e:
            return name
    return "Unknown"


@dataclass
class Change:
    start: int
    end: int
    region: str
    before: bytes
    after: bytes


def diff_blocks(a: bytes, b: bytes) -> list[Change]:
    """Byte runs that differ, skipping the CRC word (bytes 4-7)."""
    runs: list[list[int]] = []
    for i in range(min(len(a), len(b))):
        if 4 <= i < 8 or a[i] == b[i]:
            continue
        if runs and i <= runs[-1][1] + 1 and region_of(i) == region_of(runs[-1][0]):
            runs[-1][1] = i
        else:
            runs.append([i, i])
    return [Change(s, e, region_of(s), a[s:e + 1], b[s:e + 1]) for s, e in runs]


def summarize_diff(changes: list[Change]) -> list[tuple[str, int]]:
    """[(region, bytes changed)] in block order."""
    out: dict[str, int] = {}
    for c in changes:
        out[c.region] = out.get(c.region, 0) + (c.end - c.start + 1)
    return list(out.items())


# ---------------------------------------------------------------- library
@dataclass
class LibEntry:
    path: Path
    device: str
    label: str = ""
    note: str = ""
    saved: str = ""          # when it was added to the library (ISO)
    source: str = ""
    sha256: str = ""
    kind: str = ""           # "profile" or "report"
    ok: bool = False
    type_id: int | None = None
    firmware: str = ""
    problem: str = ""

    @property
    def meta_path(self) -> Path:
        return self.path.with_name(self.path.name + ".json")


def _safe(name: str) -> str:
    name = " ".join(name.split())          # "NXT L  THQ" and "NXT L THQ" are the same stick
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name or "Unknown device"


class VkbLibrary:
    """Documents\\SC Profile Manager\\VKB\\<device>\\<date time> <label>.cfg (+ .json notes)."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def devices(self) -> list[str]:
        if not self.root.exists():
            return []
        return sorted(p.name for p in self.root.iterdir() if p.is_dir() and not p.name.startswith("_"))

    def entries(self, device: str | None = None) -> list[LibEntry]:
        out = []
        for dev in ([device] if device else self.devices()):
            d = self.root / _safe(dev)
            if not d.exists():
                continue
            for p in d.iterdir():
                if p.suffix.lower() == ".json" or not p.is_file():
                    continue
                out.append(self._load(p, d.name))
        out.sort(key=lambda e: (e.device.lower(), e.saved))
        return out

    def _load(self, p: Path, device: str) -> LibEntry:
        e = LibEntry(p, device)
        meta = p.with_name(p.name + ".json")
        if meta.exists():
            try:
                raw = json.loads(meta.read_text(encoding="utf-8"))
                for k, v in raw.items():
                    if k not in ("path", "device") and hasattr(e, k):
                        setattr(e, k, v)
            except Exception:
                pass
        if not e.saved:
            e.saved = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(p.stat().st_mtime))
        if not e.kind:
            self._classify(e, p.read_bytes())
        return e

    @staticmethod
    def _classify(e: LibEntry, data: bytes) -> None:
        e.sha256 = e.sha256 or hashlib.sha256(data).hexdigest()
        if e.path.suffix.lower() in PROFILE_EXTS:
            info, _ = inspect_cfg(data)
            e.kind, e.ok, e.type_id, e.firmware, e.problem = "profile", info.ok, info.type_id, \
                info.firmware, info.problem
        else:
            e.kind, e.ok = "report", True

    def save_meta(self, e: LibEntry) -> None:
        d = asdict(e)
        d.pop("path")
        e.meta_path.write_text(json.dumps(d, indent=2), encoding="utf-8")

    def add(self, src: Path | None, device: str, label: str = "", note: str = "",
            data: bytes | None = None, suffix: str = ".cfg") -> tuple[LibEntry, bool]:
        """Copy a file (or raw bytes) in. Returns (entry, is_new). An identical
        file already stored for the same device is returned instead of copied."""
        data = Path(src).read_bytes() if data is None else data
        sha = hashlib.sha256(data).hexdigest()
        for e in self.entries(device):
            if e.sha256 == sha:
                return e, False
        stamp = time.strftime("%Y-%m-%d %H%M%S")
        ext = (Path(src).suffix if src else suffix).lower() or suffix
        name = stamp + (f" {_safe(label)}" if label else "")
        d = self.root / _safe(device)
        d.mkdir(parents=True, exist_ok=True)
        dst = d / f"{name}{ext}"
        n = 2
        while dst.exists():
            dst = d / f"{name} ({n}){ext}"
            n += 1
        dst.write_bytes(data)
        e = LibEntry(dst, d.name, label=label, note=note, saved=time.strftime("%Y-%m-%dT%H:%M:%S"),
                     source=str(src or ""), sha256=sha)
        self._classify(e, data)
        self.save_meta(e)
        return e, True

    def previous(self, e: LibEntry) -> LibEntry | None:
        """The profile saved for the same device just before this one."""
        older = [x for x in self.entries(e.device) if x.kind == "profile" and x.ok and x.saved < e.saved]
        return older[-1] if older else None

    def remove(self, e: LibEntry) -> Path:
        """Move an entry to _removed (kept, never deleted outright)."""
        bin_ = self.root / "_removed" / e.device
        bin_.mkdir(parents=True, exist_ok=True)
        dst = bin_ / e.path.name
        shutil.move(str(e.path), dst)
        if e.meta_path.exists():
            shutil.move(str(e.meta_path), bin_ / e.meta_path.name)
        return dst


def compare_files(a: Path, b: Path) -> tuple[list[Change], str]:
    ia, ba = inspect_cfg(Path(a).read_bytes())
    ib, bb = inspect_cfg(Path(b).read_bytes())
    if ba is None or bb is None:
        return [], "Both files must be valid VKBDevCfg profiles to compare."
    note = ""
    if ia.type_id != ib.type_id:
        note = (f"These come from different device types (0x{ia.type_id:02X} vs 0x{ib.type_id:02X}); "
                "most of the block will differ.")
    elif ia.firmware != ib.firmware:
        note = f"Firmware differs ({ia.firmware} vs {ib.firmware})."
    return diff_blocks(ba, bb), note


def describe_changes(changes: list[Change], note: str = "") -> str:
    if not changes:
        return (note + "\n\n" if note else "") + "No differences: both files hold the same VKB settings."
    lines = [note, ""] if note else []
    total = sum(c.end - c.start + 1 for c in changes)
    lines.append(f"{total} byte(s) differ, in these areas of the stick's settings:")
    for region, n in summarize_diff(changes):
        lines.append(f"  • {region}: {n} byte(s)")
    lines += ["", "Details (offset: before -> after):"]
    for c in changes[:200]:
        lines.append(f"  0x{c.start:03X}-0x{c.end:03X}  {c.before.hex(' ')}  ->  {c.after.hex(' ')}")
    if len(changes) > 200:
        lines.append(f"  … {len(changes) - 200} more")
    lines += ["", "Calibration lives in 'Physical axes'. A change there after recalibrating is normal."]
    return "\n".join(lines)


# --------------------------------------------------------------- VKBDevCfg
VKBDEVCFG_GLOB = "VKBDevCfg*.exe"


def find_vkbdevcfg(configured: str = "") -> Path | None:
    if configured and Path(configured).is_file():
        return Path(configured)
    home = Path.home()
    roots = [home / "Downloads", home / "Desktop", home / "Documents", Path("C:/VKB"),
             Path(os.environ.get("ProgramFiles", "C:/Program Files")),
             Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")),
             Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local")) / "Programs"]
    found: list[Path] = []
    for r in roots:
        if not r.exists():
            continue
        for depth in ("", "*/", "*/*/"):
            try:
                found += [p for p in r.glob(depth + VKBDEVCFG_GLOB) if p.is_file()]
            except OSError:
                pass
            if found:
                break
    if not found:
        return None
    return max(found, key=lambda p: p.stat().st_mtime)      # newest download wins


def is_vkbdevcfg_running() -> bool:
    if sys.platform != "win32":
        return False
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq VKBDevCfg*", "/NH"], capture_output=True,
                             text=True, timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return "vkbdevcfg" in out.lower()
    except Exception:
        return False


def launch_vkbdevcfg(exe: Path) -> None:
    # VKBDevCfg keeps zconfig.ini next to itself, so start it in its own folder.
    subprocess.Popen([str(exe)], cwd=str(Path(exe).parent))


# ------------------------------------------------------------ device report
@dataclass
class HidInfo:
    """One HID interface of a VKB device (from hidinfo.py, read-only queries)."""
    path: str
    vid: int
    pid: int
    version: int                 # bcdDevice = firmware word on VKB
    product: str = ""
    usage_page: int = 0
    usage: int = 0
    feature_len: int = 0
    input_len: int = 0

    @property
    def firmware(self) -> str:
        return firmware_text(self.version)


def device_report(devs, hids: list[HidInfo], slots: dict[str, int], roles, library: VkbLibrary,
                  app_version: str = "") -> str:
    halves = half_labels(devs)
    L = [f"VKB device report  {time.strftime('%Y-%m-%d %H:%M')}" + (f"  (SC Profile Manager {app_version})"
                                                                      if app_version else ""), ""]
    L.append("Game controllers (Windows/DirectInput order):")
    if not devs:
        L.append("  none found" + ("" if sys.platform == "win32" else " (needs Windows)"))
    for d in devs:
        vp = vid_pid(d.product_guid)
        vend = f"VID {vp[0]:04X} PID {vp[1]:04X}" if vp else "not a USB HID id"
        slot = slots.get(d.instance_guid)
        role = roles.role_of(d) if roles else None
        L.append(f"  {d.order}. {display_name(d, halves)}")
        L.append(f"     {vend}{'  (VKB)' if is_vkb(d) else ''}; {layout_text(d)}")
        L.append(f"     Star Citizen slot: {'js%d' % slot if slot else 'unknown'}"
                 f"{'; role: ' + role if role else ''}")
        L.append(f"     instance {d.instance_guid}")
    L += ["", "VKB USB interfaces (firmware read from the USB descriptor):"]
    if not hids:
        L.append("  none found" + ("" if sys.platform == "win32" else " (needs Windows)"))
    for h in hids:
        L.append(f"  PID {h.pid:04X}  firmware {h.firmware}  {h.product}")
        L.append(f"     usage {h.usage_page:02X}:{h.usage:02X}, input report {h.input_len} B, "
                 f"feature report {h.feature_len} B")
        L.append(f"     {h.path}")
    L += ["", "VKB profile backups in the library:"]
    ents = library.entries()
    if not ents:
        L.append("  none yet. In VKBDevCfg pick each stick, press Get, then Save, and import the file.")
    for dev in library.devices():
        es = [e for e in ents if e.device == dev]
        prof = [e for e in es if e.kind == "profile"]
        last = prof[-1] if prof else None
        L.append(f"  {dev}: {len(prof)} profile(s), {len(es) - len(prof)} other file(s)"
                 + (f"; newest {last.saved.replace('T', ' ')} fw {last.firmware or '?'}"
                    f"{'' if last.ok else ' (FAILED CHECK)'}" if last else ""))
    return "\n".join(L)
