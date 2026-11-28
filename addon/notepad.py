"""The notepad: a plain text pad in its own window, for writing kana to yourself.

  * A lock opens it on the monitor named in config "notepad" (the second one by
    default; the primary is 1), next to foobar2000 and away from Anki. It is an
    Anki window, so the warden lets it sit above the black like Anki itself.
    Tools > Anki Aniki notepad opens it any other time.
  * What is written is kept in %APPDATA%\\AnkiAniki\\notepad.txt, so it survives
    closing the window, restarting Anki and restarting the computer.
  * Each time a card's question comes up (Anki showing "Show Answer"), the pad is
    wiped, file included. It is for working things out, not for keeping answers
    where the next card can see them.
"""
from __future__ import annotations

import json
import os
import traceback

from aqt import gui_hooks, mw
from aqt.qt import QAction, QApplication, Qt, QVBoxLayout, QWidget
from aqt.theme import theme_manager
from aqt.utils import restoreGeom, saveGeom
from aqt.webview import AnkiWebView

from . import aniki_common as common
from . import page
from .bridge import bridge

# Not common.APP_NAME: the lock keeps windows with exactly that title (the dashboard) under the black.
TITLE = "Anki Aniki notepad"
GEOM_KEY = "anikiNotepad"

_gen = 0                       # how many times the pad has been wiped; see notepad.js
_window: Notepad | None = None


def read_text() -> str:
    try:
        with open(common.NOTEPAD_PATH, "r", encoding="utf-8") as fh:
            return fh.read()
    except FileNotFoundError:
        return ""
    except (OSError, ValueError):
        traceback.print_exc()
        return ""


def write_text(text: str) -> None:
    """Atomic replace, like the JSON files: a crash mid-write never leaves half a note."""
    common.ensure_data_dir()
    tmp = "%s.%d.tmp" % (common.NOTEPAD_PATH, os.getpid())
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    os.replace(tmp, common.NOTEPAD_PATH)


class Notepad(QWidget):
    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self.setWindowTitle(TITLE)
        self.resize(560, 720)
        self.web = AnkiWebView(parent=self, title="anki aniki notepad")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.web)
        self.web.set_bridge_command(self.on_cmd, self)
        self.web.stdHtml(page.notepad_body("dark" if theme_manager.night_mode else "light", read_text(), _gen))
        restoreGeom(self, GEOM_KEY)

    def on_cmd(self, cmd: str):
        if not cmd.startswith("aniki:"):
            return None
        try:
            _, name, raw = cmd.split(":", 2)
            arg = json.loads(raw) if raw else None
            if name == "note_save" and isinstance(arg, dict) and int(arg.get("gen", -1)) == _gen:
                write_text(str(arg.get("text") or ""))
        except Exception:
            traceback.print_exc()
        return None

    def wipe(self) -> None:
        self.web.eval("window.anikiNote && anikiNote.clear(%d)" % _gen)

    def place_on_monitor(self, number: int) -> None:
        """Onto monitor `number`, numbered like the warden does: the primary first, then
        the others left to right. Where you last put it, if that is on that monitor."""
        screens = _screens()
        if not screens:
            return
        screen = screens[min(number, len(screens)) - 1]
        area = screen.availableGeometry()
        if area.contains(self.geometry().center()):
            return
        w = min(max(self.width(), 360), area.width() - 80)
        h = min(max(self.height(), 300), area.height() - 80)
        self.resize(w, h)
        self.move(area.right() - w - 48, area.top() + (area.height() - h) // 2)

    def hideEvent(self, event) -> None:
        saveGeom(self, GEOM_KEY)
        self.web.eval("window.anikiNote && anikiNote.flush()")
        super().hideEvent(event)


def _screens() -> list:
    app = QApplication.instance()
    primary = app.primaryScreen()
    if primary is None:
        return list(app.screens())
    others = [s for s in app.screens() if s.geometry() != primary.geometry()]
    others.sort(key=lambda s: (s.geometry().x(), s.geometry().y()))
    return [primary] + others


def _get() -> Notepad:
    global _window
    if _window is None:
        _window = Notepad()
    return _window


def open_notepad(*_args) -> None:
    pad = _get()
    pad.showNormal() if pad.isMinimized() else pad.show()
    pad.raise_()
    pad.activateWindow()


def _lock_ready() -> None:
    """A lock has engaged: put the pad on its monitor without taking the keyboard from Anki."""
    cfg = common.load_config()["notepad"]
    if not cfg["open_on_lock"]:
        return
    pad = _get()
    pad.place_on_monitor(cfg["monitor"])
    pad.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    try:
        pad.showNormal() if pad.isMinimized() else pad.show()
    finally:
        pad.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)


def _question_shown(*_args) -> None:
    global _gen
    _gen += 1
    try:
        if os.path.exists(common.NOTEPAD_PATH) and os.path.getsize(common.NOTEPAD_PATH):
            write_text("")
    except OSError:
        traceback.print_exc()
    if _window is not None:
        _window.wipe()


def _close(*_args) -> None:
    global _window
    if _window is not None:
        _window.close()
        _window.deleteLater()
        _window = None


def setup() -> None:
    action = QAction("Anki Aniki notepad", mw)
    action.triggered.connect(open_notepad)
    mw.form.menuTools.addAction(action)
    gui_hooks.reviewer_did_show_question.append(_question_shown)
    gui_hooks.profile_will_close.append(_close)
    bridge.on_lock_ready = _lock_ready
