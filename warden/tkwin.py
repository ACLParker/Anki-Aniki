"""Making Tk windows behave when this process is in the background.

The warden is always a background process: it starts its windows while the
user is busy in some other program. Two facts collide there:

  * Tk *activates* the first window a program creates.
  * Windows will not restack the active window of a background process. Asking
    for always-on-top is accepted and silently ignored, so the window stays
    wherever it was born: underneath everything the user has open.

So the first window must be one that doesn't matter. `make_decoy` creates it;
`park_activation` moves the activation back onto it if it ever wanders to a
window that does matter.
"""
from __future__ import annotations

import os
import tkinter as tk

from . import win32

OFFSCREEN = -32000


def hwnd_of(top: tk.Misc) -> int:
    return win32.user32.GetAncestor(top.winfo_id(), win32.GA_ROOT)


def make_decoy(root: tk.Tk) -> int:
    """Create the throwaway first window. Call before any other window exists."""
    decoy = tk.Toplevel(root)
    decoy.overrideredirect(True)
    decoy.geometry("1x1+%d+%d" % (OFFSCREEN, OFFSCREEN))
    decoy.update_idletasks()
    hwnd = hwnd_of(decoy)
    win32.add_ex_style(hwnd, win32.WS_EX_TOOLWINDOW)
    return hwnd


def park_activation(decoy_hwnd: int) -> bool:
    """While another program has the keyboard, none of our real windows may be this
    thread's active window. Returns True when it had to move the activation."""
    user32 = win32.user32
    fg = user32.GetForegroundWindow()
    if fg and win32.window_pid_tid(fg)[0] == os.getpid():
        return False                      # we really are in front (the hatch dialog): nothing is stuck
    active = user32.GetActiveWindow()
    if not active or active == decoy_hwnd:
        return False
    user32.SetActiveWindow(decoy_hwnd)
    return True


def float_on_top(hwnd: int, x: int, y: int, w: int, h: int) -> None:
    """Show a window above everything without giving it the keyboard."""
    win32.add_ex_style(hwnd, win32.WS_EX_NOACTIVATE | win32.WS_EX_TOOLWINDOW)
    win32.user32.SetWindowPos(hwnd, win32.HWND_TOPMOST, x, y, w, h,
                              win32.SWP_NOACTIVATE | win32.SWP_SHOWWINDOW)
