"""Backdrop widget (off by default): time locked, top-right of the primary monitor.

Enable with  "backdrop": {"widgets": ["status_line", "clock"]}  in config.json.
The interface is described in status_line.py.
"""
from __future__ import annotations


class Widget:
    def __init__(self, canvas, monitor_index: int, width: int, height: int, cfg: dict) -> None:
        self.canvas = canvas
        self.item = None
        if monitor_index == 0:
            self.item = canvas.create_text(width - 40, 36, anchor="ne", fill="#4d4c48",
                                           font=("Segoe UI", 20), text="")

    def update(self, state: dict) -> None:
        if self.item is not None:
            minutes, seconds = divmod(int(state["elapsed"]), 60)
            self.canvas.itemconfigure(self.item, text="%d:%02d" % (minutes, seconds))
