"""Desktop window (Tkinter, ships with Python on Windows)."""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import backup, defaults, devices, ops
from .config import APP_NAME, Settings
from .game import GameRunningError, find_channels, is_game_running
from .profile import Profile

ROLE_SUGGESTIONS = ["Right stick", "Left stick", "THQ", "Pedals", "Throttle", "Other"]

# Tk keysym -> Star Citizen keyboard token
KEYMAP = {
    "space": "space", "Return": "enter", "Escape": "escape", "Tab": "tab", "BackSpace": "backspace",
    "Up": "up", "Down": "down", "Left": "left", "Right": "right", "Insert": "insert",
    "Delete": "delete", "Home": "home", "End": "end", "Prior": "pgup", "Next": "pgdn",
    "Shift_L": "lshift", "Shift_R": "rshift", "Control_L": "lctrl", "Control_R": "rctrl",
    "Alt_L": "lalt", "Alt_R": "ralt", "Caps_Lock": "capslock", "minus": "minus", "equal": "equals",
    "bracketleft": "lbracket", "bracketright": "rbracket", "semicolon": "semicolon",
    "apostrophe": "apostrophe", "comma": "comma", "period": "period", "slash": "slash",
    "backslash": "backslash", "grave": "grave", "Print": "print", "Pause": "pause",
    "Scroll_Lock": "scrolllock", "Num_Lock": "numlock", "KP_Add": "np_add",
    "KP_Subtract": "np_subtract", "KP_Multiply": "np_multiply", "KP_Divide": "np_divide",
    "KP_Enter": "np_enter", "KP_Decimal": "np_period",
}
MODS = {"lshift", "rshift", "lctrl", "rctrl", "lalt", "ralt"}


def sc_key(event) -> str | None:
    ks = event.keysym
    if ks in KEYMAP:
        return KEYMAP[ks]
    if len(ks) == 1 and ks.isalnum():
        return ks.lower()
    if ks.startswith("F") and ks[1:].isdigit():
        return ks.lower()
    if ks.startswith("KP_") and ks[3:].isdigit():
        return f"np_{ks[3:]}"
    return None


class EditDialog(tk.Toplevel):
    def __init__(self, master, prof: Profile, key, current: dict, default: dict | None, slots: list[int]):
        super().__init__(master)
        self.title(f"Edit {key[1]}")
        self.transient(master)
        self.resizable(False, False)
        self.result: dict[str, str | None] | None = None
        self.vars: dict[str, tk.StringVar] = {}
        self.modes: dict[str, str] = {}  # device -> 'set' | 'unbind' | 'default'
        ttk.Label(self, text=f"{key[0]}  /  {key[1]}", font=("Segoe UI", 10, "bold")).grid(
            row=0, column=0, columnspan=6, sticky="w", padx=10, pady=(10, 4))
        ttk.Label(self, text="Type an input (e.g. button5, x, rotz, lalt+f). Empty + Unbind clears "
                             "the game default. Default removes your override.",
                  wraplength=520, foreground="#555").grid(row=1, column=0, columnspan=6, sticky="w", padx=10)
        devs = ["kb1", "mo1"] + [f"js{i}" for i in slots] + ["gp1"]
        dflt_short = {"kb": "kb", "mo": "mo", "js": "js", "gp": "gp"}
        for r, dev in enumerate(devs, start=2):
            ttk.Label(self, text=dev).grid(row=r, column=0, sticky="e", padx=(10, 4), pady=2)
            v = tk.StringVar(value=current.get(dev, ""))
            self.vars[dev] = v
            self.modes[dev] = "set" if dev in current and current[dev] else (
                "unbind" if dev in current else "default")
            e = ttk.Entry(self, textvariable=v, width=26)
            e.grid(row=r, column=1, padx=2)
            state = ttk.Label(self, width=12)
            state.grid(row=r, column=2)
            v.trace_add("write", lambda *_a, d=dev, s=state: self._typed(d, s))
            self._show(dev, state)
            ttk.Button(self, text="Unbind", width=8,
                       command=lambda d=dev, s=state: self._mode(d, s, "unbind")).grid(row=r, column=3)
            ttk.Button(self, text="Default", width=8,
                       command=lambda d=dev, s=state: self._mode(d, s, "default")).grid(row=r, column=4)
            if dev == "kb1":
                ttk.Button(self, text="Capture", width=8,
                           command=lambda e=e: self._capture(e)).grid(row=r, column=5, padx=(0, 10))
            if default:
                dv = default.get(dflt_short[dev[:2]], "")
                if dv:
                    ttk.Label(self, text=f"game default: {dv}", foreground="#777").grid(
                        row=r, column=6, sticky="w", padx=(0, 10))
        bar = ttk.Frame(self)
        bar.grid(row=99, column=0, columnspan=7, sticky="e", padx=10, pady=10)
        ttk.Button(bar, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(bar, text="OK", command=self._ok).pack(side="right", padx=6)
        self.grab_set()
        self.wait_window(self)

    def _show(self, dev, lab):
        txt = {"set": "", "unbind": "(unbound)", "default": "(game default)"}[self.modes[dev]]
        lab.configure(text=txt)

    def _typed(self, dev, lab):
        if self.vars[dev].get().strip():
            self.modes[dev] = "set"
        self._show(dev, lab)

    def _mode(self, dev, lab, mode):
        self.modes[dev] = mode
        self.vars[dev].set("")
        self.modes[dev] = mode
        self._show(dev, lab)

    def _capture(self, entry):
        entry.focus_set()
        held: list[str] = []
        entry.delete(0, "end")
        entry.insert(0, "press a key...")

        def down(ev):
            k = sc_key(ev)
            if not k:
                return "break"
            if k in MODS:
                if k not in held:
                    held.append(k)
                return "break"
            entry.delete(0, "end")
            entry.insert(0, "+".join(held + [k]))
            entry.unbind("<KeyPress>")
            return "break"
        entry.bind("<KeyPress>", down)

    def _ok(self):
        self.result = {}
        for dev, v in self.vars.items():
            m = self.modes[dev]
            self.result[dev] = v.get().strip() if m == "set" else ("" if m == "unbind" else None)
        self.destroy()


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_NAME)
        self.geometry("1100x700")
        self.minsize(900, 560)
        self.settings = Settings.load()
        self.ch = ops.channel(self.settings)
        self.prof: Profile | None = None
        self.snapshot = None
        self.last_report = None
        self.jobs: queue.Queue = queue.Queue()
        try:
            ttk.Style(self).theme_use("vista" if sys.platform == "win32" else "clam")
        except tk.TclError:
            pass

        top = ttk.Frame(self, padding=(10, 8))
        top.pack(fill="x")
        ttk.Label(top, text="Channel:").pack(side="left")
        self.chan_var = tk.StringVar(value=self.ch.name)
        self.chan_box = ttk.Combobox(top, textvariable=self.chan_var, width=14, state="readonly")
        self.chan_box.pack(side="left", padx=(4, 12))
        self.chan_box.bind("<<ComboboxSelected>>", lambda _e: self.change_channel())
        self.status = ttk.Label(top, font=("Segoe UI", 9, "bold"))
        self.status.pack(side="right")
        self.path_lbl = ttk.Label(top, foreground="#555")
        self.path_lbl.pack(side="left", fill="x", expand=True)

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self._build_bindings_tab()
        self._build_backups_tab()
        self._build_devices_tab()
        self._build_patch_tab()
        self._build_settings_tab()

        self.refresh_channels()
        self.after(300, self.on_start)
        self.after(500, self.poll_game)
        self.after(200, self.poll_jobs)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    # ------------------------------------------------------------------ util
    def run_bg(self, fn, done):
        def work():
            try:
                self.jobs.put((done, fn(), None))
            except Exception as e:  # noqa: BLE001
                self.jobs.put((done, None, e))
        threading.Thread(target=work, daemon=True).start()

    def poll_jobs(self):
        try:
            while True:
                done, res, err = self.jobs.get_nowait()
                done(res, err)
        except queue.Empty:
            pass
        self.after(200, self.poll_jobs)

    def poll_game(self):
        def check():
            return is_game_running()

        def done(running, _err):
            if running:
                self.status.configure(text="● Star Citizen is running: close it to save changes",
                                      foreground="#b00")
            else:
                self.status.configure(text="● Game closed: safe to save", foreground="#080")
        self.run_bg(check, done)
        self.after(5000, self.poll_game)

    def guarded(self, fn):
        try:
            return fn()
        except GameRunningError as e:
            messagebox.showwarning(APP_NAME, str(e))
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_NAME, f"{type(e).__name__}: {e}")
        return None

    def open_folder(self, p: Path):
        p.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(p)  # noqa: S606
        else:
            subprocess.Popen(["xdg-open", str(p)])

    # -------------------------------------------------------------- channel
    def refresh_channels(self):
        names = [c.name for c in find_channels(self.settings.install_dir)] or [self.settings.channel]
        self.chan_box["values"] = names
        if self.ch.name not in names:
            self.chan_var.set(names[0])
            self.change_channel()
        self.path_lbl.configure(text=str(self.ch.client_dir))
        self.reload_all()

    def change_channel(self):
        if not self.confirm_discard():
            self.chan_var.set(self.ch.name)
            return
        self.settings.channel = self.chan_var.get()
        self.settings.save()
        self.ch = ops.channel(self.settings)
        self.path_lbl.configure(text=str(self.ch.client_dir))
        self.reload_all()

    def reload_all(self):
        self.snapshot = defaults.latest_snapshot(self.settings.defaults_dir, self.ch)
        self.load_profile_list()
        self.load_backups()
        self.load_role_profiles()
        self.update_patch_info()

    def on_start(self):
        if not Path(self.settings.install_dir).exists():
            self.nb.select(self.settings_tab)
            messagebox.showinfo(APP_NAME, "Star Citizen was not found at\n"
                                f"{self.settings.install_dir}\n\nSet the install folder on the Settings tab "
                                "(the folder that contains LIVE and PTU).")
            return
        bs = self.guarded(lambda: ops.startup_backup(self.settings, self.ch))
        if bs:
            self.load_backups()
        if self.settings.patch_check_on_start:
            prev = defaults.latest_snapshot(self.settings.defaults_dir, self.ch)
            if prev is None or prev.build != self.ch.build_id():
                self.start_patch_check(auto=True)

    def confirm_discard(self) -> bool:
        if self.prof and self.prof.dirty:
            return messagebox.askyesno(APP_NAME, "You have unsaved binding changes. Discard them?")
        return True

    def on_close(self):
        if self.confirm_discard():
            self.destroy()

    # ------------------------------------------------------------- bindings
    def _build_bindings_tab(self):
        f = ttk.Frame(self.nb, padding=8)
        self.nb.add(f, text="Bindings")
        bar = ttk.Frame(f)
        bar.pack(fill="x")
        ttk.Label(bar, text="Profile:").pack(side="left")
        self.prof_var = tk.StringVar()
        self.prof_box = ttk.Combobox(bar, textvariable=self.prof_var, width=38, state="readonly")
        self.prof_box.pack(side="left", padx=4)
        self.prof_box.bind("<<ComboboxSelected>>", lambda _e: self.select_profile())
        ttk.Label(bar, text="Search:").pack(side="left", padx=(12, 0))
        self.search_var = tk.StringVar()
        ent = ttk.Entry(bar, textvariable=self.search_var, width=18)
        ent.pack(side="left", padx=4)
        self.search_var.trace_add("write", lambda *_a: self.fill_bindings())
        self.show_all_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="Show unbound game actions", variable=self.show_all_var,
                        command=self.fill_bindings).pack(side="left", padx=8)
        self.save_btn = ttk.Button(bar, text="Save changes", command=self.save_profile, state="disabled")
        self.save_btn.pack(side="right")
        ttk.Button(bar, text="Revert", width=8, command=self.select_profile).pack(side="right", padx=4)

        self.bind_cols = ["map", "action", "kb1", "mo1", "js1", "js2", "js3", "gp1"]
        frame = ttk.Frame(f)
        frame.pack(fill="both", expand=True, pady=(8, 0))
        self.btree = ttk.Treeview(frame, columns=self.bind_cols, show="headings")
        ysb = ttk.Scrollbar(frame, orient="vertical", command=self.btree.yview)
        self.btree.configure(yscrollcommand=ysb.set)
        self.btree.pack(side="left", fill="both", expand=True)
        ysb.pack(side="right", fill="y")
        self.btree.bind("<Double-1>", lambda _e: self.edit_selected())
        self.btree.bind("<Return>", lambda _e: self.edit_selected())
        self.btree.tag_configure("changed", background="#fff4c2")
        self.bind_info = ttk.Label(f, foreground="#555")
        self.bind_info.pack(fill="x", pady=(6, 0))
        self.changed_keys: set = set()

    def _set_columns(self, slots: list[int]):
        self.bind_cols = ["map", "action", "kb1", "mo1"] + [f"js{i}" for i in slots] + ["gp1"]
        self.btree.configure(columns=self.bind_cols)
        names = {"map": "Action map", "action": "Action", "kb1": "Keyboard", "mo1": "Mouse", "gp1": "Gamepad"}
        for c in self.bind_cols:
            self.btree.heading(c, text=names.get(c, c))
            w = {"map": 170, "action": 230}.get(c, 110)
            self.btree.column(c, width=w, stretch=c in ("map", "action"))

    def load_profile_list(self):
        files = []
        if self.ch.actionmaps.exists():
            files.append("actionmaps.xml  (active in game)")
        files += [p.name for p in self.ch.exported_profiles()]
        self.prof_box["values"] = files
        if files:
            if self.prof_var.get() not in files:
                self.prof_var.set(files[0])
            self.select_profile(ask=False)
        else:
            self.prof = None
            self.prof_var.set("")
            self.btree.delete(*self.btree.get_children())
            self.bind_info.configure(text="No profiles found. Restore a backup, or export one in game "
                                          "(Options > Keybindings > Control Profiles).")

    def _profile_path(self, label: str) -> Path:
        if label.startswith("actionmaps.xml"):
            return self.ch.actionmaps
        return self.ch.mappings_dir / label

    def select_profile(self, ask=True):
        if ask and not self.confirm_discard():
            return
        label = self.prof_var.get()
        if not label:
            return
        try:
            self.prof = Profile(self._profile_path(label))
        except Exception as e:  # noqa: BLE001
            self.prof = None
            messagebox.showerror(APP_NAME, f"Could not read {label}:\n{e}")
            return
        self.changed_keys = set()
        self.fill_bindings()
        self.save_btn.configure(state="disabled")
        self.load_role_profiles()

    def fill_bindings(self):
        self.btree.delete(*self.btree.get_children())
        if not self.prof:
            return
        slots = self.prof.joystick_slots() or [1, 2, 3]
        self._set_columns(slots)
        binds = self.prof.bindings()
        keys = set(binds)
        if self.show_all_var.get() and self.snapshot:
            keys |= {tuple(k.split("/", 1)) for k in self.snapshot.actions}
        q = self.search_var.get().strip().lower()
        n = 0
        for key in sorted(keys):
            b = binds.get(key)
            vals = [key[0], key[1]]
            for c in self.bind_cols[2:]:
                if b and c in b.inputs:
                    vals.append(b.inputs[c] or "(unbound)")
                else:
                    vals.append("")
            if q and q not in " ".join(vals).lower():
                continue
            self.btree.insert("", "end", iid="\x1f".join(key), values=vals,
                              tags=("changed",) if key in self.changed_keys else ())
            n += 1
        devs = ", ".join(f"js{d['instance']} = {d['name']}" for d in self.prof.devices() if d["type"] == "joystick")
        self.bind_info.configure(text=f"{n} actions shown.  {self.prof.path.name}   {devs}\n"
                                      "Double-click a row to change it. Blank = game default.")

    def edit_selected(self):
        if not self.prof:
            return
        sel = self.btree.selection()
        if not sel:
            return
        key = tuple(sel[0].split("\x1f", 1))
        b = self.prof.bindings().get(key)
        current = dict(b.inputs) if b else {}
        default = self.snapshot.actions.get("/".join(key)) if self.snapshot else None
        slots = self.prof.joystick_slots() or [1, 2, 3]
        dlg = EditDialog(self, self.prof, key, current, default, slots)
        if dlg.result is None:
            return
        changed = False
        for dev, val in dlg.result.items():
            old = current.get(dev)
            if val is None and old is None:
                continue
            if val == old:
                continue
            self.prof.set_binding(key[0], key[1], dev, val)
            changed = True
        if changed:
            self.changed_keys.add(key)
            self.save_btn.configure(state="normal")
            self.fill_bindings()
            if self.btree.exists(sel[0]):
                self.btree.selection_set(sel[0])
                self.btree.see(sel[0])

    def save_profile(self):
        if not self.prof:
            return
        p = self.guarded(lambda: ops.write_profile(self.settings, self.ch, self.prof))
        if p:
            self.changed_keys = set()
            self.save_btn.configure(state="disabled")
            self.fill_bindings()
            hint = ("The game loads this file at launch." if self.prof.kind == "actionmaps" else
                    "In game: Options > Keybindings > Control Profiles, pick this profile to load it.")
            messagebox.showinfo(APP_NAME, f"Saved {p.name}.\nThe previous version was backed up first.\n\n{hint}")

    # -------------------------------------------------------------- backups
    def _build_backups_tab(self):
        f = ttk.Frame(self.nb, padding=8)
        self.nb.add(f, text="Backups")
        bar = ttk.Frame(f)
        bar.pack(fill="x")
        ttk.Button(bar, text="Back up now", command=self.do_backup).pack(side="left")
        ttk.Button(bar, text="Restore selected", command=self.do_restore).pack(side="left", padx=6)
        ttk.Button(bar, text="Open backups folder",
                   command=lambda: self.open_folder(backup.channel_backup_root(self.settings.backups_dir, self.ch))
                   ).pack(side="left")
        self.auto_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="Show safety copies (made before each save)", variable=self.auto_var,
                        command=self.load_backups).pack(side="left", padx=12)
        cols = ("created", "label", "build", "files")
        self.ktree = ttk.Treeview(f, columns=cols, show="headings")
        for c, w in zip(cols, (170, 220, 220, 400)):
            self.ktree.heading(c, text=c.capitalize())
            self.ktree.column(c, width=w, stretch=c == "files")
        self.ktree.pack(fill="both", expand=True, pady=(8, 0))
        self.backup_info = ttk.Label(f, foreground="#555", wraplength=1000)
        self.backup_info.pack(fill="x", pady=(6, 0))
        self.backup_sets: dict[str, backup.BackupSet] = {}

    def load_backups(self):
        self.ktree.delete(*self.ktree.get_children())
        sets = backup.list_backups(self.settings.backups_dir, self.ch, include_auto=self.auto_var.get())
        self.backup_sets = {}
        for bs in sets:
            iid = str(bs.path)
            self.backup_sets[iid] = bs
            files = ", ".join(Path(f).name for f in bs.files)
            self.ktree.insert("", "end", iid=iid, values=(bs.created.replace("T", " "), bs.label,
                                                           bs.manifest.get("build", ""), files))
        self.backup_info.configure(
            text=f"Backups are kept in {backup.channel_backup_root(self.settings.backups_dir, self.ch)}, "
                 "outside the game's USER folder, so a USER wipe does not touch them. "
                 "A backup is also made automatically at start-up whenever your files changed.")

    def do_backup(self):
        label = simpledialog.askstring(APP_NAME, "Label for this backup (optional):", parent=self) or ""
        bs = self.guarded(lambda: backup.create_backup(self.settings.backups_dir, self.ch, label))
        if bs:
            self.load_backups()
            messagebox.showinfo(APP_NAME, f"Backed up {len(bs.files)} files.")

    def do_restore(self):
        sel = self.ktree.selection()
        if not sel:
            messagebox.showinfo(APP_NAME, "Pick a backup first.")
            return
        bs = self.backup_sets[sel[0]]
        if not messagebox.askyesno(APP_NAME, f"Restore {len(bs.files)} files from {bs.name} into\n"
                                             f"{self.ch.client_dir}?\n\nCurrent files are copied aside first."):
            return
        written = self.guarded(lambda: backup.restore_backup(self.settings.backups_dir, self.ch, bs,
                                                             keep_auto=self.settings.keep_auto_backups))
        if written:
            messagebox.showinfo(APP_NAME, f"Restored {len(written)} files. Start the game; your bindings "
                                          "are in actionmaps.xml, and exported profiles appear under "
                                          "Control Profiles.")
            self.reload_all()

    # -------------------------------------------------------------- devices
    def _build_devices_tab(self):
        f = ttk.Frame(self.nb, padding=8)
        self.nb.add(f, text="Devices")
        top = ttk.LabelFrame(f, text="1. Controllers connected now (in Windows order = predicted js number)",
                             padding=6)
        top.pack(fill="both", expand=True)
        bar = ttk.Frame(top)
        bar.pack(fill="x")
        ttk.Button(bar, text="Refresh", command=self.load_devices).pack(side="left")
        ttk.Label(bar, text="Role:").pack(side="left", padx=(12, 2))
        self.role_var = tk.StringVar(value=ROLE_SUGGESTIONS[0])
        ttk.Combobox(bar, textvariable=self.role_var, values=ROLE_SUGGESTIONS, width=16).pack(side="left")
        ttk.Button(bar, text="Assign role to selected", command=self.assign_role).pack(side="left", padx=6)
        cols = ("slot", "name", "axes", "buttons", "hats", "role", "instance")
        self.dtree = ttk.Treeview(top, columns=cols, show="headings", height=6)
        for c, w in zip(cols, (50, 260, 50, 60, 50, 120, 320)):
            self.dtree.heading(c, text=c.capitalize())
            self.dtree.column(c, width=w, stretch=c == "instance")
        self.dtree.pack(fill="both", expand=True, pady=6)
        self.dev_info = ttk.Label(top, foreground="#555", wraplength=1000)
        self.dev_info.pack(fill="x")

        low = ttk.LabelFrame(f, text="2. Which device each js slot means in a profile", padding=6)
        low.pack(fill="both", expand=True, pady=(8, 0))
        self.role_rows = ttk.Frame(low)
        self.role_rows.pack(fill="x")
        bar2 = ttk.Frame(low)
        bar2.pack(fill="x", pady=(8, 0))
        ttk.Button(bar2, text="Save slot roles", command=self.save_slot_roles).pack(side="left")
        ttk.Button(bar2, text="Check order & fix profile", command=self.check_order).pack(side="left", padx=6)
        self.order_info = ttk.Label(low, foreground="#555", wraplength=1000)
        self.order_info.pack(fill="x", pady=(6, 0))
        self.slot_vars: dict[int, tk.StringVar] = {}
        self.devs: list[devices.Device] = []
        self.after(400, self.load_devices)

    def load_devices(self):
        self.dtree.delete(*self.dtree.get_children())
        try:
            self.devs = devices.enumerate_devices()
        except Exception as e:  # noqa: BLE001
            self.devs = []
            self.dev_info.configure(text=f"Could not list controllers: {e}")
            return
        rs = devices.RoleStore.load(self.settings.roles_file)
        for d in self.devs:
            self.dtree.insert("", "end", iid=d.instance_guid,
                              values=(f"js{d.order}", d.name, d.axes, d.buttons, d.povs,
                                      rs.role_of(d) or "", d.instance_guid))
        msg = ("Give each controller a role once. Devices with the same name are told apart by their "
               "axis/button counts and Windows instance ID. Not sure which is which? Open joy.cpl, "
               "press a button on the stick and see which entry reacts.")
        for g in devices.ambiguous_groups(self.devs):
            msg = (f"{len(g)} controllers share the name '{g[0].name}'. " + msg)
        if not self.devs:
            msg = "No controllers found." + ("" if sys.platform == "win32" else " (Needs Windows.)")
        self.dev_info.configure(text=msg)

    def assign_role(self):
        sel = self.dtree.selection()
        role = self.role_var.get().strip()
        if not sel or not role:
            messagebox.showinfo(APP_NAME, "Select a controller and type or pick a role.")
            return
        dev = next(d for d in self.devs if d.instance_guid == sel[0])
        rs = devices.RoleStore.load(self.settings.roles_file)
        rs.assign(role, dev)
        rs.save()
        self.load_devices()
        self.load_role_profiles()

    def load_role_profiles(self):
        for w in self.role_rows.winfo_children():
            w.destroy()
        self.slot_vars = {}
        if not self.prof:
            ttk.Label(self.role_rows, text="Pick a profile on the Bindings tab first.").pack(anchor="w")
            return
        rs = devices.RoleStore.load(self.settings.roles_file)
        saved = rs.profiles.get(ops.profile_key(self.prof), {})
        roles = sorted(set(rs.devices) | set(saved.values()) | set(ROLE_SUGGESTIONS[:3]))
        ttk.Label(self.role_rows, text=f"Profile: {self.prof.path.name}",
                  font=("Segoe UI", 9, "bold")).grid(row=0, column=0, columnspan=3, sticky="w")
        products = {d["instance"]: d["name"] for d in self.prof.devices() if d["type"] == "joystick"}
        for r, slot in enumerate(self.prof.joystick_slots(), start=1):
            ttk.Label(self.role_rows, text=f"js{slot}").grid(row=r, column=0, sticky="e", padx=4)
            v = tk.StringVar(value=saved.get(str(slot), ""))
            self.slot_vars[slot] = v
            ttk.Combobox(self.role_rows, textvariable=v, values=roles, width=18).grid(row=r, column=1, pady=1)
            ttk.Label(self.role_rows, text=products.get(slot, ""), foreground="#555").grid(
                row=r, column=2, sticky="w", padx=6)
        self.order_info.configure(text="Say which physical device each js slot was bound for when you made "
                                       "this profile (check the bindings: e.g. the slot with your trigger "
                                       "on 'button1' for firing is the right stick).")

    def save_slot_roles(self):
        if not self.prof:
            return
        rs = devices.RoleStore.load(self.settings.roles_file)
        rs.set_profile_roles(ops.profile_key(self.prof), {k: v.get().strip() for k, v in self.slot_vars.items()})
        rs.save()
        self.order_info.configure(text="Slot roles saved.")

    def check_order(self):
        if not self.prof:
            return
        self.save_slot_roles()
        mapping, problems, current = ops.plan_device_fix(self.settings, self.prof, self.devs)
        if problems:
            self.order_info.configure(text="  ".join(problems))
            if not mapping:
                return
        if not mapping:
            self.order_info.configure(text="Device order matches this profile. Nothing to change.")
            return
        desc = ", ".join(f"js{a} → js{b}" for a, b in sorted(mapping.items()))
        if self.prof.dirty and not messagebox.askyesno(APP_NAME, "This also saves your unsaved edits. Continue?"):
            return
        if messagebox.askyesno(APP_NAME, f"Your devices are in a different order than this profile expects.\n\n"
                                         f"Renumber {desc} in {self.prof.path.name}?\n(The file is backed up first.)"):
            n = self.guarded(lambda: ops.apply_device_fix(self.settings, self.ch, self.prof, mapping))
            if n is not None:
                self.order_info.configure(text=f"Updated {n} bindings ({desc}).")
                self.select_profile(ask=False)

    # ---------------------------------------------------------- patch check
    def _build_patch_tab(self):
        f = ttk.Frame(self.nb, padding=8)
        self.nb.add(f, text="Patch check")
        bar = ttk.Frame(f)
        bar.pack(fill="x")
        ttk.Button(bar, text="Check now", command=lambda: self.start_patch_check(force=True)).pack(side="left")
        ttk.Button(bar, text="Use an extracted defaultProfile.xml...", command=self.patch_from_file).pack(
            side="left", padx=6)
        self.fix_btn = ttk.Button(bar, text="Move bindings of renamed actions", command=self.apply_renames,
                                  state="disabled")
        self.fix_btn.pack(side="left")
        ttk.Button(bar, text="Open snapshots folder",
                   command=lambda: self.open_folder(defaults.snap_dir(self.settings.defaults_dir, self.ch))
                   ).pack(side="left", padx=6)
        self.patch_info = ttk.Label(f, foreground="#555", wraplength=1000)
        self.patch_info.pack(fill="x", pady=6)
        self.report_txt = tk.Text(f, wrap="none", font=("Consolas", 9))
        self.report_txt.pack(fill="both", expand=True)

    def update_patch_info(self):
        s = self.snapshot
        self.patch_info.configure(
            text=f"Installed build: {self.ch.build_id()}.   Last snapshot: "
                 f"{(s.build + ' (' + str(len(s.actions)) + ' actions)') if s else 'none yet'}.   "
                 "The check runs at start-up whenever the build changes.")

    def start_patch_check(self, auto=False, force=False, raw=None):
        self.patch_info.configure(text="Reading default bindings from Data.p4k... (can take a minute)")

        def done(res, err):
            if err:
                self.update_patch_info()
                msg = (f"Could not read defaultProfile.xml automatically:\n{err}\n\n"
                       "Option: set the path to unp4k.exe on the Settings tab, or extract "
                       "Data\\Libs\\Config\\defaultProfile.xml yourself and use "
                       "'Use an extracted defaultProfile.xml'.")
                self.report_txt.delete("1.0", "end")
                self.report_txt.insert("end", msg)
                if not auto:
                    messagebox.showwarning(APP_NAME, msg)
                return
            rep, snap = res
            self.snapshot = snap
            self.update_patch_info()
            self.report_txt.delete("1.0", "end")
            if rep is None:
                self.report_txt.insert("end", f"Snapshot of default bindings saved for build {snap.build} "
                                              f"({len(snap.actions)} actions).\nAfter the next patch you will see "
                                              "what changed here.")
                return
            self.last_report = rep
            self.report_txt.insert("end", rep.to_text())
            self.fix_btn.configure(state="normal" if rep.renamed else "disabled")
            if rep.has_changes or rep.broken:
                self.nb.select(3)
                messagebox.showinfo(APP_NAME, "The game update changed default bindings. "
                                              "See the Patch check tab." + (
                                                  " Some of YOUR bindings point at actions that no longer exist."
                                                  if rep.broken else ""))
            self.fill_bindings()
        self.run_bg(lambda: ops.patch_check(self.settings, self.ch, raw=raw, force=force), done)

    def patch_from_file(self):
        p = filedialog.askopenfilename(title="defaultProfile.xml", filetypes=[("XML", "*.xml"), ("All", "*.*")])
        if p:
            self.start_patch_check(raw=Path(p).read_bytes())

    def apply_renames(self):
        rep = self.last_report
        if not (rep and rep.renamed and self.prof):
            return
        if not messagebox.askyesno(APP_NAME, f"Move bindings of {len(rep.renamed)} renamed actions in "
                                             f"{self.prof.path.name} to their new names?"):
            return
        n = defaults.apply_renames(self.prof, rep.renamed)
        if n:
            self.changed_keys |= {tuple(v.split("/", 1)) for v in rep.renamed.values()}
            self.save_btn.configure(state="normal")
            self.fill_bindings()
            self.nb.select(0)
            messagebox.showinfo(APP_NAME, f"Moved {n} actions. Review them and press Save changes.")
        else:
            messagebox.showinfo(APP_NAME, "This profile had no bindings on the renamed actions.")

    # -------------------------------------------------------------- settings
    def _build_settings_tab(self):
        f = ttk.Frame(self.nb, padding=12)
        self.settings_tab = f
        self.nb.add(f, text="Settings")
        self.set_vars = {}
        rows = [("install_dir", "Star Citizen folder (contains LIVE, PTU)", "dir"),
                ("data_dir", "Where backups and snapshots are kept (outside USER!)", "dir"),
                ("unp4k_path", "unp4k.exe (optional, for the patch check)", "file")]
        for r, (key, label, kind) in enumerate(rows):
            ttk.Label(f, text=label).grid(row=r, column=0, sticky="w", pady=4)
            v = tk.StringVar(value=getattr(self.settings, key))
            self.set_vars[key] = v
            ttk.Entry(f, textvariable=v, width=70).grid(row=r, column=1, padx=6)
            ttk.Button(f, text="Browse...", command=lambda v=v, k=kind: self.browse(v, k)).grid(row=r, column=2)
        self.chk_vars = {}
        for r, (key, label) in enumerate([("auto_backup_on_start", "Back up automatically at start-up when files changed"),
                                          ("patch_check_on_start", "Run the patch check at start-up after a game update")],
                                         start=len(rows)):
            v = tk.BooleanVar(value=getattr(self.settings, key))
            self.chk_vars[key] = v
            ttk.Checkbutton(f, text=label, variable=v).grid(row=r, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Button(f, text="Save settings", command=self.save_settings).grid(row=10, column=0, sticky="w", pady=12)

    def browse(self, var, kind):
        p = filedialog.askdirectory() if kind == "dir" else filedialog.askopenfilename()
        if p:
            var.set(str(Path(p)))

    def save_settings(self):
        for k, v in self.set_vars.items():
            setattr(self.settings, k, v.get().strip())
        for k, v in self.chk_vars.items():
            setattr(self.settings, k, bool(v.get()))
        self.settings.save()
        self.ch = ops.channel(self.settings)
        self.refresh_channels()
        messagebox.showinfo(APP_NAME, "Settings saved.")


def run():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    App().mainloop()
