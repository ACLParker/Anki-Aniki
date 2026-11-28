"""What sits behind Anki and foobar during a lock: one borderless window per monitor.

By default that is a plain black canvas. Anything you want drawn on it later
(a timer, a wallpaper, animation) is a *widget*: a module in warden/widgets/
named in config "backdrop" -> "widgets". See widgets/status_line.py for the
whole interface; widgets/clock.py is a second, tiny example.
"""
from __future__ import annotations

import importlib
import tkinter as tk
import traceback

from . import win32


class Backdrop:
    def __init__(self, root: tk.Tk, cfg: dict, log=lambda *_: None) -> None:
        conf = cfg.get("backdrop") or {}
        color = conf.get("color") or "#000000"
        self.hwnds: list[int] = []
        self.tops: list[tk.Toplevel] = []
        self.widgets: list = []
        for index, (x, y, w, h) in enumerate(win32.monitors()):
            top = tk.Toplevel(root)
            top.overrideredirect(True)
            top.configure(bg=color)
            top.geometry("%dx%d+%d+%d" % (w, h, x, y))
            canvas = tk.Canvas(top, bg=color, highlightthickness=0, bd=0, cursor="arrow")
            canvas.pack(fill="both", expand=True)
            top.update_idletasks()
            hwnd = win32.user32.GetAncestor(top.winfo_id(), win32.GA_ROOT)
            # NOACTIVATE: a click on the void neither takes focus nor jumps in front of Anki
            win32.add_ex_style(hwnd, win32.WS_EX_NOACTIVATE | win32.WS_EX_TOOLWINDOW)
            win32.user32.SetWindowPos(hwnd, win32.HWND_TOPMOST, x, y, w, h,
                                      win32.SWP_NOACTIVATE | win32.SWP_SHOWWINDOW)
            self.tops.append(top)
            self.hwnds.append(hwnd)
            for name in conf.get("widgets") or []:
                try:
                    module = importlib.import_module("warden.widgets.%s" % name)
                    self.widgets.append(module.Widget(canvas, index, w, h, cfg))
                except Exception:
                    log("backdrop widget %r failed to load:\n%s" % (name, traceback.format_exc()))

    def update(self, state: dict) -> None:
        for widget in self.widgets:
            try:
                widget.update(state)
            except Exception:
                pass

    def raise_all(self) -> None:
        for hwnd in self.hwnds:
            win32.set_topmost(hwnd, True)

    def destroy(self) -> None:
        for top in self.tops:
            try:
                top.destroy()
            except tk.TclError:
                pass
        self.tops, self.hwnds, self.widgets = [], [], []
