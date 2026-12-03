"""Small Tk widgets for showing help: hover tips, an info panel with a
More/Less toggle, and ⓘ buttons that open the full text in a popup.

Everything takes a function that returns a HelpEntry (or text), so the text
is looked up when shown and is always current (e.g. after the game's own
descriptions finish loading).
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from .descriptions import HelpEntry

MUTED = "#555"
TIP_BG = "#ffffe6"
LINK = "#1a5fb4"


class Tooltip:
    """Hover tip. `text_fn(event)` returns the text to show at that spot, or
    None. Works for plain widgets and for Treeview rows / Notebook tabs."""

    DELAY_MS = 450

    def __init__(self, widget: tk.Widget, text_fn: Callable[[tk.Event], str | None], wrap: int = 420):
        self.w, self.text_fn, self.wrap = widget, text_fn, wrap
        self.tip: tk.Toplevel | None = None
        self.job = None
        self.shown_for = None
        widget.bind("<Motion>", self._motion, add="+")
        widget.bind("<Leave>", lambda _e: self.hide(), add="+")
        widget.bind("<ButtonPress>", lambda _e: self.hide(), add="+")

    def _motion(self, ev):
        try:
            text = self.text_fn(ev)
        except Exception:
            text = None
        if text == self.shown_for and (self.tip or self.job):
            return
        self.hide()
        if text:
            self.shown_for = text
            self.job = self.w.after(self.DELAY_MS, lambda: self.show(text, ev.x_root, ev.y_root))

    def show(self, text: str, x: int, y: int):
        self.job = None
        self.tip = tw = tk.Toplevel(self.w)
        tw.wm_overrideredirect(True)
        try:
            tw.attributes("-topmost", True)
        except tk.TclError:
            pass
        tk.Label(tw, text=text, justify="left", background=TIP_BG, relief="solid", borderwidth=1,
                 wraplength=self.wrap, padx=6, pady=4, font=("Segoe UI", 9)).pack()
        tw.update_idletasks()
        sw = tw.winfo_screenwidth()
        x = min(x + 14, sw - tw.winfo_reqwidth() - 4)
        tw.wm_geometry(f"+{x}+{y + 18}")

    def hide(self):
        if self.job:
            self.w.after_cancel(self.job)
            self.job = None
        if self.tip:
            self.tip.destroy()
            self.tip = None
        self.shown_for = None


def tip(widget: tk.Widget, entry_fn: Callable[[], HelpEntry], more: bool = True) -> Tooltip:
    """Hover tip showing a HelpEntry's summary. When the entry has more to
    say, right-click opens it in full."""
    def text(_ev):
        e = entry_fn()
        return e.summary + ("\nRight-click for more." if more and e.details else "")
    if more:
        widget.bind("<Button-3>", lambda _e: entry_fn().details and popup(widget, entry_fn()), add="+")
    return Tooltip(widget, text)


class InfoPanel(ttk.Frame):
    """Title, one-line summary, and a More/Less toggle that reveals details."""

    def __init__(self, master, placeholder: str = "", height: int = 7, max_lines: int = 12, **kw):
        super().__init__(master, **kw)
        self.max_lines = max_lines
        self.expanded = False
        self.entry: HelpEntry | None = None
        head = ttk.Frame(self)
        head.pack(fill="x")
        self.title = ttk.Label(head, font=("Segoe UI", 10, "bold"))
        self.title.pack(side="left")
        self.more = ttk.Button(head, text="More ▸", width=9, command=self.toggle)
        self.summary = ttk.Label(self, text=placeholder, foreground=MUTED, justify="left")
        self.summary.pack(fill="x", anchor="w")
        self.body = tk.Text(self, height=height, wrap="word", relief="flat", font=("Segoe UI", 9),
                            background=self._bg(), padx=2, pady=4, cursor="arrow")
        self.body.tag_configure("label", font=("Segoe UI", 9, "bold"))
        self.body.tag_configure("para", spacing3=6)
        self.body.configure(state="disabled")
        self.body.bind("<Configure>", lambda _e: self._fit())
        self.bind("<Configure>", lambda e: self.summary.configure(wraplength=max(200, e.width - 20)))

    def _bg(self) -> str:
        try:
            return ttk.Style(self).lookup("TFrame", "background") or "SystemButtonFace"
        except tk.TclError:
            return "#f0f0f0"

    def show(self, entry: HelpEntry | None):
        self.entry = entry
        if entry is None:
            self.title.configure(text="")
            self.summary.configure(text="")
            self.more.pack_forget()
            self.body.pack_forget()
            return
        self.title.configure(text=entry.title)
        self.summary.configure(text=entry.summary)
        self.body.configure(state="normal")
        self.body.delete("1.0", "end")
        if entry.details:
            self.body.insert("end", entry.details.strip() + "\n", "para")
        for label, value in entry.facts:
            self.body.insert("end", f"{label}: ", "label")
            self.body.insert("end", f"{value}\n")
        self.body.configure(state="disabled")
        if entry.has_more:
            self.more.pack(side="left", padx=8)
        else:
            self.more.pack_forget()
        self._apply()

    def toggle(self):
        self.expanded = not self.expanded
        self._apply()

    def _apply(self):
        show = self.expanded and self.entry is not None and self.entry.has_more
        self.more.configure(text="Less ▾" if show else "More ▸")
        if show:
            self.body.pack(fill="x")
            self.after_idle(self._fit)
        else:
            self.body.pack_forget()


    def _fit(self):
        """Size the details box to its text (up to max_lines)."""
        try:
            n = self.body.count("1.0", "end", "displaylines")
            n = n[0] if isinstance(n, tuple) else n
        except tk.TclError:
            return
        want = max(2, min(self.max_lines, n or 1))   # includes one spare line for paragraph spacing
        if int(self.body.cget("height")) != want:
            self.body.configure(height=want)


def popup(master: tk.Widget, entry: HelpEntry):
    """A small window with the whole entry, already expanded."""
    win = tk.Toplevel(master)
    win.title(entry.title)
    win.transient(master.winfo_toplevel())
    win.resizable(True, True)
    panel = InfoPanel(win, padding=12, height=10)
    panel.expanded = True
    panel.pack(fill="both", expand=True)
    panel.summary.configure(wraplength=440)
    panel.show(entry)
    ttk.Button(win, text="Close", command=win.destroy).pack(anchor="e", padx=12, pady=(0, 10))
    win.bind("<Escape>", lambda _e: win.destroy())
    win.update_idletasks()
    x = master.winfo_pointerx() + 10
    y = master.winfo_pointery() + 10
    win.geometry(f"480x{min(420, max(180, win.winfo_reqheight()))}+{x}+{y}")
    win.focus_set()
    return win


def info_button(parent: tk.Widget, entry_fn: Callable[[], HelpEntry]) -> tk.Label:
    """A clickable ⓘ that shows the summary on hover and everything on click."""
    lbl = tk.Label(parent, text="ⓘ", fg=LINK, cursor="hand2", font=("Segoe UI", 11))
    lbl.bind("<Button-1>", lambda _e: popup(parent, entry_fn()))
    tip(lbl, entry_fn, more=False)
    return lbl
