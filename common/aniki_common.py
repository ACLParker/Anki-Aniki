"""Shared between the warden (system Python) and the Anki add-on (Anki's Python).

Standard library only. The installer copies this file into the add-on folder,
so edit it here, not there.

Everything both sides need to agree on lives in %APPDATA%\\AnkiAniki:
  config.json   user settings (edited by hand or from the dashboard)
  lock.json     warden -> add-on : "a lock is active, started at T, goal N"
  status.json   add-on -> warden : "N of goal done, deck exhausted or not";
                                   with no lock on, "N new words learned today"
  notepad.txt   what is written in the add-on's notepad
  aniki.db      lock history, quiz results and recall times (see addon/cues.py)
"""
from __future__ import annotations

import copy
import json
import os
import sqlite3
import time

APP_NAME = "Anki Aniki"

DATA_DIR = os.path.join(
    os.environ.get("ANIKI_DATA_DIR")
    or os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "AnkiAniki")
)
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
LOCK_PATH = os.path.join(DATA_DIR, "lock.json")
STATUS_PATH = os.path.join(DATA_DIR, "status.json")
DAEMON_PATH = os.path.join(DATA_DIR, "daemon.json")
DB_PATH = os.path.join(DATA_DIR, "aniki.db")
LOG_PATH = os.path.join(DATA_DIR, "warden.log")
NOTEPAD_PATH = os.path.join(DATA_DIR, "notepad.txt")

DEFAULT_CONFIG = {
    # --- the lock -----------------------------------------------------------
    "enabled": True,
    "deck": "Kaishi 1.5k",
    # new words to learn each study day: cards first seen that day and taken through
    # their learning steps. 10 is a light pace, 20 a steady one, 30 an intensive one.
    # Anki's own "New cards/day" for the deck must be at least this.
    "goal": 20,
    # local wall-clock time, 24h
    "lock_time": "18:00",
    # 0 = Monday ... 6 = Sunday
    "lock_days": [0, 1, 2, 3, 4, 5, 6],
    # executables that stay usable during the lock (the first one is Anki)
    "allowed_apps": ["anki.exe", "foobar2000.exe"],
    "anki_exe": r"C:\Program Files\Anki\Anki.exe",
    # answers quicker than this don't count toward the goal (0 = off)
    "min_answer_seconds": 0,
    # heads-up before the lock engages (0 = off)
    "warn_minutes": 5,
    # --- the emergency hatch ---------------------------------------------------
    "hatch_hotkey": "ctrl+alt+shift+f12",
    "hatch_phrase": "I am choosing to skip my Japanese study today",
    # --- during a lock -----------------------------------------------------------
    # opens the Windows volume mixer, which then stays usable above the black
    "mixer_hotkey": "ctrl+alt+m",
    # a scratch pad inside Anki; opened on this monitor (1 = primary) as a lock engages
    "notepad": {"open_on_lock": True, "monitor": 2},
    # --- stats ------------------------------------------------------------------
    # a pause longer than this splits two study sessions
    "session_gap_minutes": 15,
    # a word counts as "internalized" once its review interval reaches this
    "internalized_days": 21,
    # --- quizzes ----------------------------------------------------------------
    # seconds to answer each quiz question; no answer by then counts as wrong (0 = no limit)
    "quiz_seconds": 8,
    # --- what is drawn behind Anki and foobar ----------------------------------
    "backdrop": {
        "color": "#000000",
        # names of modules in warden/widgets/; [] = pure black
        "widgets": ["status_line"],
    },
}


def ensure_data_dir() -> str:
    os.makedirs(DATA_DIR, exist_ok=True)
    return DATA_DIR


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (over or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def read_json(path: str, default=None):
    """Read a JSON file that another process may be replacing right now."""
    for _ in range(3):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except FileNotFoundError:
            return default
        except (OSError, ValueError):
            time.sleep(0.02)
    return default


def write_json(path: str, data) -> None:
    """Atomic replace, so a reader never sees a half-written file."""
    ensure_data_dir()
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            # the other side has it open for a read; it will be gone in a moment
            time.sleep(0.03 * (attempt + 1))
    try:
        os.remove(tmp)
    except OSError:
        pass


def load_config() -> dict:
    cfg = _merge(DEFAULT_CONFIG, read_json(CONFIG_PATH, {}) or {})
    return sanitize_config(cfg)


def save_config(cfg: dict) -> dict:
    cfg = sanitize_config(_merge(DEFAULT_CONFIG, cfg))
    write_json(CONFIG_PATH, cfg)
    return cfg


def parse_hhmm(text) -> tuple[int, int]:
    try:
        hh, mm = str(text).strip().split(":")[:2]
        hh, mm = int(hh), int(mm)
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return hh, mm
    except (ValueError, TypeError):
        pass
    return 18, 0


def sanitize_config(cfg: dict) -> dict:
    """Clamp anything that could make the lock impossible or meaningless."""

    def as_int(value, default, lo, hi):
        try:
            return max(lo, min(hi, int(value)))
        except (ValueError, TypeError):
            return default

    cfg["goal"] = as_int(cfg.get("goal"), 20, 1, 500)
    cfg["lock_time"] = "%02d:%02d" % parse_hhmm(cfg.get("lock_time"))
    days = cfg.get("lock_days")
    if not isinstance(days, list):
        days = list(range(7))
    cfg["lock_days"] = sorted({d for d in days if isinstance(d, int) and 0 <= d <= 6})
    apps = cfg.get("allowed_apps")
    if not isinstance(apps, list) or not apps:
        apps = list(DEFAULT_CONFIG["allowed_apps"])
    cfg["allowed_apps"] = [str(a).strip().lower() for a in apps if str(a).strip()]
    try:
        cfg["min_answer_seconds"] = max(0.0, min(60.0, float(cfg.get("min_answer_seconds") or 0)))
    except (ValueError, TypeError):
        cfg["min_answer_seconds"] = 0
    cfg["warn_minutes"] = as_int(cfg.get("warn_minutes"), 5, 0, 120)
    cfg["session_gap_minutes"] = as_int(cfg.get("session_gap_minutes"), 15, 1, 240)
    cfg["internalized_days"] = as_int(cfg.get("internalized_days"), 21, 1, 3650)
    cfg["quiz_seconds"] = as_int(cfg.get("quiz_seconds"), 8, 0, 120)
    phrase = str(cfg.get("hatch_phrase") or "").strip()
    cfg["hatch_phrase"] = phrase or DEFAULT_CONFIG["hatch_phrase"]
    cfg["hatch_hotkey"] = str(cfg.get("hatch_hotkey") or DEFAULT_CONFIG["hatch_hotkey"]).lower()
    cfg["mixer_hotkey"] = str(cfg.get("mixer_hotkey") or "").lower()       # "" turns it off
    pad = cfg.get("notepad") if isinstance(cfg.get("notepad"), dict) else {}
    cfg["notepad"] = {"open_on_lock": bool(pad.get("open_on_lock", True)),
                      "monitor": as_int(pad.get("monitor"), 2, 1, 16)}
    cfg["deck"] = str(cfg.get("deck") or DEFAULT_CONFIG["deck"])
    cfg["enabled"] = bool(cfg.get("enabled", True))
    if not isinstance(cfg.get("backdrop"), dict):
        cfg["backdrop"] = copy.deepcopy(DEFAULT_CONFIG["backdrop"])
    if not isinstance(cfg["backdrop"].get("widgets"), list):
        cfg["backdrop"]["widgets"] = []
    return cfg


# ---------------------------------------------------------------------------
# aniki.db : lock history, quiz results, recall times (never touches Anki's own collection)
# ---------------------------------------------------------------------------

SCHEMA = """
create table if not exists locks (
    id        integer primary key,
    day       text    not null,   -- local calendar date the lock belongs to
    kind      text    not null,   -- 'scheduled' | 'manual' | 'test'
    started   integer not null,   -- epoch ms
    ended     integer,            -- epoch ms, null while the lock is active
    goal      integer not null,   -- frozen when the lock engages; later edits don't shorten it
    deck      text    not null default '',
    done      integer not null default 0,   -- new words learned that day (before Dec 2026: words passed)
    outcome   text,               -- 'completed' | 'early' | 'exhausted' | 'escaped' | 'test' | 'fault' | 'skipped'
    strays    integer not null default 0   -- times another program was pushed away
);
create index if not exists locks_day on locks(day);
create table if not exists quiz_answers (
    id        integer primary key,
    quiz_id   integer not null,   -- epoch ms the quiz started
    ts        integer not null,   -- epoch ms of this answer
    cid       integer not null,
    mode      text    not null,
    correct   integer not null,
    ms        integer not null
);
create index if not exists quiz_cid on quiz_answers(cid);
create table if not exists recall (
    revlog_id integer primary key,   -- Anki's review-log entry for the answer (its epoch ms)
    cid       integer not null,
    ms        integer not null,      -- question drawn -> first Show Answer
    peeked    integer not null default 0   -- the hidden sentence was shown (C) before the answer
);
"""


def open_db() -> sqlite3.Connection:
    ensure_data_dir()
    con = sqlite3.connect(DB_PATH, timeout=5)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def now_ms() -> int:
    return int(time.time() * 1000)
