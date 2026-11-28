"""Device order safety.

Star Citizen numbers joysticks js1, js2, js3... in the order Windows hands
them over, and binds by that number. Two of Nathan's devices report the
same name and product GUID ("VKBsim Gladiator NXT L THQ",
{0211231D-0000-0000-0000-504944564944}), so names alone cannot tell them
apart. This module:

  * enumerates game controllers with DirectInput (the same API games use)
    and records each one's instance GUID, product GUID, name and its axis /
    button / hat counts - the counts tell the left stick from the THQ;
  * lets the user give each device a role ("Right stick", "Left stick",
    "THQ") once;
  * stores, per profile, which role each jsN slot was bound for;
  * computes the slot renumbering a profile needs for today's device order.
"""
from __future__ import annotations

import ctypes
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class Device:
    order: int                 # 1-based DirectInput enumeration order (= predicted jsN)
    name: str
    instance_guid: str
    product_guid: str
    axes: int = 0
    buttons: int = 0
    povs: int = 0

    @property
    def fingerprint(self) -> str:
        return f"{self.product_guid}|a{self.axes}|b{self.buttons}|p{self.povs}"


# --------------------------------------------------------------------------
# DirectInput enumeration (Windows only, ctypes, no extra installs)
# --------------------------------------------------------------------------
if sys.platform == "win32":
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

        def __str__(self):
            d4 = bytes(self.Data4)
            return "{%08X-%04X-%04X-%s-%s}" % (self.Data1, self.Data2, self.Data3,
                                               d4[:2].hex().upper(), d4[2:].hex().upper())

    class DIDEVICEINSTANCEW(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("guidInstance", GUID), ("guidProduct", GUID),
                    ("dwDevType", wintypes.DWORD), ("tszInstanceName", ctypes.c_wchar * 260),
                    ("tszProductName", ctypes.c_wchar * 260), ("guidFFDriver", GUID),
                    ("wUsagePage", wintypes.WORD), ("wUsage", wintypes.WORD)]

    class DIDEVCAPS(ctypes.Structure):
        _fields_ = [(n, wintypes.DWORD) for n in (
            "dwSize", "dwFlags", "dwDevType", "dwAxes", "dwButtons", "dwPOVs", "dwFFSamplePeriod",
            "dwFFMinTimeResolution", "dwFirmwareRevision", "dwHardwareRevision", "dwFFDriverVersion")]

    def _guid(s: str) -> GUID:
        import uuid
        u = uuid.UUID(s)
        g = GUID()
        g.Data1, g.Data2, g.Data3 = u.fields[0], u.fields[1], u.fields[2]
        for i, b in enumerate(u.bytes[8:]):
            g.Data4[i] = b
        return g

    IID_IDirectInput8W = "BF798031-483A-4DA2-AA99-5D64ED369700"
    DI8DEVCLASS_GAMECTRL = 4
    DIEDFL_ATTACHEDONLY = 1
    EnumCB = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.POINTER(DIDEVICEINSTANCEW), ctypes.c_void_p)

    def _vcall(obj, index, restype, *argtypes):
        vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
        return proto(vtbl[index])


def enumerate_devices() -> list[Device]:
    if sys.platform != "win32":
        return []
    di = create_dinput()
    found: list[tuple[GUID, GUID, str]] = []

    def cb(inst, _ref):
        d = inst.contents
        g_i, g_p = GUID(), GUID()
        ctypes.memmove(ctypes.byref(g_i), ctypes.byref(d.guidInstance), ctypes.sizeof(GUID))
        ctypes.memmove(ctypes.byref(g_p), ctypes.byref(d.guidProduct), ctypes.sizeof(GUID))
        found.append((g_i, g_p, d.tszProductName or d.tszInstanceName))
        return 1  # DIENUM_CONTINUE

    callback = EnumCB(cb)
    # IDirectInput8W vtable: 3 CreateDevice, 4 EnumDevices, 2 Release
    enum = _vcall(di, 4, ctypes.c_long, wintypes.DWORD, EnumCB, ctypes.c_void_p, wintypes.DWORD)
    enum(di, DI8DEVCLASS_GAMECTRL, callback, None, DIEDFL_ATTACHEDONLY)

    create = _vcall(di, 3, ctypes.c_long, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p)
    out = []
    for i, (g_i, g_p, name) in enumerate(found, start=1):
        dev = Device(i, name.strip(), str(g_i), str(g_p))
        pdev = ctypes.c_void_p()
        if create(di, ctypes.byref(g_i), ctypes.byref(pdev), None) == 0 and pdev:
            caps = DIDEVCAPS()
            caps.dwSize = ctypes.sizeof(DIDEVCAPS)
            # IDirectInputDevice8W vtable: 3 GetCapabilities, 2 Release
            if _vcall(pdev, 3, ctypes.c_long, ctypes.POINTER(DIDEVCAPS))(pdev, ctypes.byref(caps)) == 0:
                dev.axes, dev.buttons, dev.povs = caps.dwAxes, caps.dwButtons, caps.dwPOVs
            _vcall(pdev, 2, ctypes.c_ulong)(pdev)
        out.append(dev)
    _vcall(di, 2, ctypes.c_ulong)(di)
    return out


# --------------------------------------------------------------------------
# Live polling (used by live.py)
# --------------------------------------------------------------------------
def create_dinput():
    # 64-bit Windows: handles are pointer-sized. Without explicit restype/argtypes
    # ctypes truncates them to 32-bit ints and DirectInput answers E_INVALIDARG.
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetModuleHandleW.restype = ctypes.c_void_p
    k32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    dinput = ctypes.WinDLL("dinput8")
    create = dinput.DirectInput8Create
    create.restype = ctypes.c_long
    create.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(GUID),
                       ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    hinst = k32.GetModuleHandleW(None)
    di = ctypes.c_void_p()
    iid = _guid(IID_IDirectInput8W)
    hr = create(hinst, 0x0800, ctypes.byref(iid), ctypes.byref(di), None)
    if hr != 0 or not di:
        raise OSError(f"DirectInput8Create failed (0x{hr & 0xFFFFFFFF:08X})")
    return di


def release(obj) -> None:
    try:
        _vcall(obj, 2, ctypes.c_ulong)(obj)
    except Exception:
        pass


if sys.platform == "win32":
    class DIOBJECTDATAFORMAT(ctypes.Structure):
        _fields_ = [("pguid", ctypes.POINTER(GUID)), ("dwOfs", wintypes.DWORD),
                    ("dwType", wintypes.DWORD), ("dwFlags", wintypes.DWORD)]

    class DIDATAFORMAT(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("dwObjSize", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("dwDataSize", wintypes.DWORD), ("dwNumObjs", wintypes.DWORD),
                    ("rgodf", ctypes.POINTER(DIOBJECTDATAFORMAT))]

    class DIJOYSTATE2(ctypes.Structure):
        _fields_ = [("axes", ctypes.c_long * 6), ("sliders", ctypes.c_long * 2),
                    ("povs", wintypes.DWORD * 4), ("buttons", ctypes.c_ubyte * 128),
                    ("rest", ctypes.c_long * 24)]          # velocity/accel/force, unused

    class DIPROPRANGE(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("dwHeaderSize", wintypes.DWORD),
                    ("dwObj", wintypes.DWORD), ("dwHow", wintypes.DWORD),
                    ("lMin", ctypes.c_long), ("lMax", ctypes.c_long)]

    _AXIS_GUIDS = ["A36D02E0", "A36D02E1", "A36D02E2", "A36D02F4", "A36D02F5", "A36D02E3",
                   "A36D02E4", "A36D02E4"]          # X Y Z Rx Ry Rz Slider Slider
    _GUID_KEEP: list = []
    _FORMAT = None

    def _joystick2_format():
        """Rebuild c_dfDIJoystick2 (it lives in dinput8.lib, not the DLL)."""
        global _FORMAT
        if _FORMAT is not None:
            return _FORMAT
        OPT, AXIS, POV, BTN, ANY, ASPECTPOS = 0x80000000, 0x3, 0x10, 0xC, 0x00FFFF00, 0x100
        objs = []

        def g(h):
            gg = _guid(f"{h}-C9F3-11CF-BFC7-444553540000")
            _GUID_KEEP.append(gg)
            return ctypes.pointer(gg)
        for i, h in enumerate(_AXIS_GUIDS):
            objs.append(DIOBJECTDATAFORMAT(g(h), 4 * i, OPT | AXIS | ANY, ASPECTPOS))
        for i in range(4):
            objs.append(DIOBJECTDATAFORMAT(g("A36D02F2"), 32 + 4 * i, OPT | POV | ANY, 0))
        for i in range(128):
            objs.append(DIOBJECTDATAFORMAT(None, 48 + i, OPT | BTN | ANY, 0))
        arr = (DIOBJECTDATAFORMAT * len(objs))(*objs)
        _GUID_KEEP.append(arr)
        fmt = DIDATAFORMAT(ctypes.sizeof(DIDATAFORMAT), ctypes.sizeof(DIOBJECTDATAFORMAT), 1,
                           ctypes.sizeof(DIJOYSTATE2), len(objs),
                           ctypes.cast(arr, ctypes.POINTER(DIOBJECTDATAFORMAT)))
        _FORMAT = fmt
        return fmt


def open_for_polling(di, instance_guid: str, hwnd: int | None = None):
    """Create, configure and acquire one device. Returns its pointer or None."""
    create = _vcall(di, 3, ctypes.c_long, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p)
    dev = ctypes.c_void_p()
    if create(di, ctypes.byref(_guid(instance_guid.strip("{}"))), ctypes.byref(dev), None) != 0 or not dev:
        return None
    # IDirectInputDevice8W: 6 SetProperty, 7 Acquire, 11 SetDataFormat, 13 SetCooperativeLevel
    if _vcall(dev, 11, ctypes.c_long, ctypes.POINTER(DIDATAFORMAT))(dev, ctypes.byref(_joystick2_format())) != 0:
        release(dev)
        return None
    if hwnd:
        DISCL_NONEXCLUSIVE, DISCL_BACKGROUND = 0x2, 0x8
        _vcall(dev, 13, ctypes.c_long, wintypes.HWND, wintypes.DWORD)(
            dev, hwnd, DISCL_NONEXCLUSIVE | DISCL_BACKGROUND)
    rng = DIPROPRANGE(ctypes.sizeof(DIPROPRANGE), 16, 0, 0, 0, 65535)   # DIPH_DEVICE: all axes 0..65535
    _vcall(dev, 6, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)(dev, ctypes.c_void_p(4), ctypes.byref(rng))
    _vcall(dev, 7, ctypes.c_long)(dev)
    return dev


def read_state(dev):
    """-> (axes[8] 0..65535, povs[4] (-1 = centred), set of pressed 1-based buttons) or None"""
    _vcall(dev, 25, ctypes.c_long)(dev)                      # Poll
    st = DIJOYSTATE2()
    get = _vcall(dev, 9, ctypes.c_long, wintypes.DWORD, ctypes.c_void_p)
    hr = get(dev, ctypes.sizeof(st), ctypes.byref(st))
    if hr != 0:
        _vcall(dev, 7, ctypes.c_long)(dev)                   # lost? re-acquire and try next time
        return None
    axes = [int(v) for v in st.axes] + [int(v) for v in st.sliders]
    povs = [-1 if (p & 0xFFFF) == 0xFFFF else int(p) for p in st.povs]
    buttons = {i + 1 for i, b in enumerate(st.buttons) if b & 0x80}
    return axes, povs, buttons


def release_device(dev) -> None:
    try:
        _vcall(dev, 8, ctypes.c_long)(dev)                   # Unacquire
    except Exception:
        pass
    release(dev)


# --------------------------------------------------------------------------
# Roles
# --------------------------------------------------------------------------
@dataclass
class RoleStore:
    path: Path
    devices: dict[str, dict] = field(default_factory=dict)          # role -> device info
    profiles: dict[str, dict[str, str]] = field(default_factory=dict)  # profile file -> {"1": role}

    @classmethod
    def load(cls, path: Path) -> "RoleStore":
        rs = cls(Path(path))
        if rs.path.exists():
            try:
                raw = json.loads(rs.path.read_text(encoding="utf-8"))
                rs.devices = raw.get("devices", {})
                rs.profiles = raw.get("profiles", {})
            except Exception:
                pass
        return rs

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"devices": self.devices, "profiles": self.profiles},
                                        indent=2), encoding="utf-8")

    def assign(self, role: str, dev: Device) -> None:
        # a device can only hold one role
        for r in [r for r, d in self.devices.items() if d.get("instance_guid") == dev.instance_guid]:
            del self.devices[r]
        info = asdict(dev)
        info.pop("order", None)
        self.devices[role] = info

    def role_of(self, dev: Device) -> str | None:
        for role, d in self.devices.items():          # exact device first
            if d.get("instance_guid") == dev.instance_guid:
                return role
        for role, d in self.devices.items():          # then same model + layout
            if (d.get("product_guid"), d.get("axes"), d.get("buttons"), d.get("povs")) == \
                    (dev.product_guid, dev.axes, dev.buttons, dev.povs):
                return role
        return None

    def current_slots(self, devs: list[Device]) -> dict[str, int]:
        """role -> current jsN"""
        out = {}
        for d in devs:
            r = self.role_of(d)
            if r and r not in out:
                out[r] = d.order
        return out

    def set_profile_roles(self, profile_name: str, slots: dict[int, str]) -> None:
        self.profiles[profile_name] = {str(k): v for k, v in slots.items() if v}


def ambiguous_groups(devs: list[Device]) -> list[list[Device]]:
    """Devices sharing a product GUID - the ones that can swap unnoticed."""
    by: dict[str, list[Device]] = {}
    for d in devs:
        by.setdefault(d.product_guid, []).append(d)
    return [g for g in by.values() if len(g) > 1]


def compute_remap(profile_roles: dict[str, str], current: dict[str, int],
                  used_slots: list[int] | None = None) -> tuple[dict[int, int], list[str]]:
    """profile_roles: {"1": "Right stick", ...} (what the profile was made for)
    current: {"Right stick": 2, ...} (where that device is now)
    used_slots: every jsN the profile uses (so untagged slots don't collide)
    Returns ({old_slot: new_slot}, problems)."""
    mapping: dict[int, int] = {}
    problems = []
    for slot, role in profile_roles.items():
        if role not in current:
            problems.append(f"'{role}' (js{slot}) is not connected or has no role assigned")
            continue
        mapping[int(slot)] = current[role]
    targets = list(mapping.values())
    if len(set(targets)) != len(targets):
        problems.append("two roles point at the same device - check role assignments")
        return {}, problems
    free = sorted(set(mapping) - set(targets))
    for s in sorted(set(used_slots or []) - set(mapping)):
        if s in targets:
            if free:
                mapping[s] = free.pop(0)
            else:
                problems.append(f"js{s} has no role and its slot is needed by another device")
    return {k: v for k, v in mapping.items() if k != v}, problems
