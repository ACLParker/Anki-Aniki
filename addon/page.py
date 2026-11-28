"""Assembles the dashboard and notepad pages. No aqt imports, so the preview tool can use it too."""
from __future__ import annotations

import json
import os

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


def _read(name: str) -> str:
    with open(os.path.join(WEB, name), "r", encoding="utf-8") as fh:
        return fh.read()


def body(theme: str = "dark", before_script: str = "") -> str:
    """Everything inline: the page must work offline and without Anki's media server."""
    return (
        "<style>%s</style>"
        '<div class="aniki" id="aniki" data-theme="%s">'
        '<div class="wrap" id="app"></div><div id="tip"></div><div id="peek"></div></div>'
        "%s<script>%s</script>"
    ) % (_read("dashboard.css"), "light" if theme == "light" else "dark", before_script,
         _read("dashboard.js"))


def notepad_body(theme: str, text: str, gen: int) -> str:
    """The notepad: dashboard.css for the colours, notepad.css for the layout."""
    init = json.dumps({"text": text, "gen": gen}, ensure_ascii=False).replace("</", "<\\/")
    return (
        "<style>%s\n%s</style>"
        '<div class="aniki pad" id="aniki" data-theme="%s">'
        '<div class="pad-head"><h1>Notepad</h1>'
        '<span class="sub">Wiped each time a card&#39;s question comes up</span></div>'
        '<textarea id="pad" spellcheck="false" autocomplete="off" placeholder="Write here"></textarea>'
        "</div><script>window.__note = %s;</script><script>%s</script>"
    ) % (_read("dashboard.css"), _read("notepad.css"), "light" if theme == "light" else "dark", init,
         _read("notepad.js"))
