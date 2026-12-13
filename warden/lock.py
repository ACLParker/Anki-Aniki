"""One lock session: black out every monitor, keep only the allowed programs
reachable, and let go when the Anki add-on reports the goal is met.

How the lock holds
  * A borderless always-on-top window covers each monitor (taskbar included).
  * Windows of the allowed programs are made always-on-top too, so they sit
    above the black. Everything else is still running, but underneath.
    The one exception is the Anki Aniki dashboard: it is an Anki window, but
    it stays under the black with the rest. Quizzes are for after the reviews.
  * Ten times a second: if any other program has the keyboard focus, our
    stack is re-raised and focus goes back to the last allowed window.
  * A keyboard hook swallows Win, Alt+Tab, Alt+Esc and Ctrl(+Shift)+Esc.
    Alt+Tab instead cycles between the allowed windows.
  * The mixer hotkey opens the Windows volume mixer, which is let through like
    an allowed program: a video left playing elsewhere can be muted from it.

How it lets go
  * the day's new words learned (the add-on counts them; see addon/stats.py),
    or nothing left to study in the deck today
  * the emergency hatch (hotkey, then type the phrase)
  * a fault: the deck doesn't exist, or the add-on never answers
  * this process dying: the hook and the windows die with it
"""
from __future__ import annotations

import os
import subprocess
import time
import tkinter as tk
import winreg

import aniki_common as common

from . import tkwin, win32
from .backdrop import Backdrop
from .keyhook import KeyHook

TICK_MS = 100
STATUS_EVERY_S = 0.5
STATUS_FRESH_MS = 6000
EXHAUSTED_POLLS = 6            # consecutive "nothing left" reports before believing it
ANKI_RELAUNCH_S = 30
FAULT_DECK_S = 15              # deck missing for this long -> release
FAULT_SILENT_S = 300           # add-on silent this long while Anki is open -> release
TASKBAR_CLASSES = ("Shell_TrayWnd", "Shell_SecondaryTrayWnd")
TOPMOST_PATH = os.path.join(common.DATA_DIR, "topmost.json")
APPS_PATH = os.path.join(common.DATA_DIR, "apps.json")     # where the allowed programs live, as last seen
APP_PATHS_KEY = "Software\\Microsoft\\Windows\\CurrentVersion\\App Paths"
UNCOVERED_S = 2.0              # the black may be out of place this long before it is forced on top
MIXER_EXE = "sndvol.exe"       # the Windows volume mixer: always let through, opened by the mixer hotkey
MIXER_WAIT_S = 8               # how long a just-opened mixer is waited for, to hand it the keyboard


def pretty_hotkey(text: str) -> str:
    return " + ".join(part.strip().capitalize() for part in text.split("+"))


class LockSession:
    def __init__(self, cfg: dict, row: dict, log, test_seconds: float | None = None) -> None:
        self.cfg = cfg
        self.row = row
        self.log = log
        self.test_seconds = test_seconds
        self.goal = int(row["goal"])
        self.deck = row["deck"] or cfg["deck"]
        self.allowed = {a.lower() for a in cfg["allowed_apps"]} | {MIXER_EXE}
        self.anki_name = cfg["allowed_apps"][0].lower()
        self.own_pid = os.getpid()
        self.outcome: str | None = None
        self.done = int(row["done"] or 0)
        self.strays = int(row["strays"] or 0)
        self.message = "Waiting for Anki…"
        self.last_fg = None
        self.last_stray = (None, 0.0)
        self.last_raise = 0.0
        self.last_status_poll = 0.0
        self.last_launch = 0.0
        self.last_cache_flush = time.monotonic()
        self.exhausted_polls = 0
        self.deck_missing_since: float | None = None
        self.silent_since: float | None = None
        self.started_mono = time.monotonic()
        self.elapsed_before = max(0.0, (common.now_ms() - int(row["started"])) / 1000)
        # windows we turned always-on-top and must turn back (survives a crash of this process)
        self.made_topmost: set[int] = set(common.read_json(TOPMOST_PATH, []) or [])
        self.hatch_win: tk.Toplevel | None = None
        self.errors = 0
        self.allowed_now: list[int] = []
        self.anki_shown_once = False
        self.companions_checked = False
        self.all_minimized = False
        self.hatch_hwnd = None
        self.uncovered_since: float | None = None
        self.uncovered_logged = False
        self.last_forced = 0.0
        self.parked_logged = False
        self.mixer_until = 0.0
        self.allowed_before: set[int] | None = None

    # ------------------------------------------------------------------ run
    def run(self) -> str:
        win32.set_dpi_aware()
        self.root = tk.Tk()
        self.root.withdraw()
        # must be the first window: see tkwin for why the black would otherwise open underneath
        self.decoy_hwnd = tkwin.make_decoy(self.root)
        self.backdrop = Backdrop(self.root, self.cfg, self.log)
        # somewhere harmless for the keyboard focus to rest while Anki is still starting
        self.sink = tk.Toplevel(self.root)
        self.sink.overrideredirect(True)
        self.sink.geometry("1x1+0+0")
        self.sink.configure(bg="#000000")
        self.sink.update_idletasks()
        self.sink_hwnd = tkwin.hwnd_of(self.sink)
        win32.add_ex_style(self.sink_hwnd, win32.WS_EX_TOOLWINDOW)
        win32.set_topmost(self.sink_hwnd, True)

        self.hook = self._start_hook()
        self._publish(active=True)
        self.log("lock %s engaged (goal %d new words, deck %r, %d monitors, hook %s)" % (
            self.row["id"], self.goal, self.deck, len(self.backdrop.hwnds),
            "ok" if self.hook.ok else "FAILED"))
        try:
            self.root.after(0, self._tick)
            self.root.mainloop()
        finally:
            self._cleanup()
        return self.outcome or "fault"

    def _start_hook(self) -> KeyHook:
        hook = KeyHook(self.cfg["hatch_hotkey"], self.cfg.get("mixer_hotkey") or "")
        hook.start()
        hook.installed.wait(3)
        hook.active = True
        return hook

    def _publish(self, active: bool) -> None:
        common.write_json(common.LOCK_PATH, {
            "active": active, "id": self.row["id"], "kind": self.row["kind"],
            "started": int(self.row["started"]), "goal": self.goal, "deck": self.deck,
            "outcome": None if active else self.outcome, "done": self.done,
        })

    def _cleanup(self) -> None:
        try:
            self.hook.stop()
        except Exception:
            pass
        for hwnd in list(self.made_topmost):
            if win32.user32.IsWindow(hwnd):
                win32.set_topmost(hwnd, False)
        self.made_topmost.clear()
        try:
            os.remove(TOPMOST_PATH)
        except OSError:
            pass
        try:
            self.backdrop.destroy()
            self.root.destroy()
        except Exception:
            pass
        if self.outcome:
            self._save_row(final=True)
            self._publish(active=False)
        self.log("lock %s released: %s (%d/%d, %d strays)" % (
            self.row["id"], self.outcome, self.done, self.goal, self.strays))

    def _save_row(self, final: bool = False) -> None:
        try:
            con = common.open_db()
            with con:
                if final:
                    con.execute("update locks set done=?, strays=?, ended=?, outcome=? where id=?",
                                (self.done, self.strays, common.now_ms(), self.outcome, self.row["id"]))
                else:
                    con.execute("update locks set done=?, strays=? where id=?",
                                (self.done, self.strays, self.row["id"]))
            con.close()
        except Exception as exc:
            self.log("could not save lock row: %r" % (exc,))

    def finish(self, outcome: str) -> None:
        if self.outcome is None:
            self.outcome = outcome
            self.hook.active = False
            self.root.quit()

    # ----------------------------------------------------------------- tick
    def _tick(self) -> None:
        try:
            self._enforce()
            self.errors = 0
        except Exception as exc:                      # a bug must not leave a frozen black screen
            self.errors += 1
            if self.errors in (1, 10):
                self.log("tick error: %r" % (exc,))
            if self.errors >= 50:                     # five seconds of nothing but errors
                self.finish("fault")
        try:                                          # the hatch must work even if the rest is broken
            while not self.hook.events.empty():
                event = self.hook.events.get_nowait()
                if event == "cycle":
                    self._cycle(self.allowed_now)
                elif event == "hatch":
                    self._open_hatch()
                elif event == "mixer":
                    self._open_mixer()
        except Exception as exc:
            self.log("event error: %r" % (exc,))
        if self.test_seconds is not None and time.monotonic() - self.started_mono >= self.test_seconds:
            self.finish("test")
        if self.outcome is None:
            self.root.after(TICK_MS, self._tick)

    def _enforce(self) -> None:
        now = time.monotonic()
        user32 = win32.user32
        if now - self.last_cache_flush > 30:          # pids get reused
            win32._exe_cache.clear()
            self.last_cache_flush = now
            self._remember_paths(self.allowed_now)
        if not self.hook.is_alive():
            self.log("keyboard hook thread died; restarting it")
            self.hook = self._start_hook()
        if tkwin.park_activation(self.decoy_hwnd) and not self.parked_logged:
            self.parked_logged = True
            self.log("one of the lock's own windows had been activated in the background; released it")

        windows = win32.top_level_windows()           # front to back
        allowed: list[int] = []
        anki_running = False
        for hwnd in windows:
            pid, _ = win32.window_pid_tid(hwnd)
            if pid == self.own_pid:
                continue
            exe = win32.exe_of_pid(pid)
            if exe in self.allowed:
                if exe == self.anki_name:
                    anki_running = True
                if user32.IsWindowVisible(hwnd) and not self._set_aside(hwnd, exe):
                    allowed.append(hwnd)
        # A window that opens mid-lock goes in front of the other allowed windows, as a new
        # window normally does. One shown without the focus (the notepad) would otherwise be
        # lifted above the black *behind* the others, and stay hidden under a big foobar window.
        appeared = [h for h in allowed if h not in self.allowed_before] if self.allowed_before is not None else []
        self.allowed_before = set(allowed)
        if appeared:
            allowed = appeared + [h for h in allowed if h not in appeared]
        self.allowed_now = allowed

        mains = self._switchable(allowed)
        if not self.companions_checked:
            self.companions_checked = True
            self._remember_paths(allowed)
            if self.elapsed_before < 10:              # not when resuming after a restart
                self._start_companions(mains)
        if not self.anki_shown_once:
            # the lock opens on Anki's main window, wherever the focus was and even if it was minimized
            main = self._anki_main(mains, lenient=now - self.started_mono > 15)
            if main:
                self.anki_shown_once = True
                self.last_fg = main
                win32.force_foreground(main)          # also restores it when minimized
        self.all_minimized = bool(mains) and all(user32.IsIconic(h) for h in mains)
        if self.mixer_until:
            mixer = self._mixer_window(allowed)
            if mixer:
                self.mixer_until = 0.0
                self.last_fg = mixer
                win32.force_foreground(mixer)
            elif now > self.mixer_until:
                self.mixer_until = 0.0
                self.log("the volume mixer was started but no window of it appeared")

        if not anki_running and now - self.last_launch > ANKI_RELAUNCH_S:
            self.last_launch = now
            self._launch_anki()

        # the black over everything, the allowed programs over the black
        sunk = any(not win32.ex_style(h) & win32.WS_EX_TOPMOST for h in self.backdrop.hwnds)
        if sunk or appeared or self._out_of_order(windows, allowed):
            self._arrange(allowed, now)

        # who has the keyboard?
        fg = user32.GetForegroundWindow()
        if fg:
            pid, _ = win32.window_pid_tid(fg)
            if pid == self.own_pid:
                # One of our own windows has the focus (the sink, say). Hand it to a real window.
                home = self._home(allowed)
                if fg != home and fg != self.hatch_hwnd:
                    win32.force_foreground(home)
            elif fg in allowed:
                if user32.IsIconic(fg):
                    # just minimized and still holding the keyboard: pass the focus on
                    win32.force_foreground(self._home(allowed))
                else:
                    self.last_fg = fg
            elif win32.exe_of_pid(pid) in self.allowed:
                # a window we keep under the black (the dashboard): back to the review, no stray counted
                if user32.IsWindowVisible(fg):
                    win32.force_foreground(self._home(allowed))
            else:
                self._push_away(fg, allowed, now)

        # anything that climbed over the black (the taskbar likes to)
        intruder = self._intruder_above(windows, set(allowed))
        if intruder and now - self.last_raise > 0.25:
            self._arrange(allowed, now)
        self._watch_cover(now, sunk, intruder)

        if now - self.last_status_poll >= STATUS_EVERY_S:
            self.last_status_poll = now
            self._poll_status(now, anki_visible=any(
                win32.exe_of_pid(win32.window_pid_tid(h)[0]) == self.anki_name for h in allowed))
            elapsed = self.elapsed_before + (now - self.started_mono)
            self.backdrop.update({
                "done": self.done, "goal": self.goal, "elapsed": elapsed,
                "message": self.message or (
                    "Everything is minimized. Alt + Tab brings a window back." if self.all_minimized else ""),
                "hotkey": pretty_hotkey(self.cfg["hatch_hotkey"]),
                "mixer_hotkey": pretty_hotkey(self.cfg["mixer_hotkey"]) if self.cfg.get("mixer_hotkey") else "",
            })

    def _set_aside(self, hwnd, exe: str) -> bool:
        """Windows of an allowed program that stay under the black: the dashboard."""
        return exe == self.anki_name and win32.window_text(hwnd) == common.APP_NAME

    def _anki_main(self, switchable: list[int], lenient: bool = False):
        """Anki's main window, the one reviews happen in ("<profile> - Anki"), as
        opposed to its browser, editor and other windows."""
        mine = [h for h in switchable if win32.exe_of_pid(win32.window_pid_tid(h)[0]) == self.anki_name]
        for hwnd in mine:
            if win32.window_text(hwnd).endswith(" - Anki"):
                return hwnd
        return mine[0] if mine and lenient else None

    def _watch_cover(self, now: float, sunk: bool, intruder) -> None:
        """The black must never stay out of place. If ordinary arranging has not put it
        right within UNCOVERED_S, force it over everything (the allowed programs are
        lifted back above it on the next tick) and say what was in the way."""
        if not sunk and not intruder:
            if self.uncovered_logged:
                self.log("the black is back on top")
            self.uncovered_since, self.uncovered_logged = None, False
            return
        self.uncovered_since = self.uncovered_since or now
        if now - self.uncovered_since < UNCOVERED_S or now - self.last_forced < UNCOVERED_S:
            return
        self.last_forced = now
        tkwin.park_activation(self.decoy_hwnd)
        self.backdrop.raise_all()
        if not self.uncovered_logged:
            self.uncovered_logged = True
            what = "its always-on-top flag was gone" if sunk else "in front of it: %s %s %r" % (
                win32.exe_of_pid(win32.window_pid_tid(intruder)[0]) or "?", win32.class_name(intruder),
                win32.window_text(intruder)[:40])
            self.log("the black was out of place for %.0f s (%s); forced it on top" % (UNCOVERED_S, what))

    # ------------------------------------------------------- allowed programs
    def _remember_paths(self, allowed: list[int]) -> None:
        """Note where the allowed programs live, so a later lock can start them."""
        known = common.read_json(APPS_PATH, {}) or {}
        changed = False
        for hwnd in allowed:
            pid, _ = win32.window_pid_tid(hwnd)
            exe = win32.exe_of_pid(pid)
            path = win32.path_of_pid(pid) if exe and exe not in (self.anki_name, MIXER_EXE) else ""
            if path and known.get(exe) != path:
                known[exe] = path
                changed = True
        if changed:
            common.write_json(APPS_PATH, known)

    def _app_path(self, name: str) -> str | None:
        path = (common.read_json(APPS_PATH, {}) or {}).get(name)
        if path and os.path.exists(path):
            return path
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):      # where installers register
            try:
                with winreg.OpenKey(hive, APP_PATHS_KEY + "\\" + name) as key:
                    path = os.path.expandvars(str(winreg.QueryValueEx(key, None)[0]).strip('"'))
                if os.path.exists(path):
                    return path
            except OSError:
                pass
        return None

    def _start_companions(self, mains: list[int]) -> None:
        """As the lock engages, open the other allowed programs that have no window
        (not running, or tucked away in the tray). Once: closing them later is your call."""
        have = {win32.exe_of_pid(win32.window_pid_tid(h)[0]) for h in mains}
        for name in self.cfg["allowed_apps"][1:]:
            name = name.lower()
            if name in have:
                continue
            path = self._app_path(name)
            if not path:
                self.log("%s is not open and its location is unknown; not starting it" % name)
                continue
            try:
                subprocess.Popen([path], cwd=os.path.dirname(path), close_fds=True,
                                 creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
                self.log("started %s" % name)
            except OSError as exc:
                self.log("could not start %s: %r" % (name, exc))

    def _launch_anki(self) -> None:
        exe = self.cfg["anki_exe"]
        if not os.path.exists(exe):
            self.message = "Anki was not found at %s — set anki_exe in config.json" % exe
            return
        try:
            subprocess.Popen([exe], cwd=os.path.dirname(exe), close_fds=True,
                             creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
            self.log("launched Anki")
        except OSError as exc:
            self.log("could not launch Anki: %r" % (exc,))

    def _mixer_window(self, allowed: list[int]):
        """The mixer's main window: its main window if it has one, else any titled one."""
        mine = [h for h in allowed if win32.exe_of_pid(win32.window_pid_tid(h)[0]) == MIXER_EXE
                and win32.window_text(h) and win32.has_area(h)]
        mains = self._switchable(mine)
        return (mains or mine or [None])[0]

    def _open_mixer(self) -> None:
        """The volume mixer, in front: brought back if it is open, started if not."""
        mixer = self._mixer_window(self.allowed_now)
        if mixer:
            self.last_fg = mixer
            win32.force_foreground(mixer)             # also restores it when minimized
            return
        if self.mixer_until:                          # already on its way
            return
        windir = os.environ.get("SystemRoot") or r"C:\Windows"
        # Sysnative: the real System32 even when this Python is 32-bit
        for folder in ("Sysnative", "System32"):
            path = os.path.join(windir, folder, "SndVol.exe")
            if os.path.exists(path):
                break
        else:
            self.log("the volume mixer (SndVol.exe) was not found")
            return
        try:
            subprocess.Popen([path], close_fds=True,
                             creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
            self.mixer_until = time.monotonic() + MIXER_WAIT_S
            self.log("opened the volume mixer")
        except OSError as exc:
            self.log("could not open the volume mixer: %r" % (exc,))

    def _intruder_above(self, windows: list[int], allowed: set[int]):
        """A foreign, visible, clickable window in front of any backdrop, or None."""
        backdrops = set(self.backdrop.hwnds)
        remaining = len(backdrops)
        for hwnd in windows:
            if hwnd in backdrops:
                remaining -= 1
                if remaining == 0:
                    return None
                continue
            if hwnd in allowed or not win32.user32.IsWindowVisible(hwnd):
                continue
            pid, _ = win32.window_pid_tid(hwnd)
            if pid == self.own_pid or not win32.has_area(hwnd) or win32.is_cloaked(hwnd):
                continue
            if win32.class_name(hwnd) in TASKBAR_CLASSES:
                return hwnd
            # leave input-method popups, volume flyouts and click-through overlays alone
            if win32.ex_style(hwnd) & (win32.WS_EX_NOACTIVATE | win32.WS_EX_TRANSPARENT):
                continue
            return hwnd
        return None

    def _out_of_order(self, windows: list[int], allowed: list[int]) -> bool:
        """True when an allowed window is not always-on-top yet, or sits behind a backdrop."""
        if not allowed:
            return False
        live = {h for h in allowed if not win32.user32.IsIconic(h)}
        if any(not win32.ex_style(h) & win32.WS_EX_TOPMOST for h in live):
            return True
        backdrops = set(self.backdrop.hwnds)
        passed_backdrop = False
        for hwnd in windows:                          # front to back
            if hwnd in backdrops:
                passed_backdrop = True
            elif passed_backdrop and hwnd in live:
                return True
        return False

    def _arrange(self, allowed: list[int], now: float) -> None:
        """Put the windows in the one order that works, front to back:
        hatch dialog, focus sink, allowed programs, backdrops, everything else.

        Each window is placed explicitly *behind* the previous one. Asking Windows
        to make another program's window always-on-top while that program is in
        the background sets the flag but leaves the window where it was; an
        explicit position is honoured.

        A window only becomes the reference for the next one once it really is in
        the always-on-top band. Placing a backdrop behind a window that is not
        would take the backdrop out of that band, underneath everything."""
        self.last_raise = now
        flags = win32.SWP_NOMOVE | win32.SWP_NOSIZE | win32.SWP_NOACTIVATE
        user32 = win32.user32
        win32.set_topmost(self.sink_hwnd, True)       # our own window: always allowed to go first
        prev = self.sink_hwnd
        changed = False
        for hwnd in allowed:                          # already front to back: their own order is kept
            if user32.IsIconic(hwnd):
                continue
            if not win32.ex_style(hwnd) & win32.WS_EX_TOPMOST:
                win32.set_topmost(hwnd, True)
                if hwnd not in self.made_topmost:
                    self.made_topmost.add(hwnd)
                    changed = True
            user32.SetWindowPos(hwnd, prev, 0, 0, 0, 0, flags)
            if win32.ex_style(hwnd) & win32.WS_EX_TOPMOST:
                prev = hwnd
        for hwnd in self.backdrop.hwnds:
            user32.SetWindowPos(hwnd, prev, 0, 0, 0, 0, flags)
            if win32.ex_style(hwnd) & win32.WS_EX_TOPMOST:
                prev = hwnd
            else:
                # Black over everything is the safe side. The allowed windows are
                # lifted above it again on the next tick.
                win32.set_topmost(hwnd, True)
        if self.hatch_hwnd:
            win32.set_topmost(self.hatch_hwnd, True)
        if changed:
            common.write_json(TOPMOST_PATH, sorted(self.made_topmost))

    def _push_away(self, fg, allowed: list[int], now: float) -> None:
        fresh = self.last_stray[0] != fg or now - self.last_stray[1] > 2
        if fresh:
            self.strays += 1
            self.log("pushed away: %s %r" % (
                win32.exe_of_pid(win32.window_pid_tid(fg)[0]) or "?", win32.window_text(fg)[:60]))
            self._save_row()
        self.last_stray = (fg, now)
        self._arrange(allowed, now)
        home = self._home(allowed)
        if not win32.force_foreground(home) and fresh:
            self.log("could not move focus to %r yet" % (win32.window_text(home)[:40],))

    def _home(self, allowed: list[int]):
        """The window focus should return to."""
        if self.hatch_hwnd:
            return self.hatch_hwnd
        # A minimized window is never "home": minimizing is the user's choice, and
        # handing focus back to it would pop it straight up again. Alt+Tab restores it.
        is_min = win32.user32.IsIconic
        if self.last_fg in allowed and not is_min(self.last_fg):
            return self.last_fg
        shown = [h for h in self._switchable(allowed) if not is_min(h)]
        return self._anki_main(shown, lenient=True) or (shown[0] if shown else self.sink_hwnd)

    def _switchable(self, allowed: list[int]) -> list[int]:
        """Main windows: unowned, titled, not tool windows."""
        return [h for h in allowed
                if not win32.user32.GetWindow(h, win32.GW_OWNER)
                and not win32.ex_style(h) & win32.WS_EX_TOOLWINDOW
                and win32.window_text(h)]

    def _cycle(self, allowed: list[int]) -> None:
        """Our own Alt+Tab, limited to the allowed programs."""
        ring = sorted(self._switchable(allowed))
        if not ring:
            return
        fg = win32.user32.GetForegroundWindow()
        nxt = ring[(ring.index(fg) + 1) % len(ring)] if fg in ring else ring[0]
        win32.force_foreground(nxt)
        self.last_fg = nxt

    # --------------------------------------------------------------- status
    def _poll_status(self, now: float, anki_visible: bool) -> None:
        st = common.read_json(common.STATUS_PATH) or {}
        fresh = (common.now_ms() - int(st.get("heartbeat") or 0) < STATUS_FRESH_MS
                 and st.get("lock_id") == self.row["id"])
        if not fresh or not st.get("ready"):
            self.exhausted_polls = 0
            if anki_visible:
                self.silent_since = self.silent_since or now
                waited = now - self.silent_since
                if waited > 20:
                    self.message = ("Anki is open but the Anki Aniki add-on is not answering. "
                                    "Restart Anki; if that does not help, use the hatch.")
                if waited > FAULT_SILENT_S:
                    self.log("add-on silent for %ds with Anki open: releasing as fault" % waited)
                    self.finish("fault")
            else:
                self.silent_since = None
                self.message = "Waiting for Anki…"
            return
        self.silent_since = None
        if not st.get("deck_found"):
            self.deck_missing_since = self.deck_missing_since or now
            self.message = "Deck “%s” does not exist in Anki." % self.deck
            if now - self.deck_missing_since > FAULT_DECK_S:
                self.log("deck %r not found: releasing as fault" % self.deck)
                self.finish("fault")
            return
        self.deck_missing_since = None
        self.message = ""
        done = int(st.get("done") or 0)
        if done != self.done:
            self.done = done
            self._save_row()
        if done >= self.goal:
            self.finish("completed")
        elif st.get("exhausted"):
            self.exhausted_polls += 1
            if self.exhausted_polls >= EXHAUSTED_POLLS:
                self.finish("exhausted")
        else:
            self.exhausted_polls = 0

    # ---------------------------------------------------------------- hatch
    def _open_hatch(self) -> None:
        if self.hatch_win is not None:
            win32.force_foreground(self.hatch_hwnd)
            return
        phrase = self.cfg["hatch_phrase"]
        mons = win32.monitors()
        mx, my, mw_, mh = mons[0] if mons else (0, 0, 1280, 720)
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.configure(bg="#1a1a19", highlightbackground="#383835", highlightthickness=1)
        frame = tk.Frame(win, bg="#1a1a19", padx=28, pady=24)
        frame.pack()
        tk.Label(frame, text="Emergency hatch", bg="#1a1a19", fg="#f0efec",
                 font=("Segoe UI", 15, "bold")).pack(anchor="w")
        tk.Label(frame, justify="left", wraplength=520, bg="#1a1a19", fg="#c3c2b7", font=("Segoe UI", 10),
                 text="Type the sentence below exactly, then press Enter. This ends today's lock "
                      "and is recorded in your history. Esc goes back to studying.").pack(anchor="w", pady=(6, 14))
        tk.Label(frame, text=phrase, bg="#1a1a19", fg="#f0efec", wraplength=520, justify="left",
                 font=("Segoe UI", 12)).pack(anchor="w")
        entry = tk.Entry(frame, width=58, font=("Segoe UI", 12), bg="#0d0d0d", fg="#f0efec",
                         insertbackground="#f0efec", relief="flat", highlightthickness=1,
                         highlightbackground="#383835", highlightcolor="#3987e5")
        entry.pack(anchor="w", pady=(12, 6), ipady=6)
        note = tk.Label(frame, text="", bg="#1a1a19", fg="#898781", font=("Segoe UI", 9))
        note.pack(anchor="w")

        def close(_event=None):
            self.hatch_win = None
            self.hatch_hwnd = None
            win.destroy()
            return "break"

        def submit(_event=None):
            if entry.get().strip() == phrase.strip():
                self.log("hatch phrase accepted")
                close()
                self.finish("escaped")
            else:
                note.configure(text="That does not match. Check capitals and spacing.")
            return "break"

        for seq in ("<<Paste>>", "<Control-v>", "<Control-V>", "<Shift-Insert>", "<Button-3>", "<Button-2>"):
            entry.bind(seq, lambda _e: "break")       # typed, not pasted: the friction is the point
        entry.bind("<Return>", submit)
        win.bind("<Escape>", close)
        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        win.geometry("+%d+%d" % (mx + (mw_ - w) // 2, my + (mh - h) // 2))
        win.update_idletasks()
        self.hatch_win = win
        self.hatch_hwnd = tkwin.hwnd_of(win)
        win32.set_topmost(self.hatch_hwnd, True)
        win32.force_foreground(self.hatch_hwnd)
        entry.focus_force()
