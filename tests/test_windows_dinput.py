"""Runs only on Windows (CI): DirectInput must initialise even with no sticks."""
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


def test_directinput_create_and_enumerate():
    from scpm import devices
    di = devices.create_dinput()
    assert di
    devices.release(di)
    assert isinstance(devices.enumerate_devices(), list)
    assert devices._joystick2_format().dwNumObjs == 140


def test_live_reader_opens():
    from scpm import devices, live
    r = live.Reader()
    r.open(devices.enumerate_devices())
    assert r.error == ""
    r.poll()
    r.close()


def test_hid_listing_runs():
    # call the inner function so a ctypes mistake fails the test instead of being swallowed
    from scpm import hidinfo, vkbread
    sa, hid, _k32 = hidinfo._dlls()
    assert isinstance(hidinfo.interface_paths(sa, hid), list)
    assert isinstance(hidinfo._list(), list)
    assert hasattr(vkbread, "WinTransport")
