"""Anki Aniki: the part that lives inside Anki.

  bridge.py     reports lock progress to the warden (the process that owns the screen)
  dashboard.py  Tools > Anki Aniki dashboard: stats, session history, quizzes, settings
  notepad.py    Tools > Anki Aniki notepad: a scratch pad, opened beside the lock, wiped on each new card

Source of truth is the project folder; `python aniki.py install` copies it here.
"""
from aqt import mw

if mw is not None:
    from . import bridge, dashboard, notepad

    bridge.setup()
    dashboard.setup()
    notepad.setup()
