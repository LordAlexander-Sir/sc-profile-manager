"""Everything the web interface can ask the Python side to do.

The window (scpm/webgui.py) hands an Api object to pywebview, which makes each
public method callable from JavaScript as `pywebview.api.<name>(...)`. Every
method takes and returns plain JSON-friendly values. The same object also
backs the small development server (scpm/webdev.py) used for screenshots and
tests, so nothing here depends on pywebview.

Live joystick input runs on its own thread (DirectInput is opened and polled
from that one thread); the page asks for the latest state with live().
"""
from __future__ import annotations

import functools
import os
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

from . import __version__, backup, channelcopy, defaults, devices, gamelog, gametext, grouping, hidinfo, live, mods, ops, vjoy, vkb, vkbread
from .config import APP_NAME, Settings
from .descriptions import HelpDB, HelpEntry, category_order
from .game import GameRunningError, find_channels, is_game_running
from .profile import Profile

ROLE_SUGGESTIONS = ["Right stick", "Left stick", "THQ", "Pedals", "Throttle", "Other"]
AXIS_LABELS = {"x": "X", "y": "Y", "z": "Z", "rotx": "RX", "roty": "RY", "rotz": "RZ",
               "slider1": "Slider 1", "slider2": "Slider 2"}
SEP = "\x1f"

NOTES_TEMPLATE = """{
  "_about": "Your own help text. Same layout as the app's built-in descriptions (scpm/data/descriptions.json). Anything here wins. Copy the _example block into actions to use it.",
  "_example": {
    "v_ifcs_toggle_vector_decoupling": {
      "summary": "Decoupled mode. I keep it on the left stick hat press.",
      "details": "Write anything you want to remember here."
    }
  },
  "actions": {},
  "topics": {}
}
"""


class UserError(Exception):
    """A problem to show the user as a plain message (no exception type)."""


def entry(e: HelpEntry | None) -> dict | None:
    if e is None:
        return None
    return {"title": e.title, "summary": e.summary, "details": e.details,
            "facts": [list(f) for f in e.facts]}


def exposed(fn):
    """Run under the api lock; turn exceptions into {'error': ...} for the page."""
    @functools.wraps(fn)
    def wrapper(self, *a, **kw):
        with self._lock:
            try:
                return fn(self, *a, **kw)
            except GameRunningError as e:
                return {"error": str(e), "kind": "game_running"}
            except (UserError, mods.ModError, vjoy.VJoyError) as e:
                return {"error": str(e)}
            except Exception as e:  # noqa: BLE001
                return {"error": f"{type(e).__name__}: {e}"}
    return wrapper


def exposed_unlocked(fn):
    """Like exposed, but without holding the api lock: for calls that wait on
    the network, so the page's status and live-input polling keep running."""
    @functools.wraps(fn)
    def wrapper(self, *a, **kw):
        try:
            return fn(self, *a, **kw)
        except GameRunningError as e:
            return {"error": str(e), "kind": "game_running"}
        except (UserError, mods.ModError, vjoy.VJoyError) as e:
            return {"error": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"error": f"{type(e).__name__}: {e}"}
    return wrapper


class LiveLoop:
    """Owns the DirectInput reader on one thread and keeps the latest state."""

    def __init__(self, reader, interval: float = 0.03):
        self.reader = reader
        self.interval = interval
        self._lock = threading.Lock()
        self._want: tuple[list, dict] | None = None
        self.devs: list = []
        self.slots: dict[str, int] = {}
        self.tracker = live.Tracker()
        self.states: dict = {}
        self.active: set[str] = set()
        self.events: deque = deque(maxlen=200)     # (seq, input)
        self.seq = 0
        self.ok = False
        self.error = ""
        self.hwnd: int | None = None
        self._stop = False
        self._thread: threading.Thread | None = None

    def start(self):
        if not self._thread:
            self._thread = threading.Thread(target=self._run, name="live-input", daemon=True)
            self._thread.start()

    def stop(self):
        self._stop = True

    def open(self, devs: list, slots: dict[str, int]):
        with self._lock:
            self._want = (list(devs), dict(slots))
        if not self._thread:            # tests and the dev server step by hand
            self.step()

    def step(self):
        with self._lock:
            want, self._want = self._want, None
        if want is not None:
            devs, slots = want
            self.reader.hwnd = self.hwnd
            self.reader.open(devs)
            with self._lock:
                self.devs, self.slots = devs, slots
                self.tracker = live.Tracker()
                self.error = self.reader.error
                self.ok = bool(devs) and not self.reader.error
        if not self.ok:
            return
        try:
            states = self.reader.poll()
            active, new = self.tracker.update(states, self.slots)
        except Exception as e:  # noqa: BLE001
            with self._lock:
                self.ok, self.error = False, f"Live input stopped: {e}"
            return
        with self._lock:
            self.states, self.active = states, active
            for inp in new:
                self.seq += 1
                self.events.append((self.seq, inp))

    def _run(self):
        while not self._stop:
            try:
                self.step()
            except Exception as e:  # noqa: BLE001
                self.ok, self.error = False, f"Live input stopped: {e}"
            time.sleep(self.interval)
        try:
            self.reader.close()
        except Exception:
            pass

    def snapshot(self, since: int):
        with self._lock:
            return (self.ok, self.error, set(self.active), [i for s, i in self.events if s > since],
                    self.seq, dict(self.states))


class Api:
    READER = None    # tests swap in live.FakeReader

    def __init__(self, threaded: bool = True):
        self._lock = threading.RLock()
        self._window = None
        self._settings = Settings.load()
        self._help = HelpDB.load(self._settings.data / "descriptions.json")
        self._ch = ops.channel(self._settings)
        self._prof: Profile | None = None
        self._prof_label = ""
        self._changed: set[tuple[str, str]] = set()
        self._snapshot = None
        self._attrs: tuple[str, dict] = ("", {})
        self._groups = grouping.load_groups()
        self._report = None
        self._text_tried: set[str] = set()
        self._devs: list = []
        self._hids: list = []
        self._live = LiveLoop((self.READER or live.Reader)())
        if threaded:
            self._live.start()

    # ------------------------------------------------------------ helpers
    def _set_window(self, window):
        self._window = window

    def _dialog(self, kind: str, **kw):
        if not self._window:
            raise UserError("File dialogs need the app window.")
        import webview
        types = {"open": webview.FileDialog.OPEN, "folder": webview.FileDialog.FOLDER,
                 "save": webview.FileDialog.SAVE}
        res = self._window.create_file_dialog(types[kind], **kw)
        if not res:
            return None
        return res if isinstance(res, str) else (list(res) if kw.get("allow_multiple") else res[0])

    def _open_path(self, p: Path):
        if sys.platform == "win32":
            os.startfile(p)  # noqa: S606
        else:
            subprocess.Popen(["xdg-open", str(p)])

    def _profile_path(self, label: str) -> Path:
        if label.startswith("actionmaps.xml"):
            return self._ch.actionmaps
        return self._ch.mappings_dir / label

    def _need_profile(self) -> Profile:
        if not self._prof:
            raise UserError("Pick a profile first.")
        return self._prof

    def _input_index(self) -> dict[str, list[tuple[str, str]]]:
        idx: dict[str, list[tuple[str, str]]] = {}
        if self._prof:
            for key, b in self._prof.bindings().items():
                for dev, val in b.inputs.items():
                    if val:
                        idx.setdefault(f"{dev}_{val}", []).append(key)
        return idx

    def _slots(self) -> dict[str, int]:
        return self._live.slots

    def _restart_live(self):
        src = None
        if self._ch.actionmaps.exists():
            try:
                src = Profile(self._ch.actionmaps)      # written by the game: its real slot order
            except Exception:
                src = None
        src = src or self._prof
        slots = live.assign_slots(src.devices() if src else [], self._devs)
        self._live.slots = slots
        self._live.open(self._devs, slots)

    def _load_game_text(self, status: str = ""):
        build, text = gametext.load(self._settings.defaults_dir, self._ch)
        snap = self._snapshot
        if not snap:
            status = status or "Run the patch check once to load the game's own names and descriptions."
        elif text and build == snap.build:
            status = status or f"{len(text)} names and descriptions from the game (build {build})."
        self._help.set_game(snap, text if snap else {}, status)
        if snap and build != snap.build and snap.build not in self._text_tried:
            self._text_tried.add(snap.build)
            self._help.game_text_status = "Reading the game's names and descriptions from Data.p4k..."
            threading.Thread(target=self._fetch_game_text, args=(snap,), daemon=True).start()

    def _fetch_game_text(self, snap):
        try:
            gametext.refresh(self._settings.defaults_dir, self._ch, snap, self._settings.unp4k_path)
            err = ""
        except Exception as e:  # noqa: BLE001
            err = f"Could not read the game's descriptions: {e}"
        with self._lock:
            self._load_game_text(err)

    def _reload_all(self):
        self._snapshot = defaults.latest_snapshot(self._settings.defaults_dir, self._ch)
        self._load_game_text()
        labels = self._profile_labels()
        if self._prof_label not in labels:
            self._prof_label = labels[0] if labels else ""
        self._load_profile(self._prof_label)

    def _profile_labels(self) -> list[str]:
        out = []
        if self._ch.actionmaps.exists():
            out.append("actionmaps.xml  (active in game)")
        out += [p.name for p in self._ch.exported_profiles()]
        return out

    def _mtime(self) -> float:
        try:
            return self._prof.path.stat().st_mtime if self._prof else 0.0
        except OSError:
            return 0.0

    def _load_profile(self, label: str):
        self._prof, self._prof_label, self._changed = None, label, set()
        self._prof_mtime, self._warned_mtime = 0.0, 0.0
        if label:
            try:
                self._prof = Profile(self._profile_path(label))
                self._prof_mtime = self._mtime()
            except Exception as e:  # noqa: BLE001
                raise UserError(f"Could not read {label}: {e}") from e

    def _action_attrs(self) -> dict[str, dict]:
        """Axis/button details from the saved defaultProfile.xml of the current snapshot."""
        snap = self._snapshot
        if not snap:
            return {}
        if self._attrs[0] != snap.build:
            p = defaults.snap_dir(self._settings.defaults_dir, self._ch) / f"{snap.build}_defaultProfile.xml"
            self._attrs = (snap.build, grouping.load_attrs(p))
        return self._attrs[1]

    def _setting_info(self, rows: list[dict], st: dict):
        """Fill in each setting's "info": the app's own summary, else the game's description."""
        h = self._help
        for s in st["subs"]:
            self._setting_info(rows, s)
        info = ""
        for i in st["rows"]:
            amap, act = rows[i]["id"].split("/", 1)
            cur = h._cur_action(amap, act).get("summary")
            if cur:
                info = cur
                break
        if not info:
            info = next((rows[i]["desc"] for i in st["rows"] if rows[i].get("desc")), "")
        st["info"] = info

    def _tree(self, rows: list[dict], layout: str) -> list[dict]:
        tree = grouping.build(rows, layout, self._groups, category_order)
        for sec in tree:
            for g in sec["groups"]:
                if g.get("game") and not g["info"]:
                    first = next((st["rows"][0] for st in g["settings"] if st["rows"]), None)
                    amap = rows[first]["id"].split("/")[0] if first is not None else ""
                    cur = self._help.maps_cur.get(amap, {}).get("summary", "")
                    g["info"] = cur or "Everything in the game's \"" + g["name"] + "\" list."
                for st in g["settings"]:
                    self._setting_info(rows, st)
        return tree

    def _device_names(self) -> dict[str, str]:
        if not self._prof:
            return {}
        return {f"js{d['instance']}": d["name"] for d in self._prof.devices()
                if d["type"] == "joystick" and d["name"]}

    def _dev_by_guid(self, guid: str):
        return next((d for d in self._devs if d.instance_guid == guid), None)

    @property
    def _mods(self) -> mods.ModManager:
        root = self._settings.data
        if getattr(self, "_mods_mgr", None) is None or self._mods_mgr.root.parent != root:
            self._mods_mgr = mods.ModManager(root)
        return self._mods_mgr

    @property
    def _lib(self) -> vkb.VkbLibrary:
        return vkb.VkbLibrary(self._settings.vkb_dir)

    # ------------------------------------------------------------ app
    @exposed
    def init(self):
        """First call from the page: channels, status, and the start-up checks."""
        self._reload_all()
        self.refresh_devices.__wrapped__(self)
        out = self._app_state()
        out["install_found"] = Path(self._settings.install_dir).exists()
        out["backed_up"] = False
        out["patch_needed"] = False
        if out["install_found"]:
            bs = None
            try:
                bs = ops.startup_backup(self._settings, self._ch)
            except Exception:
                bs = None
            out["backed_up"] = bool(bs)
            if self._settings.patch_check_on_start:
                prev = defaults.latest_snapshot(self._settings.defaults_dir, self._ch)
                out["patch_needed"] = prev is None or prev.build != self._ch.build_id()
        return out

    def _app_state(self):
        chans = [c.name for c in find_channels(self._settings.install_dir)] or [self._settings.channel]
        return {"app": APP_NAME, "version": __version__, "channels": chans, "channel": self._ch.name,
                "client_dir": str(self._ch.client_dir), "profiles": self._profile_labels(),
                "profile": self._prof_label, "dirty": bool(self._prof and self._prof.dirty)}

    @exposed
    def status(self):
        out = {"game_running": is_game_running(), "game_text": self._help.game_text_status,
               "game_names": bool(self._help.text), "file_reloaded": "", "file_changed": ""}
        m = self._mtime()
        if self._prof and m and m != self._prof_mtime:     # the game (or something else) rewrote the file
            if not self._prof.dirty:
                self._load_profile(self._prof_label)
                out["file_reloaded"] = self._prof_label
            elif m != self._warned_mtime:
                self._warned_mtime = m
                out["file_changed"] = self._prof_label
        return out

    @exposed
    def set_channel(self, name: str):
        self._settings.channel = name
        self._settings.save()
        self._ch = ops.channel(self._settings)
        self._reload_all()
        self._restart_live()
        return self._app_state()

    @exposed
    def help_topic(self, key: str):
        return entry(self._help.topic(key))

    @exposed
    def help_topics(self, keys: list):
        """key -> one-line summary, for hover text on buttons."""
        return {k: self._help.topic(k).summary for k in keys}

    @exposed
    def help_overview(self):
        tabs = ["bindings", "backups", "devices", "vkb", "stick_tuning", "controller_test", "patch_check",
                "mods", "settings"]
        names = {"mods": "Add-ons"}
        e = self._help.topic("app.help")
        items = []
        for t in tabs:
            tp = self._help.topics.get(f"tab.{t}", {})
            if tp:
                items.append([names.get(t, t.replace("_", " ").capitalize()), tp.get("summary", "")])
        return {"title": e.title, "summary": e.summary, "details": e.details, "tabs": items}

    @exposed
    def open_folder(self, which: str):
        p = {"backups": backup.channel_backup_root(self._settings.backups_dir, self._ch),
             "snapshots": defaults.snap_dir(self._settings.defaults_dir, self._ch),
             "vkb": self._lib.root, "data": self._settings.data, "mods": self._mods.root}[which]
        p.mkdir(parents=True, exist_ok=True)
        self._open_path(p)
        return {"path": str(p)}

    # ------------------------------------------------------------ bindings
    @exposed
    def load_profile(self, label: str):
        self._load_profile(label)
        return self._app_state()

    @exposed
    def bindings(self, query: str = "", show_unbound: bool = False, ids: bool = False, only_input: str = "",
                 category: str = "", device: str = "", layout: str = ""):
        """Rows for the Bindings table. `category` limits rows to one section (the counts in
        `categories` ignore it, so the side list shows where search hits are); `device` keeps
        only actions bound on that device (kb1, mo1, js1 ...). With `layout` ("grouped" or
        "game") the answer also has `tree`: the rows folded into groups and settings
        (see grouping.py), and the section counts count settings instead of actions."""
        prof = self._prof
        if not prof:
            return {"columns": [], "rows": [], "total": 0, "devices": {}, "file": "", "categories": [],
                    "empty": "No profiles found. Restore a backup, or export one in game "
                             "(Options > Keybindings > Control Profiles)."}
        slots = prof.joystick_slots() or [1, 2, 3]
        cols = ["kb1", "mo1"] + [f"js{i}" for i in slots] + ["gp1"]
        binds = prof.bindings()
        keys = set(binds)
        q = query.strip().lower()
        if (show_unbound or query.strip()) and self._snapshot:   # a search also finds actions you have not bound
            keys |= {tuple(k.split("/", 1)) for k, e in self._snapshot.actions.items()
                     if e.get("label") or ids or q}   # no label: the game hides it from its own menu
        h = self._help
        cats: dict[str, str] = {}
        def cat(amap):
            if amap not in cats:
                cats[amap] = h.category(amap)
            return cats[amap]
        if ids:
            order = lambda k: (category_order(cat(k[0])), k)
        else:
            pos = {k: i for i, k in enumerate(self._snapshot.actions)} if (layout and self._snapshot) else {}
            order = lambda k: (category_order(cat(k[0])), h.map_title(k[0]).lower(),   # noqa: E731
                               pos.get("/".join(k), 1 << 30), h.action_title(*k).lower())
        rows, counts, every = [], {}, []
        snap_acts = self._snapshot.actions if self._snapshot else {}
        attrs = self._action_attrs() if layout else {}
        dflt_col = {"kb1": "kb", "mo1": "mo", "js1": "js", "gp1": "gp"}   # the game's defaults apply to the first device
        for key in sorted(keys, key=order):
            b = binds.get(key)
            group = key[0] if ids else h.map_title(key[0])
            title = key[1] if ids else h.action_title(*key)
            cells, inputs = {}, []
            for c in cols:
                if b and c in b.inputs:
                    cells[c] = b.inputs[c] or "(unbound)"
                    if b.inputs[c]:
                        inputs.append(f"{c}_{b.inputs[c]}")
            dflt = {}
            d = snap_acts.get("/".join(key))
            if d:
                for c in cols:
                    v = (d.get(dflt_col.get(c, "")) or "").strip()
                    if v and c not in cells:
                        dflt[c] = v
            if q and q not in (" ".join([group, title, *cells.values(), *key])).lower() \
                    and q not in h.search_text(*key):
                continue
            if only_input and only_input not in inputs:
                continue
            if device and not any(i.startswith(device + "_") for i in inputs):
                continue
            c = cat(key[0])
            counts[c] = counts.get(c, 0) + 1
            row = {"key": SEP.join(key), "group": group, "category": c, "action": title,
                   "id": "/".join(key), "cells": cells, "defaults": dflt, "inputs": inputs,
                   "changed": key in self._changed, "custom": b is not None}
            if layout:
                label = h.action_title(*key)
                row["kind"] = grouping.kind(key[1], label, d or {}, attrs.get("/".join(key), {}))
                desc = h.loc((d or {}).get("desc", ""))
                row["desc"] = "" if len(desc) < 12 or desc.strip(" .").lower() == label.strip(" .").lower() else desc
                if row["kind"] == "mouse" and "mouse" not in title.lower():
                    row["action"] = title + " (mouse)"
                every.append(row)
            if category and c != category:
                continue
            rows.append(row)
        all_cats = sorted({cat(k[0]) for k in keys}, key=category_order)
        tree = None
        if layout:
            tree = self._tree(rows, layout)
            counts = {sec["name"]: sum(len(g["settings"]) for g in sec["groups"])
                      for sec in grouping.build(every, layout, self._groups)}
        return {"columns": cols, "rows": rows, "tree": tree, "layout": layout, "total": len(binds), "devices": self._device_names(),
                "file": prof.path.name, "dirty": prof.dirty, "game_names": bool(h.text),
                "game_text": h.game_text_status, "have_defaults": bool(snap_acts),
                "categories": [{"name": n, "count": counts.get(n, 0)} for n in all_cats]}

    @exposed
    def action_info(self, key: str):
        k = tuple(key.split(SEP, 1))
        b = self._prof.bindings().get(k) if self._prof else None
        return entry(self._help.action(k[0], k[1], dict(b.inputs) if b else None))

    @exposed
    def edit_info(self, key: str):
        prof = self._need_profile()
        k = tuple(key.split(SEP, 1))
        b = prof.bindings().get(k)
        current = dict(b.inputs) if b else {}
        dflt = self._snapshot.actions.get("/".join(k)) if self._snapshot else None
        slots = sorted(set(prof.joystick_slots() or [1, 2, 3]) | set(self._slots().values()))
        devs = ["kb1", "mo1"] + [f"js{i}" for i in slots] + ["gp1"]
        rows = []
        for d in devs:
            mode = "set" if current.get(d) else ("unbind" if d in current else "default")
            dv = (dflt or {}).get(d[:2], "") or ""
            rows.append({"dev": d, "value": current.get(d, "") or "", "mode": mode, "default": dv.strip(),
                         "name": self._device_names().get(d, "")})
        return {"key": key, "help": entry(self._help.action(k[0], k[1], current)), "rows": rows}

    @exposed
    def set_binding(self, key: str, result: dict):
        """result: device -> input text, '' to unbind, None to go back to the game default."""
        prof = self._need_profile()
        k = tuple(key.split(SEP, 1))
        b = prof.bindings().get(k)
        current = dict(b.inputs) if b else {}
        changed = False
        for dev, val in result.items():
            val = val.strip() if isinstance(val, str) else None
            old = current.get(dev)
            if val == old or (val is None and old is None):
                continue
            prof.set_binding(k[0], k[1], dev, val)
            changed = True
        if changed:
            self._changed.add(k)
        return {"changed": changed, "dirty": prof.dirty}

    @exposed
    def save_profile(self):
        prof = self._need_profile()
        p = ops.write_profile(self._settings, self._ch, prof)
        self._changed = set()
        self._prof_mtime = self._mtime()
        hint = ("The game loads this file at launch." if prof.kind == "actionmaps" else
                "In game: Options > Keybindings > Control Profiles, pick this profile to load it.")
        return {"message": f"Saved {p.name}. The previous version was backed up first. {hint}"}

    @exposed
    def revert(self):
        self._load_profile(self._prof_label)
        return self._app_state()

    # ------------------------------------------------------------ backups
    @exposed
    def backups(self, include_auto: bool = False):
        sets = backup.list_backups(self._settings.backups_dir, self._ch, include_auto=include_auto)
        return {"folder": str(backup.channel_backup_root(self._settings.backups_dir, self._ch)),
                "items": [{"path": str(b.path), "created": b.created.replace("T", " "), "label": b.label,
                           "build": b.manifest.get("build", ""), "auto": b.path.parent.name == backup.AUTO_DIR,
                           "files": [Path(f).name for f in b.files],
                           "summary": backup.summary(b.files)} for b in sets]}

    @exposed
    def backup_now(self, label: str = ""):
        bs = backup.create_backup(self._settings.backups_dir, self._ch, label or "")
        return {"message": f"Backed up {backup.summary(bs.files)}."}

    def _backup_set(self, path: str) -> backup.BackupSet:
        sets = backup.list_backups(self._settings.backups_dir, self._ch, include_auto=True)
        bs = next((b for b in sets if str(b.path) == path), None)
        if not bs:
            raise UserError("That backup no longer exists.")
        return bs

    @exposed
    def restore_preview(self, path: str):
        """What is in a backup and how it compares with the game now, before restoring."""
        return backup.restore_preview(self._ch, self._backup_set(path))

    @exposed
    def restore(self, path: str, choice: dict | None = None):
        """choice: {"controls": bool, "settings": [names], "characters": [backup paths]}.
        Without one, the recommended picks are used."""
        bs = self._backup_set(path)
        if choice is None:
            written = backup.restore_backup(self._settings.backups_dir, self._ch, bs,
                                            keep_auto=self._settings.keep_auto_backups)
            self._reload_all()
            return {"message": f"Restored {len(written)} files. Start the game; your bindings are in "
                               "actionmaps.xml, and exported profiles appear under Control Profiles."}
        try:
            res = backup.restore_selected(self._settings.backups_dir, self._ch, bs,
                                          controls=bool(choice.get("controls")),
                                          settings=list(choice.get("settings") or []),
                                          characters=list(choice.get("characters") or []),
                                          keep_auto=self._settings.keep_auto_backups)
        except FileNotFoundError as e:
            raise UserError(str(e))
        self._reload_all()
        parts = []
        if res["controls"]:
            parts.append(f"{res['controls']} controls file{'s' if res['controls'] != 1 else ''}")
        if res["settings"]:
            parts.append(f"{res['settings']} graphics/game setting{'s' if res['settings'] != 1 else ''}")
        if res["characters"]:
            parts.append(f"{res['characters']} character{'s' if res['characters'] != 1 else ''}")
        if not parts:
            return {"message": "Nothing was picked, so nothing changed."}
        return {"message": "Restored " + ", ".join(parts) + ". What was there before was copied aside "
                           "first (Show safety copies). Start the game to use them."}

    # ------------------------------------------------------------ copy between channels
    def _other_channel(self, name: str):
        ch = next((c for c in find_channels(self._settings.install_dir) if c.name.upper() == (name or "").upper()), None)
        if not ch or ch.root == self._ch.root:
            raise UserError(f"No other channel called {name} was found next to {self._ch.name}.")
        return ch

    @exposed
    def copy_sources(self):
        """The channel shown now, and the other installed channels that have controls to copy from."""
        others = [channelcopy.channel_info(c) for c in find_channels(self._settings.install_dir)
                  if c.root != self._ch.root and backup.collect_sources(c)]
        return {"target": channelcopy.channel_info(self._ch), "sources": others}

    @exposed
    def copy_preview(self, source: str):
        """What copying <source> into the channel shown now would do."""
        return channelcopy.preview(self._settings.defaults_dir, self._other_channel(source), self._ch)

    @exposed
    def copy_scan_target(self, source: str):
        """Read the shown channel's actions from its Data.p4k (the patch check), then preview again."""
        src = self._other_channel(source)
        try:
            self._run_patch()
        except Exception as e:  # noqa: BLE001
            raise UserError(f"Could not read {self._ch.name}'s game files: {e}\n\nThe copy still works; "
                            "old bindings are just not checked first.") from e
        return channelcopy.preview(self._settings.defaults_dir, src, self._ch)

    @exposed
    def copy_from(self, source: str, choice: dict):
        """choice: {"controls": [paths], "settings": [names], "characters": [paths], "fix_renamed": bool}"""
        src = self._other_channel(source)
        if self._prof and self._prof.dirty:
            raise UserError("You have unsaved binding changes in this channel. Save or revert them first.")
        try:
            res = channelcopy.copy_selected(self._settings.backups_dir, self._settings.defaults_dir, src, self._ch,
                                            controls=list(choice.get("controls") or []),
                                            settings=list(choice.get("settings") or []),
                                            characters=list(choice.get("characters") or []),
                                            fix_renamed=bool(choice.get("fix_renamed", True)),
                                            keep_auto=self._settings.keep_auto_backups)
        except FileNotFoundError as e:
            raise UserError(str(e))
        self._reload_all()
        self._restart_live()
        parts = []
        if res["controls"]:
            parts.append(f"{res['controls']} controls file{'s' if res['controls'] != 1 else ''}")
        if res["settings"]:
            parts.append(f"{res['settings']} graphics/game setting{'s' if res['settings'] != 1 else ''}")
        if res["characters"]:
            parts.append(f"{res['characters']} character{'s' if res['characters'] != 1 else ''}")
        if not parts:
            return {**self._app_state(), "message": "Nothing was picked, so nothing changed."}
        msg = f"Copied {', '.join(parts)} from {src.name} to {self._ch.name}."
        if res["moved"]:
            msg += f" Moved {res['moved']} binding{'s' if res['moved'] != 1 else ''} onto actions {self._ch.name} renamed."
        if res["left"]:
            msg += (f" {res['left']} binding{'s' if res['left'] != 1 else ''} point at actions {self._ch.name} "
                    "doesn't have; the Patch check page lists them.")
        if res["safety"]:
            msg += f" What {self._ch.name} had before is in its safety copies on the Backups page."
        return {**self._app_state(), "message": msg, "left": res["left"]}

    # ------------------------------------------------------------ devices
    @exposed
    def refresh_devices(self):
        err = ""
        try:
            self._devs = devices.enumerate_devices()
        except Exception as e:  # noqa: BLE001
            self._devs, err = [], f"Could not list controllers: {e}"
        self._hids = hidinfo.list_vkb_interfaces()
        self._restart_live()
        return self._devices_view(err)

    def _devices_view(self, err: str = ""):
        rs = devices.RoleStore.load(self._settings.roles_file)
        halves = vkb.half_labels(self._devs)
        fw = {h.pid: h.firmware for h in self._hids}
        slots = self._slots()
        items = []
        for d in sorted(self._devs, key=lambda d: slots.get(d.instance_guid, d.order)):
            vp = vkb.vid_pid(d.product_guid)
            items.append({"guid": d.instance_guid, "order": d.order, "slot": slots.get(d.instance_guid),
                          "name": d.name, "display": vkb.display_name(d, halves), "half": halves.get(d.instance_guid, ""),
                          "axes": d.axes, "buttons": d.buttons, "hats": d.povs, "role": rs.role_of(d) or "",
                          "vkb": vkb.is_vkb(d), "pid": f"{vp[1]:04X}" if vp else "",
                          "firmware": fw.get(vp[1], "") if vp else "", "layout": vkb.layout_text(d)})
        groups = [g[0].name for g in devices.ambiguous_groups(self._devs)]
        msg = err or ("" if self._devs else "No controllers found." +
                      ("" if sys.platform == "win32" else " (Needs Windows.)"))
        return {"items": items, "message": msg, "same_name": groups, "roles": ROLE_SUGGESTIONS,
                "live_error": self._live.error}

    @exposed
    def devices(self):
        return self._devices_view()

    @exposed
    def assign_role(self, guid: str, role: str):
        dev = self._dev_by_guid(guid)
        if not dev or not role.strip():
            raise UserError("Select a controller and type or pick a role.")
        rs = devices.RoleStore.load(self._settings.roles_file)
        rs.assign(role.strip(), dev)
        rs.save()
        return self._devices_view()

    @exposed
    def slot_roles(self):
        prof = self._prof
        if not prof:
            return {"profile": "", "slots": [], "roles": ROLE_SUGGESTIONS[:3]}
        rs = devices.RoleStore.load(self._settings.roles_file)
        saved = rs.profiles.get(ops.profile_key(prof), {})
        roles = sorted(set(rs.devices) | set(saved.values()) | set(ROLE_SUGGESTIONS[:3]))
        products = {d["instance"]: d["name"] for d in prof.devices() if d["type"] == "joystick"}
        return {"profile": prof.path.name, "roles": roles,
                "slots": [{"slot": s, "role": saved.get(str(s), ""), "product": products.get(s, "")}
                          for s in prof.joystick_slots()]}

    @exposed
    def save_slot_roles(self, roles: dict):
        prof = self._need_profile()
        rs = devices.RoleStore.load(self._settings.roles_file)
        rs.set_profile_roles(ops.profile_key(prof), {int(k): (v or "").strip() for k, v in roles.items()})
        rs.save()
        return {"message": "Slot roles saved."}

    @exposed
    def check_order(self):
        prof = self._need_profile()
        mapping, problems, _cur = ops.plan_device_fix(self._settings, prof, self._devs)
        if not mapping:
            return {"mapping": {}, "message": "  ".join(problems) or
                    "Device order matches this profile. Nothing to change."}
        desc = ", ".join(f"js{a} → js{b}" for a, b in sorted(mapping.items()))
        return {"mapping": {str(a): b for a, b in mapping.items()}, "describe": desc,
                "problems": problems, "dirty": prof.dirty, "file": prof.path.name}

    @exposed
    def swap_preview(self, a: int, b: int):
        """What is bound on js<a> and js<b>, to show before swapping them."""
        prof = self._need_profile()
        a, b = int(a), int(b)
        out = {f"js{a}": [], f"js{b}": []}
        for (am, ac), bd in sorted(prof.bindings().items(), key=lambda kv: self._help.action_title(*kv[0]).lower()):
            for dev, val in bd.inputs.items():
                if dev in out and val:
                    out[dev].append(f"{self._help.action_title(am, ac)}: {val}")
        names = self._device_names()
        return {"a": a, "b": b, "file": prof.path.name, "dirty": prof.dirty,
                "lists": out, "names": {k: names.get(k, "") for k in out}}

    @exposed
    def swap_sticks(self, a: int, b: int):
        """Swap all bindings between two js slots and save (backed up first)."""
        prof = self._need_profile()
        n = prof.swap_joystick_bindings(int(a), int(b))
        ops.write_profile(self._settings, self._ch, prof, "before_stick_swap")
        self._load_profile(self._prof_label)
        return {"message": f"Swapped {n} bindings between js{a} and js{b} in {prof.path.name}. "
                           "The old file was backed up first (Backups, safety copies)."}

    @exposed
    def apply_order(self, mapping: dict):
        prof = self._need_profile()
        m = {int(a): int(b) for a, b in mapping.items()}
        n = ops.apply_device_fix(self._settings, self._ch, prof, m)
        self._load_profile(self._prof_label)
        return {"message": f"Updated {n} bindings."}

    # ------------------------------------------------------------ Game.log check
    def _game_pins(self) -> dict[int, str]:
        """{slot: product name} the game wrote into actionmaps.xml."""
        try:
            prof = Profile(self._ch.actionmaps) if self._ch.actionmaps.exists() else None
        except Exception:
            prof = None
        if not prof:
            return {}
        return {d["instance"]: d["name"] for d in prof.devices() if d["type"] == "joystick" and d["name"]}

    def _expected_halves(self, pins: dict[int, str], halves: dict[str, str]) -> tuple[dict[int, str], str]:
        """{slot: 'half A'} the bindings in actionmaps.xml were made for, and where that came from."""
        rs = devices.RoleStore.load(self._settings.roles_file)
        saved = rs.profiles.get(self._ch.actionmaps.name, {})
        out: dict[int, str] = {}
        for slot, role in saved.items():
            for d in self._devs:
                if d.instance_guid in halves and rs.role_of(d) == role:
                    out[int(slot)] = halves[d.instance_guid]
                    break
        # only trust the roles if they name every identical-name slot
        groups: dict[str, list[int]] = {}
        for s, n in pins.items():
            groups.setdefault(n.strip().lower(), []).append(s)
        dup = sorted(s for g in groups.values() if len(g) > 1 for s in g)
        if dup and all(s in out for s in dup) and len({out[s] for s in dup}) == len(dup):
            return {s: out[s] for s in dup}, "slot roles on this page"
        fallback = {}
        for g in groups.values():
            if len(g) > 1:
                for i, s in enumerate(sorted(g)):
                    fallback[s] = f"half {chr(ord('A') + i)}"
        return fallback, "default: half A on the lower slot"

    @exposed
    def gamelog_files(self):
        files = gamelog.log_files(self._ch.root)
        return {"channel": self._ch.name, "folder": str(self._ch.root),
                "items": [{"path": str(p), "name": p.name if p.name == "Game.log" else "logbackups\\" + p.name,
                           "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime))}
                          for p in files]}

    @exposed
    def gamelog_check(self, path: str = ""):
        p = Path(path) if path else self._ch.root / "Game.log"
        pins = self._game_pins()
        known = sorted(set(pins.values()) | {d.name for d in self._devs} | {"vJoy Device"})
        gl = gamelog.read(p, known)
        halves = vkb.half_labels(self._devs)
        expected, source = self._expected_halves(pins, halves)
        res = gamelog.analyse(gl, pins, self._devs, halves, expected)
        return {"channel": self._ch.name, "file": str(p),
                "modified": f"{gl.modified:%Y-%m-%d %H:%M}" if gl.modified else "",
                "game_running": is_game_running(), "expected_source": source,
                "header": gl.header, "lines": len(gl.joysticks), "dump": len(gl.dump),
                "report": gamelog.report_text(self._ch.name, gl, res, pins, self._devs, halves, expected),
                **res}

    # ------------------------------------------------------------ live input
    @exposed
    def live(self, since: int = 0):
        """Active inputs, inputs pressed since `since`, and what they do."""
        if not self._live._thread:
            self._live.step()
        ok, err, active, new, seq, _states = self._live.snapshot(since)
        idx = self._input_index()
        presses = [i for i in new if "_button" in i or "_hat" in i] or new
        last = presses[-1] if presses else ""
        info = {}
        for inp in set(active) | ({last} if last else set()):
            info[inp] = [self._help.action_title(*k) for k in idx.get(inp, [])]
        return {"ok": ok, "error": err, "active": sorted(active), "new": new, "last": last, "seq": seq,
                "bound": info}

    @exposed
    def test_state(self, guid: str = ""):
        """Everything the Controller test screen shows for one device."""
        ok, err, active, _new, _seq, states = self._live.snapshot(10 ** 12)
        slots = self._slots()
        dev = self._dev_by_guid(guid) or (min(self._devs, key=lambda d: slots.get(d.instance_guid, d.order))
                                          if self._devs else None)
        if not dev:
            return {"device": None, "message": err or "No controllers found" +
                    ("." if sys.platform == "win32" else " (needs Windows).")}
        slot = f"js{slots.get(dev.instance_guid, dev.order)}"
        st = states.get(dev.instance_guid) or live.JoyState()
        idx = self._input_index()
        axes = []
        for i, name in enumerate(live.AXES):
            raw = st.axes[i]
            acts = [self._help.action_title(*k) for k in idx.get(f"{slot}_{name}", [])]
            axes.append({"name": name, "label": AXIS_LABELS[name], "raw": raw,
                         "value": round((raw - 32767.5) / 32767.5, 3), "actions": acts,
                         "active": f"{slot}_{name}" in active})
        held = sorted(i for i in active if i.startswith(slot + "_"))
        buttons_bound = {}
        for inp, keys in idx.items():
            if inp.startswith(slot + "_button"):
                try:
                    buttons_bound[int(inp[len(slot) + 7:])] = self._help.action_title(*keys[0])
                except ValueError:
                    pass
        return {"device": {"guid": dev.instance_guid, "slot": slot, "name": dev.name,
                           "buttons": min(max(dev.buttons, 1), 128), "hats": dev.povs},
                "ok": ok, "error": err, "axes": axes, "pressed": sorted(st.buttons),
                "hats": [live.hat_dirs(st.povs[i]) for i in range(max(dev.povs, 0))],
                "bound": buttons_bound,
                "held": [{"input": h.split("_", 1)[1],
                          "actions": [{"title": self._help.action_title(*k), "group": self._help.map_title(k[0])}
                                      for k in idx.get(h, [])]} for h in held]}

    # ------------------------------------------------------------ tuning
    @exposed
    def tuning(self):
        prof = self._prof
        rows = prof.tuning() if prof else []
        out = []
        for row in rows:
            target = row["target"] if row["target"].startswith("axis") else self._help.humanize(row["target"])
            e = self._help.topic(f"tuning.{row['setting']}", row["setting"])
            grp = self._help.topic("tuning.group")
            facts = [("Applies to", f"{row['target']}  ({self._help.humanize(row['target'])})"
                      if not row["target"].startswith("axis") else f"{row['target']} on {row['device']}"),
                     ("Value now", row["value"]), ("Device", row["device"])]
            out.append({"device": row["device"], "target": target, "setting": e.title, "value": row["value"],
                        "help": entry(HelpEntry(e.title, e.summary,
                                                "\n\n".join(x for x in (e.details, grp.details) if x), facts))})
        return {"file": prof.path.name if prof else "", "rows": out}

    # ------------------------------------------------------------ patch check
    @exposed
    def patch_info(self):
        s = self._snapshot
        return {"build": self._ch.build_id(), "snapshot": s.build if s else "",
                "actions": len(s.actions) if s else 0,
                "report": self._report.to_text() if self._report else "",
                "renamed": len(self._report.renamed) if self._report else 0}

    def _run_patch(self, raw=None, force=False):
        rep, snap = ops.patch_check(self._settings, self._ch, raw=raw, force=force)
        self._snapshot = snap
        self._load_game_text()
        if rep is None:
            text = (f"Snapshot of default bindings saved for build {snap.build} ({len(snap.actions)} actions).\n"
                    "After the next patch you will see what changed here.")
            return {**self.patch_info.__wrapped__(self), "report": text, "changes": False}
        self._report = rep
        counts = self._stale_counts()
        return {**self.patch_info.__wrapped__(self), "changes": rep.has_changes, "broken": bool(rep.broken),
                "active_broken": next((c["count"] for c in counts if c["active"]), 0),
                "old_broken": [c for c in counts if not c["active"] and c["count"]]}

    @exposed
    def patch_check(self, force: bool = False):
        try:
            return self._run_patch(force=force)
        except Exception as e:  # noqa: BLE001
            raise UserError(f"Could not read defaultProfile.xml automatically: {e}\n\nSet the path to "
                            "unp4k.exe in Settings, or extract Data\\Libs\\Config\\defaultProfile.xml yourself "
                            "and use 'Use an extracted defaultProfile.xml'.") from e

    @exposed
    def patch_from_file(self, path: str = ""):
        path = path or self._dialog("open", file_types=("XML (*.xml)", "All files (*.*)"))
        if not path:
            return {"cancelled": True}
        return self._run_patch(raw=Path(path).read_bytes())

    @exposed
    def stale(self):
        """Bindings in the open profile on actions the current game no longer has,
        each with a guess at what it became."""
        snap, prof, h = self._snapshot, self._prof, self._help
        if not snap or not prof:
            return {"items": [], "ready": bool(snap), "file": prof.path.name if prof else ""}
        renamed = self._report.renamed if self._report else {}
        items = []
        for (am, ac), b in sorted(prof.bindings().items()):
            key = f"{am}/{ac}"
            ins = [f"{d} {v}" for d, v in b.inputs.items() if v]
            if key in snap.actions or not ins:
                continue
            new, why = defaults.suggest_replacement(key, snap.actions, renamed)
            nb = prof.bindings().get(tuple(new.split("/", 1))) if new else None
            items.append({"key": key, "title": h.action_title(am, ac), "group": h.map_title(am),
                          "inputs": ", ".join(ins), "suggest": new or "", "why": why,
                          "suggest_title": h.action_title(*new.split("/", 1)) if new else "",
                          "suggest_group": h.map_title(new.split("/", 1)[0]) if new else "",
                          "suggest_has": ", ".join(f"{d} {v}" for d, v in nb.inputs.items() if v) if nb else ""})
        return {"items": items, "ready": True, "file": prof.path.name, "active": prof.path == self._ch.actionmaps,
                "profiles": self._stale_counts()}

    def _stale_counts(self):
        """How many dead bindings each profile file has, the active actionmaps.xml first."""
        snap = self._snapshot
        out = []
        if not snap:
            return out
        for pr in ops.all_profiles(self._ch):
            n = sum(1 for (am, ac), b in pr.bindings().items()
                    if f"{am}/{ac}" not in snap.actions and any(v for v in b.inputs.values()))
            label = next((l for l in self._profile_labels() if self._profile_path(l) == pr.path), pr.path.name)
            out.append({"label": label, "file": pr.path.name, "count": n, "active": pr.path == self._ch.actionmaps,
                        "open": pr.path == (self._prof.path if self._prof else None)})
        return out

    @exposed
    def fix_stale(self, moves: dict, remove: list):
        """Move bindings old -> new, and drop the ones in `remove`. Not saved until Save changes."""
        prof = self._need_profile()
        snap = self._snapshot
        moves = {o: n for o, n in (moves or {}).items() if n and (not snap or n in snap.actions)}
        moved = defaults.apply_renames(prof, moves)
        dropped = defaults.remove_actions(prof, remove or [])
        self._changed |= {tuple(n.split("/", 1)) for n in moves.values()}
        parts = []
        if moved:
            parts.append(f"moved {moved}")
        if dropped:
            parts.append(f"removed {dropped}")
        if not parts:
            return {"message": "Nothing to change.", "dirty": prof.dirty}
        return {"message": f"{', '.join(parts).capitalize()} old bindings. Check them on Bindings and press Save changes.",
                "dirty": prof.dirty}

    @exposed
    def apply_renames(self):
        rep, prof = self._report, self._need_profile()
        if not (rep and rep.renamed):
            raise UserError("No renamed actions in the last report.")
        n = defaults.apply_renames(prof, rep.renamed)
        if not n:
            return {"message": "This profile had no bindings on the renamed actions."}
        self._changed |= {tuple(v.split("/", 1)) for v in rep.renamed.values()}
        return {"message": f"Moved {n} actions. Review them on Bindings and press Save changes.", "moved": n}

    # ------------------------------------------------------------ settings
    @exposed
    def get_settings(self):
        s = self._settings
        def field(key):
            e = self._help.topic(f"app.{key}")
            return {"key": key, "title": e.title, "summary": e.summary, "value": getattr(s, key)}
        return {"paths": [dict(field(k), kind=kind) for k, kind in (("install_dir", "folder"), ("data_dir", "folder"),
                                                                   ("unp4k_path", "file"), ("vkbdevcfg_path", "file"))],
                "toggles": [field(k) for k in ("auto_backup_on_start", "patch_check_on_start", "mods_check_on_start",
                                                "vkb_stick_read")],
                "keep": field("keep_auto_backups"), "game_text": self._help.game_text_status}

    @exposed
    def save_settings(self, values: dict):
        s = self._settings
        for k in ("install_dir", "data_dir", "unp4k_path", "vkbdevcfg_path"):
            if k in values:
                setattr(s, k, str(values[k]).strip())
        for k in ("auto_backup_on_start", "patch_check_on_start", "mods_check_on_start", "vkb_stick_read"):
            if k in values:
                setattr(s, k, bool(values[k]))
        if "keep_auto_backups" in values:
            try:
                s.keep_auto_backups = max(1, int(values["keep_auto_backups"]))
            except (TypeError, ValueError):
                pass
        s.save()
        self._ch = ops.channel(s)
        self._reload_all()
        return {"message": "Settings saved.", **self._app_state()}

    @exposed
    def browse(self, kind: str):
        return {"path": self._dialog("folder" if kind == "folder" else "open") or ""}

    @exposed
    def reload_game_text(self):
        if self._snapshot:
            self._text_tried.discard(self._snapshot.build)
            gametext.text_file(self._settings.defaults_dir, self._ch).unlink(missing_ok=True)
        self._load_game_text()
        return {"status": self._help.game_text_status}

    @exposed
    def edit_notes(self):
        p = self._settings.data / "descriptions.json"
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(NOTES_TEMPLATE, encoding="utf-8")
        self._open_path(p)
        return {"message": f"Your notes file is {p}. Add or change text there, save it, then restart the app."}

    # ------------------------------------------------------------ VKB
    @exposed
    def vkb_library(self):
        lib = self._lib
        items = []
        for e in lib.entries():
            check = "OK" if e.ok and e.kind == "profile" else ("file" if e.kind == "report" else "FAILED")
            items.append({"path": str(e.path), "device": e.device, "saved": e.saved.replace("T", " "),
                          "label": e.label, "firmware": e.firmware, "check": check, "note": e.note,
                          "profile": e.kind == "profile", "problem": e.problem})
        return {"folder": str(lib.root), "items": items, "stick_read": self._settings.vkb_stick_read,
                "stick_names": self._stick_names()}

    def _stick_names(self) -> list[str]:
        names: list[str] = []
        for d in self._devs:
            if vkb.is_vkb(d) and d.name not in names:
                names.append(d.name)
        for h in self._hids:
            if h.product and h.product not in names:
                names.append(h.product)
        for n in self._lib.devices():
            if n not in names:
                names.append(n)
        return names

    def _entry(self, path: str) -> vkb.LibEntry:
        e = next((x for x in self._lib.entries() if str(x.path) == path), None)
        if not e:
            raise UserError("That backup is no longer in the library.")
        return e

    @exposed
    def vkb_pick_files(self):
        paths = self._dialog("open", allow_multiple=True,
                             file_types=("VKBDevCfg profiles (*.cfg)", "Reports (*.fp3;*.txt;*.pdf;*.htm;*.html)",
                                         "All files (*.*)"))
        return {"paths": paths or []}

    @exposed
    def vkb_import(self, paths: list, device: str, label: str = ""):
        if not paths or not device.strip():
            raise UserError("Pick files and the stick they are from.")
        added, same, bad = 0, 0, []
        for p in paths:
            e, new = self._lib.add(Path(p), device.strip(), label)
            added += new
            same += not new
            if e.kind == "profile" and not e.ok:
                bad.append(f"{Path(p).name}: {e.problem}")
        msg = f"Imported {added} file(s) for {device}."
        if same:
            msg += f" {same} already in the library, skipped."
        return {"message": msg, "problems": bad}

    @exposed
    def vkb_compare(self, a: str, b: str = ""):
        ea = self._entry(a)
        if b:
            eb = self._entry(b)
            older, newer = sorted([ea, eb], key=lambda e: e.saved)
        else:
            if ea.kind != "profile":
                raise UserError("Select a .cfg backup first.")
            older, newer = self._lib.previous(ea), ea
            if not older:
                raise UserError("There is no older backup of this stick to compare with.")
        changes, note = vkb.compare_files(older.path, newer.path)
        head = (f"Older: {older.device}  {older.saved.replace('T', ' ')}  {older.label}\n"
                f"Newer: {newer.device}  {newer.saved.replace('T', ' ')}  {newer.label}\n\n")
        return {"title": "Compare VKB backups", "text": head + vkb.describe_changes(changes, note)}

    @exposed
    def vkb_copy_out(self, path: str, dest: str = ""):
        e = self._entry(path)
        dest = dest or self._dialog("save", save_filename=e.path.name)
        if not dest:
            return {"cancelled": True}
        Path(dest).write_bytes(e.path.read_bytes())
        return {"message": f"Copied to {dest}. To put it back on the stick: in VKBDevCfg select the same "
                           "stick, press Load, check it, then press Set."}

    @exposed
    def vkb_note(self, path: str, note: str):
        e = self._entry(path)
        e.note = note
        self._lib.save_meta(e)
        return self.vkb_library.__wrapped__(self)

    @exposed
    def vkb_remove(self, path: str):
        self._lib.remove(self._entry(path))
        return self.vkb_library.__wrapped__(self)

    @exposed
    def vkb_report(self):
        rs = devices.RoleStore.load(self._settings.roles_file)
        text = vkb.device_report(self._devs, self._hids, self._slots(), rs, self._lib, __version__)
        if not self._hids and sys.platform == "win32":
            text += "\n\n(No VKB USB interfaces were readable; Windows may be blocking the query.)"
        return {"title": "VKB device report", "text": text, "save_name": "VKB device report.txt"}

    @exposed
    def save_text(self, text: str, name: str):
        dest = self._dialog("save", save_filename=name)
        if not dest:
            return {"cancelled": True}
        Path(dest).write_text(text, encoding="utf-8")
        return {"message": f"Saved {dest}."}

    @exposed
    def vkb_open_devcfg(self, exe: str = ""):
        found = Path(exe) if exe else vkb.find_vkbdevcfg(self._settings.vkbdevcfg_path)
        if not found:
            return {"not_found": True}
        if exe:
            self._settings.vkbdevcfg_path = str(found)
            self._settings.save()
        try:
            vkb.launch_vkbdevcfg(found)
        except OSError as e:
            raise UserError(f"Could not start {found}: {e}") from e
        return {"message": "VKBDevCfg is starting. To back up a stick there: pick it in the device list, "
                           "press Get, then Save. Then press Import files here."}

    @exposed
    def vkb_pick_devcfg(self):
        p = self._dialog("open", file_types=("VKBDevCfg (VKBDevCfg*.exe)", "Programs (*.exe)"))
        return {"path": p or ""}

    @exposed
    def vkb_read_plan(self, guids: list | None = None):
        """Which sticks a read-from-stick would cover (selected ones, else all)."""
        if not self._settings.vkb_stick_read:
            raise UserError("Back up from stick is off. Turn it on in Settings first.")
        by_pid = vkbread.config_interfaces(self._hids)
        sel = {vkb.vid_pid(d.product_guid)[1] for d in self._devs if d.instance_guid in (guids or []) and vkb.is_vkb(d)}
        if sel:
            by_pid = {p: hs for p, hs in by_pid.items() if p in sel}
        if not by_pid:
            raise UserError("No VKB stick with a settings channel was found" + (" for the selection" if sel else "")
                            + ". Press Refresh, or back up with VKBDevCfg (Get, then Save) and import the file.")
        return {"pids": sorted(by_pid), "names": [self._pid_name(p, hs) for p, hs in sorted(by_pid.items())]}

    @staticmethod
    def _pid_name(pid, hs):
        return next((h.product for h in hs if h.product), "") or f"VKB PID {pid:04X}"

    @exposed
    def vkb_read_sticks(self, pids: list):
        by_pid = {p: hs for p, hs in vkbread.config_interfaces(self._hids).items() if p in set(pids)}
        done, failed, diag = [], [], []
        for pid, hs in by_pid.items():
            name = self._pid_name(pid, hs)
            log: list[str] = []
            try:
                r = vkbread.read_stick(hs, log)
            except Exception as e:  # noqa: BLE001
                failed.append(f"{name}: {e}")
                diag += [f"== {name} (PID {pid:04X}) ==", *log, f"result: {e}", ""]
                continue
            _e, new = self._lib.add(None, name, label="read from stick", data=r.to_cfg(), suffix=".cfg")
            done.append(f"{name}: settings last saved under firmware {r.firmware}"
                        + ("" if new else " (unchanged since the last backup, not stored twice)"))
        diag_path = ""
        if diag:
            d = self._lib.root / "_diagnostics"
            d.mkdir(parents=True, exist_ok=True)
            p = d / f"stick read {time.strftime('%Y-%m-%d %H%M%S')}.txt"
            p.write_text(f"SC Profile Manager {__version__}\n\n" + "\n".join(diag), encoding="utf-8")
            diag_path = str(p)
        return {"done": done, "failed": failed, "diagnostics": diag_path}

    # ------------------------------------------------------------ mods (community text packs)
    def _mod_item(self, ch, spec: mods.ModSpec, gb: dict, check: bool, errors: dict) -> dict:
        mgr = self._mods
        inst = mgr.installed(ch, spec.id)
        latest = None
        if check:
            try:
                latest = mgr.latest(spec, ch.name, force=True)
            except mods.ModError as e:
                errors[spec.id] = str(e)
        else:
            latest = mgr.known_latest(spec, ch.name)
        cached = (mgr.cache_dir(spec.id, ch) / "release.json").exists()
        made_for = (inst or {}).get("made_for", "")
        return {**spec.to_dict(), "tag": spec.tag_for(ch.name), "installed": inst, **mgr.status(ch, spec),
                "latest": latest.to_dict() if latest else None, "error": errors.get(spec.id, ""),
                "update": bool(inst and latest and latest.key != inst.get("key")),
                "cached": cached, "made_for": made_for, "build_match": mods.build_matches(made_for, gb),
                "ptu": ch.name.upper() in mods.PTU_LIKE}

    @exposed_unlocked
    def mods_list(self, check: bool = False):
        with self._lock:
            ch = self._ch
        gb = mods.game_build(ch)
        errors: dict = {}
        items = [self._mod_item(ch, sp, gb, check, errors) for sp in self._mods.catalog()]
        return {"channel": ch.name, "game_build": gb, "folder": str(self._mods.root),
                "channel_dir": str(ch.root), "items": items, "leftovers": self._mods.leftovers(ch)}

    def _mod_result(self, spec, res: dict, verb: str) -> dict:
        msg = f"{verb} {spec.name} {res.get('label', '')}".strip() + f": {len(res['files'])} file" \
              + ("s" if len(res["files"]) != 1 else "")
        if res.get("cfg"):
            msg += " and " + ", ".join(f"{k} = {v}" for k, v in res["cfg"].items()) + " in user.cfg"
        msg += ". Start the game to see it."
        if res.get("replaced_others"):
            msg += " It replaced " + ", ".join(res["replaced_others"]) + ", which wrote the same file."
        if res.get("skipped_cfg"):
            msg += " Left out of user.cfg (not a language line): " + "; ".join(res["skipped_cfg"]) + "."
        return {"message": msg}

    @exposed_unlocked
    def mods_install(self, mod_id: str):
        with self._lock:
            ch = self._ch
        spec = self._mods.spec(mod_id)
        rel = self._mods.latest(spec, ch.name, max_age=120)
        verb = "Updated" if self._mods.installed(ch, mod_id) else "Installed"
        return self._mod_result(spec, self._mods.install(ch, spec, rel), verb)

    @exposed_unlocked
    def mods_reinstall(self, mod_id: str):
        with self._lock:
            ch = self._ch
        spec = self._mods.spec(mod_id)
        return self._mod_result(spec, self._mods.install(ch, spec, None), "Put back")

    @exposed
    def mods_remove(self, mod_id: str, restore: bool = False):
        spec = self._mods.spec(mod_id)
        res = self._mods.remove(self._ch, spec, restore=bool(restore))
        msg = f"Removed {spec.name} from {self._ch.name}. The game uses its own text again."
        if res["restored"]:
            msg = f"Removed {spec.name} from {self._ch.name} and put back what was there before: " \
                  + ", ".join(res["restored"]) + "."
        elif res["set_aside"]:
            msg += " The file that was there before the app installed it stays in the Mods folder (Open folder)."
        if res["kept"]:
            msg += " Left alone because something else changed them: " + ", ".join(res["kept"]) + "."
        return {"message": msg}

    @exposed
    def mods_clear_leftovers(self):
        moved = self._mods.clear_leftovers(self._ch)
        if not moved:
            return {"message": "Nothing to clear."}
        return {"message": f"Took {len(moved)} old text file{'s' if len(moved) != 1 else ''} out of {self._ch.name}. "
                           "The game uses its own text again. Copies are in the Mods folder (Open folder)."}

    @exposed_unlocked
    def mods_add(self, url: str):
        repo = mods.parse_repo(url)
        rel = mods.fetch_release(repo)
        spec = self._mods.add_user_mod(repo, rel)
        return {"message": f"Added {spec.name}. Newest release: {rel.label}. Press Install to put it in the game.",
                "id": spec.id}

    @exposed
    def mods_forget(self, mod_id: str):
        spec = self._mods.spec(mod_id)
        if not spec.user:
            raise UserError("Only packs you added yourself can be taken off the list.")
        if any(mod_id in v for v in self._mods.state().values()):
            raise UserError(f"Remove {spec.name} from the game first.")
        self._mods.remove_user_mod(mod_id)
        return {"message": f"Took {spec.name} off the list."}

    @exposed_unlocked
    def mods_startup(self):
        """At start-up: for packs installed in this channel, is a newer one out, did the game patch past it?"""
        with self._lock:
            ch, on = self._ch, self._settings.mods_check_on_start
        notes = []
        installed = self._mods.state().get(ch.name.upper(), {})
        if not on or not installed:
            return {"notes": notes}
        gb = mods.game_build(ch)
        for spec in self._mods.catalog():
            if spec.id not in installed:
                continue
            it = self._mod_item(ch, spec, gb, True, {})
            if it["update"]:
                notes.append(f"A newer {spec.name} is out ({it['latest']['label']}). Update it on the Add-ons page.")
            elif it["build_match"] is False:
                notes.append(f"The game was patched since your {spec.name} was made. Text may be missing until "
                             "the author releases a new one; check the Add-ons page.")
            if it["state"] == "missing":
                notes.append(f"{spec.name} files are gone from {ch.name}. Reinstall it on the Add-ons page.")
        return {"notes": notes}

    # ------------------------------------------------------------ vJoy (virtual joystick driver)
    @property
    def _vjoy(self) -> vjoy.VJoyHelper:
        if getattr(self, "_vjoy_helper", None) is None:
            self._vjoy_helper = vjoy.VJoyHelper(self._settings.data)
        return self._vjoy_helper

    def _vjoy_slots(self) -> dict:
        """Where Star Citizen should put the vJoy device(s), next to the real sticks."""
        try:
            devs = devices.enumerate_devices()
        except Exception:  # noqa: BLE001
            return {"seen": [], "warning": ""}
        with self._lock:
            prof = self._prof
        prof_devs = prof.devices() if prof else []
        slots = live.assign_slots(prof_devs, devs)
        seen = [{"name": d.name, "slot": slots.get(d.instance_guid)} for d in devs if vjoy.is_vjoy(d.name)]
        sticks = [slots.get(d.instance_guid, 99) for d in devs if not vjoy.is_vjoy(d.name)]
        warning = ""
        if seen and sticks and min(s["slot"] or 99 for s in seen) < max(sticks):
            warning = ("vJoy sits in front of one of your real sticks. If Star Citizen moves your sticks, "
                       "use Check device order on the Devices page.")
        known = {d["name"] for d in prof_devs if d.get("type") == "joystick"}
        for s in seen:
            s["in_profile"] = any(vjoy.is_vjoy(n) for n in known)
        return {"seen": seen, "warning": warning}

    @exposed_unlocked
    def vjoy_status(self):
        st = self._vjoy.status()
        st["slots"] = self._vjoy_slots() if st["state"] not in ("none", "not_windows") else {"seen": [], "warning": ""}
        st["game_running"] = is_game_running()
        return st

    @exposed_unlocked
    def vjoy_install(self):
        r = self._vjoy.install()
        return {"message": f"Installed vJoy {r['version']}. If Windows asks to restart, restart before playing."}

    @exposed_unlocked
    def vjoy_uninstall(self, version: str):
        r = self._vjoy.uninstall(version)
        return {"message": f"Removed vJoy {r['version']}. Restart Windows, then install the new one here."}

    @exposed_unlocked
    def vjoy_setup(self, dev_id: int = 1):
        r = self._vjoy.setup_device(int(dev_id))
        return {"message": f"Made vJoy device {r['id']} with {r['axes']} axes and {r['buttons']} buttons."}

    @exposed_unlocked
    def vjoy_test(self, dev_id: int = 1):
        with self._lock:                 # so the Controller test page can show the vJoy device move
            try:
                if not any(vjoy.is_vjoy(d.name) for d in self._devs):
                    self._devs = devices.enumerate_devices()
                    self._restart_live()
            except Exception:  # noqa: BLE001
                pass
        done = self._vjoy.test(int(dev_id))
        return {"message": f"Moved vJoy device {int(dev_id)}: " + ", ".join(done) + ". Everything is back at rest."}

    @exposed
    def open_url(self, url: str):
        if not str(url).startswith("https://github.com/"):
            raise UserError("Only GitHub pages open from here.")
        import webbrowser
        webbrowser.open(url)
        return {}

    # ------------------------------------------------------------ shutdown
    def _confirm_close(self) -> bool:
        if self._prof and self._prof.dirty and self._window:
            return bool(self._window.create_confirmation_dialog(
                APP_NAME, "You have unsaved binding changes. Close anyway and lose them?"))
        return True

    def _close(self):
        self._live.stop()
