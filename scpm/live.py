"""Live joystick input: which buttons are pressed / axes moving right now.

Reads devices through DirectInput with a DIJOYSTATE2 layout (128 buttons,
8 axes, 4 hats), the same view Star Citizen gets. Translates the state into
Star Citizen input names (js2_button22, js1_rotz, js2_hat1_up) so the GUI
can light up the bindings that use them.
"""
from __future__ import annotations

import ctypes
import sys
import time
from dataclasses import dataclass, field

AXES = ["x", "y", "z", "rotx", "roty", "rotz", "slider1", "slider2"]
AXIS_MOVE_THRESHOLD = 0.12       # fraction of full travel from the resting value
AXIS_HOLD_SECONDS = 0.6          # keep an axis "lit" this long after it last moved


@dataclass
class JoyState:
    axes: list[int] = field(default_factory=lambda: [32767] * 8)   # 0..65535
    buttons: set[int] = field(default_factory=set)                 # 1-based
    povs: list[int] = field(default_factory=lambda: [-1] * 4)      # hundredths of a degree, -1 centred


def hat_dirs(pov: int) -> list[str]:
    if pov < 0 or pov >= 36000:
        return []
    out = []
    if pov >= 31500 or pov <= 4500:
        out.append("up")
    if 4500 <= pov <= 13500:
        out.append("right")
    if 13500 <= pov <= 22500:
        out.append("down")
    if 22500 <= pov <= 31500:
        out.append("left")
    return out


def assign_slots(profile_devices: list[dict], di_devices: list) -> dict[str, int]:
    """instance_guid -> SC js slot.

    The game records in actionmaps.xml which product sits in each js slot.
    Match DirectInput devices to those slots by product GUID, keeping
    Windows order among devices with the same product (the two
    'NXT L THQ' halves). Anything unmatched falls back to Windows order."""
    slots: dict[str, int] = {}
    wanted = sorted((d for d in profile_devices if d.get("type") == "joystick" and d.get("guid")),
                    key=lambda d: d["instance"])
    remaining = list(di_devices)
    for pd in wanted:
        for dev in remaining:
            if dev.product_guid.upper() == pd["guid"].upper():
                slots[dev.instance_guid] = pd["instance"]
                remaining.remove(dev)
                break
    used = set(slots.values())
    for dev in remaining:
        slot = dev.order
        while slot in used:
            slot += 1
        slots[dev.instance_guid] = slot
        used.add(slot)
    return slots


class Tracker:
    """Turns successive device states into the set of active SC inputs."""

    def __init__(self):
        self.rest: dict[str, list[int]] = {}
        self.axis_moved_at: dict[str, float] = {}
        self.active: set[str] = set()

    def update(self, states: dict[str, JoyState], slots: dict[str, int],
               now: float | None = None) -> tuple[set[str], list[str]]:
        """Returns (active inputs, inputs that just became active)."""
        now = time.monotonic() if now is None else now
        active: set[str] = set()
        for guid, st in states.items():
            slot = slots.get(guid)
            if slot is None:
                continue
            p = f"js{slot}_"
            active |= {f"{p}button{b}" for b in st.buttons}
            for i, pov in enumerate(st.povs[:4]):
                active |= {f"{p}hat{i + 1}_{d}" for d in hat_dirs(pov)}
            rest = self.rest.setdefault(guid, list(st.axes))
            for i, v in enumerate(st.axes[:8]):
                name = f"{p}{AXES[i]}"
                if abs(v - rest[i]) > AXIS_MOVE_THRESHOLD * 65535:
                    self.axis_moved_at[name] = now
                    rest[i] = v
                if now - self.axis_moved_at.get(name, -1e9) < AXIS_HOLD_SECONDS:
                    active.add(name)
        new = sorted(active - self.active)
        self.active = active
        return active, new


# --------------------------------------------------------------------------
# DirectInput polling (Windows)
# --------------------------------------------------------------------------
class Reader:
    """Opens every attached game controller and polls its state."""

    available = sys.platform == "win32"

    def __init__(self, hwnd: int | None = None):
        self.hwnd = hwnd
        self.devs = []
        self._di = None
        self._handles: dict[str, ctypes.c_void_p] = {}
        self.error = ""

    def open(self, devs) -> None:
        self.close()
        self.devs = list(devs)
        if not self.available:
            self.error = "Live input needs Windows."
            return
        from . import devices as D
        try:
            self._di = D.create_dinput()
            for dev in self.devs:
                h = D.open_for_polling(self._di, dev.instance_guid, self.hwnd)
                if h:
                    self._handles[dev.instance_guid] = h
        except Exception as e:  # noqa: BLE001
            self.error = f"Could not open controllers: {e}"

    def poll(self) -> dict[str, JoyState]:
        if not self._handles:
            return {}
        from . import devices as D
        out = {}
        for guid, h in self._handles.items():
            raw = D.read_state(h)
            if raw is not None:
                axes, povs, buttons = raw
                out[guid] = JoyState(axes, buttons, povs)
        return out

    def close(self) -> None:
        if self._handles or self._di:
            from . import devices as D
            for h in self._handles.values():
                D.release_device(h)
            if self._di:
                D.release(self._di)
        self._handles = {}
        self._di = None


class FakeReader(Reader):
    """For tests and screenshots: states are set by hand."""
    available = True

    def __init__(self, hwnd=None):
        super().__init__(hwnd)
        self.states: dict[str, JoyState] = {}

    def open(self, devs):
        self.devs = list(devs)
        for d in self.devs:
            self.states.setdefault(d.instance_guid, JoyState())

    def poll(self):
        return {k: JoyState(list(v.axes), set(v.buttons), list(v.povs)) for k, v in self.states.items()}

    def close(self):
        pass
