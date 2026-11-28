from scpm import live
from scpm.devices import Device
from scpm.live import JoyState, Tracker, assign_slots, hat_dirs

R = "{0200231D-0000-0000-0000-504944564944}"
L = "{0211231D-0000-0000-0000-504944564944}"


def devs():
    # Windows lists the L THQ halves first this time
    return [Device(1, "VKBsim Gladiator NXT L THQ", "{A}", L, 8, 128, 1),
            Device(2, "VKBsim Gladiator NXT L THQ", "{B}", L, 3, 32, 0),
            Device(3, "VKBsim Gladiator NXT R", "{C}", R, 8, 128, 1)]


def test_assign_slots_follows_game_file():
    prof = [{"type": "keyboard", "instance": 1, "guid": ""},
            {"type": "joystick", "instance": 1, "guid": R},
            {"type": "joystick", "instance": 2, "guid": L},
            {"type": "joystick", "instance": 3, "guid": L},
            {"type": "joystick", "instance": 4, "guid": ""}]
    assert assign_slots(prof, devs()) == {"{C}": 1, "{A}": 2, "{B}": 3}
    # no profile info -> Windows order
    assert assign_slots([], devs()) == {"{A}": 1, "{B}": 2, "{C}": 3}


def test_hat_dirs():
    assert hat_dirs(-1) == []
    assert hat_dirs(0) == ["up"]
    assert hat_dirs(4500) == ["up", "right"]
    assert hat_dirs(18000) == ["down"]
    assert hat_dirs(27000) == ["left"]


def test_tracker_buttons_axes_hats():
    t = Tracker()
    slots = {"{A}": 2}
    st = JoyState()
    active, new = t.update({"{A}": st}, slots, now=0.0)
    assert active == set() and new == []
    st.buttons = {22}
    st.povs[0] = 9000
    active, new = t.update({"{A}": st}, slots, now=0.1)
    assert new == ["js2_button22", "js2_hat1_right"]
    st.axes[5] = 60000               # rotz pushed hard
    active, new = t.update({"{A}": st}, slots, now=0.2)
    assert new == ["js2_rotz"]
    st.buttons = set()
    active, new = t.update({"{A}": st}, slots, now=0.3)
    assert "js2_button22" not in active and "js2_rotz" in active
    active, _ = t.update({"{A}": st}, slots, now=0.2 + live.AXIS_HOLD_SECONDS + 0.1)
    assert "js2_rotz" not in active
    # small wobble is ignored
    st.axes[5] = 60500
    active, new = t.update({"{A}": st}, slots, now=5.0)
    assert new == [] and "js2_rotz" not in active
