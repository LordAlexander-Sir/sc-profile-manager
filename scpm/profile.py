"""Read, edit and write Star Citizen control profiles.

Handles both
  * exported profiles   ...\\controls\\mappings\\layout_*_exported.xml
    <ActionMaps ...> <CustomisationUIHeader/> <options/> <actionmap>...</ActionMaps>
  * the live file       ...\\Profiles\\default\\actionmaps.xml
    <ActionMaps> <ActionProfiles profileName="default"> <options/> <actionmap>... </ActionProfiles>

A binding is a <rebind input="js1_button5"/> under <action> under <actionmap>.
The prefix says which device: kb1_, mo1_, js1_..jsN_, gp1_.
An input that is only the prefix plus a space ("js1_ ") means "unbound on
that device" (it clears the game's default).
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

DEVICE_RE = re.compile(r"^(kb|mo|js|gp)(\d+)_(.*)$", re.S)
JS_RE = re.compile(r"^js(\d+)_")

DEVICE_LABELS = {"kb": "Keyboard", "mo": "Mouse", "js": "Joystick", "gp": "Gamepad"}


def split_input(inp: str) -> tuple[str, str]:
    """'js2_button3' -> ('js2', 'button3');  'js1_ ' -> ('js1', '')"""
    m = DEVICE_RE.match(inp or "")
    if not m:
        return "", (inp or "").strip()
    return f"{m.group(1)}{m.group(2)}", m.group(3).strip()


@dataclass
class Binding:
    actionmap: str
    action: str
    inputs: dict[str, str] = field(default_factory=dict)  # 'js1' -> 'button5' ('' = explicitly unbound)

    @property
    def key(self) -> tuple[str, str]:
        return (self.actionmap, self.action)


class Profile:
    def __init__(self, path: Path):
        self.path = Path(path)
        raw = self.path.read_bytes()
        self._had_decl = raw.lstrip().startswith(b"<?xml")
        self.tree = ET.ElementTree(ET.fromstring(raw))
        self.root = self.tree.getroot()
        self.container = self._find_container()
        self.dirty = False

    # ---- structure ----------------------------------------------------
    def _find_container(self) -> ET.Element:
        profiles = self.root.findall("ActionProfiles")
        for p in profiles:
            if p.get("profileName", "default") == "default":
                return p
        if profiles:
            return profiles[0]
        return self.root

    @property
    def kind(self) -> str:
        return "actionmaps" if self.container is not self.root else "export"

    @property
    def name(self) -> str:
        hdr = self.root.find("CustomisationUIHeader")
        return (self.root.get("profileName") or (hdr.get("label") if hdr is not None else None)
                or self.path.stem)

    def devices(self) -> list[dict]:
        """<options type="joystick" instance="1" Product="Name {GUID}"/> entries."""
        out = []
        for o in self.container.findall("options"):
            if o.get("type") in ("keyboard", "mouse", "joystick", "gamepad"):
                prod = (o.get("Product") or "").strip()
                m = re.match(r"^(.*?)\s*(\{[0-9A-Fa-f-]+\})?\s*$", prod)
                out.append({
                    "type": o.get("type"),
                    "instance": int(o.get("instance", "0") or 0),
                    "product": prod,
                    "name": (m.group(1).strip() if m else prod),
                    "guid": (m.group(2) or "").upper() if m else "",
                })
        return out

    def joystick_slots(self) -> list[int]:
        """js slots that matter: a device is recorded there, or something is bound to it."""
        slots = {d["instance"] for d in self.devices() if d["type"] == "joystick" and d["name"]}
        for b in self.bindings().values():
            for dev, val in b.inputs.items():
                if dev.startswith("js") and val:
                    slots.add(int(dev[2:]))
        return sorted(slots)

    def tuning(self) -> list[dict]:
        """Axis tuning the game saved (Advanced Controls Customization):
        <deviceoptions name=..><option input="x" deadzone="0.05"/></deviceoptions> and
        <options type="joystick" instance="1"><flight_move_pitch invert="1"/>..</options>.
        Returns rows {device, target, setting, value}."""
        rows = []
        for do in self.container.findall("deviceoptions"):
            dev = re.sub(r"\s*\{[0-9A-Fa-f-]+\}\s*$", "", (do.get("name") or "").strip())
            for opt in do.findall("option"):
                for k, v in opt.attrib.items():
                    if k != "input":
                        rows.append({"device": dev, "target": f"axis {opt.get('input', '')}",
                                     "setting": k, "value": v})
        for o in self.container.findall("options"):
            t, inst = o.get("type", ""), o.get("instance", "")
            name = re.sub(r"\s*\{[0-9A-Fa-f-]+\}\s*$", "", (o.get("Product") or "").strip())
            short = {"joystick": "js", "keyboard": "kb", "mouse": "mo", "gamepad": "gp"}.get(t, t)
            dev = f"{name} ({short}{inst})" if name else f"{t} {inst}".strip()
            for grp in o:
                for k, v in grp.attrib.items():
                    rows.append({"device": dev, "target": grp.tag, "setting": k, "value": v})
                for curve in grp.findall("nonlinearity_curve"):
                    pts = [f"{pt.get('in')}->{pt.get('out')}" for pt in curve.findall("point")]
                    rows.append({"device": dev, "target": grp.tag, "setting": "nonlinearity_curve",
                                 "value": ", ".join(pts) or "(empty)"})
        return rows

    # ---- reading ------------------------------------------------------
    def bindings(self) -> dict[tuple[str, str], Binding]:
        out: dict[tuple[str, str], Binding] = {}
        for am in self.container.findall("actionmap"):
            for ac in am.findall("action"):
                b = out.setdefault((am.get("name", ""), ac.get("name", "")),
                                   Binding(am.get("name", ""), ac.get("name", "")))
                for rb in ac.findall("rebind"):
                    dev, val = split_input(rb.get("input", ""))
                    if dev:
                        b.inputs[dev] = val
        return out

    # ---- editing ------------------------------------------------------
    def _action_el(self, actionmap: str, action: str, create: bool) -> ET.Element | None:
        am = next((e for e in self.container.findall("actionmap") if e.get("name") == actionmap), None)
        if am is None:
            if not create:
                return None
            am = ET.SubElement(self.container, "actionmap", {"name": actionmap})
        ac = next((e for e in am.findall("action") if e.get("name") == action), None)
        if ac is None and create:
            ac = ET.SubElement(am, "action", {"name": action})
        return ac

    def set_binding(self, actionmap: str, action: str, device: str, value: str | None) -> None:
        """device: 'kb1', 'mo1', 'js2', 'gp1'.
        value: 'button3' / 'lalt+f' / 'x'  -> bind
               ''                          -> explicitly unbind (clears the default)
               None                        -> remove our override (game default applies)
        """
        device = device.strip().lower()
        if not DEVICE_RE.match(device + "_"):
            raise ValueError(f"Unknown device '{device}' (use kb1, mo1, js1..js8, gp1)")
        ac = self._action_el(actionmap, action, create=value is not None)
        if ac is None:
            return
        keep_attrs: dict[str, str] = {}
        for rb in list(ac.findall("rebind")):
            dev, _ = split_input(rb.get("input", ""))
            if dev == device:
                keep_attrs = {k: v for k, v in rb.attrib.items() if k != "input"}
                ac.remove(rb)
        if value is not None:
            value = value.strip()
            attrs = {"input": f"{device}_{value if value else ' '}"}
            attrs.update(keep_attrs)
            ET.SubElement(ac, "rebind", attrs)
        if not list(ac):  # empty action -> drop it, and an empty actionmap too
            for am in self.container.findall("actionmap"):
                if ac in list(am):
                    am.remove(ac)
                    if not list(am):
                        self.container.remove(am)
        self.dirty = True

    def remap_joysticks(self, mapping: dict[int, int]) -> int:
        """Renumber joystick slots, e.g. {1: 2, 2: 1} swaps js1 and js2.
        Rewrites every jsN_ binding, the <options> device list and the
        export header. Returns the number of bindings changed."""
        mapping = {int(k): int(v) for k, v in mapping.items() if int(k) != int(v)}
        if not mapping:
            return 0
        changed = 0
        for rb in self.container.iter("rebind"):
            inp = rb.get("input", "")
            m = JS_RE.match(inp)
            if m and int(m.group(1)) in mapping:
                rb.set("input", f"js{mapping[int(m.group(1))]}_" + inp[m.end():])
                changed += 1
        for o in self.container.findall("options"):
            if o.get("type") == "joystick" and int(o.get("instance", "0") or 0) in mapping:
                o.set("instance", str(mapping[int(o.get("instance"))]))
        hdr = self.root.find("CustomisationUIHeader/devices")
        if hdr is not None:
            for j in hdr.findall("joystick"):
                if int(j.get("instance", "0") or 0) in mapping:
                    j.set("instance", str(mapping[int(j.get("instance"))]))
        # keep <options> in slot order so the file looks like the game wrote it
        opts = [o for o in self.container.findall("options") if o.get("type") == "joystick"]
        if opts:
            first = list(self.container).index(opts[0])
            for o in opts:
                self.container.remove(o)
            for i, o in enumerate(sorted(opts, key=lambda e: int(e.get("instance", "0") or 0))):
                self.container.insert(first + i, o)
        self.dirty = True
        return changed

    def swap_joystick_bindings(self, a: int, b: int) -> int:
        """Move everything bound on js<a> to js<b> and the other way round, while
        each slot keeps the device the game recorded for it (the Product). Use it
        when bindings ended up on the wrong stick. Per-slot tuning (invert, curves)
        travels with the bindings. Returns the number of bindings moved."""
        a, b = int(a), int(b)
        if a == b:
            return 0
        products = {}
        for o in self.container.findall("options"):
            if o.get("type") == "joystick":
                products[int(o.get("instance", "0") or 0)] = o.get("Product")
        hdr = self.root.find("CustomisationUIHeader/devices")
        hdr_names = {}
        if hdr is not None:
            for j in hdr.findall("joystick"):
                hdr_names[int(j.get("instance", "0") or 0)] = dict(j.attrib)
        n = self.remap_joysticks({a: b, b: a})
        for o in self.container.findall("options"):
            if o.get("type") == "joystick":
                inst = int(o.get("instance", "0") or 0)
                if inst in (a, b):
                    if products.get(inst) is None:
                        o.attrib.pop("Product", None)
                    else:
                        o.set("Product", products[inst])
        if hdr is not None:
            for j in hdr.findall("joystick"):
                inst = int(j.get("instance", "0") or 0)
                if inst in (a, b) and inst in hdr_names:
                    j.attrib.clear()
                    j.attrib.update(hdr_names[inst])
        return n

    # ---- writing ------------------------------------------------------
    def to_bytes(self) -> bytes:
        ET.indent(self.tree, space=" ")
        body = ET.tostring(self.root, encoding="unicode", short_empty_elements=True)
        if self._had_decl:
            body = '<?xml version="1.0" encoding="UTF-8"?>\n' + body
        return (body + "\n").encode("utf-8")

    def save(self, path: Path | None = None) -> Path:
        out = Path(path) if path else self.path
        data = self.to_bytes()
        ET.fromstring(data)  # sanity: never write something we cannot read back
        tmp = out.with_suffix(out.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(out)
        self.path = out
        self.dirty = False
        return out
