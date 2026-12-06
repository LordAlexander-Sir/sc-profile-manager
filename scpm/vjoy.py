"""vJoy virtual joystick: check, install, set up and test it.

vJoy is a driver that adds virtual joysticks to Windows. Other programs
(Joystick Gremlin, or later this app's own touch panel) move their axes and
press their buttons, and games such as Star Citizen see an ordinary joystick.

This module only helps put vJoy on the PC; it never touches the VKB sticks.
    * find what is installed (the Windows uninstall list, the vjoy driver key)
    * download the one installer we trust, a pinned file checked by SHA-256:
      BrunnerInnovation/vJoy v2.2.2.0, the build signed for Windows 10 and 11
      (njz3/vJoy's own release notes point Windows 11 users to it)
    * run it, or vJoyConfig / the old uninstaller, through the Windows admin
      prompt (the user must say Yes; nothing here can skip that)
    * read the virtual devices and wiggle one through vJoyInterface.dll, only
      when the user presses Test, and always put it back to rest after.

Windows-only parts are behind small functions that tests replace.
"""
from __future__ import annotations

import hashlib
import struct
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath

from .game import require_game_closed


class VJoyError(Exception):
    """A problem to show the user as it is."""


@dataclass(frozen=True)
class Installer:
    version: str
    repo: str
    tag: str
    name: str
    size: int
    sha256: str

    @property
    def url(self) -> str:
        return f"https://github.com/{self.repo}/releases/download/{self.tag}/{self.name}"

    @property
    def page(self) -> str:
        return f"https://github.com/{self.repo}/releases/tag/{self.tag}"


PINNED = Installer(
    version="2.2.2.0", repo="BrunnerInnovation/vJoy", tag="v2.2.2.0",
    name="vJoySetup_v2.2.2.0_Win10_Win11.exe", size=5302312,
    sha256="ef569a3105cd301b89580f18f60c66b339e95296acf2c0dfcaf4b4bbf8ab68fe")

# Inno Setup switches: progress window only, no questions, never reboot by itself.
INSTALL_ARGS = "/SILENT /SUPPRESSMSGBOXES /NORESTART /SP-"
UNINSTALL_ARGS = "/SILENT /SUPPRESSMSGBOXES /NORESTART"
# What "Set up" creates: all 8 axes (sliders for a touch throttle etc.) and 64 buttons.
SETUP_AXES = ["x", "y", "z", "rx", "ry", "rz", "sl0", "sl1"]
SETUP_BUTTONS = 64

AXES = [("X", 0x30), ("Y", 0x31), ("Z", 0x32), ("RX", 0x33), ("RY", 0x34), ("RZ", 0x35),
        ("Slider 1", 0x36), ("Slider 2", 0x37)]
STAT = {0: "used by this app", 1: "free", 2: "in use by another program", 3: "missing", 4: "unknown"}
AXIS_MAX = 0x8000

INNO_EXIT = {
    1: "Setup could not start.", 2: "Setup was cancelled before it began.",
    3: "Setup hit a fatal error while getting ready.", 4: "Setup hit a fatal error while installing.",
    5: "Setup was cancelled.", 6: "Setup was stopped.",
    7: "Setup could not get ready to install. A restart of Windows may help.",
    8: "Setup needs Windows to restart first. Restart, then press Install again.",
}


def parse_version(s: str) -> tuple[int, ...]:
    out = []
    for part in str(s or "").strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        if not digits:
            break
        out.append(int(digits))
    return tuple(out)


@dataclass
class Install:
    name: str
    version: str
    location: str = ""
    uninstall: str = ""
    publisher: str = ""

    @property
    def outdated(self) -> bool:
        v = parse_version(self.version)
        return bool(v) and v < parse_version(PINNED.version)


@dataclass
class VDevice:
    id: int
    status: str
    axes: list[str] = field(default_factory=list)
    buttons: int = 0
    povs: int = 0


# ------------------------------------------------------------------ Windows parts (tests replace these)
UNINSTALL_KEYS = [r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                  r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"]


def _reg_installs() -> list[Install]:
    if sys.platform != "win32":
        return []
    import winreg
    found, seen = [], set()
    for path in UNINSTALL_KEYS:
        try:
            root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path)
        except OSError:
            continue
        with root:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                try:
                    with winreg.OpenKey(root, sub) as k:
                        def val(n, k=k):
                            try:
                                return str(winreg.QueryValueEx(k, n)[0])
                            except OSError:
                                return ""
                        name = val("DisplayName")
                        if not name.lower().startswith("vjoy"):
                            continue
                        inst = Install(name=name, version=val("DisplayVersion"), location=val("InstallLocation"),
                                       uninstall=val("UninstallString"), publisher=val("Publisher"))
                except OSError:
                    continue
                if (inst.name, inst.version) not in seen:
                    seen.add((inst.name, inst.version))
                    found.append(inst)
    return found


def _driver_present() -> bool:
    if sys.platform != "win32":
        return False
    import winreg
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\vjoy"))
        return True
    except OSError:
        return False


def _run_elevated(exe: str, params: str, timeout: float = 900) -> int:
    """Run exe through the Windows admin prompt and wait. Returns its exit code."""
    if sys.platform != "win32":
        raise VJoyError("This needs Windows.")
    import ctypes
    from ctypes import wintypes

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE),
                    ("hProcess", wintypes.HANDLE)]

    SEE_MASK_NOCLOSEPROCESS, SEE_MASK_NOASYNC = 0x40, 0x100
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC
    info.lpVerb, info.lpFile, info.lpParameters = "runas", exe, params
    info.lpDirectory = str(Path(exe).parent)
    info.nShow = 1
    shell32, k32 = ctypes.windll.shell32, ctypes.windll.kernel32
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        err = ctypes.GetLastError()
        if err == 1223:
            raise VJoyError("Nothing changed: Windows asked for permission and the answer was No.")
        raise VJoyError(f"Windows could not start {Path(exe).name} (error {err}).")
    if not info.hProcess:
        return 0
    try:
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        if k32.WaitForSingleObject(info.hProcess, int(timeout * 1000)) != 0:
            raise VJoyError(f"{Path(exe).name} is still running. Finish it, then press Refresh.")
        code = wintypes.DWORD()
        k32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
        return int(code.value)
    finally:
        k32.CloseHandle(info.hProcess)


REG_INSTALLS = _reg_installs
DRIVER_PRESENT = _driver_present
RUN_ELEVATED = _run_elevated


def http_get(url: str, accept: str = "application/octet-stream", limit: int = 0) -> bytes:
    from . import mods                      # same GitHub fetcher the text packs use
    return mods.HTTP_GET(url, accept=accept, limit=limit or 5 * 1024 * 1024)


HTTP_GET = http_get


# ------------------------------------------------------------------ vJoyInterface.dll
class Interface:
    """Thin ctypes wrapper over the vJoyInterface.dll that ships with vJoy."""

    def __init__(self, dll):
        self.dll = dll

    @classmethod
    def load(cls, location: str) -> "Interface":
        if sys.platform != "win32":
            raise VJoyError("vJoy needs Windows.")
        import ctypes
        arch = "x64" if struct.calcsize("P") == 8 else "x86"
        tried = []
        for p in (Path(location) / arch / "vJoyInterface.dll", Path(location) / "vJoyInterface.dll"):
            tried.append(str(p))
            if p.is_file():
                dll = ctypes.WinDLL(str(p))
                c = ctypes
                for name, res, args in [
                        ("vJoyEnabled", c.c_bool, []), ("GetvJoyVersion", c.c_short, []),
                        ("DriverMatch", c.c_bool, [c.POINTER(c.c_ushort), c.POINTER(c.c_ushort)]),
                        ("GetVJDStatus", c.c_int, [c.c_uint]), ("GetVJDButtonNumber", c.c_int, [c.c_uint]),
                        ("GetVJDContPovNumber", c.c_int, [c.c_uint]), ("GetVJDDiscPovNumber", c.c_int, [c.c_uint]),
                        ("GetVJDAxisExist", c.c_bool, [c.c_uint, c.c_uint]),
                        ("AcquireVJD", c.c_bool, [c.c_uint]), ("RelinquishVJD", None, [c.c_uint]),
                        ("ResetVJD", c.c_bool, [c.c_uint]),
                        ("SetAxis", c.c_bool, [c.c_long, c.c_uint, c.c_uint]),
                        ("SetBtn", c.c_bool, [c.c_bool, c.c_uint, c.c_ubyte])]:
                    fn = getattr(dll, name)
                    fn.restype, fn.argtypes = res, args
                return cls(dll)
        raise VJoyError("vJoy's vJoyInterface.dll was not found (looked in " + "; ".join(tried) + ").")

    def enabled(self) -> bool:
        return bool(self.dll.vJoyEnabled())

    def versions(self) -> tuple[int, int, bool]:
        import ctypes
        a, b = ctypes.c_ushort(), ctypes.c_ushort()
        ok = bool(self.dll.DriverMatch(ctypes.byref(a), ctypes.byref(b)))
        return a.value, b.value, ok

    def devices(self) -> list[VDevice]:
        out = []
        for i in range(1, 17):
            st = int(self.dll.GetVJDStatus(i))
            if st == 3:          # missing
                continue
            axes = [n for n, u in AXES if self.dll.GetVJDAxisExist(i, u)]
            povs = max(int(self.dll.GetVJDContPovNumber(i)), int(self.dll.GetVJDDiscPovNumber(i)), 0)
            out.append(VDevice(i, STAT.get(st, "unknown"), axes, int(self.dll.GetVJDButtonNumber(i)), povs))
        return out

    def wiggle(self, dev_id: int, seconds: float = 4.0, sleep=time.sleep) -> list[str]:
        """Sweep each axis once and press button 1, then put everything back to rest."""
        d = next((x for x in self.devices() if x.id == dev_id), None)
        if d is None:
            raise VJoyError(f"vJoy device {dev_id} does not exist.")
        if d.status == STAT[2]:
            raise VJoyError(f"vJoy device {dev_id} is in use by another program (Joystick Gremlin?). Close it first.")
        if not self.dll.AcquireVJD(dev_id):
            raise VJoyError(f"Could not take control of vJoy device {dev_id}.")
        done = []
        try:
            usage = dict(AXES)
            steps = 20
            per = max(seconds / max(len(d.axes), 1) / (steps * 2 + 1), 0.005)
            for name in d.axes:
                u = usage[name]
                for s in list(range(steps + 1)) + list(range(steps, -1, -1)):
                    self.dll.SetAxis(int(1 + (AXIS_MAX - 1) * s / steps), dev_id, u)
                    sleep(per)
                self.dll.SetAxis(AXIS_MAX // 2, dev_id, u)
                done.append(name)
            if d.buttons:
                self.dll.SetBtn(True, dev_id, 1)
                sleep(0.6)
                self.dll.SetBtn(False, dev_id, 1)
                done.append("button 1")
        finally:
            self.dll.ResetVJD(dev_id)
            for _n, u in AXES:
                self.dll.SetAxis(AXIS_MAX // 2, dev_id, u)
            self.dll.RelinquishVJD(dev_id)
        return done


LOAD_INTERFACE = Interface.load


# ------------------------------------------------------------------ the helper the page uses
class VJoyHelper:
    def __init__(self, data_dir: Path):
        self.root = Path(data_dir) / "Add-ons" / "vJoy"

    # ---- what is there
    def installs(self) -> list[Install]:
        return REG_INSTALLS()

    def status(self) -> dict:
        if sys.platform != "win32" and REG_INSTALLS is _reg_installs:
            return {"state": "not_windows", "installs": [], "devices": [], "pinned": self._pinned()}
        installs = self.installs()
        driver = DRIVER_PRESENT()
        out = {"installs": [i.__dict__ | {"outdated": i.outdated} for i in installs], "driver": driver,
               "devices": [], "dll_error": "", "enabled": None, "versions": None, "pinned": self._pinned()}
        if not installs:
            out["state"] = "broken" if driver else "none"
            return out
        cur = max(installs, key=lambda i: parse_version(i.version))
        out["version"] = cur.version
        if len(installs) > 1:
            out["state"] = "several"
        elif cur.outdated:
            out["state"] = "old"
        else:
            out["state"] = "ok"
        try:
            itf = LOAD_INTERFACE(cur.location)
            out["enabled"] = itf.enabled()
            dll_v, drv_v, match = itf.versions()
            out["versions"] = {"dll": f"{dll_v:X}", "driver": f"{drv_v:X}", "match": match}
            out["devices"] = [d.__dict__ for d in itf.devices()]
        except VJoyError as e:
            out["dll_error"] = str(e)
        except OSError as e:
            out["dll_error"] = f"vJoy's DLL would not load: {e}"
        if out["state"] == "ok" and (out["dll_error"] or out["enabled"] is False or not driver):
            out["state"] = "broken"
        return out

    def _pinned(self) -> dict:
        f = self.root / PINNED.name
        return {"version": PINNED.version, "page": PINNED.page, "name": PINNED.name,
                "cached": f.is_file() and f.stat().st_size == PINNED.size}

    # ---- installer file
    def installer_file(self) -> Path:
        """The pinned installer, from cache or GitHub, always checked against its SHA-256."""
        f = self.root / PINNED.name
        if f.is_file() and _sha(f.read_bytes()) == PINNED.sha256:
            return f
        data = HTTP_GET(PINNED.url, accept="application/octet-stream", limit=PINNED.size + 1024)
        if len(data) != PINNED.size or _sha(data) != PINNED.sha256:
            raise VJoyError("The vJoy installer from GitHub is not the exact file this app expects, so it was "
                            "not run. It may have been changed or the download broke. Try again later, or "
                            "install it yourself from " + PINNED.page)
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(f)
        return f

    # ---- actions
    def install(self) -> dict:
        require_game_closed()
        olds = [i for i in self.installs() if i.outdated]
        if olds:
            raise VJoyError(f"An older vJoy ({olds[0].version}) is installed. Remove it first, restart Windows, "
                            "then install the new one.")
        exe = self.installer_file()
        code = RUN_ELEVATED(str(exe), INSTALL_ARGS)
        if code:
            raise VJoyError(INNO_EXIT.get(code, f"Setup ended with code {code}."))
        return {"version": PINNED.version}

    def uninstall(self, version: str) -> dict:
        require_game_closed()
        inst = next((i for i in self.installs() if i.version == version), None)
        if not inst or not inst.uninstall:
            raise VJoyError("Windows lists no uninstaller for that vJoy. Remove it in Settings > Apps.")
        exe, args = _split_cmd(inst.uninstall)
        if PureWindowsPath(exe).name.lower().startswith("unins"):      # Inno Setup uninstaller
            args = (args + " " + UNINSTALL_ARGS).strip()
        code = RUN_ELEVATED(exe, args)
        if code:
            raise VJoyError(f"The uninstaller ended with code {code}. Try Settings > Apps instead.")
        return {"version": inst.version}

    def setup_device(self, dev_id: int = 1) -> dict:
        require_game_closed()
        st = self.status()
        if st["state"] in ("none", "not_windows"):
            raise VJoyError("Install vJoy first.")
        if any(d["id"] == dev_id for d in st["devices"]):
            raise VJoyError(f"vJoy device {dev_id} already exists. It was left as it is, so nothing that uses it breaks.")
        cur = max(self.installs(), key=lambda i: parse_version(i.version))
        exe = _find_config(cur.location)
        args = f"{dev_id} -f -a {' '.join(SETUP_AXES)} -b {SETUP_BUTTONS}"
        code = RUN_ELEVATED(str(exe), args, timeout=120)
        if code:
            raise VJoyError(f"vJoyConfig ended with code {code}. Open Configure vJoy from the Start menu to set it up.")
        return {"id": dev_id, "axes": len(SETUP_AXES), "buttons": SETUP_BUTTONS}

    def test(self, dev_id: int = 1) -> list[str]:
        require_game_closed()
        cur = max(self.installs(), key=lambda i: parse_version(i.version), default=None)
        if cur is None:
            raise VJoyError("Install vJoy first.")
        return LOAD_INTERFACE(cur.location).wiggle(dev_id)


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _split_cmd(cmd: str) -> tuple[str, str]:
    cmd = cmd.strip()
    if cmd.startswith('"'):
        end = cmd.find('"', 1)
        return cmd[1:end], cmd[end + 1:].strip()
    low = cmd.lower()
    i = low.find(".exe")
    if i >= 0:
        return cmd[:i + 4], cmd[i + 4:].strip()
    return cmd, ""


def _find_config(location: str) -> Path:
    arch = "x64" if struct.calcsize("P") == 8 else "x86"
    for p in (Path(location) / arch / "vJoyConfig.exe", Path(location) / "x64" / "vJoyConfig.exe",
              Path(location) / "vJoyConfig.exe"):
        if p.is_file():
            return p
    raise VJoyError(f"vJoyConfig.exe was not found under {location}. Open Configure vJoy from the Start menu instead.")


def is_vjoy(name: str) -> bool:
    return "vjoy" in (name or "").lower()
