import json
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from scpm import cryxml, defaults, gametext
from scpm.descriptions import HelpDB
from scpm.game import GameChannel
from scpm.profile import Profile

FX = Path(__file__).parent / "fixtures"

INI = ("﻿ui_CIPitch=Pitch\n"
       "ui_CIPitchDesc=Rotates the nose up and down\n"
       "ui_CIStrafeForward,P=Strafe Forward\n"
       "ui_CGSpaceFlightMovement=Flight - Movement\n"
       "ui_CINew=Brand New Thing\n"
       "ui_CINewDesc=Line one\\nLine two\n"
       "unrelated_key=ignored\n").encode("utf-8")


def test_parse_ini():
    t = gametext.parse_ini(INI)
    assert t["ui_cipitch"] == "Pitch"
    assert t["ui_cistrafeforward"] == "Strafe Forward"
    assert t["ui_cinewdesc"] == "Line one\nLine two"


def test_parse_defaults_keeps_text_keys():
    acts = defaults.parse_defaults((FX / "defaultProfile_new.xml").read_bytes())
    e = acts["spaceship_movement/v_pitch"]
    assert e["label"] == "@ui_CIPitch" and e["map_label"] == "@ui_CGSpaceFlightMovement"
    assert "ui_cipitchdesc" in gametext.wanted_keys(acts)


def test_game_text_from_p4k_and_lookup(tmp_path):
    live = tmp_path / "LIVE"
    live.mkdir()
    with zipfile.ZipFile(live / "Data.p4k", "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("Data\\Libs\\Config\\defaultProfile.xml",
                   cryxml.from_element(ET.parse(FX / "defaultProfile_new.xml").getroot()))
        z.writestr("Data\\Localization\\english\\global.ini", INI)
    ch = GameChannel(live)
    snap = defaults.save_snapshot(tmp_path / "Defaults", ch, "b1", defaults.extract_default_profile(ch))
    text = gametext.refresh(tmp_path / "Defaults", ch, snap)
    assert "unrelated_key" not in text
    build, loaded = gametext.load(tmp_path / "Defaults", ch)
    assert build == "b1" and loaded == text

    h = HelpDB.load()
    h.set_game(snap, loaded)
    # game label + description
    assert h.action_title("spaceship_movement", "v_new_feature") == "Brand New Thing"
    assert h.action_summary("spaceship_movement", "v_new_feature") == "Line one\nLine two"
    # curated summary wins, game text moves to "Game says"
    e = h.action("spaceship_movement", "v_pitch", {"js1": "y"})
    assert e.title == "Pitch" and "Nose up and down" in e.summary
    facts = dict(e.facts)
    assert facts["Game says"] == "Rotates the nose up and down"
    assert "Joystick y" in facts["Game default"] and facts["Your profile"] == "js1 y"
    assert facts["Game ID"] == "spaceship_movement / v_pitch"
    assert h.map_title("spaceship_movement") == "Ship: flight"           # curated title
    assert "nose up" in h.search_text("spaceship_movement", "v_pitch")


def test_fallbacks_and_user_notes(tmp_path):
    h = HelpDB.load()
    assert h.action_title("spaceship_movement", "v_ifcs_toggle_esp_mode") == "IFCS toggle ESP mode"
    assert h.action("x_map", "v_unknown_thing").has_more          # always has the game ID at least
    assert h.topic("app.install_dir").details
    assert h.topic("tuning.deadzone").summary
    notes = tmp_path / "descriptions.json"
    notes.write_text(json.dumps({"actions": {"v_pitch": {"summary": "My pitch note"}}}), encoding="utf-8")
    h2 = HelpDB.load(notes)
    e = h2.action("spaceship_movement", "v_pitch")
    assert e.summary == "My pitch note" and "deadzone" in e.details   # curated details kept


def test_every_topic_has_a_summary():
    d = json.loads((Path(__file__).parents[1] / "scpm" / "data" / "descriptions.json").read_text("utf-8"))
    for sec in ("actions", "maps", "topics"):
        for k, v in d[sec].items():
            assert v.get("summary"), f"{sec}.{k} has no summary"


def test_profile_tuning(tmp_path):
    f = tmp_path / "actionmaps.xml"
    f.write_text("""<ActionMaps><ActionProfiles profileName="default">
 <deviceoptions name=" VKBsim Gladiator NXT R    {0200231D-0000-0000-0000-504944564944}">
  <option input="x" deadzone="0.05" saturation="0.9"/>
 </deviceoptions>
 <options type="joystick" instance="1" Product="VKBsim Gladiator NXT R {0200231D-0000-0000-0000-504944564944}">
  <flight_move_pitch invert="1"/>
  <flight_move_roll><nonlinearity_curve><point in="0.5" out="0.25"/></nonlinearity_curve></flight_move_roll>
 </options>
</ActionProfiles></ActionMaps>""", encoding="utf-8")
    rows = Profile(f).tuning()
    assert {"device": "VKBsim Gladiator NXT R", "target": "axis x", "setting": "deadzone", "value": "0.05"} in rows
    assert {"device": "VKBsim Gladiator NXT R (js1)", "target": "flight_move_pitch", "setting": "invert", "value": "1"} in rows
    assert any(r["setting"] == "nonlinearity_curve" and r["value"] == "0.5->0.25" for r in rows)
    assert Profile(FX / "actionmaps.xml").tuning() == []
