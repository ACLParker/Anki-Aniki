"""Low-level keyboard hook: swallows the shortcuts that leave the allowed programs,
and reports the lock's own two (the emergency hatch, the volume mixer).

Runs on its own thread with its own message loop, so a busy UI thread never
delays keystrokes. The callback only reads a few flags; anything that takes
time is handed to the UI thread through `events`.

Cannot be blocked from user mode, by design of Windows: Ctrl+Alt+Del and Win+L.
"""
from __future__ import annotations

import ctypes
import queue
import threading
from ctypes import wintypes

from . import win32

VK = {"shift": 0x10, "ctrl": 0x11, "control": 0x11, "alt": 0x12, "win": 0x5B}
VK_TAB, VK_ESCAPE, VK_LWIN, VK_RWIN = 0x09, 0x1B, 0x5B, 0x5C


def parse_hotkey(text: str, fallback: bool = True) -> tuple[frozenset[int], int] | None:
    """'ctrl+alt+shift+f12' -> ({ctrl, alt, shift}, VK_F12). Something unreadable falls
    back to that default, or gives None with fallback=False (an optional hotkey: off)."""
    mods, key = set(), 0
    for part in (text or "").lower().replace(" ", "").split("+"):
        if part in VK:
            mods.add(VK[part])
        elif len(part) >= 2 and part[0] == "f" and part[1:].isdigit() and 1 <= int(part[1:]) <= 24:
            key = 0x70 + int(part[1:]) - 1
        elif len(part) == 1 and part.isalnum():
            key = ord(part.upper())
    if not key or not mods:
        return (frozenset((0x11, 0x12, 0x10)), 0x7B) if fallback else None
    return frozenset(mods), key


def _down(vk: int) -> bool:
    return bool(win32.user32.GetAsyncKeyState(vk) & 0x8000)


class KeyHook(threading.Thread):
    def __init__(self, hatch_hotkey: str, mixer_hotkey: str = "") -> None:
        super().__init__(daemon=True, name="aniki-keyhook")
        self.active = False                    # False: every key passes untouched
        self.events: queue.SimpleQueue = queue.SimpleQueue()
        self.hatch_mods, self.hatch_key = parse_hotkey(hatch_hotkey)
        self.mixer = parse_hotkey(mixer_hotkey, fallback=False)
        self.installed = threading.Event()
        self.ok = False
        self._tid = 0
        self._swallowed: set[int] = set()
        self._proc = win32.HOOKPROC(self._callback)   # must outlive the hook

    def run(self) -> None:
        self._tid = win32.kernel32.GetCurrentThreadId()
        hook = win32.user32.SetWindowsHookExW(
            win32.WH_KEYBOARD_LL, self._proc, win32.kernel32.GetModuleHandleW(None), 0
        )
        self.ok = bool(hook)
        self.installed.set()
        if not hook:
            return
        msg = wintypes.MSG()
        try:
            while win32.user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
        finally:
            win32.user32.UnhookWindowsHookEx(hook)

    def stop(self) -> None:
        self.active = False
        if self._tid:
            win32.user32.PostThreadMessageW(self._tid, win32.WM_QUIT, 0, 0)

    def _callback(self, code, wparam, lparam):
        try:
            if code == 0 and self.active:
                vk = ctypes.cast(lparam, ctypes.POINTER(win32.KBDLLHOOKSTRUCT)).contents.vkCode
                pressed = wparam in (win32.WM_KEYDOWN, win32.WM_SYSKEYDOWN)
                if pressed:
                    if self._should_block(vk):
                        self._swallowed.add(vk)
                        return 1
                elif vk in self._swallowed:      # swallow the release of what we swallowed
                    self._swallowed.discard(vk)
                    return 1
        except Exception:
            pass                                 # never let a bug here eat the keyboard
        return win32.user32.CallNextHookEx(None, code, wparam, lparam)

    def _should_block(self, vk: int) -> bool:
        if vk in (VK_LWIN, VK_RWIN):                       # Start, Win+D, Win+Tab, Win+R ...
            return True
        alt, ctrl = _down(0x12), _down(0x11)
        if vk == VK_TAB and alt:                           # Alt+Tab: we cycle allowed windows
            self.events.put("cycle")
            return True
        if vk == VK_ESCAPE and (alt or ctrl):              # Alt+Esc, Ctrl+Esc, Ctrl+Shift+Esc
            return True
        if vk == self.hatch_key and all(_down(m) for m in self.hatch_mods):
            self.events.put("hatch")
            return True
        if self.mixer and vk == self.mixer[1] and all(_down(m) for m in self.mixer[0]):
            self.events.put("mixer")
            return True
        return False
