"""vJoy helper (scpm/vjoy.py), with Windows, GitHub and the DLL faked."""
import hashlib

import pytest

from scpm import vjoy
from scpm.game import GameRunningError


class FakeDll:
    def __init__(self, devices=None, busy=()):
        self.devs = devices if devices is not None else {1: (["X", "Y", "Slider 1"], 64)}
        self.busy = set(busy)
        self.calls = []
        self.owned = set()

    def vJoyEnabled(self):
        return True

    def DriverMatch(self, a, b):
        return True

    def GetVJDStatus(self, i):
        if i not in self.devs:
            return 3
        return 2 if i in self.busy else (0 if i in self.owned else 1)

    def GetVJDAxisExist(self, i, usage):
        return any(dict(vjoy.AXES)[n] == usage for n in self.devs[i][0])

    def GetVJDButtonNumber(self, i):
        return self.devs[i][1]

    def GetVJDContPovNumber(self, i):
        return 0

    def GetVJDDiscPovNumber(self, i):
        return 0

    def AcquireVJD(self, i):
        self.owned.add(i)
        return True

    def RelinquishVJD(self, i):
        self.owned.discard(i)
        self.calls.append(("release", i))

    def ResetVJD(self, i):
        self.calls.append(("reset", i))
        return True

    def SetAxis(self, v, i, u):
        self.calls.append(("axis", u, v))
        return True

    def SetBtn(self, on, i, b):
        self.calls.append(("btn", b, on))
        return True


class FakeItf(vjoy.Interface):
    def versions(self):
        return 0x222, 0x222, True


@pytest.fixture
def env(monkeypatch, tmp_path):
    st = {"installs": [], "driver": False, "dll": FakeDll(), "runs": [], "code": 0, "gets": []}
    monkeypatch.setattr(vjoy, "REG_INSTALLS", lambda: list(st["installs"]))
    monkeypatch.setattr(vjoy, "DRIVER_PRESENT", lambda: st["driver"])
    monkeypatch.setattr(vjoy, "LOAD_INTERFACE", lambda loc: FakeItf(st["dll"]))

    def run(exe, params, timeout=900):
        st["runs"].append((exe, params))
        return st["code"]
    monkeypatch.setattr(vjoy, "RUN_ELEVATED", run)
    monkeypatch.setattr("scpm.game.is_game_running", lambda: False)
    return st, vjoy.VJoyHelper(tmp_path)


def test_parse_version():
    assert vjoy.parse_version("v2.2.2.0") == (2, 2, 2, 0)
    assert vjoy.parse_version("2.1.9.1") < vjoy.parse_version(vjoy.PINNED.version)
    assert vjoy.Install("vJoy", "2.1.9.1").outdated
    assert not vjoy.Install("vJoy", "2.2.2.0").outdated
    assert not vjoy.Install("vJoy", "").outdated


def test_status_none_and_ok(env):
    st, h = env
    assert h.status()["state"] == "none"
    st["installs"] = [vjoy.Install("vJoy Device Driver", "2.2.2.0", r"C:\Program Files\vJoy" + "\\")]
    st["driver"] = True
    s = h.status()
    assert s["state"] == "ok"
    assert s["devices"] == [{"id": 1, "status": "free", "axes": ["X", "Y", "Slider 1"], "buttons": 64, "povs": 0}]


def test_status_old_and_broken(env):
    st, h = env
    st["installs"] = [vjoy.Install("vJoy", "2.1.9.1", "C:/vJoy")]
    st["driver"] = True
    assert h.status()["state"] == "old"
    st["installs"] = [vjoy.Install("vJoy", "2.2.2.0", "C:/vJoy")]
    st["driver"] = False
    assert h.status()["state"] == "broken"


def test_install_checks_the_file(env, monkeypatch):
    st, h = env
    good = b"x" * 10
    monkeypatch.setattr(vjoy, "PINNED", vjoy.Installer("2.2.2.0", "BrunnerInnovation/vJoy", "v2.2.2.0", "setup.exe",
                                                      len(good), hashlib.sha256(good).hexdigest()))
    monkeypatch.setattr(vjoy, "HTTP_GET", lambda url, accept="", limit=0: (st["gets"].append(url), b"y" * 10)[1])
    with pytest.raises(vjoy.VJoyError, match="not the exact file"):
        h.install()
    assert st["runs"] == []                          # a wrong file is never run
    monkeypatch.setattr(vjoy, "HTTP_GET", lambda url, accept="", limit=0: (st["gets"].append(url), good)[1])
    assert h.install() == {"version": "2.2.2.0"}
    exe, args = st["runs"][-1]
    assert exe.endswith("setup.exe") and "/SILENT" in args and "/NORESTART" in args
    n = len(st["gets"])
    h.install()                                      # second time from the checked cache
    assert len(st["gets"]) == n
    st["code"] = 8
    with pytest.raises(vjoy.VJoyError, match="restart"):
        h.install()


def test_install_refuses_over_old(env):
    st, h = env
    st["installs"] = [vjoy.Install("vJoy", "2.1.9.1", "C:/vJoy", '"C:\\Program Files\\vJoy\\unins000.exe"')]
    with pytest.raises(vjoy.VJoyError, match="Remove it first"):
        h.install()
    assert h.uninstall("2.1.9.1") == {"version": "2.1.9.1"}
    exe, args = st["runs"][-1]
    assert exe == "C:\\Program Files\\vJoy\\unins000.exe" and "/SILENT" in args


def test_install_needs_game_closed(env, monkeypatch):
    _, h = env
    monkeypatch.setattr("scpm.game.is_game_running", lambda: True)
    with pytest.raises(GameRunningError):
        h.install()


def test_setup_never_overwrites(env, tmp_path):
    st, h = env
    loc = tmp_path / "vJoy"
    (loc / "x64").mkdir(parents=True)
    (loc / "x64" / "vJoyConfig.exe").write_bytes(b"")
    st["installs"] = [vjoy.Install("vJoy", "2.2.2.0", str(loc))]
    st["driver"] = True
    with pytest.raises(vjoy.VJoyError, match="already exists"):
        h.setup_device(1)
    st["dll"] = FakeDll(devices={})
    assert h.setup_device(1)["buttons"] == 64
    exe, args = st["runs"][-1]
    assert exe.endswith("vJoyConfig.exe")
    assert args == "1 -f -a x y z rx ry rz sl0 sl1 -b 64"


def test_wiggle_returns_to_rest(env):
    st, _h = env
    st["installs"] = [vjoy.Install("vJoy", "2.2.2.0", "C:/vJoy")]
    done = FakeItf(st["dll"]).wiggle(1, seconds=0, sleep=lambda s: None)
    assert done == ["X", "Y", "Slider 1", "button 1"]
    calls = st["dll"].calls
    assert ("btn", 1, True) in calls and ("btn", 1, False) in calls
    assert calls[-1] == ("release", 1)
    last = {}
    for c in calls:
        if c[0] == "axis":
            last[c[1]] = c[2]
    assert set(last.values()) == {vjoy.AXIS_MAX // 2}   # every axis left centred


def test_wiggle_leaves_busy_device(env):
    st, _ = env
    st["dll"] = FakeDll(busy={1})
    with pytest.raises(vjoy.VJoyError, match="another program"):
        FakeItf(st["dll"]).wiggle(1, sleep=lambda s: None)
    assert st["dll"].calls == []


def test_split_cmd():
    assert vjoy._split_cmd('"C:\\a b\\unins000.exe" /x') == ("C:\\a b\\unins000.exe", "/x")
    assert vjoy._split_cmd("C:\\vJoy\\unins000.exe") == ("C:\\vJoy\\unins000.exe", "")
    assert vjoy.is_vjoy("vJoy Device") and not vjoy.is_vjoy("VKBsim Gladiator NXT R")
