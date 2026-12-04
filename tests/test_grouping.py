"""Folding the game's actions into groups and settings (scpm/grouping.py)."""
from scpm import grouping


def test_stem_folds_versions_of_one_setting():
    for label in ("Acceleration Limiter - Increase (hold)", "Acceleration Limiter - Step Up (tap)",
                  "Acceleration Limiter (rel)", "Acceleration Limiter (abs)"):
        assert grouping.stem(label) == ("Acceleration Limiter", "")
    assert grouping.stem("Strafe up (abs.)") == ("Strafe", "ud")
    assert grouping.stem("Strafe left / right (abs.)") == ("Strafe", "lr")
    assert grouping.stem("Enable decoupled mode")[0] == "decoupled mode"
    assert grouping.stem("Set Master Mode to SCM")[0] == "Master Mode"
    assert grouping.stem("IFCS - Stability - Toggle")[0] == "IFCS - Stability"


def test_kind_tells_axes_from_buttons():
    k = grouping.kind
    assert k("v_pitch", "Pitch", {"js": "y"}, {"group": "flight_move_pitch"}) == "stk"
    assert k("v_pitch_up", "Pitch up", {"kb": "down"}, {"press": True}) == "hold"
    assert k("v_accel_range_abs", "Acceleration Limiter (abs)", {}, {"group": "x"}) == "sld"
    assert k("v_accel_range_rel", "Acceleration Limiter (rel)", {}, {"group": "x"}) == "rel"
    assert k("v_pitch_mouse", "Pitch", {}, {}) == "mouse"
    assert k("v_accel_range_increment", "Acceleration Limiter - Step Up (tap)", {}, {"press": True}) == "tap"
    assert k("v_vtol_on", "Enable VTOL", {}, {"mode": "press"}) == "on"
    assert k("v_vtol_toggle", "Toggle VTOL", {}, {"mode": "press"}) == "tog"
    assert k("v_master_mode_cycle_long", "Cycle Master Mode (Long Press)", {}, {"mode": "delayed_press"}) == "long"
    assert k("v_space_brake", "Spacebrake", {"kb": "x"}, {"mode": "press"}) == "press"


def _rows(titles, cat="Flight", group="Ship: flight"):
    return [{"id": f"spaceship_movement/a{i}", "category": cat, "group": group, "action": t}
            for i, t in enumerate(titles)]


def test_fold_makes_settings_and_sub_menus():
    titles = ["Pitch up", "Pitch down", "Pitch", "Boost", "Throttle - Increase", "Throttle - Decrease",
              "Throttle - Forward / Back", "Throttle - Trim - Set (Long Press)", "Throttle - Trim - Release (Short Press)",
              "Throttle - Cruise Mode - Toggle", "Throttle - Cruise Mode - Enable"]
    tree = grouping.build(_rows(titles), "game")
    sets = {s["name"]: s for s in tree[0]["groups"][0]["settings"]}
    assert set(sets) == {"Pitch", "Boost", "Throttle"}
    assert len(sets["Pitch"]["rows"]) == 3 and sets["Boost"]["rows"] == [3]
    th = sets["Throttle"]
    assert len(th["rows"]) == 3 and [s["name"] for s in th["subs"]] == ["Trim", "Cruise Mode"]


def test_grouped_layout_uses_the_app_groups_and_keeps_the_rest():
    rows = _rows(["Pitch", "Boost", "Something new"])
    groups = {"sections": [{"name": "Flight", "groups": [
        {"name": "Speed", "info": "How fast.", "items": [{"name": "Boost", "keys": ["spaceship_movement/a1"]}]},
        {"name": "Turning", "info": "", "items": [{"name": "Pitch", "keys": ["spaceship_movement/a0", "x/missing"]}]}]}]}
    tree = grouping.build(rows, "grouped", groups)
    g = tree[0]["groups"]
    assert [x["name"] for x in g] == ["Speed", "Turning", "Ship: flight"]
    assert g[0]["info"] == "How fast." and g[0]["settings"][0]["rows"] == [1]
    assert g[2]["game"] and g[2]["settings"][0]["name"] == "Something new"


def test_shipped_groups_file_loads():
    data = grouping.load_groups()
    names = [s["name"] for s in data["sections"]]
    assert "Flight" in names and "On foot" in names
    flight = next(s for s in data["sections"] if s["name"] == "Flight")
    assert [g["name"] for g in flight["groups"]][:3] == ["Turning", "Moving", "Speed"]
