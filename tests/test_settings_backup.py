"""Graphics/game settings and custom characters in backups, and the safe restore."""
import json
import shutil
from pathlib import Path

import pytest

from scpm import backup, gamesettings, webapi
from scpm.config import Settings
from scpm.game import GameChannel

FX = Path(__file__).parent / "fixtures"

OLD = """<Attributes Version="12">
 <Attr name="SysSpec" value="4"/>
 <Attr name="FOV" value="95"/>
 <Attr name="Gamma" value="1.2"/>
 <Attr name="VSync" value="0"/>
 <Attr name="OldThing" value="7"/>
 <Attr name="HudColour" value="3"/>
</Attributes>
"""
NEW_DEFAULTS = """<?xml version="1.0" encoding="utf-8"?>
<Attributes Version="13">
 <Attr name="SysSpec" value="3"/>
 <Attr name="FOV" value="85.0"/>
 <Attr name="Gamma" value="1.2"/>
 <Attr name="VSync" value="1"/>
 <Attr name="HudColour" value="Amber"/>
 <Attr name="NewThing" value="1"/>
</Attributes>
"""


def _attrs(p):
    return gamesettings.read_attributes(p)


@pytest.fixture
def game(tmp_path):
    live = tmp_path / "StarCitizen" / "LIVE"
    c0 = live / "user" / "client" / "0"
    (c0 / "controls" / "mappings").mkdir(parents=True)
    (c0 / "Profiles" / "default").mkdir(parents=True)
    (c0 / "CustomCharacters").mkdir()
    shutil.copy(FX / "layout_test_exported.xml", c0 / "controls" / "mappings")
    shutil.copy(FX / "actionmaps.xml", c0 / "Profiles" / "default")
    (c0 / "Profiles" / "default" / "attributes.xml").write_text(OLD)
    (c0 / "CustomCharacters" / "Alex.chf").write_bytes(b"\x01\x02alex")
    (c0 / "CustomCharacters" / "Kara.chf").write_bytes(b"\x01\x02kara")
    (live / "build_manifest.id").write_text(json.dumps({"Data": {"Branch": "sc-alpha-4.4.0",
                                                                 "RequestedP4ChangeNum": "111"}}))
    s = Settings(install_dir=str(tmp_path / "StarCitizen"), data_dir=str(tmp_path / "Docs"))
    return s, GameChannel(live)


def _wipe_and_patch(ch, write_defaults=True):
    shutil.rmtree(ch.root / "user")
    (ch.root / "build_manifest.id").write_text(json.dumps({"Data": {"Branch": "sc-alpha-4.5.0",
                                                                    "RequestedP4ChangeNum": "222"}}))
    if write_defaults:                      # the game was started once: it wrote the new defaults
        ch.profile_dir.mkdir(parents=True)
        ch.attributes.write_text(NEW_DEFAULTS)


def test_backup_includes_settings_and_characters(game):
    s, ch = game
    bs = backup.create_backup(s.backups_dir, ch)
    assert "profile/attributes.xml" in bs.files
    assert {"characters/Alex.chf", "characters/Kara.chf"} <= set(bs.files)
    assert backup.summary(bs.files) == "2 controls files, graphics/game settings, 2 characters"
    (ch.characters_dir / "New.chf").write_bytes(b"new")
    assert backup.needs_backup(s.backups_dir, ch)     # a new character triggers the start-up backup


def test_compare_flags_patch_problems(game, tmp_path):
    cur = tmp_path / "now.xml"
    cur.write_text(NEW_DEFAULTS)
    rows = {r.name: r for r in gamesettings.compare(game[1].attributes, cur)}
    assert rows["SysSpec"].status == "changed" and rows["SysSpec"].recommended
    assert rows["FOV"].status == "changed"            # 95 where 85.0 is expected: fine
    assert rows["Gamma"].status == "same"
    assert rows["OldThing"].status == "removed" and not rows["OldThing"].recommended
    assert rows["HudColour"].status == "mismatch" and not rows["HudColour"].recommended
    assert rows["NewThing"].status == "new"


def test_restore_merges_settings_into_new_defaults(game):
    s, ch = game
    bs = backup.create_backup(s.backups_dir, ch)
    _wipe_and_patch(ch)
    pv = backup.restore_preview(ch, bs)
    assert not pv["same_build"] and pv["settings"]["current_exists"]
    names = [r["name"] for r in pv["settings"]["rows"] if r["recommended"]]
    assert sorted(names) == ["FOV", "SysSpec", "VSync"]
    res = backup.restore_selected(s.backups_dir, ch, bs, controls=True, settings=names,
                                  characters=["characters/Kara.chf"])
    assert res["settings"] == 3 and res["characters"] == 1 and res["controls"] == 2
    a = _attrs(ch.attributes)
    assert a == {"SysSpec": "4", "FOV": "95", "Gamma": "1.2", "VSync": "0", "HudColour": "Amber",
                 "NewThing": "1"}                       # no OldThing, the patch's values kept
    assert ch.attributes.read_text().startswith("<?xml")
    assert (ch.characters_dir / "Kara.chf").read_bytes() == b"\x01\x02kara"
    assert not (ch.characters_dir / "Alex.chf").exists()
    # the game's own file was copied aside before it was changed
    autos = [b for b in backup.list_backups(s.backups_dir, ch, include_auto=True) if b.manifest["kind"] == "auto"]
    assert any(_attrs(b.path / "profile/attributes.xml") == _attrs_text(NEW_DEFAULTS, b.path)
               for b in autos if (b.path / "profile/attributes.xml").exists())


def _attrs_text(text, tmp):
    p = tmp / "_cmp.xml"
    p.write_text(text)
    return _attrs(p)


def test_settings_restore_needs_the_games_file(game):
    s, ch = game
    bs = backup.create_backup(s.backups_dir, ch)
    _wipe_and_patch(ch, write_defaults=False)
    pv = backup.restore_preview(ch, bs)
    assert pv["settings"]["current_exists"] is False
    with pytest.raises(FileNotFoundError):
        backup.restore_selected(s.backups_dir, ch, bs, settings=["SysSpec"])
    # the plain restore still brings controls and characters back, and leaves settings alone
    got = backup.restore_backup(s.backups_dir, ch, bs)
    assert ch.actionmaps.exists() and not ch.attributes.exists()
    assert (ch.characters_dir / "Alex.chf").exists() and len(got) == 4


def test_character_status(game):
    s, ch = game
    bs = backup.create_backup(s.backups_dir, ch)
    (ch.characters_dir / "Alex.chf").write_bytes(b"edited")
    (ch.characters_dir / "Kara.chf").unlink()
    st = {c["name"]: (c["status"], c["recommended"]) for c in backup.restore_preview(ch, bs)["characters"]}
    assert st == {"Alex": ("different", False), "Kara": ("missing", True)}


def test_webapi_restore_with_choice(game, monkeypatch, tmp_path):
    s, ch = game
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"install_dir": s.install_dir, "data_dir": s.data_dir,
                                    "patch_check_on_start": False}))
    monkeypatch.setenv("SCPM_SETTINGS", str(settings))
    monkeypatch.setattr(webapi, "is_game_running", lambda: False)
    monkeypatch.setattr("scpm.game.is_game_running", lambda: False)
    monkeypatch.setattr("scpm.devices.enumerate_devices", lambda: [])
    a = webapi.Api(threaded=False)
    a.init()
    item = a.backups()["items"][0]
    assert "2 characters" in item["summary"]
    _wipe_and_patch(ch)
    pv = a.restore_preview(item["path"])
    assert "error" not in pv and pv["settings"]["current_exists"]
    r = a.restore(item["path"], {"controls": False, "settings": ["SysSpec"], "characters": []})
    assert r["message"].startswith("Restored 1 graphics/game setting")
    assert _attrs(ch.attributes)["SysSpec"] == "4" and _attrs(ch.attributes)["VSync"] == "1"
    assert not ch.actionmaps.exists()
