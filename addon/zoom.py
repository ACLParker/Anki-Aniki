"""How far the add-on's views are zoomed in, as a factor of Anki's own size (1.0).

Each Ctrl + mouse-wheel step in an Anki web view adds or takes 0.1 (Qt WebEngine's
step; the main window's View > Zoom In uses the same), so 1.2 is two steps in and
1.4 is four.

  DASHBOARD  the dashboard window, every tab
  QUIZ       the dashboard while a quiz question is on screen (dashboard.js asks for it)
  REVIEWER   Anki's main view while cards are being studied, in a lock or out of one

Ctrl + wheel still works on top of these until the next switch: the dashboard returns
to its default as a quiz starts or ends, and the reviewer's is set each time studying
starts. When studying ends, the main view gets back the zoom it had before, so the deck
list and the deck overview keep their own.
"""
from __future__ import annotations

from aqt import gui_hooks, mw

DASHBOARD = 1.2
QUIZ = 1.4
REVIEWER = 1.4

# states the main view passes through during a review without leaving it for good
_REVIEW_STATES = ("review", "resetRequired")

_before_review: float | None = None


def _state_changed(new_state: str, _old_state: str) -> None:
    global _before_review
    web = mw.web
    if web is None:
        return
    if new_state == "review":
        if _before_review is None:
            _before_review = web.zoomFactor()
        web.setZoomFactor(REVIEWER)
    elif new_state not in _REVIEW_STATES and _before_review is not None:
        web.setZoomFactor(_before_review)
        _before_review = None


def setup() -> None:
    gui_hooks.state_did_change.append(_state_changed)
