"""Anki Aniki: the part that lives inside Anki.

  bridge.py     reports lock progress to the warden (the process that owns the screen)
  buttons.py    colours Again red and Good blue in the reviewer: the two buttons to grade with
  cues.py       in the reviewer: 新しい on a card's first sight; on later ones the sentence hidden (C shows it)
                and the seconds to Show Answer, shown and logged for the dashboard
  dashboard.py  Tools > Anki Aniki dashboard: stats, session history, quizzes, settings
  notepad.py    Tools > Anki Aniki notepad: a scratch pad, opened beside the lock, wiped on each new card
  zoom.py       how far the dashboard, its quizzes and the reviewer are zoomed in

Source of truth is the project folder; `python aniki.py install` copies it here.
"""
from aqt import mw

if mw is not None:
    from . import bridge, buttons, cues, dashboard, notepad, zoom

    bridge.setup()
    buttons.setup()
    cues.setup()
    dashboard.setup()
    notepad.setup()
    zoom.setup()
