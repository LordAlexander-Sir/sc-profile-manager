"""Community text packs (scpm/mods.py), with GitHub faked."""
import hashlib
import io
import json
import zipfile

import pytest

from scpm import mods
from scpm.game import GameChannel

INI = "data/Localization/english/global.ini"


def make_zip(text: str, cfg: str = "g_language = english", extra: dict | None = None, top: str = "") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(top + "USER.cfg", cfg)
        z.writestr(top + "readme.md", "# Pack\n### for **Star Citizen [Build: sc-alpha-4.10.3_live_13165946]**\n")
        z.writestr(top + "Data/Localization/english/global.ini", "﻿" + text)
        for k, v in (extra or {}).items():
            z.writestr(k, v)
    return buf.getvalue()


class FakeGitHub:
    def __init__(self):
        self.releases = {}      # (repo, tag) -> (release id, zip bytes, updated)
        self.calls = []

    def put(self, repo, tag, rid, data, name="StarStrings-LIVE.zip", updated="2026-12-01T00:00:00Z"):
        self.releases[(repo, tag)] = (rid, data, updated, name)

    def __call__(self, url, accept="", limit=0):
        self.calls.append(url)
        if url.startswith("https://dl/"):
            rid = int(url.rsplit("/", 1)[1])
            return next(d for r, d, _, _ in self.releases.values() if r == rid)
        path = url.replace(mods.API, "")
        repo = "/".join(path.split("/")[2:4])
        tag = path.rsplit("/", 1)[1] if "/tags/" in path else ""
        if (repo, tag) not in self.releases:
            raise mods.ModError("GitHub has no such release (404).")
        rid, data, updated, name = self.releases[(repo, tag)]
        return json.dumps({"id": rid, "tag_name": tag or "v1", "name": f"SC LIVE Build (release-2026-12-0{rid % 10}-abc{rid})",
                           "published_at": updated, "html_url": "https://github.com/x",
                           "assets": [{"name": "other.txt", "browser_download_url": "https://dl/0"},
                                      {"name": name, "size": len(data), "updated_at": updated,
                                       "browser_download_url": f"https://dl/{rid}",
                                       "digest": "sha256:" + hashlib.sha256(data).hexdigest()}]}).encode()


@pytest.fixture
def gh(monkeypatch):
    f = FakeGitHub()
    monkeypatch.setattr(mods, "HTTP_GET", f)
    monkeypatch.setattr("scpm.game.is_game_running", lambda: False)
    return f


@pytest.fixture
def live(tmp_path):
    root = tmp_path / "StarCitizen" / "LIVE"
    (root / "user" / "client" / "0").mkdir(parents=True)
    (root / "build_manifest.id").write_text(json.dumps({"Data": {"Branch": "sc-alpha-4.10.3",
                                                                 "RequestedP4ChangeNum": "13165946"}}))
    return GameChannel(root)


def test_cfg_merge_keeps_other_lines():
    txt = "r_DisplayInfo = 2\n; comment\nG_LANGUAGE = german\n"
    assert mods.cfg_get(txt, "g_language") == "german"
    new = mods.cfg_set(txt, "g_language", "english")
    assert new == "r_DisplayInfo = 2\n; comment\ng_language = english\n"
    assert mods.cfg_set(new, "g_language", None) == "r_DisplayInfo = 2\n; comment\n"
    assert mods.cfg_set("", "g_language", "english") == "g_language = english\n"


def test_read_zip_takes_only_localization_and_language_lines():
    data = make_zip("a=b", cfg="g_language = english\nsys_maxfps = 30",
                    extra={"../evil.ini": "x", "Data/Scripts/x.lua": "x", "Data/Localization/../../x": "y"})
    p = mods.read_zip(data)
    assert list(p.files) == [INI]
    assert p.cfg == {"g_language": "english"} and p.skipped_cfg == ["sys_maxfps = 30"]
    assert p.made_for == "sc-alpha-4.10.3_live_13165946"
    assert list(mods.read_zip(make_zip("a=b", top="Pack-main/")).files) == [INI]   # wrapped in a folder
    with pytest.raises(mods.ModError):
        mods.read_zip(b"not a zip")


def test_build_match():
    assert mods.build_matches("sc-alpha-4.10.3_live_13165946", {"change": "13165946"}) is True
    assert mods.build_matches("sc-alpha-4.10.3_live_13165946", {"change": "13200000"}) is False
    assert mods.build_matches("", {"change": "1"}) is None


def test_install_update_remove(tmp_path, gh, live):
    mgr = mods.ModManager(tmp_path / "Docs")
    spec = mgr.spec("starstrings")
    assert spec.tag_for("LIVE") == "latest" and spec.tag_for("EPTU") == "latest-ptu"
    assert spec.asset_for("PTU") == "StarStrings-PTU.zip"
    # someone else's global.ini and user.cfg are there already
    old = live.root / "data" / "Localization" / "english" / "global.ini"
    old.parent.mkdir(parents=True)
    old.write_text("mine=1")
    (live.root / "user.cfg").write_text("r_DisplayInfo = 2\n")

    gh.put("MrKraken/StarStrings", "latest", 101, make_zip("k=v1"))
    rel = mgr.latest(spec, "LIVE")
    assert rel.asset_name == "StarStrings-LIVE.zip" and rel.label == "2026-12-01 (abc101)"
    res = mgr.install(live, spec, rel)
    assert res["files"] == [INI] and res["cfg"] == {"g_language": "english"}
    assert old.read_text(encoding="utf-8-sig") == "k=v1"
    assert (live.root / "user.cfg").read_text() == "r_DisplayInfo = 2\ng_language = english\n"
    st = mgr.status(live, spec)
    assert st["state"] == "ok"
    assert mods.build_matches(mgr.installed(live, "starstrings")["made_for"], mods.game_build(live)) is True

    # a rebuilt release under the same tag is an update
    gh.put("MrKraken/StarStrings", "latest", 102, make_zip("k=v2"), updated="2026-12-05T00:00:00Z")
    new = mgr.latest(spec, "LIVE", force=True)
    assert new.key != mgr.installed(live, "starstrings")["key"]
    mgr.install(live, spec, new)
    assert old.read_text(encoding="utf-8-sig") == "k=v2"

    # the game's file check removes it: status says so, reinstall from the cache needs no download
    old.unlink()
    assert mgr.status(live, spec)["state"] == "missing"
    n = len(gh.calls)
    mgr.install(live, spec, None)
    assert len(gh.calls) == n and old.read_text(encoding="utf-8-sig") == "k=v2"

    # remove with restore puts back what was there before and undoes the cfg line
    res = mgr.remove(live, spec, restore=True)
    assert res["restored"] == [INI]
    assert old.read_text() == "mine=1"
    assert (live.root / "user.cfg").read_text() == "r_DisplayInfo = 2\n"
    assert mgr.installed(live, "starstrings") is None


def test_remove_cleans_empty_folders_and_keeps_existing_language(tmp_path, gh, live):
    mgr = mods.ModManager(tmp_path / "Docs")
    spec = mgr.spec("starstrings")
    (live.root / "user.cfg").write_text("g_language = english\n")
    gh.put("MrKraken/StarStrings", "latest", 7, make_zip("k=v"))
    mgr.install(live, spec, mgr.latest(spec, "LIVE"))
    mgr.remove(live, spec)
    assert not (live.root / "data" / "Localization").exists()
    assert (live.root / "user.cfg").read_text() == "g_language = english\n"   # it was there before


def test_bad_checksum_refused(tmp_path, gh, live, monkeypatch):
    mgr = mods.ModManager(tmp_path / "Docs")
    spec = mgr.spec("starstrings")
    gh.put("MrKraken/StarStrings", "latest", 9, make_zip("k=v"))
    rel = mgr.latest(spec, "LIVE")
    rel.digest = "sha256:" + "0" * 64
    with pytest.raises(mods.ModError, match="checksum"):
        mgr.install(live, spec, rel)
    assert not (live.root / "data").exists()


def test_install_refused_while_game_runs(tmp_path, gh, live, monkeypatch):
    from scpm.game import GameRunningError
    monkeypatch.setattr("scpm.game.is_game_running", lambda: True)
    mgr = mods.ModManager(tmp_path / "Docs")
    with pytest.raises(GameRunningError):
        mgr.install(live, mgr.spec("starstrings"), None)


def test_user_added_pack(tmp_path, gh, live):
    assert mods.parse_repo("https://github.com/Someone/SCText/") == "Someone/SCText"
    with pytest.raises(mods.ModError):
        mods.parse_repo("not a repo url")
    mgr = mods.ModManager(tmp_path / "Docs")
    gh.put("Someone/SCText", "", 55, make_zip("x=y"), name="pack.zip")
    spec = mgr.add_user_mod("Someone/SCText", mods.fetch_release("Someone/SCText"))
    assert spec.user and spec.tag_for("LIVE") == ""
    mgr.install(live, spec, mgr.latest(spec, "LIVE"))
    assert mgr.installed(live, spec.id)
    # installing StarStrings over it takes over the same file
    gh.put("MrKraken/StarStrings", "latest", 56, make_zip("k=v"))
    ss = mgr.spec("starstrings")
    res = mgr.install(live, ss, mgr.latest(ss, "LIVE"))
    assert res["replaced_others"] == [spec.id] and mgr.installed(live, spec.id) is None
    mgr.remove(live, ss)
    assert not (live.root / "data" / "Localization").exists()       # nothing of the user's was there first


def test_remove_does_not_bring_back_an_old_pack(tmp_path, gh, live):
    """Nathan's PTU: an outdated StarStrings was there by hand. Install, then Remove,
    must leave the game's own text, not the stale file."""
    mgr = mods.ModManager(tmp_path / "Docs")
    spec = mgr.spec("starstrings")
    stale = live.root / "Data" / "Localization" / "english" / "global.ini"
    stale.parent.mkdir(parents=True)
    stale.write_text("old_pack=1")
    (live.root / "user.cfg").write_text("g_language = english\n")
    gh.put("MrKraken/StarStrings", "latest-ptu", 11, make_zip("k=v"), name="StarStrings-PTU.zip")
    ptu = GameChannel(live.root)          # same folder; channel name does not matter here
    mgr.install(ptu, spec, mgr.latest(spec, "PTU"))
    assert stale.read_text(encoding="utf-8-sig") == "k=v"     # written into the existing "Data" folder
    assert mgr.leftovers(ptu) == []
    res = mgr.remove(ptu, spec)
    assert res["restored"] == [] and res["set_aside"] == [INI]
    assert not stale.exists() and not (live.root / "Data" / "Localization").exists()
    saved = next((tmp_path / "Docs" / "Mods" / "_replaced").rglob("global.ini"))
    assert saved.read_text() == "old_pack=1"


def test_leftovers_found_and_cleared(tmp_path, gh, live, monkeypatch):
    mgr = mods.ModManager(tmp_path / "Docs")
    assert mgr.leftovers(live) == []
    stale = live.root / "data" / "Localization" / "english" / "global.ini"
    stale.parent.mkdir(parents=True)
    stale.write_text("old_pack=1")
    left = mgr.leftovers(live)
    assert [x["path"] for x in left] == [INI]
    from scpm.game import GameRunningError
    monkeypatch.setattr("scpm.game.is_game_running", lambda: True)
    with pytest.raises(GameRunningError):
        mgr.clear_leftovers(live)
    monkeypatch.setattr("scpm.game.is_game_running", lambda: False)
    assert mgr.clear_leftovers(live) == [INI]
    assert not (live.root / "data" / "Localization").exists() and (live.root / "data").exists()
    assert next((tmp_path / "Docs" / "Mods" / "_replaced").rglob("global.ini")).read_text() == "old_pack=1"
    # files a pack installed are not leftovers
    gh.put("MrKraken/StarStrings", "latest", 12, make_zip("k=v"))
    spec = mgr.spec("starstrings")
    mgr.install(live, spec, mgr.latest(spec, "LIVE"))
    assert mgr.leftovers(live) == []
