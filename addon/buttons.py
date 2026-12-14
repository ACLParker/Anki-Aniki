"""Again in red, Good in blue, in the reviewer's answer bar.

Grade with two buttons: Good when the word came from the word alone, Again
when it needed the sentence or did not come (cues.py has the routine). Hard
and Easy are for rare, deliberate use, and pressing them out of habit muddies
the scheduler's picture of what you know. They stay where they are, plain;
only the two buttons meant for everyday use are coloured, so the eye goes to
them first.

Anki draws each answer button as <button data-ease="N"> (1 Again, 2 Hard,
3 Good, 4 Easy) inside #middle of the bar under the card, so plain CSS added
to that web view is enough. Nothing about answering changes.
"""
from __future__ import annotations

from aqt import gui_hooks
from aqt.reviewer import ReviewerBottomBar

AGAIN = "#dc2626"     # white text on it: 4.8:1
GOOD = "#2563eb"      # white text on it: 5.2:1

CSS = """
#middle button[data-ease="1"], #middle button[data-ease="3"] {
  color: #fff; font-weight: 600; border: 1px solid transparent;
}
#middle button[data-ease="1"] { background: %(again)s; }
#middle button[data-ease="3"] { background: %(good)s; }
#middle button[data-ease="1"]:hover, #middle button[data-ease="3"]:hover {
  border: 1px solid transparent; filter: brightness(1.12);
}
#middle button[data-ease="1"]:hover { background: %(again)s; }
#middle button[data-ease="3"]:hover { background: %(good)s; }
/* Anki marks the focused button with its border, which the colour above hides */
#middle button[data-ease="1"]:focus-visible, #middle button[data-ease="3"]:focus-visible {
  outline: 2px solid var(--border-focus, %(good)s) !important; outline-offset: 2px;
}
/* the interval shown above each button is drawn from inside it: keep it ordinary text */
#middle button[data-ease] .nobold { color: var(--fg); font-weight: normal; }
""" % {"again": AGAIN, "good": GOOD}


def _style_answer_bar(web_content, context) -> None:
    if isinstance(context, ReviewerBottomBar):
        web_content.head += "<style>%s</style>" % CSS


def setup() -> None:
    gui_hooks.webview_will_set_content.append(_style_answer_bar)
