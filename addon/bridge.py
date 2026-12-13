"""The add-on's half of the lock.

The warden (a separate process) owns the screen. It cannot see inside Anki, so
once a second this module answers one question for it in status.json:
how many new words of the deck have been learned today (first seen today and
taken through their learning steps; see stats.new_learned), and is there
anything left to study today? A rehearsal counts from the moment it began
instead, so a day whose goal is already met can still be rehearsed.

With no lock on, it reports today's count every few seconds, so the warden
can leave the screen alone at lock time when the day's goal is already met.
"""
from __future__ import annotations

import json
import time
import traceback

from aqt import gui_hooks, mw
from aqt.qt import QTimer
from aqt.utils import tooltip

from . import aniki_common as common
from . import stats

IDLE_HEARTBEAT_S = 10
COUNTS_EVERY_S = 2


class Bridge:
    def __init__(self) -> None:
        self.timer = QTimer(mw)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.tick)
        self.active_id = None      # the lock on screen, known the moment lock.json says so
        self.lock_id = None        # the same, once the collection could be read for it
        self.progress: tuple[int, int] | None = None     # (done, goal) while a lock is on
        self.on_lock_start = None  # set by the dashboard: it steps aside for the lock
        self.on_lock_end = None
        self.on_lock_ready = None  # set by the notepad: called once the collection is readable for a new lock
        self.last_status: dict = {}
        self.last_counts_at = 0.0
        self.counts = None
        self.last_idle_beat = 0.0
        self.error_logged = False
        self.on_change = None      # set by the dashboard: called when progress moves

    def start(self) -> None:
        self.timer.start()
        gui_hooks.reviewer_did_answer_card.append(lambda *_: QTimer.singleShot(60, self.tick))
        gui_hooks.state_did_undo.append(lambda *_: QTimer.singleShot(60, self.tick))

    # ------------------------------------------------------------------
    def tick(self) -> None:
        try:
            self._tick()
        except Exception:
            if not self.error_logged:      # once, not once a second
                self.error_logged = True
                traceback.print_exc()

    def _tick(self) -> None:
        lock = common.read_json(common.LOCK_PATH) or {}
        now = time.time()
        if not lock.get("active"):
            if self.active_id is not None:
                self._lock_ended(lock)
            if now - self.last_idle_beat >= IDLE_HEARTBEAT_S:
                self.last_idle_beat = now
                status = {"heartbeat": common.now_ms(), "idle": True, "ready": mw.col is not None}
                today = self._today()
                if today:
                    status["today"] = today
                common.write_json(common.STATUS_PATH, status)
            return

        if self.active_id != lock.get("id"):
            self.active_id = lock.get("id")
            self._call(self.on_lock_start)

        status = {
            "heartbeat": common.now_ms(), "lock_id": lock.get("id"), "ready": False,
            "goal": lock.get("goal"),
        }
        col = mw.col
        if col is None:
            common.write_json(common.STATUS_PATH, status)
            return
        if mw.progress.busy():
            # a sync or import holds the collection; repeat the last known numbers
            carried = {k: v for k, v in self.last_status.items() if k not in ("heartbeat",)}
            if carried.get("lock_id") == lock.get("id"):
                status.update(carried)
            status["heartbeat"] = common.now_ms()
            common.write_json(common.STATUS_PATH, status)
            return

        cfg = common.load_config()
        deck = lock.get("deck") or cfg["deck"]
        ids = stats.deck_ids(col.db, deck)
        started = int(lock.get("started") or 0)
        # the whole study day the lock belongs to; a rehearsal only from its own start
        since = started if lock.get("kind") == "test" else stats.day_start_ms(started, _rollover(col))
        done = stats.new_learned(col.db, ids, since, int(float(cfg["min_answer_seconds"]) * 1000))
        if now - self.last_counts_at >= COUNTS_EVERY_S or done != self.last_status.get("done"):
            self.last_counts_at = now
            self.counts = self._counts(deck)
        status.update({
            "ready": True,
            "deck_found": bool(ids),
            "done": done,
            "remaining": self.counts,
            # nothing left to study today: the warden lets go rather than trap you
            "exhausted": bool(ids) and self.counts is not None and sum(self.counts) == 0,
            "state": mw.state,
        })
        common.write_json(common.STATUS_PATH, status)

        goal = int(lock.get("goal") or 0)
        moved = self.progress != (min(done, goal), goal)
        self.progress = (min(done, goal), goal)
        if self.lock_id != lock.get("id"):
            self.lock_id = lock.get("id")
            self._lock_started(deck)       # may redraw the top bar: progress is already set for it
            self._call(self.on_lock_ready)
        if moved:
            self.paint_toolbar()
        if done != self.last_status.get("done") and self.on_change:
            self.on_change()
        self.last_status = status

    def _today(self) -> dict | None:
        """Today's new words, for the warden to read at lock time; None if Anki can't say."""
        col = mw.col
        if col is None or mw.progress.busy():
            return None
        try:
            cfg = common.load_config()
            start = stats.day_start_ms(common.now_ms(), _rollover(col))
            ids = stats.deck_ids(col.db, cfg["deck"])
            return {
                "deck": cfg["deck"], "day_start": start, "day_end": start + 86_400_000,
                "new": stats.new_learned(col.db, ids, start, int(float(cfg["min_answer_seconds"]) * 1000)),
            }
        except Exception:
            if not self.error_logged:      # once, not every few seconds; the lock then engages as usual
                self.error_logged = True
                traceback.print_exc()
            return None

    def _counts(self, deck: str):
        try:
            did = mw.col.decks.id_for_name(deck)
            if not did:
                return None
            node = mw.col.sched.deck_due_tree(did)
            if node is None:
                return None
            return [int(node.new_count), int(node.learn_count), int(node.review_count)]
        except Exception:
            return None

    # ------------------------------------------------------------------
    def _lock_started(self, deck: str) -> None:
        """Put the deck in front of the user, unless they are mid-something."""
        try:
            did = mw.col.decks.id_for_name(deck)
            if did and mw.state in ("deckBrowser", "overview"):
                mw.col.decks.select(did)
                mw.moveToState("review")
        except Exception:
            traceback.print_exc()

    def _lock_ended(self, lock: dict) -> None:
        self.active_id = None
        self.lock_id = None
        self.last_status = {}
        self.progress = None
        self.paint_toolbar()
        message = {
            "completed": "Anki Aniki: goal reached — the lock is open. お疲れ様でした！",
            "exhausted": "Anki Aniki: nothing left to study today — the lock is open.",
            "escaped": "Anki Aniki: emergency hatch used. The skip has been recorded.",
        }.get(lock.get("outcome") or "")
        if message:
            tooltip(message, period=6000)
        self._call(self.on_lock_end)
        self._call(self.on_change)

    @staticmethod
    def _call(fn) -> None:
        if fn:
            try:
                fn()
            except Exception:
                traceback.print_exc()

    # ------------------------------------------------------------------
    # Progress is shown in Anki's own top bar, as the text of the "Aniki" link.
    # It used to be a strip added under the review area; that took its height
    # away from the card. The top bar is already there, so this costs nothing.
    def toolbar_text(self) -> str:
        if self.progress is None:
            return "Aniki"
        return "Aniki  %d / %d" % self.progress

    def toolbar_tip(self) -> str:
        if self.progress is None:
            return "Anki Aniki: stats, sessions and quizzes"
        hotkey = " + ".join(part.capitalize() for part in common.load_config()["hatch_hotkey"].split("+"))
        return ("Anki Aniki lock: %d of %d new words learned today (first seen today, through every "
                "learning step). Emergency hatch: %s" % (self.progress[0], self.progress[1], hotkey))

    def paint_toolbar(self) -> None:
        """Update the link in place (a full toolbar redraw would flicker on every answer)."""
        try:
            mw.toolbar.web.eval(
                "(function(){var a=document.getElementById('aniki');"
                "if(a){a.textContent=%s;a.title=%s;}})();"
                % (json.dumps(self.toolbar_text()), json.dumps(self.toolbar_tip())))
        except Exception:
            traceback.print_exc()


def _rollover(col) -> int:
    """The hour Anki's study day turns over (4 AM unless changed in Preferences)."""
    try:
        return int(col.get_config("rollover", 4) or 4)
    except Exception:
        return 4


bridge = Bridge()


def setup() -> None:
    bridge.start()
