"""Game.log reading: which device the game put on each js slot."""
from pathlib import Path

from scpm import gamelog, vkb
from scpm.devices import Device

R = "{0200231D-0000-0000-0000-504944564944}"
L = "{0211231D-0000-0000-0000-504944564944}"
NR, NL = "VKBsim Gladiator NXT R", "VKBsim Gladiator NXT L THQ"
PINS = {1: NR, 2: NL, 3: NL}


def devs(order=("R", "LA", "LB")):
    spec = {"R": (NR, R, 8, 128, 1), "LA": (NL, L, 8, 128, 1), "LB": (NL, L, 1, 128, 4)}
    return [Device(i, spec[k][0], "{" + k + "}", *spec[k][1:]) for i, k in enumerate(order, 1)]


def check(text, di=None, expected=None):
    di = di or devs()
    gl = gamelog.parse(text, "Game.log", [NR, NL, "vJoy Device"])
    halves = vkb.half_labels(di)
    return gl, gamelog.analyse(gl, PINS, di, halves, expected or {2: "half A", 3: "half B"})


LOG_NUMBERED = f"""<2026-12-06T22:30:01.000Z> Log started on Sun Dec  6 22:30:01 2026
<2026-12-06T22:30:01.000Z> Branch: sc-alpha-5.0.0
<2026-12-06T22:30:05.000Z> [Notice] <Input> Connected joystick0: {NR} {R} [Input]
<2026-12-06T22:30:05.000Z> [Notice] <Input> Connected joystick1: {NL} {L} [Input]
<2026-12-06T22:30:05.000Z> [Notice] <Input> Connected joystick2: {NL} {L} [Input]
<2026-12-06T22:30:05.000Z> [Notice] <Input> Connected joystick3: vJoy Device {{BEAD1234-0000-0000-0000-504944564944}} [Input]
"""


def test_numbered_lines_zero_based_and_vjoy():
    gl, a = check(LOG_NUMBERED)
    assert len(gl.joysticks) == 4 and gl.header[0].startswith("<2026")
    assert [(r["slot"], r["name"]) for r in a["rows"]] == [(1, NR), (2, NL), (3, NL), (4, "vJoy Device")]
    assert a["status"] == "ok" and a["assumed"]          # halves taken from Windows order
    assert "0-based" in a["how"]


def test_flip_found_when_windows_lists_half_b_first():
    gl, a = check(LOG_NUMBERED, di=devs(("R", "LB", "LA")))
    assert a["status"] == "flipped"
    assert a["fix"] == {"a": 2, "b": 3, "command": "pp_resortdevices joystick 2 3"}
    assert [r["half"] for r in a["rows"][1:3]] == ["half B", "half A"]


def test_axis_counts_in_the_log_beat_windows_order():
    text = (f"Connected joystick 1 '{NR}' {R} axes: 8 buttons: 128 hats: 1\n"
            f"Connected joystick 2 '{NL}' {L} axes: 1 buttons: 128 hats: 4\n"
            f"Connected joystick 3 '{NL}' {L} axes: 8 buttons: 128 hats: 1\n")
    gl, a = check(text)
    assert [r["slot"] for r in a["rows"]] == [1, 2, 3]
    assert a["status"] == "flipped" and not a["assumed"]
    assert a["rows"][1]["how"] == "1 axes in the log"


def test_unnumbered_lines_use_pin_rule_and_left_first_order():
    # no numbers: L THQ met first takes js2, the second falls to the lowest free slot (js1), R is displaced to js3
    text = f"Joystick connected: {NL} {L}\nJoystick connected: {NL} {L}\nJoystick connected: {NR} {R}\n"
    gl, a = check(text)
    assert [r["slot"] for r in a["rows"]] == [2, 1, 3]
    assert "pin rule" in a["how"]


def test_disconnect_and_reconnect_keeps_final_set():
    text = LOG_NUMBERED + f"Disconnected joystick2: {NL} {L}\nConnected joystick2: {NL} {L}\n"
    gl, a = check(text)
    assert len(a["rows"]) == 4


def test_dump_section_and_report(tmp_path):
    text = LOG_NUMBERED + "> i_DumpDeviceInformation\nDevice 0: keyboard\nDevice 3: joystick VKB\n"
    p = tmp_path / "Game.log"
    p.write_text(text)
    gl = gamelog.read(p, [NR, NL])
    assert gl.dump[0].endswith("i_DumpDeviceInformation") and len(gl.dump) == 3
    a = gamelog.analyse(gl, PINS, devs(), vkb.half_labels(devs()), {2: "half A", 3: "half B"})
    rep = gamelog.report_text("PTU", gl, a, PINS, devs(), vkb.half_labels(devs()), {2: "half A", 3: "half B"})
    assert "Device 3: joystick VKB" in rep and "Connected joystick1" in rep and "PTU" in rep


def test_missing_log_and_empty_log(tmp_path):
    gl = gamelog.read(tmp_path / "Game.log")
    assert gl.error and gamelog.analyse(gl, PINS, [], {}, {})["status"] == "unknown"
    gl, a = check("nothing about controllers here\n")
    assert a["status"] == "unknown" and "Copy report" in a["message"]


def test_log_files_lists_backups_newest_first(tmp_path):
    (tmp_path / "Game.log").write_text("x")
    bk = tmp_path / "logbackups"
    bk.mkdir()
    import os
    for i, n in enumerate(["a.log", "b.log"]):
        (bk / n).write_text("x")
        os.utime(bk / n, (1000 + i, 1000 + i))
    assert [p.name for p in gamelog.log_files(tmp_path)] == ["Game.log", "b.log", "a.log"]


# real lines from Nathan's PTU 5.0.0 Game.log (2026-12-06), spacing kept
REAL_PTU_5 = """<2026-12-06T22:30:03.643Z> Log started on Sun Dec  6 22:30:03 2026
<2026-12-06T22:30:03.643Z> FileVersion: 5.0.203.55743
<2026-12-06T22:30:08.311Z> - Connected joystick0:  VKBsim Gladiator NXT R    {0200231D-0000-0000-0000-504944564944}
<2026-12-06T22:30:08.416Z> - Connected joystick1:  VKBsim Gladiator NXT L THQ   {0211231D-0000-0000-0000-504944564944}
<2026-12-06T22:30:08.525Z> - Connected joystick2:  VKBsim Gladiator NXT L THQ   {0211231D-0000-0000-0000-504944564944}
"""


def test_real_ptu_5_log_lines():
    gl, a = check(REAL_PTU_5)
    assert [(r["slot"], r["name"]) for r in a["rows"]] == [(1, NR), (2, NL), (3, NL)]
    assert gl.joysticks[1].product_guid == L and gl.joysticks[1].time.startswith("2026-12-06T22:30:08")
    assert a["status"] == "ok" and "pin rule" not in a["how"]     # numbers and pin rule agree
    # names also come out without the known-name list
    gl2 = gamelog.parse(REAL_PTU_5)
    assert [d.name for d in gl2.joysticks] == [NR, NL, NL]
