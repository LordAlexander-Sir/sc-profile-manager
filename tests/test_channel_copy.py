"""Copy controls, characters and settings from one channel into another (LIVE -> PTU)."""
import json
import os
import shutil
import time
from pathlib import Path

import pytest

from scpm import backup, channelcopy, defaults, gamesettings, webapi
from scpm.config import Settings
from scpm.game import GameChannel
from scpm.profile import Profile

FX = Path(__file__).parent / "fixtures"

LIVE_DEFAULTS = b"""<profile><actionmap name="spaceship_movement">
 <action name="v_pitch" joystick="y"/><action name="v_old_boost" keyboard="lshift"/><action name="v_gone" keyboard="x"/>
</actionmap></profile>"""
PTU_DEFAULTS = b"""<profile><actionmap name="spaceship_movement">
 <action name="v_pitch" joystick="y"/><action name="v_old_boost_v2" keyboard="lshift"/><action name="v_new" keyboard="n"/>
</actionmap></profile>"""
LIVE_MAP = """<ActionMaps>
 <ActionProfiles version="1" optionsVersion="2" rebindVersion="2" profileName="default">
  <options type="joystick" instance="1" Product=" VKBsim Gladiator NXT R    {0200231D-0000-0000-0000-504944564944}"/>
  <actionmap name="spaceship_movement">
   <action name="v_pitch"><rebind input="js1_y"/></action>
   <action name="v_old_boost"><rebind input="js1_button5"/></action>
   <action name="v_gone"><rebind input="js1_button9"/></action>
  </actionmap>
 </ActionProfiles>
</ActionMaps>
"""
ATTR_LIVE = '<Attributes Version="13">\n <Attr name="SysSpec" value="4"/>\n <Attr name="FOV" value="95"/>\n <Attr name="Old" value="1"/>\n</Attributes>\n'
ATTR_PTU = '<Attributes Version="14">\n <Attr name="SysSpec" value="3"/>\n <Attr name="FOV" value="85"/>\n <Attr name="New" value="2"/>\n</Attributes>\n'


def _channel(root: Path, name: str, version: str, change: str) -> GameChannel:
    ch = root / name
    c0 = ch / "user" / "client" / "0"
    (c0 / "Profiles" / "default").mkdir(parents=True)
    (c0 / "controls" / "mappings").mkdir(parents=True)
    (ch / "build_manifest.id").write_text(json.dumps({"Data": {"Branch": f"sc-alpha-{version}",
                                                               "RequestedP4ChangeNum": change}}))
    return GameChannel(ch)


@pytest.fixture
def two(tmp_path):
    root = tmp_path / "StarCitizen"
    live = _channel(root, "LIVE", "4.4.0", "100")
    ptu = _channel(root, "PTU", "4.5.0", "200")
    live.actionmaps.write_text(LIVE_MAP)
    (live.mappings_dir / "layout_LordAlexVKB_exported.xml").write_text(LIVE_MAP)
    live.attributes.write_text(ATTR_LIVE)
    (live.client_dir / "CustomCharacters").mkdir()
    (live.characters_dir / "Alex.chf").write_bytes(b"alex")
    # PTU: an old install (bindings from long ago), just updated in the launcher
    shutil.copy(FX / "actionmaps.xml", ptu.actionmaps)
    old = time.time() - 400 * 86400
    os.utime(ptu.actionmaps, (old, old))
    ptu.attributes.write_text(ATTR_PTU)
    s = Settings(install_dir=str(root), data_dir=str(tmp_path / "Docs"))
    return s, live, ptu


def _snap(s, live, ptu):
    defaults.save_snapshot(s.defaults_dir, live, live.build_id(), LIVE_DEFAULTS)
    defaults.save_snapshot(s.defaults_dir, ptu, ptu.build_id(), PTU_DEFAULTS)


def test_preview_shows_both_sides(two):
    s, live, ptu = two
    pv = channelcopy.preview(s.defaults_dir, live, ptu)
    assert pv["source"]["version"] == "4.4.0" and pv["target"]["version"] == "4.5.0"
    assert pv["source"]["change"] == "100" and not pv["same_build"]
    ctl = {c["name"]: c for c in pv["controls"]}
    assert ctl["actionmaps.xml"]["status"] == "different" and ctl["actionmaps.xml"]["recommended"]
    assert ctl["layout_LordAlexVKB_exported.xml"]["status"] == "missing"
    assert pv["characters"][0]["status"] == "missing"
    assert not pv["check"]["ready"]              # PTU's actions not read yet
    rows = {r["name"]: r for r in pv["settings"]["rows"]}
    assert rows["Old"]["status"] == "removed" and not rows["Old"]["recommended"]


def test_newer_target_is_not_ticked(two):
    s, live, ptu = two
    ptu.actionmaps.write_text(LIVE_MAP.replace("js1_button5", "js1_button6"))   # set up by hand in PTU, just now
    old = time.time() - 86400
    os.utime(live.actionmaps, (old, old))
    c = channelcopy.preview(s.defaults_dir, live, ptu)["controls"][0]
    assert c["target_newer"] and not c["recommended"]


def test_check_against_target_build(two):
    s, live, ptu = two
    _snap(s, live, ptu)
    ck = channelcopy.preview(s.defaults_dir, live, ptu)["check"]
    assert ck["ready"] and ck["current"]
    miss = {m["key"]: m for m in ck["missing"]}
    assert set(miss) == {"spaceship_movement/v_old_boost", "spaceship_movement/v_gone"}
    assert miss["spaceship_movement/v_old_boost"]["suggest"] == "spaceship_movement/v_old_boost_v2"
    assert not miss["spaceship_movement/v_gone"]["suggest"]


def test_copy_backs_up_target_fixes_renames_and_merges_settings(two):
    s, live, ptu = two
    _snap(s, live, ptu)
    before = ptu.actionmaps.read_bytes()
    res = channelcopy.copy_selected(s.backups_dir, s.defaults_dir, live, ptu,
                                    controls=["profile/actionmaps.xml", "mappings/layout_LordAlexVKB_exported.xml"],
                                    settings=["SysSpec", "FOV"], characters=["characters/Alex.chf"])
    assert res["controls"] == 2 and res["characters"] == 1 and res["settings"] == 2
    assert res["moved"] == 2 and res["left"] == 2          # boost moved in both files; v_gone stays
    b = Profile(ptu.actionmaps).bindings()
    assert ("spaceship_movement", "v_old_boost_v2") in b and ("spaceship_movement", "v_old_boost") not in b
    assert ("spaceship_movement", "v_gone") in b
    assert live.actionmaps.read_text() == LIVE_MAP        # the source is never touched
    a = gamesettings.read_attributes(ptu.attributes)
    assert a == {"SysSpec": "4", "FOV": "95", "New": "2"}  # merged into PTU's own file, no "Old"
    assert (ptu.characters_dir / "Alex.chf").read_bytes() == b"alex"
    autos = backup.list_backups(s.backups_dir, ptu, include_auto=True)
    assert autos and autos[0].label == "before_copy_from_LIVE"
    assert (autos[0].path / "profile/actionmaps.xml").read_bytes() == before
    assert (autos[0].path / "profile/attributes.xml").read_text() == ATTR_PTU


def test_copy_without_fix_keeps_bindings_as_they_are(two):
    s, live, ptu = two
    _snap(s, live, ptu)
    channelcopy.copy_selected(s.backups_dir, s.defaults_dir, live, ptu, controls=["profile/actionmaps.xml"],
                              fix_renamed=False)
    assert ptu.actionmaps.read_text() == LIVE_MAP


def test_settings_need_targets_own_file(two):
    s, live, ptu = two
    ptu.attributes.unlink()
    with pytest.raises(FileNotFoundError):
        channelcopy.copy_selected(s.backups_dir, s.defaults_dir, live, ptu, settings=["SysSpec"])


def test_copy_refused_while_game_runs(two, monkeypatch):
    s, live, ptu = two
    monkeypatch.setattr("scpm.game.is_game_running", lambda: True)
    with pytest.raises(Exception, match="running"):
        channelcopy.copy_selected(s.backups_dir, s.defaults_dir, live, ptu, controls=["profile/actionmaps.xml"])


def test_api_copy_from_other_channel(two, monkeypatch):
    s, live, ptu = two
    s.channel = "PTU"
    monkeypatch.setattr(webapi.Settings, "load", classmethod(lambda cls: s))
    monkeypatch.setattr(webapi.devices, "enumerate_devices", lambda: [])
    webapi.Api.READER = webapi.live.FakeReader
    api = webapi.Api(threaded=False)
    src = api.copy_sources()
    assert src["target"]["name"] == "PTU" and [x["name"] for x in src["sources"]] == ["LIVE"]
    assert "error" in api.copy_preview("PTU")              # can't copy a channel onto itself
    pv = api.copy_preview("LIVE")
    assert pv["target"]["name"] == "PTU"
    r = api.copy_from("LIVE", {"controls": ["profile/actionmaps.xml"], "settings": [], "characters": []})
    assert "Copied 1 controls file from LIVE to PTU" in r["message"]
    assert ptu.actionmaps.read_text() == LIVE_MAP


def test_newer_but_near_default_target_is_ticked(two):
    """The game rewrites actionmaps.xml whenever it closes, so a PTU launched once has a
    newer file with hardly any bindings: that one should still be replaced."""
    s, live, ptu = two
    os.utime(ptu.actionmaps, None)
    old = time.time() - 86400
    os.utime(live.actionmaps, (old, old))
    c = channelcopy.preview(s.defaults_dir, live, ptu)["controls"][0]
    assert c["src_bound"] == 3 and c["dst_bound"] == 1
    assert c["target_sparse"] and not c["target_newer"] and c["recommended"]
