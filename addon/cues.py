"""The reviewer's side of the study routine (README, "Studying a card").

  * First sight of a new card: read the sentence aloud, understand it and tie
    the word to it. The card says so with a light-blue 新しい at the top right,
    on the question and on the answer.
  * Every later sight (learning steps, reviews, relearning): the word only.
    The sentence is taken off the question, so it cannot do the remembering;
    C shows it, and a card that needed it is graded Again. If nothing comes
    within about five seconds, show the answer. When it is shown, the seconds
    since the question came up sit dim at the bottom right, to grade by
    ("6.1 s · with sentence" if C was pressed).

"New" is Anki's card type: a card never answered, or reset to new. The timer
starts when the question is drawn and is read once, at the first Show Answer;
drawing the answer again (after editing the card, say) shows the same number.

Each timed answer is logged to aniki.db (table recall: Anki's review-log id,
the seconds to Show Answer, whether C was pressed) for the dashboard's "Time to
recall". The log is keyed by the review-log id, so an answer Anki undoes drops
out of the dashboard by itself. Anki's own answer time is left as it is.

The sentence is found by the note's field called Sentence: its text is wrapped,
where it appears in the question, in a span that stays hidden until C. Nothing
is written to the note or its template. If the text is not found as stored
(a template showing it through {{furigana:Sentence}}, say), it stays visible.

Both marks and the hiding are applied to the card's HTML through
card_will_show, so they arrive and leave with the card itself. Being inside the
card, the marks would take its styling (Kaishi's 44px centred text);
`all: initial` stops that.
"""
from __future__ import annotations

import time
import traceback

from anki.consts import CARD_TYPE_NEW
from aqt import gui_hooks, mw
from aqt.reviewer import Reviewer

from . import aniki_common as common

SENTENCE_FIELDS = ("sentence",)          # field names, lower case
PEEK_KEY = "c"                           # S is Anki's "study"; C is free in the reviewer

NEW_TIP = "First sight: read the sentence aloud, understand it, and tie the word to it"
NEW_HTML = '<div id="aniki-new" lang="ja" title="%s">新しい</div>' % NEW_TIP
TIME_HTML = '<div id="aniki-time">%s</div>'
SENTENCE_HTML = '<span id="aniki-sentence" hidden>%s</span>'
PEEK_JS = "(function(){var s=document.getElementById('aniki-sentence');if(s)s.hidden=false;})();"

CSS = """
#aniki-new, #aniki-time {
  all: initial;
  position: fixed; z-index: 10;
  font-family: "Yu Gothic UI", "Meiryo UI", Meiryo, "Noto Sans JP", sans-serif;
  -webkit-user-select: none; user-select: none;
}
#aniki-new {
  top: 10px; right: 12px;
  padding: 2px 10px 3px; border: 1px solid #bae6fd; border-radius: 999px;
  background: #e0f2fe; color: #0369a1;
  font-size: 14px; line-height: 1.4; font-weight: 600; letter-spacing: .06em;
  cursor: default;
}
.nightMode #aniki-new {
  border-color: rgba(125, 211, 252, .3); background: rgba(56, 189, 248, .12); color: #7dd3fc;
}
/* Anki's flag is drawn in the same corner: when the card has one, sit to its left */
body:has(#_flag:not([hidden])) #aniki-new { right: 50px; }
#aniki-time {
  bottom: 10px; right: 14px;
  color: var(--fg-subtle, #8a8a8a);
  font-size: 13px; line-height: 1; font-variant-numeric: tabular-nums;
  pointer-events: none;
}
#aniki-sentence[hidden] { display: none !important; }
"""


class Shown:
    """A question on screen that is being timed: any card but a new one."""

    def __init__(self, cid: int, hidden: bool) -> None:
        self.cid = cid
        self.start = time.monotonic()
        self.elapsed: float | None = None      # seconds to the first Show Answer
        self.hidden = hidden                   # its sentence was taken off the question
        self.peeked = False                    # and C put it back


_shown: Shown | None = None
_error_logged = False


def seconds_label(seconds: float) -> str:
    """4.2 s under ten seconds, whole seconds from there: the five-second mark is what matters."""
    if round(seconds, 1) < 10:
        return "%.1f s" % seconds
    return "%d s" % round(seconds)


def answer_label(shown: Shown) -> str:
    return seconds_label(shown.elapsed) + (" · with sentence" if shown.peeked else "")


def sentence_of(note) -> str:
    for name in note.keys():
        if name.lower() in SENTENCE_FIELDS:
            return (note[name] or "").strip()
    return ""


def hide_sentence(html: str, sentence: str) -> tuple[str, bool]:
    """Wrap the last place the sentence appears (it follows the word) in a hidden span."""
    if not sentence:
        return html, False
    at = html.rfind(sentence)
    if at < 0:
        return html, False
    return html[:at] + SENTENCE_HTML % sentence + html[at + len(sentence):], True


def _mark_card(text: str, card, kind: str) -> str:
    global _shown
    if kind not in ("reviewQuestion", "reviewAnswer"):
        return text                          # previews, the card layout screen
    new = card.type == CARD_TYPE_NEW
    if kind == "reviewQuestion":
        if new:
            _shown = None
            return text + NEW_HTML
        text, hidden = hide_sentence(text, sentence_of(card.note()))
        _shown = Shown(card.id, hidden)
        return text
    if new:
        return text + NEW_HTML
    shown = _shown
    if shown is None or shown.cid != card.id:
        return text
    if shown.elapsed is None:
        shown.elapsed = time.monotonic() - shown.start
    return text + TIME_HTML % answer_label(shown)


def peek() -> None:
    """C on a question: put its sentence back, and remember that it was needed."""
    shown, reviewer = _shown, mw.reviewer
    if (shown is None or not shown.hidden or shown.peeked or mw.state != "review"
            or reviewer.state != "question" or reviewer.card is None or reviewer.card.id != shown.cid):
        return
    shown.peeked = True
    reviewer.web.eval(PEEK_JS)


def save_recall(revlog_id: int, cid: int, ms: int, peeked: bool) -> None:
    con = common.open_db()
    try:
        with con:
            con.execute("insert or replace into recall (revlog_id, cid, ms, peeked) values (?,?,?,?)",
                        (int(revlog_id), int(cid), int(ms), 1 if peeked else 0))
    finally:
        con.close()


def _log_answer(_reviewer, card, _ease) -> None:
    """The card has just been answered and Anki has written its review-log entry."""
    global _error_logged
    shown = _shown
    if shown is None or shown.cid != card.id or shown.elapsed is None:
        return
    try:
        revlog_id = mw.col.db.scalar("select max(id) from revlog where cid = ?", card.id)
        if revlog_id:
            save_recall(revlog_id, card.id, round(shown.elapsed * 1000), shown.peeked)
    except Exception:
        if not _error_logged:              # once, not on every answer
            _error_logged = True
            traceback.print_exc()


def _add_shortcut(state: str, shortcuts: list) -> None:
    if state == "review":
        shortcuts.append((PEEK_KEY, peek))


def _add_css(web_content, context) -> None:
    if isinstance(context, Reviewer):
        web_content.head += "<style>%s</style>" % CSS


def setup() -> None:
    gui_hooks.card_will_show.append(_mark_card)
    gui_hooks.webview_will_set_content.append(_add_css)
    gui_hooks.state_shortcuts_will_change.append(_add_shortcut)
    gui_hooks.reviewer_did_answer_card.append(_log_answer)
