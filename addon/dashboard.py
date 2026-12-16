"""The dashboard window: an Anki web view fed by stats.py."""
from __future__ import annotations

import hashlib
import json
import os
import re
import traceback

from aqt import gui_hooks, mw
from aqt.qt import QAction, QDialog, QEvent, Qt, QVBoxLayout
from aqt.theme import theme_manager
from aqt.utils import restoreGeom, saveGeom, tooltip
from aqt.webview import AnkiWebView

from . import aniki_common as common
from . import page, stats, zoom
from .bridge import bridge

DAEMON_FRESH_MS = 90_000


def _rows(sql: str) -> list[dict]:
    try:
        con = common.open_db()
        try:
            return [dict(r) for r in con.execute(sql)]
        finally:
            con.close()
    except Exception:
        traceback.print_exc()
        return []


# The stats are the slow part. They are kept until something they are read from changes:
# Anki's collection (answers, card states, notes, decks), aniki.db (locks, quizzes, recall
# times), the settings, or the study day. Opening the window or coming back to it then
# costs a few cheap queries, not a rebuild.
_cache: dict = {"sig": None, "stats": None}


def _signature(col, cfg: dict) -> str:
    rev = col.db.first("select max(id), count(*) from revlog") or (0, 0)
    parts = [
        col.db.scalar("select mod from col"), rev[0], rev[1],
        col.db.scalar("select max(mod) from cards"), col.db.scalar("select max(mod) from notes"),
        json.dumps(cfg, sort_keys=True),
        stats.anki_day(common.now_ms(), int(col.get_config("rollover", 4) or 4)).isoformat(),
    ]
    try:
        st = os.stat(common.DB_PATH)
        parts += [st.st_mtime_ns, st.st_size]
    except OSError:
        parts.append(None)
    return hashlib.sha1(json.dumps(parts, default=str).encode()).hexdigest()[:16]


def _stats(col, cfg: dict, sig: str, force: bool) -> dict:
    if force or _cache["sig"] != sig or _cache["stats"] is None:
        _cache["stats"] = stats.build(
            col.db, cfg,
            rollover=int(col.get_config("rollover", 4) or 4),
            crt=int(col.db.scalar("select crt from col") or 0),
            locks=_rows("select * from locks order by started desc limit 500"),
            quiz_rows=_rows("select quiz_id, cid, mode, correct, ms from quiz_answers"),
            # all of it: the answers-per-day chart draws the median for every day there is one
            recall_rows=_rows("select revlog_id, ms, peeked from recall"),
        )
        _cache["sig"] = sig
    return _cache["stats"]


def clear_cache() -> None:
    _cache["sig"] = _cache["stats"] = None


def payload(arg: dict | None = None) -> dict:
    """What the page needs. `arg.have` is the stats version the page already shows: when it
    is still current the stats are left out ("same") and the page keeps what it has.
    `arg.force` rebuilds them regardless (the Refresh button)."""
    arg = arg or {}
    cfg = common.load_config()
    col = mw.col
    theme = "dark" if theme_manager.night_mode else "light"
    daemon = common.read_json(common.DAEMON_PATH) or {}
    lock = common.read_json(common.LOCK_PATH) or {}
    status = common.read_json(common.STATUS_PATH) or {}
    if lock.get("active") and status.get("lock_id") == lock.get("id"):
        lock["done"] = status.get("done", 0)
    warden = {
        "running": common.now_ms() - int(daemon.get("heartbeat") or 0) < DAEMON_FRESH_MS,
        "lock": lock if lock.get("active") else None,
    }
    if col is None:
        return {"stats": {"deck": cfg["deck"], "deck_found": False, "goal": cfg["goal"]},
                "config": cfg, "theme": theme, "warden": warden, "deck_new_limit": None, "version": None}
    out = {"config": cfg, "theme": theme, "warden": warden,
           "deck_new_limit": deck_new_limit(col, cfg["deck"])}
    force = bool(arg.get("force"))
    sig = _signature(col, cfg)
    if not force and arg.get("have") and arg["have"] == sig and _cache["sig"] == sig:
        out.update(same=True, version=sig)
        return out
    out.update(stats=_stats(col, cfg, sig, force), version=sig)
    return out


def deck_new_limit(col, deck: str) -> int | None:
    """Anki's own New cards/day for the deck: a limit set on the deck itself if
    there is one (today only, or always), else its options preset's."""
    try:
        did = col.decks.id_for_name(deck)
        if not did:
            return None
        info = col.decks.get(did) or {}
        if info.get("dyn"):
            return None
        today = info.get("newLimitToday") or {}
        if today.get("limit") is not None and today.get("today") == col.sched.today:
            return int(today["limit"])
        if info.get("newLimit") is not None:
            return int(info["newLimit"])
        return int(col.decks.config_dict_for_deck_id(did)["new"]["perDay"])
    except Exception:
        traceback.print_exc()
        return None


def save_quiz(arg: dict) -> None:
    answers = arg.get("answers") or []
    if not answers:
        return
    con = common.open_db()
    try:
        with con:
            con.executemany(
                "insert into quiz_answers (quiz_id, ts, cid, mode, correct, ms) values (?,?,?,?,?,?)",
                [(int(arg["quiz_id"]), common.now_ms(), int(a["cid"]), str(arg.get("mode") or ""),
                  1 if a.get("correct") else 0, int(a.get("ms") or 0)) for a in answers],
            )
    finally:
        con.close()


_SOUND = re.compile(r"\[sound:([^\]]+)\]")
# the note field holding the word's own pronunciation clip, most specific name first
AUDIO_FIELDS = ("word audio", "vocab audio", "expression audio", "audio")


def play_word_audio(cid: int) -> bool:
    """Play the pronunciation clip of the word on card `cid` (not the sentence audio)."""
    col = mw.col
    if col is None:
        return False
    row = col.db.first(
        "select n.mid, n.flds from notes n join cards c on c.nid = n.id where c.id = ?", int(cid))
    if not row:
        return False
    mid, flds = row
    fields = (flds or "").split("\x1f")
    by_name = {(name or "").lower(): int(ord_) for ord_, name in
               col.db.all("select ord, name from fields where ntid = ?", mid)}
    for name in AUDIO_FIELDS:
        ord_ = by_name.get(name)
        if ord_ is None or ord_ >= len(fields):
            continue
        match = _SOUND.search(fields[ord_])
        if not match:
            continue
        path = os.path.join(col.media.dir(), os.path.basename(match.group(1)))
        if os.path.exists(path):
            from aqt.sound import av_player
            av_player.play_file(path)
            return True
    return False


class Dashboard(QDialog):
    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self.setWindowTitle("Anki Aniki")
        self.resize(1200, 880)
        self.web = AnkiWebView(parent=self, title="anki aniki dashboard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.web)
        self.web.set_bridge_command(self.on_cmd, self)
        self.web.stdHtml(page.body("dark" if theme_manager.night_mode else "light"))
        self.web.setZoomFactor(zoom.DASHBOARD)
        restoreGeom(self, "anikiDashboard")

    def on_cmd(self, cmd: str):
        if not cmd.startswith("aniki:"):
            return None
        try:
            _, name, raw = cmd.split(":", 2)
            arg = json.loads(raw) if raw else None
            if name == "load":
                return payload(arg if isinstance(arg, dict) else None)
            if name == "save_config" and isinstance(arg, dict):
                return {"ok": True, "config": common.save_config(arg)}
            if name == "quiz_save" and isinstance(arg, dict):
                save_quiz(arg)
                return {"ok": True}
            if name == "play_audio" and isinstance(arg, dict):
                return {"ok": play_word_audio(int(arg.get("cid") or 0))}
            if name == "zoom" and isinstance(arg, dict):
                # the page says when a quiz question comes up and goes: see zoom.py
                self.web.setZoomFactor(zoom.QUIZ if arg.get("quiz") else zoom.DASHBOARD)
                return {"ok": True}
        except Exception:
            traceback.print_exc()
            return {"ok": False}
        return None

    def refresh(self) -> None:
        if self.isVisible():
            self.web.eval("window.anikiRefresh && anikiRefresh()")

    def changeEvent(self, event) -> None:
        # coming back from a review session: show fresh numbers
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self.refresh()
        super().changeEvent(event)

    def closeEvent(self, event) -> None:
        saveGeom(self, "anikiDashboard")
        super().closeEvent(event)

    def reject(self) -> None:
        saveGeom(self, "anikiDashboard")
        super().reject()


_dialog: Dashboard | None = None


def lock_active() -> bool:
    return bool((common.read_json(common.LOCK_PATH) or {}).get("active"))


def open_dashboard(*_args) -> None:
    global _dialog
    if lock_active():
        # the dashboard (and its quizzes) is for after the day's words, not instead of them
        tooltip("The dashboard opens again once today's lock is done.", period=4000)
        return
    if _dialog is None:
        _dialog = Dashboard()
    else:
        _dialog.refresh()
    _dialog.show()
    _dialog.raise_()
    _dialog.activateWindow()


def _close(*_args) -> None:
    global _dialog
    clear_cache()           # the next profile has its own collection
    if _dialog is not None:
        _dialog.close()
        _dialog = None


_reopen_after_lock = False


def _lock_started() -> None:
    """A lock is for the reviews: put the dashboard away until it is over."""
    global _reopen_after_lock
    if _dialog is not None and _dialog.isVisible():
        _reopen_after_lock = True
        _dialog.hide()


def _lock_ended() -> None:
    global _reopen_after_lock
    if _reopen_after_lock and _dialog is not None:
        _dialog.show()
        _dialog.refresh()
    _reopen_after_lock = False


def _toolbar_link(links: list, toolbar) -> None:
    # the link doubles as the lock's progress readout: see Bridge.toolbar_text
    links.append(toolbar.create_link(
        "aniki", bridge.toolbar_text(), open_dashboard, tip=bridge.toolbar_tip(), id="aniki",
    ))


def setup() -> None:
    action = QAction("Anki Aniki dashboard", mw)
    action.triggered.connect(open_dashboard)
    mw.form.menuTools.addAction(action)
    gui_hooks.top_toolbar_did_init_links.append(_toolbar_link)
    gui_hooks.profile_will_close.append(_close)
    bridge.on_change = lambda: _dialog.refresh() if _dialog is not None else None
    bridge.on_lock_start = _lock_started
    bridge.on_lock_end = _lock_ended
