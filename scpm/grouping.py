"""How the Bindings page folds the game's ~750 actions into a short list.

Three levels, like the game's own menu but tidier:
  section (Flight, On foot ...) > group (Turning, Moving ...) > setting (Throttle) > versions
A *setting* is one thing you control (Acceleration Limiter); its *versions* are the
game actions that control it in different ways (slider, twist, hold buttons, tap buttons).

Two orders:
  "grouped": the app's own groups from data/groups.json (by what the controls do)
  "game":    the game's own groups (action maps), versions folded by name

Each version also gets a *kind* (stk, sld, rel, mouse, inv, hold, tap, long, short, dbl,
tog, on, off, press) so the page can explain how to use it.
"""
from __future__ import annotations

import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

AXES = {"x", "y", "z", "rotx", "roty", "rotz", "slider1", "slider2"}


# ------------------------------------------------------------------ data files
def _data_file(name: str) -> Path:
    here = Path(__file__).parent / "data" / name
    if here.exists():
        return here
    return Path(getattr(sys, "_MEIPASS", "")) / "scpm" / "data" / name   # PyInstaller one-file build


def load_groups() -> dict:
    try:
        return json.loads(_data_file("groups.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"sections": []}


def load_attrs(xml_path: Path) -> dict[str, dict]:
    """activationMode / onPress / optionGroup per "map/action" from a saved defaultProfile.xml.
    These say whether an action is an axis or a button; snapshots do not keep them."""
    out: dict[str, dict] = {}
    try:
        root = ET.parse(xml_path).getroot()
    except Exception:  # noqa: BLE001
        return out
    for am in root.iter("actionmap"):
        for a in am.findall("action"):
            g = a.get
            out[f"{am.get('name', '')}/{g('name', '')}"] = {
                "mode": g("activationMode", "") or "", "press": g("onPress", "") == "1" or g("onHold", "") == "1",
                "group": g("optionGroup", "") or ""}
    return out


# ------------------------------------------------------------------ kinds
def is_axis(action: str, dflt: dict, attrs: dict) -> bool:
    if attrs.get("mode") or attrs.get("press"):
        return False
    js = (dflt.get("js") or "").strip()
    gp = (dflt.get("gp") or "").strip()
    if js in AXES:
        return True
    if "thumb" in gp.split("+")[-1]:
        return True
    if attrs.get("group"):
        return True
    return action.endswith(("_abs", "_rel", "_mouse")) or action in {"v_pitch", "v_yaw", "v_roll"}


def kind(action: str, label: str, dflt: dict | None = None, attrs: dict | None = None) -> str:
    """How a version is used: an axis kind (stk stick, sld slider, rel twist, mouse, inv reversed)
    or a button kind (hold, tap, long, short, dbl, tog, on, off, press)."""
    dflt, attrs, lab = dflt or {}, attrs or {}, (label or "").lower()
    if is_axis(action, dflt, attrs):
        if "mouse" in action:
            return "mouse"
        if "(rel" in lab or action.endswith("_rel"):
            return "rel"
        if "invert" in lab:
            return "inv"
        if ("(abs" in lab and "strafe" not in lab) or action.endswith("_abs") or "limiter" in lab or "range" in action:
            return "sld"
        return "stk"
    am = attrs.get("mode", "")
    if "invert" in lab:
        return "inv"
    if am == "all":
        return "hold"
    if "(hold)" in lab or am in ("hold", "hold_no_retrigger") or "temporarily" in lab:
        return "hold"
    if "(tap)" in lab or "step up" in lab or "step down" in lab:
        return "tap"
    if "long press" in lab or am.startswith("delayed"):
        return "long"
    if "short press" in lab:
        return "short"
    if "double" in am:
        return "dbl"
    if re.search(r"enable\s*/\s*disable|on\s*/\s*off|toggle", lab) or am == "smart_toggle":
        return "tog"
    if re.search(r"\b(enable|on)\b", lab) and not re.search(r"\b(disable|off)\b", lab):
        return "on"
    if re.search(r"\b(disable|off)\b", lab):
        return "off"
    if attrs.get("press") and re.search(r"\b(up|down|left|right|increase|decrease|forward|back)\b", lab):
        return "hold"
    return "press"


# ------------------------------------------------------------------ folding by name
_LEAD = re.compile(r"^(enable / disable|enable|disable|toggle|cycle|set|expand|retract|deploy|activate|deactivate)\s+", re.IGNORECASE)
_TRAIL = re.compile(r"\s+(on\s*/\s*off|on|off|toggle|enable|disable|increase|decrease|up|down|left|right|forward|back|"
                    r"backward|next|previous|prev)$", re.IGNORECASE)
_DIR = {"up": "ud", "down": "ud", "left": "lr", "right": "lr", "forward": "fb", "back": "fb", "backward": "fb"}
_FAM = {"ud": " up / down", "lr": " left / right", "fb": " forward / back"}


def stem(label: str) -> tuple[str, str]:
    """The setting a version belongs to: ("Speed Limiter", "") for "Speed Limiter - Step Up (tap)",
    ("Strafe", "ud") for "Strafe up (abs.)". The second part keeps up/down apart from left/right."""
    s = re.sub(r"\s*\([^)]*\)", "", re.sub(r"\s+", " ", label or "")).strip()
    s = re.sub(r"\s+to\s+\S+$", "", s, flags=re.IGNORECASE)
    segs = [p.strip() for p in s.split(" - ") if p.strip()] or [label or "?"]
    base = " - ".join(segs[:2]) if len(segs) >= 3 else segs[0]
    fam = ""
    m = re.search(r"\b(up|down|left|right|forward|back|backward)\s*/\s*(up|down|left|right|forward|back|backward)$", base, re.IGNORECASE)
    if m:
        fam, base = _DIR[m.group(1).lower()], base[:m.start()].strip()
    for _ in range(3):
        b2 = _LEAD.sub("", base)
        m = _TRAIL.search(b2)
        if m:
            w = m.group(1).lower()
            if w in _DIR and not fam:
                fam = _DIR[w]
            b2 = b2[:m.start()]
        b2 = b2.strip(" -/")
        if b2 == base or not b2:
            break
        base = b2
    return base, fam


def fold(items: list[tuple[int, str]]) -> list[dict]:
    """Fold (row index, title) pairs into settings: {"name", "rows", "subs"}.
    Versions with the same stem become one setting, and settings that share an
    "X - " start go under one "X" with sub-menus (Throttle > Cruise Mode, Trim)."""
    fams: dict[str, set] = {}
    for _, t in items:
        b, f = stem(t)
        fams.setdefault(b.lower(), set()).add(f)
    groups: dict[tuple, dict] = {}
    for i, t in items:
        b, f = stem(t)
        if len(fams[b.lower()] - {""}) <= 1:
            f = ""
        name = b + _FAM.get(f, "")
        g = groups.setdefault((b.lower(), f), {"name": name[:1].upper() + name[1:], "rows": [], "subs": []})
        g["rows"].append(i)
    sets = list(groups.values())
    titles = dict(items)
    for s in sets:
        if len(s["rows"]) == 1:
            s["name"] = titles[s["rows"][0]]
    pref: dict[str, int] = {}
    for s in sets:
        if " - " in s["name"]:
            p = s["name"].split(" - ")[0]
            pref[p] = pref.get(p, 0) + 1
    names = {s["name"] for s in sets}
    out, parents = [], {}
    for s in sets:
        p = s["name"].split(" - ")[0]
        nest = (" - " in s["name"] and pref[p] + (p in names) >= 2) or (s["name"] == p and pref.get(p, 0) >= 1)
        if not nest:
            out.append(s)
            continue
        par = parents.get(p)
        if not par:
            par = parents[p] = {"name": p, "rows": [], "subs": []}
            out.append(par)
        if s["name"] == p:
            par["rows"] = s["rows"]
        else:
            par["subs"].append(dict(s, name=s["name"][len(p) + 3:]))
    return out


# ------------------------------------------------------------------ the tree
def build(rows: list[dict], mode: str = "grouped", groups: dict | None = None,
          section_order=None) -> list[dict]:
    """rows: the Bindings rows (need "id" = "map/action", "category" = section, "group" = game group,
    "action" = title). Returns [{"name", "groups": [{"name", "info", "settings": [...]}]}].
    A setting is {"name", "rows": [row index], "subs": [setting]}; empty ones are left out."""
    by_sec: dict[str, list[int]] = {}
    for i, r in enumerate(rows):
        by_sec.setdefault(r["category"], []).append(i)
    curated = {s["name"]: s["groups"] for s in (groups or {}).get("sections", [])} if mode == "grouped" else {}
    secs = sorted(by_sec, key=section_order) if section_order else list(by_sec)
    out = []
    for sec in secs:
        idx = by_sec[sec]
        where = {rows[i]["id"]: i for i in idx}
        used: set[int] = set()
        glist = []

        def take(item, where=where, used=used):
            rs = [where[k] for k in item.get("keys", []) if k in where and where[k] not in used]
            used.update(rs)
            subs = [s for s in (take(x) for x in item.get("subs", [])) if s]
            if not rs and not subs:
                return None
            if not rs and len(subs) == 1 and not subs[0]["subs"]:   # only one part left: no need for a sub-menu
                return dict(subs[0], name=item["name"] if len(subs[0]["rows"]) > 1 else subs[0]["name"])
            return {"name": item["name"], "rows": rs, "subs": subs}

        for g in curated.get(sec, []):
            sets = [s for s in (take(it) for it in g["items"]) if s]
            if sets:
                glist.append({"name": g["name"], "info": g.get("info", ""), "settings": sets})
        rest: dict[str, list[int]] = {}
        for i in idx:
            if i not in used:
                rest.setdefault(rows[i]["group"], []).append(i)
        for gname, ri in rest.items():
            glist.append({"name": gname, "info": "", "game": True,
                          "settings": fold([(i, rows[i]["action"]) for i in ri])})
        out.append({"name": sec, "groups": glist})
    return out
