"""The VKB tab: VKB devices, VKBDevCfg profile backups, launching VKBDevCfg."""
from __future__ import annotations

import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import __version__, devices, hidinfo, vkb, vkbread
from .config import APP_NAME
from .helpui import tip


def text_window(master, title: str, text: str, save_name: str = "") -> tk.Toplevel:
    win = tk.Toplevel(master)
    win.title(title)
    win.transient(master.winfo_toplevel())
    frame = ttk.Frame(win, padding=8)
    frame.pack(fill="both", expand=True)
    box = tk.Text(frame, wrap="none", font=("Consolas", 9), height=30, width=110)
    ysb = ttk.Scrollbar(frame, orient="vertical", command=box.yview)
    box.configure(yscrollcommand=ysb.set)
    box.insert("1.0", text)
    box.configure(state="disabled")
    box.pack(side="left", fill="both", expand=True)
    ysb.pack(side="right", fill="y")
    bar = ttk.Frame(win, padding=(8, 0, 8, 8))
    bar.pack(fill="x")

    def copy():
        win.clipboard_clear()
        win.clipboard_append(text)

    def save():
        p = filedialog.asksaveasfilename(parent=win, initialfile=save_name or "report.txt",
                                         defaultextension=".txt", filetypes=[("Text", "*.txt")])
        if p:
            Path(p).write_text(text, encoding="utf-8")
    ttk.Button(bar, text="Copy", command=copy).pack(side="left")
    if save_name:
        ttk.Button(bar, text="Save as...", command=save).pack(side="left", padx=6)
    ttk.Button(bar, text="Close", command=win.destroy).pack(side="right")
    win.bind("<Escape>", lambda _e: win.destroy())
    return win


class VkbTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=8)
        self.app = app
        self.hids: list[vkb.HidInfo] = []
        self.entries: dict[str, vkb.LibEntry] = {}

        top = ttk.LabelFrame(self, text="VKB controllers connected now", padding=6)
        top.pack(fill="both", expand=True)
        bar = ttk.Frame(top)
        bar.pack(fill="x")
        self._btn(bar, "Refresh", self.refresh_devices, "vkb.refresh")
        self._btn(bar, "Test selected", self.test_selected, "vkb.test", padx=6)
        self._btn(bar, "Device report", self.show_report, "vkb.report")
        self.launch_btn = self._btn(bar, "Open VKBDevCfg", self.open_vkbdevcfg, "vkb.launch", padx=6)
        self.read_btn = self._btn(bar, "Back up from stick (experimental)", self.read_from_stick, "vkb.read")
        cols = ("slot", "name", "pid", "firmware", "layout", "role")
        self.dtree = ttk.Treeview(top, columns=cols, show="headings", height=4)
        for c, w, t in zip(cols, (50, 300, 60, 80, 240, 120),
                           ("Slot", "Controller", "PID", "Firmware", "Layout", "Role")):
            self.dtree.heading(c, text=t)
            self.dtree.column(c, width=w, stretch=c == "name")
        self.dtree.pack(fill="both", expand=True, pady=6)
        self.dev_info = ttk.Label(top, foreground="#555", wraplength=1000, justify="left")
        self.dev_info.pack(fill="x")

        low = ttk.LabelFrame(self, text="VKB settings backups (.cfg files saved from VKBDevCfg)", padding=6)
        low.pack(fill="both", expand=True, pady=(8, 0))
        bar2 = ttk.Frame(low)
        bar2.pack(fill="x")
        self._btn(bar2, "Import files...", self.import_files, "vkb.import")
        self._btn(bar2, "Compare with previous", self.compare_previous, "vkb.compare", padx=6)
        self._btn(bar2, "Compare two selected", self.compare_two, "vkb.compare2")
        self._btn(bar2, "Copy out...", self.copy_out, "vkb.copy_out", padx=6)
        self._btn(bar2, "Edit note", self.edit_note, "vkb.note")
        self._btn(bar2, "Remove", self.remove, "vkb.remove", padx=6)
        self._btn(bar2, "Open folder", lambda: self.app.open_folder(self.lib.root), "vkb.folder")
        cols = ("device", "saved", "label", "firmware", "check", "note")
        self.ltree = ttk.Treeview(low, columns=cols, show="headings", height=8)
        for c, w, t in zip(cols, (220, 140, 180, 70, 90, 300),
                           ("Device", "Saved", "Label", "Saved under fw", "Check", "Note")):
            self.ltree.heading(c, text=t)
            self.ltree.column(c, width=w, stretch=c == "note")
        self.ltree.pack(fill="both", expand=True, pady=6)
        self.lib_info = ttk.Label(low, foreground="#555", wraplength=1000, justify="left")
        self.lib_info.pack(fill="x")
        self.refresh()

    # ---------------------------------------------------------------- helpers
    def _btn(self, bar, text, cmd, key, padx=0):
        b = ttk.Button(bar, text=text, command=cmd)
        b.pack(side="left", padx=padx)
        tip(b, lambda: self.app.help.topic(key))
        return b

    @property
    def lib(self) -> vkb.VkbLibrary:
        return vkb.VkbLibrary(self.app.settings.vkb_dir)

    def vkb_devs(self):
        return [d for d in self.app.devs if vkb.is_vkb(d)]

    def stick_names(self) -> list[str]:
        """One name per physical VKB device (both halves of a split stick share one)."""
        names: list[str] = []
        for d in self.vkb_devs():
            if d.name not in names:
                names.append(d.name)
        for h in self.hids:
            if h.product and h.product not in names:
                names.append(h.product)
        for n in self.lib.devices():
            if n not in names:
                names.append(n)
        return names

    def refresh(self):
        self.refresh_devices()
        self.refresh_library()

    # ---------------------------------------------------------------- devices
    def refresh_devices(self):
        self.hids = hidinfo.list_vkb_interfaces()
        fw = {h.pid: h.firmware for h in self.hids}
        halves = vkb.half_labels(self.app.devs)
        rs = devices.RoleStore.load(self.app.settings.roles_file)
        self.dtree.delete(*self.dtree.get_children())
        for d in self.vkb_devs():
            slot = self.app.live_slots.get(d.instance_guid)
            pid = vkb.vid_pid(d.product_guid)[1]
            self.dtree.insert("", "end", iid=d.instance_guid, values=(
                f"js{slot}" if slot else "?", vkb.display_name(d, halves), f"{pid:04X}", fw.get(pid, ""),
                vkb.layout_text(d), rs.role_of(d) or ""))
        n = len(self.vkb_devs())
        if not n:
            msg = "No VKB controllers found." + ("" if sys.platform == "win32" else " (Needs Windows.)")
        else:
            msg = (f"{n} VKB game controller(s). A stick split into two controllers shows as half A "
                   "(more axes) and half B, whatever order Windows lists them in. Select one and press "
                   "Test selected to see its axes, buttons and hats live.")
        self.read_btn.configure(state="normal" if self.app.settings.vkb_stick_read else "disabled")
        if not self.app.settings.vkb_stick_read:
            msg += ("\nBack up from stick is off. Turn it on in Settings if you want the app to read "
                    "the settings off the stick itself (read-only, experimental).")
        self.dev_info.configure(text=msg)

    def test_selected(self):
        sel = self.dtree.selection()
        if not sel:
            messagebox.showinfo(APP_NAME, "Select a controller first.")
            return
        a = self.app
        a.test_auto.set(False)
        slot = a.live_slots.get(sel[0])
        for v in a.test_box["values"]:
            if slot and v.startswith(f"js{slot}:"):
                a.test_var.set(v)
                a.draw_test_grid()
        a.nb.select(a.test_tab)

    def show_report(self):
        a = self.app
        rs = devices.RoleStore.load(a.settings.roles_file)
        text = vkb.device_report(a.devs, self.hids, a.live_slots, rs, self.lib, __version__)
        if not self.hids and sys.platform == "win32":
            text += "\n\n(No VKB USB interfaces were readable; Windows may be blocking the query.)"
        text_window(self, "VKB device report", text, save_name="VKB device report.txt")

    def open_vkbdevcfg(self):
        exe = vkb.find_vkbdevcfg(self.app.settings.vkbdevcfg_path)
        if not exe:
            if not messagebox.askyesno(APP_NAME, "VKBDevCfg was not found in Downloads, Desktop, Documents or "
                                                 "Program Files.\n\nPoint to VKBDevCfg-C.exe now?"):
                return
            p = filedialog.askopenfilename(title="Find VKBDevCfg-C.exe",
                                           filetypes=[("VKBDevCfg", "VKBDevCfg*.exe"), ("Programs", "*.exe")])
            if not p:
                return
            exe = Path(p)
            self.app.settings.vkbdevcfg_path = str(exe)
            self.app.settings.save()
            if "vkbdevcfg_path" in self.app.set_vars:
                self.app.set_vars["vkbdevcfg_path"].set(str(exe))
        try:
            vkb.launch_vkbdevcfg(exe)
        except OSError as e:
            messagebox.showerror(APP_NAME, f"Could not start {exe}:\n{e}")
            return
        self.lib_info.configure(text="VKBDevCfg is starting. To back up a stick there: pick it in the device "
                                     "list, press Get, then Save. Then press Import files... here.")

    def read_from_stick(self):
        if not self.app.settings.vkb_stick_read:
            return
        by_pid = vkbread.config_interfaces(self.hids)
        if not by_pid:
            messagebox.showinfo(APP_NAME, "No VKB stick with a settings channel was found. Press Refresh, "
                                          "or back up with VKBDevCfg (Get, then Save) and import the file.")
            return
        sel_pids = {vkb.vid_pid(d.product_guid)[1] for d in self.vkb_devs()
                    if d.instance_guid in self.dtree.selection()}
        if sel_pids:                           # only the selected stick(s); none selected = all
            by_pid = {p: hs for p, hs in by_pid.items() if p in sel_pids}
            if not by_pid:
                messagebox.showinfo(APP_NAME, "The selected stick has no settings channel the app can read.")
                return
        names = {pid: (next((h.product for h in hs if h.product), "") or f"VKB PID {pid:04X}")
                 for pid, hs in by_pid.items()}
        if not messagebox.askokcancel(
                APP_NAME, "Experimental: read the settings stored on "
                          + ", ".join(names.values()) + ".\n\nThis only reads, like VKBDevCfg's Get button. "
                          "It sends no write, reset or calibration command. It has been verified on a Gladiator "
                          "EVO R, not yet on your sticks; if a read fails nothing is saved.\n\n"
                          "Close VKBDevCfg first. Continue?"):
            return
        done, failed, diag = [], [], []
        for pid, hs in by_pid.items():
            log: list[str] = []
            try:
                r = vkbread.read_stick(hs, log)
            except Exception as e:  # noqa: BLE001
                failed.append(f"{names[pid]}: {e}")
                diag += [f"== {names[pid]} (PID {pid:04X}) ==", *log, f"result: {e}", ""]
                continue
            e, new = self.lib.add(None, names[pid], label="read from stick", data=r.to_cfg(), suffix=".cfg")
            done.append(f"{names[pid]}: settings last saved under firmware {r.firmware}"
                        + ("" if new else " (unchanged since the last backup, not stored twice)"))
        diag_path = None
        if diag:
            d = self.lib.root / "_diagnostics"
            d.mkdir(parents=True, exist_ok=True)
            diag_path = d / f"stick read {time.strftime('%Y-%m-%d %H%M%S')}.txt"
            diag_path.write_text(f"SC Profile Manager {__version__}\n\n" + "\n".join(diag), encoding="utf-8")
        self.refresh_library()
        msg = ""
        if done:
            msg += "Backed up:\n" + "\n".join(done) + "\n\nThe files load in VKBDevCfg with Load."
        if failed:
            msg += ("\n\n" if msg else "") + "Could not read:\n" + "\n".join(failed) + \
                   "\n\nUse Get, then Save in VKBDevCfg, and import the file instead." + \
                   (f"\n\nDetails were written to:\n{diag_path}" if diag_path else "")
        (messagebox.showwarning if failed else messagebox.showinfo)(APP_NAME, msg)

    # ---------------------------------------------------------------- library
    def refresh_library(self):
        self.ltree.delete(*self.ltree.get_children())
        self.entries = {}
        for e in self.lib.entries():
            iid = str(e.path)
            self.entries[iid] = e
            check = "OK" if e.ok and e.kind == "profile" else ("file" if e.kind == "report" else "FAILED")
            self.ltree.insert("", "end", iid=iid, values=(e.device, e.saved.replace("T", " "), e.label,
                                                          e.firmware, check, e.note))
        self.lib_info.configure(
            text=f"Kept in {self.lib.root}, outside the game folder. VKB settings live on the stick itself, "
                 "so a USER wipe never touches them, but a Default reset or firmware update can. To restore, "
                 "copy a file out and use Load, then Set in VKBDevCfg.")

    def _selected(self, n=1) -> list[vkb.LibEntry]:
        return [self.entries[i] for i in self.ltree.selection()[:n] if i in self.entries]

    def import_files(self):
        paths = filedialog.askopenfilenames(title="VKB files to import",
                                            filetypes=[("VKBDevCfg profiles", "*.cfg"),
                                                       ("Reports", "*.fp3 *.txt *.pdf *.htm *.html"),
                                                       ("All files", "*.*")])
        if not paths:
            return
        names = self.stick_names()
        dev = ask_choice(self, "Which stick are these from?", names,
                         names[0] if names else "VKBsim Gladiator NXT R")
        if not dev:
            return
        label = simpledialog.askstring(APP_NAME, "Label (optional), e.g. 'before firmware update':",
                                       parent=self) or ""
        added, same, bad = 0, 0, []
        for p in paths:
            e, new = self.lib.add(Path(p), dev, label)
            added += new
            same += not new
            if e.kind == "profile" and not e.ok:
                bad.append(f"{Path(p).name}: {e.problem}")
        self.refresh_library()
        msg = f"Imported {added} file(s) for {dev}."
        if same:
            msg += f" {same} already in the library, skipped."
        if bad:
            msg += "\n\nThese did not pass the check:\n" + "\n".join(bad)
        (messagebox.showwarning if bad else messagebox.showinfo)(APP_NAME, msg)

    def compare_previous(self):
        sel = self._selected()
        if not sel or sel[0].kind != "profile":
            messagebox.showinfo(APP_NAME, "Select a .cfg backup first.")
            return
        prev = self.lib.previous(sel[0])
        if not prev:
            messagebox.showinfo(APP_NAME, "There is no older backup of this stick to compare with.")
            return
        self._compare(prev, sel[0])

    def compare_two(self):
        sel = self._selected(2)
        if len(sel) != 2:
            messagebox.showinfo(APP_NAME, "Select two .cfg backups (Ctrl+click).")
            return
        a, b = sorted(sel, key=lambda e: e.saved)
        self._compare(a, b)

    def _compare(self, a: vkb.LibEntry, b: vkb.LibEntry):
        changes, note = vkb.compare_files(a.path, b.path)
        head = (f"Older: {a.device}  {a.saved.replace('T', ' ')}  {a.label}\n"
                f"Newer: {b.device}  {b.saved.replace('T', ' ')}  {b.label}\n\n")
        text_window(self, "Compare VKB backups", head + vkb.describe_changes(changes, note))

    def copy_out(self):
        sel = self._selected()
        if not sel:
            messagebox.showinfo(APP_NAME, "Select a backup first.")
            return
        e = sel[0]
        p = filedialog.asksaveasfilename(initialfile=e.path.name, defaultextension=e.path.suffix)
        if p:
            Path(p).write_bytes(e.path.read_bytes())
            messagebox.showinfo(APP_NAME, f"Copied to {p}.\n\nTo put it back on the stick: in VKBDevCfg "
                                          "select the same stick, press Load, check it, then press Set.")

    def edit_note(self):
        sel = self._selected()
        if not sel:
            return
        e = sel[0]
        note = simpledialog.askstring(APP_NAME, "Note for this backup:", initialvalue=e.note, parent=self)
        if note is not None:
            e.note = note
            self.lib.save_meta(e)
            self.refresh_library()

    def remove(self):
        sel = self._selected()
        if not sel:
            return
        e = sel[0]
        if messagebox.askyesno(APP_NAME, f"Remove {e.path.name} from the library?\n\nIt is moved to the "
                                         "_removed folder, not deleted."):
            self.lib.remove(e)
            self.refresh_library()


def ask_choice(master, prompt: str, choices: list[str], initial: str = "") -> str:
    """A small dialog with an editable combobox. Returns '' on cancel."""
    win = tk.Toplevel(master)
    win.title(APP_NAME)
    win.transient(master.winfo_toplevel())
    ttk.Label(win, text=prompt, padding=(10, 10, 10, 4)).pack(anchor="w")
    var = tk.StringVar(value=initial)
    box = ttk.Combobox(win, textvariable=var, values=choices, width=50)
    box.pack(padx=10, fill="x")
    out = {"v": ""}

    def ok():
        out["v"] = var.get().strip()
        win.destroy()
    bar = ttk.Frame(win, padding=10)
    bar.pack(fill="x")
    ttk.Button(bar, text="OK", command=ok).pack(side="right")
    ttk.Button(bar, text="Cancel", command=win.destroy).pack(side="right", padx=6)
    win.bind("<Return>", lambda _e: ok())
    win.bind("<Escape>", lambda _e: win.destroy())
    box.focus_set()
    win.grab_set()
    master.wait_window(win)
    return out["v"]
