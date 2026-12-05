"""Graphics and game settings (attributes.xml): compare a backup with what
the game has now, and put back only the values that are safe.

attributes.xml sits next to actionmaps.xml in user\\client\\0\\Profiles\\default
and looks like:

    <Attributes Version="..">
      <Attr name="SysSpec" value="3"/>
      ...
    </Attributes>

Copying an old file over a new one after a patch can bring back settings the
game no longer uses, or values in a form it no longer expects. So a restore
never copies the whole file. It starts from the file the game wrote itself
(after a USER wipe, starting the game once writes the new version's defaults)
and changes only the values that are picked, after checking each one:

    changed   your backup differs from the game's value     -> restored
    removed   the game no longer has this setting           -> left out
    mismatch  the game now expects another kind of value    -> left out
    same      nothing to do
    new       only the game has it (added by a patch)       -> kept as is
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from . import cryxml

SAFE = ("changed",)            # statuses ticked by default


@dataclass
class SettingRow:
    name: str
    label: str
    backup: str | None
    current: str | None
    status: str
    note: str = ""

    @property
    def recommended(self) -> bool:
        return self.status in SAFE

    def to_dict(self) -> dict:
        return {"name": self.name, "label": self.label, "backup": self.backup, "current": self.current,
                "status": self.status, "note": self.note, "recommended": self.recommended}


def _root(path: Path) -> ET.Element:
    data = Path(path).read_bytes()
    if cryxml.is_cryxml(data):
        return cryxml.to_element(data)
    return ET.fromstring(data)


def read_attributes(path: Path) -> dict[str, str]:
    """name -> value, in file order. Any element carrying name= and value= counts."""
    out: dict[str, str] = {}
    for el in _root(path).iter():
        n, v = el.get("name"), el.get("value")
        if n is not None and v is not None:
            out[n] = v
    return out


def kind_of(v: str) -> str:
    s = v.strip()
    if re.fullmatch(r"[-+]?\d+", s):
        return "int"
    if re.fullmatch(r"[-+]?(\d+\.\d*|\.\d+|\d+)([eE][-+]?\d+)?", s):
        return "float"
    return "text"


def _compatible(backup: str, current: str) -> bool:
    kb, kc = kind_of(backup), kind_of(current)
    if kb == kc:
        return True
    return kb == "int" and kc == "float"       # 1 is fine where 1.0 is expected


LABELS = {"SysSpec": "Graphics quality preset"}


def label_for(name: str) -> str:
    if name in LABELS:
        return LABELS[name]
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|_", " ", name).split()
    return " ".join(words[:1] + [w if w.isupper() else w.lower() for w in words[1:]]) or name


def _same(a: str, b: str) -> bool:
    if a.strip() == b.strip():
        return True
    try:
        return float(a) == float(b)
    except ValueError:
        return False


def compare(backup_file: Path, current_file: Path | None) -> list[SettingRow]:
    """Every setting in either file, with its status."""
    old = read_attributes(backup_file)
    now = read_attributes(current_file) if current_file and Path(current_file).exists() else {}
    rows: list[SettingRow] = []
    for name, bv in old.items():
        cv = now.get(name)
        if cv is None:
            rows.append(SettingRow(name, label_for(name), bv, None, "removed",
                                   "The game's current settings don't have this one. It may have been "
                                   "removed or renamed in a patch, so it is left out unless you tick it."))
        elif _same(bv, cv):
            rows.append(SettingRow(name, label_for(name), bv, cv, "same"))
        elif not _compatible(bv, cv):
            rows.append(SettingRow(name, label_for(name), bv, cv, "mismatch",
                                   "The game now stores a different kind of value here, so your old "
                                   "value may not work. Left out unless you tick it."))
        else:
            rows.append(SettingRow(name, label_for(name), bv, cv, "changed"))
    for name, cv in now.items():
        if name not in old:
            rows.append(SettingRow(name, label_for(name), None, cv, "new",
                                   "Only in the game's current settings (probably added by a patch). Kept."))
    return rows


def merge(current_file: Path, backup_file: Path, names: list[str]) -> int:
    """Write current_file with the picked values taken from backup_file.
    Everything else in the game's file stays exactly as the game wrote it."""
    raw = Path(current_file).read_bytes()
    if cryxml.is_cryxml(raw):
        raise ValueError("attributes.xml is in the game's binary format; it can't be edited safely")
    old = read_attributes(backup_file)
    picked = {n: old[n] for n in names if n in old}
    if not picked:
        return 0
    tree = ET.ElementTree(ET.fromstring(raw))
    root = tree.getroot()
    tag = "Attr"
    seen = set()
    for el in root.iter():
        n = el.get("name")
        if n is not None and el.get("value") is not None:
            tag = el.tag
            if n in picked:
                el.set("value", picked[n])
                seen.add(n)
    for n, v in picked.items():          # settings the game doesn't list (only when ticked)
        if n not in seen:
            ET.SubElement(root, tag, {"name": n, "value": v})
    ET.indent(tree, space=" ")
    text = ET.tostring(root, encoding="unicode")
    if raw.lstrip().startswith(b"<?xml"):
        text = '<?xml version="1.0" encoding="utf-8"?>\n' + text
    Path(current_file).write_text(text + "\n", encoding="utf-8")
    return len(picked)
