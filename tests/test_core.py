import json
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from scpm import backup, cryxml, defaults, devices, ops
from scpm.config import Settings
from scpm.game import GameChannel
from scpm.profile import Profile

FX = Path(__file__).parent / "fixtures"


@pytest.fixture
def game(tmp_path):
    live = tmp_path / "StarCitizen" / "LIVE"
    mp = live / "user" / "client" / "0" / "controls" / "mappings"
    pd = live / "user" / "client" / "0" / "Profiles" / "default"
    mp.mkdir(parents=True)
    pd.mkdir(parents=True)
    shutil.copy(FX / "layout_test_exported.xml", mp)
    shutil.copy(FX / "actionmaps.xml", pd)
    (live / "build_manifest.id").write_text(json.dumps({"Data": {"Branch": "sc-alpha-4.4.0",
                                                                 "RequestedP4ChangeNum": "111"}}))
    s = Settings(install_dir=str(tmp_path / "StarCitizen"), data_dir=str(tmp_path / "Docs"))
    return s, GameChannel(live)


def test_parse_export():
    p = Profile(FX / "layout_test_exported.xml")
    assert p.kind == "export"
    b = p.bindings()
    assert b[("spaceship_movement", "v_pitch")].inputs == {"js1": "y"}
    cc = b[("spaceship_movement", "v_ifcs_toggle_cruise_control")].inputs
    assert cc == {"js3": "button4", "kb1": ""}
    assert p.joystick_slots() == [1, 2, 3]
    names = [d["name"] for d in p.devices() if d["type"] == "joystick"]
    assert names == ["VKBsim Gladiator NXT R", "VKBsim Gladiator NXT L THQ", "VKBsim Gladiator NXT L THQ"]


def test_parse_actionmaps():
    p = Profile(FX / "actionmaps.xml")
    assert p.kind == "actionmaps"
    assert p.bindings()[("spaceship_movement", "v_pitch")].inputs == {"js1": "y"}


def test_edit_roundtrip(tmp_path):
    f = tmp_path / "x.xml"
    shutil.copy(FX / "layout_test_exported.xml", f)
    p = Profile(f)
    p.set_binding("spaceship_movement", "v_pitch", "js1", "rotx")
    p.set_binding("spaceship_movement", "v_ifcs_toggle_cruise_control", "js3", "button9")
    p.set_binding("spaceship_movement", "v_ifcs_toggle_cruise_control", "kb1", None)
    p.set_binding("new_map", "v_new", "kb1", "lalt+f")
    p.set_binding("spaceship_weapons", "v_old_action", "js2", None)  # action becomes empty -> removed
    p.save()
    q = Profile(f)
    b = q.bindings()
    assert b[("spaceship_movement", "v_pitch")].inputs == {"js1": "rotx"}
    assert b[("spaceship_movement", "v_ifcs_toggle_cruise_control")].inputs == {"js3": "button9"}
    assert b[("new_map", "v_new")].inputs == {"kb1": "lalt+f"}
    assert ("spaceship_weapons", "v_old_action") not in b
    # activationMode kept when the input changed
    rb = [r for r in q.root.iter("rebind") if r.get("input") == "js3_button9"][0]
    assert rb.get("activationMode") == "press"
    # unbind writes the "device + space" marker
    q.set_binding("spaceship_movement", "v_pitch", "kb1", "")
    assert any(r.get("input") == "kb1_ " for r in q.root.iter("rebind"))


def test_remap_swap():
    p = Profile(FX / "layout_test_exported.xml")
    n = p.remap_joysticks({2: 3, 3: 2})
    b = p.bindings()
    assert n == 3
    assert b[("spaceship_movement", "v_strafe_forward")].inputs == {"js3": "y"}
    assert b[("spaceship_movement", "v_ifcs_toggle_cruise_control")].inputs["js2"] == "button4"
    insts = [int(o.get("instance")) for o in p.root.findall("options") if o.get("type") == "joystick"]
    assert insts == [1, 2, 3]


def test_compute_remap_identical_names():
    roles = {"1": "Right stick", "2": "Left stick", "3": "THQ"}
    current = {"Right stick": 2, "Left stick": 1, "THQ": 3}
    m, probs = devices.compute_remap(roles, current, [1, 2, 3])
    assert m == {1: 2, 2: 1} and not probs
    # untagged slot pushed out of the way
    m, probs = devices.compute_remap({"1": "Right stick"}, {"Right stick": 2}, [1, 2])
    assert m == {1: 2, 2: 1}
    m, probs = devices.compute_remap(roles, {"Right stick": 1}, [1, 2, 3])
    assert probs


def test_role_store_fingerprint(tmp_path):
    rs = devices.RoleStore.load(tmp_path / "r.json")
    lstick = devices.Device(2, "VKBsim Gladiator NXT L THQ", "{A}", "{0211231D-0000-0000-0000-504944564944}", 6, 64, 1)
    thq = devices.Device(3, "VKBsim Gladiator NXT L THQ", "{B}", "{0211231D-0000-0000-0000-504944564944}", 3, 32, 0)
    rs.assign("Left stick", lstick)
    rs.assign("THQ", thq)
    rs.save()
    rs = devices.RoleStore.load(tmp_path / "r.json")
    # instance GUIDs changed (e.g. new USB port) and order swapped: counts still decide
    l2 = devices.Device(3, lstick.name, "{C}", lstick.product_guid, 6, 64, 1)
    t2 = devices.Device(2, thq.name, "{D}", thq.product_guid, 3, 32, 0)
    assert rs.current_slots([t2, l2]) == {"THQ": 2, "Left stick": 3}
    assert len(devices.ambiguous_groups([t2, l2])) == 1


def test_backup_restore_after_wipe(game):
    s, ch = game
    assert backup.needs_backup(s.backups_dir, ch)
    bs = backup.create_backup(s.backups_dir, ch, "my setup")
    assert set(bs.files) == {"mappings/layout_test_exported.xml", "profile/actionmaps.xml"}
    assert not backup.needs_backup(s.backups_dir, ch)
    shutil.rmtree(ch.root / "user")          # USER folder wiped
    got = backup.restore_backup(s.backups_dir, ch, backup.list_backups(s.backups_dir, ch)[0])
    assert len(got) == 2 and ch.actionmaps.exists()
    assert Profile(ch.actionmaps).bindings()[("spaceship_movement", "v_pitch")].inputs == {"js1": "y"}


def test_write_profile_makes_safety_copy(game):
    s, ch = game
    p = Profile(ch.exported_profiles()[0])
    p.set_binding("spaceship_movement", "v_pitch", "js1", "x")
    ops.write_profile(s, ch, p)
    autos = backup.list_backups(s.backups_dir, ch, include_auto=True)
    assert any(b.manifest.get("kind") == "auto" for b in autos)
    saved = [b for b in autos if b.manifest.get("kind") == "auto"][0]
    old = Profile(saved.path / "mappings" / "layout_test_exported.xml")
    assert old.bindings()[("spaceship_movement", "v_pitch")].inputs == {"js1": "y"}


def test_cryxml_roundtrip():
    el = ET.parse(FX / "defaultProfile_new.xml").getroot()
    data = cryxml.from_element(el)
    back = cryxml.to_element(data)
    assert ET.tostring(back) == ET.tostring(el).replace(b"\n", b"").replace(b" <", b"<") or \
        [a.get("name") for a in back.iter("action")] == [a.get("name") for a in el.iter("action")]
    assert defaults.parse_defaults(data) == defaults.parse_defaults((FX / "defaultProfile_new.xml").read_bytes())


def test_p4k_direct_read(tmp_path):
    import zipfile
    p4k = tmp_path / "Data.p4k"
    raw = cryxml.from_element(ET.parse(FX / "defaultProfile_old.xml").getroot())
    with zipfile.ZipFile(p4k, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("Data\\Libs\\Config\\other.xml", b"x" * 100)
        z.writestr("Data\\Libs\\Config\\defaultProfile.xml", raw)
    assert defaults.read_p4k_entry(p4k) == raw


def test_patch_check_flow(game):
    s, ch = game
    rep, snap = ops.patch_check(s, ch, raw=(FX / "defaultProfile_old.xml").read_bytes())
    assert rep is None and len(snap.actions) == 5
    (ch.root / "build_manifest.id").write_text(json.dumps({"Data": {"Branch": "sc-alpha-4.5.0",
                                                                    "RequestedP4ChangeNum": "222"}}))
    rep, snap = ops.patch_check(s, ch, raw=(FX / "defaultProfile_new.xml").read_bytes())
    assert rep.added == ["spaceship_movement/v_new_feature"]
    assert rep.renamed == {"spaceship_weapons/v_old_action": "spaceship_weapons/v_renamed_action"}
    assert rep.removed == []
    assert rep.changed == {"spaceship_movement/v_ifcs_toggle_cruise_control": {"kb": ("c", "lalt+c")}}
    assert rep.broken == {"layout_test_exported.xml": ["spaceship_weapons/v_old_action"]}
    assert "renamed to spaceship_weapons/v_renamed_action" in rep.to_text()
    p = Profile(ch.exported_profiles()[0])
    assert defaults.apply_renames(p, rep.renamed) == 1
    assert p.bindings()[("spaceship_weapons", "v_renamed_action")].inputs == {"js2": "button7"}


def test_cli_show_and_set(game, monkeypatch, capsys):
    s, ch = game
    monkeypatch.setenv("SCPM_SETTINGS", str(Path(s.data_dir) / "settings.json"))
    s.save()
    from scpm.cli import main
    assert main(["set", "layout_test_exported", "spaceship_movement", "v_pitch", "js1", "rotx"]) == 0
    assert main(["show", "layout_test_exported", "--filter", "v_pitch"]) == 0
    out = capsys.readouterr().out
    assert "js1=rotx" in out
