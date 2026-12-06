"""Read Star Citizen's Game.log to see which controller the game really put
on each js slot, and spot when the two identical "L THQ" halves flipped.

The game never stores which physical device a binding is for. actionmaps.xml
only pins a product name to each slot, and the two halves of the left stick
share one name, so whichever the game meets first takes the lower slot. The
log is the only record of what it actually did.

The exact wording of the log lines is not documented, so the parser is
deliberately loose: any line that mentions a joystick together with a
connect/product/GUID word counts, and every such line is kept as raw text so
the report can be checked by eye.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

GUID_RE = re.compile(r"\{([0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12})\}")
NUM_RE = re.compile(r"joystick\s*(?:#|no\.?|number|index|instance)?\s*[:=]?\s*(\d{1,2})\b", re.I)
JS_RE = re.compile(r"\bjs(\d{1,2})\b", re.I)
TIME_RE = re.compile(r"^<([^>]{8,40})>")
HEADER_RE = re.compile(r"(Branch|Changelist|Build|FileVersion|ProductVersion|Product Version|Log started)\s*[:=]?\s*(.*)", re.I)
COUNT_RES = {
    "axes": re.compile(r"(\d+)\s*ax(?:es|is)\b|ax(?:es|is)\s*[:=]?\s*(\d+)", re.I),
    "buttons": re.compile(r"(\d+)\s*buttons?\b|buttons?\s*[:=]?\s*(\d+)", re.I),
    "hats": re.compile(r"(\d+)\s*(?:hats?|povs?)\b|(?:hats?|povs?)\s*[:=]?\s*(\d+)", re.I),
}
PIDVID_TAIL = "504944564944"     # DirectInput product GUIDs end in "PIDVID"
DUMP_WORD = "dumpdeviceinformation"
MAX_DUMP_LINES = 80


@dataclass
class LogDevice:
    line_no: int
    raw: str
    event: str                     # "connected" / "disconnected"
    number: int | None = None      # number the line itself gives, if any
    name: str = ""
    product_guid: str = ""
    other_guids: list[str] = field(default_factory=list)
    axes: int | None = None
    buttons: int | None = None
    hats: int | None = None
    time: str = ""


@dataclass
class GameLog:
    path: Path
    modified: datetime | None
    header: list[str] = field(default_factory=list)
    joysticks: list[LogDevice] = field(default_factory=list)
    dump: list[str] = field(default_factory=list)       # i_DumpDeviceInformation output, raw
    error: str = ""


def log_files(channel_root: Path, limit: int = 12) -> list[Path]:
    """Game.log first, then the newest copies the launcher kept in logbackups."""
    out = []
    cur = Path(channel_root) / "Game.log"
    if cur.exists():
        out.append(cur)
    bk = Path(channel_root) / "logbackups"
    if bk.is_dir():
        olds = sorted((p for p in bk.iterdir() if p.suffix.lower() == ".log"),
                      key=lambda p: p.stat().st_mtime, reverse=True)
        out += olds[:limit]
    return out


def _count(text: str, rx: re.Pattern) -> int | None:
    m = rx.search(text)
    if not m:
        return None
    return int(m.group(1) or m.group(2))


def _is_joystick_line(low: str) -> bool:
    if "joystick" not in low:
        return False
    if DUMP_WORD in low:
        return False
    return any(w in low for w in ("connect", "product", "attached", "added", "removed", "device")) \
        or bool(GUID_RE.search(low))


def _name_from(line: str, known: list[str]) -> str:
    low = line.lower()
    for n in sorted(known, key=len, reverse=True):
        if n and n.lower() in low:
            return n
    # "...joystick2: Some Name {GUID}" / "... 'Some Name' ..."
    q = re.search(r"['\"]([^'\"]{3,80})['\"]", line)
    if q:
        return q.group(1).strip()
    m = re.search(r"joystick\s*\d*\s*[:\-]\s*(.+?)\s*(?:\{|\[|$)", line, re.I)
    if m:
        return m.group(1).strip()
    return ""


def parse(text: str, path: Path | str = "", known_names: list[str] | None = None,
          modified: datetime | None = None) -> GameLog:
    gl = GameLog(Path(path), modified)
    known = list(known_names or [])
    dump_left = 0
    for i, line in enumerate(text.splitlines(), 1):
        low = line.lower()
        if dump_left:
            if line.strip():
                gl.dump.append(line.rstrip())
            dump_left -= 1
        if DUMP_WORD in low:
            gl.dump.append(line.rstrip())
            dump_left = MAX_DUMP_LINES
            continue
        if i <= 60 and len(gl.header) < 8:
            h = HEADER_RE.search(line)
            if h and h.group(2).strip():
                gl.header.append(line.strip())
        if not _is_joystick_line(low):
            continue
        guids = [g.upper() for g in GUID_RE.findall(line)]
        prod = next((g for g in guids if g.endswith(PIDVID_TAIL)), "")
        num = NUM_RE.search(line) or JS_RE.search(line)
        tm = TIME_RE.match(line)
        ev = "disconnected" if re.search(r"disconnect|removed|unplug|lost", low) else "connected"
        gl.joysticks.append(LogDevice(
            line_no=i, raw=line.strip(), event=ev,
            number=int(num.group(1)) if num else None,
            name=_name_from(line, known),
            product_guid="{" + prod + "}" if prod else "",
            other_guids=["{" + g + "}" for g in guids if g != prod],
            axes=_count(line, COUNT_RES["axes"]), buttons=_count(line, COUNT_RES["buttons"]),
            hats=_count(line, COUNT_RES["hats"]), time=tm.group(1) if tm else ""))
    return gl


def read(path: Path, known_names: list[str] | None = None) -> GameLog:
    path = Path(path)
    try:
        mod = datetime.fromtimestamp(path.stat().st_mtime)
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except FileNotFoundError:
        return GameLog(path, None, error=f"{path} does not exist yet. Start the game once to create it.")
    except OSError as e:
        return GameLog(path, None, error=f"Could not read {path.name}: {e}")
    return parse(text, path, known_names, mod)


# ------------------------------------------------------------ analysis
def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip()).lower()


def session_devices(gl: GameLog) -> list[LogDevice]:
    """The joysticks present at the end of the log, in the order the game first met them."""
    order: list[LogDevice] = []
    for d in gl.joysticks:
        if d.event == "connected":
            if d.number is not None:
                order = [o for o in order if o.number != d.number]
            order.append(d)
        else:
            for o in list(order):
                if (d.number is not None and o.number == d.number) or \
                        (d.number is None and d.name and _norm(o.name) == _norm(d.name)):
                    order.remove(o)
                    break
    return order


def pin_model(names_in_order: list[str], pins: dict[int, str]) -> list[int]:
    """The community-derived rule: walk devices in the game's order; a device
    whose name matches a pin takes that slot, else (or if it is taken) the
    lowest free slot (gk1016/sc-preflight SPEC.md)."""
    used: set[int] = set()
    out = []
    for n in names_in_order:
        # the first pin with this name only: a taken slot does not move on to a second same-name pin
        slot = next((s for s, pn in sorted(pins.items()) if _norm(pn) == _norm(n)), None)
        if slot is None or slot in used:
            slot = 1
            while slot in used:
                slot += 1
        used.add(slot)
        out.append(slot)
    return out


def game_slots(gl: GameLog, pins: dict[int, str]) -> tuple[list[dict], str]:
    """[{slot, name, entry}] and a sentence on how the slots were worked out."""
    devs = session_devices(gl)
    if not devs:
        return [], ""
    model = pin_model([d.name for d in devs], pins)
    nums = [d.number for d in devs]
    if all(n is not None for n in nums) and len(set(nums)) == len(nums):
        base = 0 if min(nums) == 0 else 1
        slots = [n + 1 - base for n in nums]
        how = (f"Slots from the numbers in the log lines ({'0-based, so +1' if base == 0 else 'as written'}).")
        if slots != model:
            how += (" The pin rule would give " + ", ".join(f"js{s}" for s in model) +
                    " for the same order, so the numbers may be Windows order rather than js slots.")
    else:
        slots = model
        how = "The log lines carry no slot number, so slots follow the game's pin rule in log order."
    return [{"slot": s, "name": d.name, "entry": d} for s, d in zip(slots, devs)], how


def _half_of_axes(axes: int | None, group: list) -> str:
    """Match an axis count to a half label among the current DirectInput devices of one group."""
    if axes is None:
        return ""
    hits = [h for h, d in group if d.axes == axes]
    return hits[0] if len(hits) == 1 else ""


def analyse(gl: GameLog, pins: dict[int, str], di_devices: list, halves: dict[str, str],
            expected_half: dict[int, str]) -> dict:
    """Compare what the game did with what the bindings were made for.

    pins: {slot: product name} from actionmaps.xml.
    di_devices: current DirectInput devices (scpm.devices.Device).
    halves: instance_guid -> 'half A' / 'half B' (scpm.vkb.half_labels).
    expected_half: {slot: 'half A'} the bindings were made for.
    """
    rows, how = game_slots(gl, pins)
    res = {"rows": [], "how": how, "status": "unknown", "message": "", "fix": None, "assumed": False}
    if gl.error:
        res["message"] = gl.error
        return res
    if not rows:
        res["message"] = ("No joystick lines found in this log. Start the game to the main menu, then read the log "
                          "again. If it still finds nothing, use Copy report so the line wording can be checked.")
        return res
    # which half sits on each slot
    by_name: dict[str, list] = {}
    for d in sorted(di_devices, key=lambda d: d.order):
        if d.instance_guid in halves:
            by_name.setdefault(_norm(d.name), []).append((halves[d.instance_guid], d))
    seen: dict[str, int] = {}
    for r in rows:
        e: LogDevice = r["entry"]
        half, why = "", ""
        group = by_name.get(_norm(r["name"]))
        if group:
            other = {g.upper() for g in e.other_guids}
            direct = [h for h, d in group if d.instance_guid.upper() in other]
            if direct:
                half, why = direct[0], "instance ID in the log"
            elif _half_of_axes(e.axes, group):
                half, why = _half_of_axes(e.axes, group), f"{e.axes} axes in the log"
            else:
                k = seen.get(_norm(r["name"]), 0)
                if k < len(group):
                    half, why = group[k][0], "assumed: same order Windows lists them now"
                    res["assumed"] = True
            seen[_norm(r["name"])] = seen.get(_norm(r["name"]), 0) + 1
        res["rows"].append({"slot": r["slot"], "name": r["name"] or "(no name in log)", "half": half,
                            "how": why, "expected": expected_half.get(r["slot"], ""),
                            "pin": pins.get(r["slot"], ""), "line": e.line_no, "raw": e.raw})
    # flipped?
    checked = [x for x in res["rows"] if x["half"] and x["expected"]]
    wrong = [x for x in checked if x["half"] != x["expected"]]
    if not checked:
        res["message"] = "The log was read, but no slot holds one of the identical-name halves the bindings expect."
    elif not wrong:
        res["status"] = "ok"
        res["message"] = "The game put each L THQ half on the slot your bindings were made for."
    else:
        res["status"] = "flipped"
        slots = sorted({x["slot"] for x in wrong})
        if len(slots) == 2:
            a, b = slots
            res["fix"] = {"a": a, "b": b, "command": f"pp_resortdevices joystick {a} {b}"}
            res["message"] = (f"The game swapped the two halves: js{a} got {wrong[0]['half']} and js{b} got "
                              f"{wrong[1]['half']}. Fix it in game with the console command below, or swap the "
                              f"js{a}/js{b} bindings in actionmaps.xml if it happens every time.")
        else:
            res["message"] = ("The halves are not where the bindings expect: " +
                              ", ".join(f"js{x['slot']} has {x['half']} (expected {x['expected']})" for x in wrong))
    if res["assumed"] and res["status"] != "unknown":
        res["message"] += (" Which half is which was assumed from Windows order, because the log lines don't "
                           "say (Star Citizen 5.0 logs only name and product ID for each stick).")
    return res


def report_text(channel: str, gl: GameLog, analysis: dict, pins: dict[int, str], di_devices: list,
                halves: dict[str, str], expected_half: dict[int, str]) -> str:
    """Plain text to paste back into the chat."""
    L = [f"SC Profile Manager – Game.log check ({channel})",
         f"File: {gl.path}" + (f"  (modified {gl.modified:%Y-%m-%d %H:%M})" if gl.modified else "")]
    if gl.error:
        L.append("Error: " + gl.error)
    L += ["", "Log header:"] + (["  " + h for h in gl.header] or ["  (none found)"])
    L += ["", "Result: " + analysis.get("status", "?") + " – " + analysis.get("message", "")]
    if analysis.get("how"):
        L.append("How: " + analysis["how"])
    if analysis.get("fix"):
        L.append("Fix: " + analysis["fix"]["command"])
    L += ["", "Game slots from the log:"]
    for r in analysis.get("rows", []):
        L.append(f"  js{r['slot']}: {r['name']} {('· ' + r['half']) if r['half'] else ''}"
                 f"{(' (' + r['how'] + ')') if r['how'] else ''}; expected {r['expected'] or '-'}")
    L += ["", "Pins in actionmaps.xml:"] + [f"  js{s}: {n}" for s, n in sorted(pins.items())]
    L += ["", "Expected halves (slot roles):"] + [f"  js{s}: {h}" for s, h in sorted(expected_half.items())]
    L += ["", "Windows (DirectInput) order now:"]
    for d in sorted(di_devices, key=lambda d: d.order):
        h = halves.get(d.instance_guid, "")
        L.append(f"  {d.order}. {d.name}{(' · ' + h) if h else ''}  {d.axes} axes, {d.buttons} buttons, "
                 f"{d.povs} hats  {d.instance_guid}")
    L += ["", f"Joystick lines in the log ({len(gl.joysticks)}):"]
    L += [f"  [{d.line_no}] {d.raw}" for d in gl.joysticks[:60]] or ["  (none)"]
    if len(gl.joysticks) > 60:
        L.append(f"  … and {len(gl.joysticks) - 60} more")
    L += ["", "i_DumpDeviceInformation output:"] + (["  " + x for x in gl.dump[:120]] or
                                                    ["  (none: PTU 5.0 shows it only in the game console, not in Game.log)"])
    return "\n".join(L)
