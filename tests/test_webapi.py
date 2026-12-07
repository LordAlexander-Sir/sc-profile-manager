"""The Python side of the web interface (scpm/webapi.py) and its page files."""
import json
import re
import shutil
from pathlib import Path

import pytest

from scpm import devices, live, webapi
from scpm.devices import Device
from scpm.profile import Profile
from scpm.webgui import web_dir

FX = Path(__file__).parent / "fixtures"
R = "{0200231D-0000-0000-0000-504944564944}"
L = "{0211231D-0000-0000-0000-504944564944}"


def fake_devices():
    return [Device(1, "VKBsim Gladiator NXT R", "{R}", R, 8, 128, 1),
            Device(2, "VKBsim Gladiator NXT L THQ", "{LA}", L, 8, 128, 1),
            Device(3, "VKBsim Gladiator NXT L THQ", "{LB}", L, 1, 128, 4)]


@pytest.fixture
def api(tmp_path, monkeypatch):
    live_dir = tmp_path / "StarCitizen" / "LIVE"
    mp = live_dir / "user" / "client" / "0" / "controls" / "mappings"
    pd = live_dir / "user" / "client" / "0" / "Profiles" / "default"
    mp.mkdir(parents=True)
    pd.mkdir(parents=True)
    shutil.copy(FX / "layout_test_exported.xml", mp)
    shutil.copy(FX / "actionmaps.xml", pd)
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"install_dir": str(tmp_path / "StarCitizen"),
                                    "data_dir": str(tmp_path / "Docs"), "patch_check_on_start": False}))
    monkeypatch.setenv("SCPM_SETTINGS", str(settings))
    monkeypatch.setattr(devices, "enumerate_devices", fake_devices)
    monkeypatch.setattr(webapi.Api, "READER", live.FakeReader)
    monkeypatch.setattr(webapi, "is_game_running", lambda: False)
    monkeypatch.setattr("scpm.game.is_game_running", lambda: False)
    a = webapi.Api(threaded=False)
    a.init()
    return a


def test_init_lists_channel_profiles_and_backs_up(api):
    st = api._app_state()
    assert st["channel"] == "LIVE"
    assert st["profiles"][0].startswith("actionmaps.xml")
    assert "layout_test_exported.xml" in st["profiles"]
    assert len(api.backups()["items"]) == 1          # start-up backup


def test_bindings_edit_and_save(api):
    api.load_profile("layout_test_exported.xml")
    b = api.bindings()
    assert b["columns"] == ["kb1", "mo1", "js1", "js2", "js3", "gp1"]
    row = next(r for r in b["rows"] if r["id"] == "spaceship_movement/v_pitch")
    assert row["cells"] == {"js1": "y"} and row["inputs"] == ["js1_y"]
    assert api.bindings(only_input="js1_y")["rows"] == [row]
    info = api.edit_info(row["key"])
    assert {r["dev"] for r in info["rows"]} >= {"kb1", "js1", "js2", "js3"}
    assert api.set_binding(row["key"], {"js1": "y", "js2": "button30"}) == {"changed": True, "dirty": True}
    assert next(r for r in api.bindings()["rows"] if r["key"] == row["key"])["changed"]
    assert "Saved layout_test_exported.xml" in api.save_profile()["message"]
    saved = Profile(api._ch.mappings_dir / "layout_test_exported.xml").bindings()
    assert saved[("spaceship_movement", "v_pitch")].inputs == {"js1": "y", "js2": "button30"}


def test_bindings_sections_and_device_filter(api):
    api.load_profile("layout_test_exported.xml")
    b = api.bindings()
    cats = {c["name"]: c["count"] for c in b["categories"]}
    assert cats["Flight"] >= 1 and sum(cats.values()) == len(b["rows"])
    flight = api.bindings(category="Flight")
    assert flight["rows"] and {r["category"] for r in flight["rows"]} == {"Flight"}
    assert {c["name"]: c["count"] for c in flight["categories"]} == cats   # counts ignore the section
    js2 = api.bindings(device="js2")["rows"]
    assert js2 and all(any(i.startswith("js2_") for i in r["inputs"]) for r in js2)
    assert len(js2) < len(b["rows"])


def test_fallback_categories():
    from scpm.descriptions import fallback_category
    assert fallback_category("spaceship_movement") == "Flight"
    assert fallback_category("spaceship_targeting_advanced") == "Weapons & combat"
    assert fallback_category("spaceship_mining") == "Mining & salvage"
    assert fallback_category("vehicle_driver") == "Ground vehicles"
    assert fallback_category("zero_gravity_eva") == "EVA"
    assert fallback_category("spaceship_something_new") == "Ship systems"
    assert fallback_category("weird_map") == "Other"


def test_sections_ignore_the_games_coarse_ones():
    from scpm.descriptions import HelpDB
    from scpm.defaults import Snapshot
    h = HelpDB()
    acts = {"spaceship_movement/v_pitch": {"category": "@cat_flight", "map_label": "@m1"},
            "spaceship_weapons/v_fire": {"category": "@cat_flight", "map_label": "@m2"},
            "odd_map/a": {"category": "@cat_onfoot", "map_label": "@m3"},
            "odder_map/b": {"category": "@cat_new", "map_label": "@m4"}}
    h.set_game(Snapshot("1", "now", acts), {"cat_flight": "FLIGHT", "cat_onfoot": "ON FOOT", "cat_new": "Brand new"})
    assert h.category("spaceship_movement") == "Flight"
    assert h.category("spaceship_weapons") == "Weapons & combat"
    assert h.category("odd_map") == "On foot"          # game's ON FOOT, the app's name
    assert h.category("odder_map") == "Other"


def test_reloads_when_the_file_changes_on_disk(api):
    import os
    api.load_profile("layout_test_exported.xml")
    assert api.status()["file_reloaded"] == ""
    path = api._prof.path
    st = path.stat()
    os.utime(path, (st.st_atime, st.st_mtime + 10))
    assert api.status()["file_reloaded"] == "layout_test_exported.xml"
    assert api.status()["file_reloaded"] == ""
    key = api.bindings()["rows"][0]["key"]
    api.set_binding(key, {"js1": "button9"})
    os.utime(path, (st.st_atime, st.st_mtime + 20))
    s = api.status()
    assert s["file_changed"] and not s["file_reloaded"] and api._prof.dirty
    assert api.status()["file_changed"] == ""                     # warned once


def test_errors_come_back_as_messages(api):
    assert "error" in api.restore("nope")
    assert "error" in api.set_binding("a\x1fb", {"zz9": "x"})


def test_live_and_controller_test_show_game_actions(api):
    api.load_profile("layout_test_exported.xml")
    st = api._live.reader.states
    api._live.step()                                 # rest positions
    st["{R}"].buttons = {1}
    st["{R}"].axes[1] = 60000                          # js1 y pushed
    r = api.live(0)
    assert r["ok"] and "js1_button1" in r["active"] and "js1_y" in r["active"]
    assert r["last"] == "js1_button1"
    t = api.test_state("{R}")
    assert t["device"]["slot"] == "js1"
    y = next(a for a in t["axes"] if a["name"] == "y")
    assert y["active"] and y["value"] > 0.8
    assert y["actions"]                                # bound to pitch in the fixture
    assert 1 in t["pressed"]
    nothing = next(a for a in t["axes"] if a["name"] == "slider2")
    assert nothing["actions"] == []
    assert api.live(r["seq"])["new"] == []             # events are only reported once


def test_devices_roles_and_slots(api):
    d = api.devices()
    assert [x["slot"] for x in d["items"]] == [1, 2, 3]
    assert {x["half"] for x in d["items"]} == {"", "half A", "half B"}
    d = api.assign_role("{R}", "Right stick")
    assert next(x for x in d["items"] if x["guid"] == "{R}")["role"] == "Right stick"
    assert "error" in api.assign_role("{nope}", "x")
    api.load_profile("layout_test_exported.xml")
    assert api.save_slot_roles({"1": "Right stick"})["message"]
    assert api.slot_roles()["slots"][0]["role"] == "Right stick"


def test_settings_roundtrip(api, tmp_path):
    s = api.get_settings()
    assert {p["key"] for p in s["paths"]} == {"install_dir", "data_dir", "unp4k_path", "vkbdevcfg_path"}
    r = api.save_settings({"keep_auto_backups": "7", "vkb_stick_read": True})
    assert r["message"] == "Settings saved."
    assert api._settings.keep_auto_backups == 7 and api._settings.vkb_stick_read


def test_vkb_library_and_report(api, tmp_path):
    f = tmp_path / "x.txt"
    f.write_text("report")
    r = api.vkb_import([str(f)], "VKBsim Gladiator NXT R", "test")
    assert "Imported 1" in r["message"]
    lib = api.vkb_library()
    assert lib["items"][0]["device"] == "VKBsim Gladiator NXT R"
    assert "VKB device report" in api.vkb_report()["text"]
    assert "error" in api.vkb_read_plan([])            # stick reading is off by default
    api.vkb_remove(lib["items"][0]["path"])
    assert api.vkb_library()["items"] == []


def test_dialogs_need_the_window(api):
    assert api.browse("folder") == {"error": "File dialogs need the app window."}


def test_page_files_and_calls_exist():
    root = web_dir()
    html = (root / "index.html").read_text(encoding="utf-8")
    js = (root / "app.js").read_text(encoding="utf-8")
    assert 'src="app.js"' in html and 'href="app.css"' in html
    called = set(re.findall(r"\bapi\.(\w+)\(", js)) | set(re.findall(r'\bcall\("(\w+)"', js))
    missing = sorted(c for c in called if not callable(getattr(webapi.Api, c, None)) or c.startswith("_"))
    assert not missing, missing
    # every id the script looks up is in the page
    ids = set(re.findall(r'\$\("#([\w-]+)', js))
    page_ids = set(re.findall(r'id="([\w-]+)"', html))
    made_by_js = {"edit-btn", "detect-btn", "detect-msg", "set-keep", "role-list", "slot-role-list", "show-all-inline",
                  "rs-controls", "rs-rec", "rs-none", "cp-fix", "cp-scan", "glog-copy-cmd", "glog-swap", "mods-clear"}
    assert not (ids - page_ids - made_by_js), ids - page_ids - made_by_js


def test_stale_bindings_are_listed_and_fixed(api):
    from scpm import defaults
    from scpm.defaults import Snapshot, suggest_replacement
    acts = defaults.parse_defaults((FX / "defaultProfile_new.xml").read_bytes())
    assert suggest_replacement("spaceship_flight/v_pitch", acts) == ("spaceship_movement/v_pitch", "moved to another group")
    assert suggest_replacement("spaceship_movement/v_ifcs_toggle_cruise_ctrl", acts)[0] == \
        "spaceship_movement/v_ifcs_toggle_cruise_control"
    assert suggest_replacement("spaceship_weapons/zzz", acts) == (None, "")
    api._snapshot = Snapshot("2", "now", acts)
    api.load_profile("layout_test_exported.xml")
    items = api.stale()["items"]
    assert [i["key"] for i in items] == ["spaceship_weapons/v_old_action"]
    assert items[0]["inputs"] == "js2 button7" and items[0]["suggest"] == ""
    profs = api.stale()["profiles"]
    assert profs[0]["active"] and profs[0]["file"] == "actionmaps.xml"          # in-use file first
    assert next(p for p in profs if p["file"] == "layout_test_exported.xml") == \
        {"label": "layout_test_exported.xml", "file": "layout_test_exported.xml", "count": 1, "active": False, "open": True}
    api._report = defaults.PatchReport("1", "2", renamed={"spaceship_weapons/v_old_action": "spaceship_weapons/v_renamed_action"})
    assert api.stale()["items"][0]["suggest"] == "spaceship_weapons/v_renamed_action"
    r = api.fix_stale({"spaceship_weapons/v_old_action": "spaceship_weapons/v_renamed_action"}, [])
    assert "Moved 1" in r["message"] and r["dirty"]
    assert api.stale()["items"] == []
    b = api._prof.bindings()
    assert b[("spaceship_weapons", "v_renamed_action")].inputs == {"js2": "button7"}
    assert ("spaceship_weapons", "v_old_action") not in b


def test_swap_sticks_moves_bindings_not_devices(api):
    api.load_profile("layout_test_exported.xml")
    before = api._prof.bindings()
    prods = {d["instance"]: d["product"] for d in api._prof.devices() if d["type"] == "joystick"}
    pv = api.swap_preview(1, 2)
    assert pv["lists"]["js1"] and pv["lists"]["js2"]
    assert "Swapped" in api.swap_sticks(1, 2)["message"]
    after = Profile(api._ch.mappings_dir / "layout_test_exported.xml")
    swap = {"js1": "js2", "js2": "js1"}
    for k, b in before.items():
        assert after.bindings()[k].inputs == {swap.get(d, d): v for d, v in b.inputs.items()}
    assert {d["instance"]: d["product"] for d in after.devices() if d["type"] == "joystick"} == prods
    assert len(api.backups(True)["items"]) >= 2                    # safety copy made first


def test_search_finds_unbound_actions(api):
    from scpm import defaults
    from scpm.defaults import Snapshot
    api._snapshot = Snapshot("2", "now", defaults.parse_defaults((FX / "defaultProfile_new.xml").read_bytes()))
    api.load_profile("layout_test_exported.xml")
    assert not any(r["id"].endswith("v_new_feature") for r in api.bindings()["rows"])
    assert any(r["id"].endswith("v_new_feature") for r in api.bindings(query="new feature")["rows"])


def test_game_defaults_show_in_grey_for_untouched_actions(api):
    from scpm import defaults
    from scpm.defaults import Snapshot
    api._snapshot = Snapshot("2", "now", defaults.parse_defaults((FX / "defaultProfile_new.xml").read_bytes()))
    api.load_profile("layout_test_exported.xml")
    r = api.bindings(show_unbound=True)
    assert r["have_defaults"]
    new = next(x for x in r["rows"] if x["id"].endswith("v_new_feature"))
    assert not new["custom"] and new["cells"] == {} and new["defaults"]
    fire = next(x for x in r["rows"] if x["id"] == "spaceship_weapons/v_attack1_group1")
    assert "mo1" in fire["defaults"]                       # mouse1 is the game default, not overridden


def test_bindings_tree_layouts(api):
    api.load_profile("layout_test_exported.xml")
    for layout in ("grouped", "game"):
        b = api.bindings(layout=layout)
        assert b["layout"] == layout and b["tree"]
        walk = lambda st: st["rows"] + [i for x in st["subs"] for i in walk(x)]  # noqa: E731
        idx = [i for sec in b["tree"] for g in sec["groups"] for st in g["settings"] for i in walk(st)]
        assert sorted(idx) == list(range(len(b["rows"])))       # every row placed once
        assert all("kind" in r for r in b["rows"])
    assert api.bindings()["tree"] is None                         # old callers get the plain rows


def test_mods_page(api, monkeypatch):
    from scpm import mods
    from test_mods import FakeGitHub, make_zip
    gh = FakeGitHub()
    monkeypatch.setattr(mods, "HTTP_GET", gh)
    gh.put("MrKraken/StarStrings", "latest", 3, make_zip("k=v"))
    r = api.mods_list()
    ss = next(m for m in r["items"] if m["id"] == "starstrings")
    assert r["channel"] == "LIVE" and ss["state"] == "not_installed" and ss["latest"] is None
    assert api.mods_startup() == {"notes": []}            # nothing installed: no network call
    assert gh.calls == []
    ss = next(m for m in api.mods_list(True)["items"] if m["id"] == "starstrings")
    assert ss["latest"]["label"] == "2026-12-03 (abc3)" and not ss["update"]
    msg = api.mods_install("starstrings")["message"]
    assert msg.startswith("Installed StarStrings") and "g_language = english" in msg
    gh.put("MrKraken/StarStrings", "latest", 4, make_zip("k=v2"), updated="2026-12-06T00:00:00Z")
    notes = api.mods_startup()["notes"]
    assert notes and "newer StarStrings" in notes[0]
    assert "Removed StarStrings" in api.mods_remove("starstrings")["message"]
    ini = api._ch.root / "data" / "Localization" / "english" / "global.ini"
    ini.parent.mkdir(parents=True)
    ini.write_text("old=1")
    assert [x["path"] for x in api.mods_list()["leftovers"]] == ["data/Localization/english/global.ini"]
    assert "Took 1 old text file" in api.mods_clear_leftovers()["message"] and not ini.exists()
    assert "error" in api.mods_forget("starstrings")
    assert "error" in api.open_url("https://evil.example/")


def test_gamelog_check_reads_channel_log(api):
    root = api._ch.root
    (root / "Game.log").write_text(
        "Connected joystick0: VKBsim Gladiator NXT R {0200231D-0000-0000-0000-504944564944}\n"
        "Connected joystick1: VKBsim Gladiator NXT L THQ {0211231D-0000-0000-0000-504944564944}\n"
        "Connected joystick2: VKBsim Gladiator NXT L THQ {0211231D-0000-0000-0000-504944564944}\n")
    files = api.gamelog_files()
    assert files["items"][0]["name"] == "Game.log"
    r = api.gamelog_check("")
    assert "error" not in r, r
    assert r["lines"] == 3 and "Joystick lines in the log (3)" in r["report"]
