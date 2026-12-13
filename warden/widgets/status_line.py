"""Backdrop widget: one dim line of text at the bottom of the primary monitor.

It shows progress and, on purpose, the emergency-hatch and volume-mixer
shortcuts: the day you need one is the day you will not remember it.

--- The widget interface -----------------------------------------------------
A widget is a module in this folder with a class named `Widget`:

    Widget(canvas, monitor_index, width, height, cfg)
        One instance is created per monitor. `canvas` is a tkinter.Canvas that
        fills that monitor (0 is the primary). Draw whatever you like on it.

    update(state)
        Called about twice a second with a dict:
          done, goal      new words learned today so far, and the target
          elapsed         seconds since the lock engaged
          message         '' or a short notice ("Waiting for Anki…")
          hotkey          the hatch shortcut, formatted for display
          mixer_hotkey    the volume-mixer shortcut, formatted; '' when it is off

Turn widgets on and off in config.json:  "backdrop": {"widgets": ["status_line"]}
"""
from __future__ import annotations

FONT = ("Segoe UI", 11)
DIM = "#4d4c48"
NOTICE = "#c3c2b7"


class Widget:
    def __init__(self, canvas, monitor_index: int, width: int, height: int, cfg: dict) -> None:
        self.canvas = canvas
        self.primary = monitor_index == 0
        if self.primary:
            self.line = canvas.create_text(width // 2, height - 28, fill=DIM, font=FONT, text="")
            self.notice = canvas.create_text(width // 2, height - 58, fill=NOTICE, font=FONT, text="")

    def update(self, state: dict) -> None:
        if not self.primary:
            return
        text = "Anki Aniki   ·   %d / %d new words   ·   %s opens the emergency hatch" % (
            min(state["done"], state["goal"]), state["goal"], state["hotkey"])
        if state.get("mixer_hotkey"):
            text += "   ·   %s the volume mixer" % state["mixer_hotkey"]
        self.canvas.itemconfigure(self.line, text=text)
        self.canvas.itemconfigure(self.notice, text=state.get("message") or "")
