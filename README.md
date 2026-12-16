# Anki Aniki

A commitment device for Anki. Every day at the lock time, every monitor goes
black and only Anki and foobar2000 stay usable until the day's quota of **new
words** has been learned: 10 a day is a light pace, 20 a steady one, 30 an
intensive one. An Anki add-on adds a dashboard with stats, session history and
reinforcement quizzes, a notepad that opens beside the lock, and marks in the
reviewer for the study routine below.

## Studying a card

- **The first time you see a new card**: read the sentence aloud, understand
  it, and connect the word to it. A new card (never answered, or reset to new)
  carries a light-blue **新しい** at the top right of the review screen.
- **Later learning steps and reviews**: look at the word only. Saying it aloud
  is fine. If nothing comes within about 5 seconds, show the answer. The
  sentence is taken off the question so it can't do the remembering; **C**
  brings it back if you need it (and then the grade is Again). After Show
  Answer, the seconds you took sit dim at the bottom right, followed by
  *· with sentence* if you pressed C.

Grade every card with two buttons: **Good** when the word came from the word
alone, **Again** when it needed the sentence or did not come. Hard and Easy are
for rare, deliberate use; pressed out of habit they muddy the scheduler's
picture of what you know. In the reviewer, Again is red and Good is blue; Hard
and Easy stay plain. Keyboard: **1** Again, **3** Good (Space also answers
Good). The marks come from `addon/cues.py`, the colours from
`addon/buttons.py`.

The sentence is the note's **Sentence** field, found where it appears on the
question. Nothing is written to the note or its template. A template that shows
the field through a filter (`{{furigana:Sentence}}`, say) changes its text, so
it can't be found and stays visible. S, the obvious key, is Anki's own *Study*
shortcut, hence C.

Every timed answer is logged with its time to Show Answer and whether C was
pressed. The dashboard's Sessions tab shows it as **Time to recall**: medians
for reviews and learning steps over the last 7 days, the share over 5 seconds,
how often the sentence was needed, and the median per day for the last 30
days. The log is matched against Anki's review log, so an answer you undo drops
out. Anki's own answer time is unchanged.

## Commands

Run from this folder.

| Command | What it does |
|---|---|
| `python aniki.py install` | Copies the add-on into Anki, registers the warden to start at logon, and starts (or restarts) it. Restart Anki afterwards. |
| `python aniki.py status` | What is installed, running and scheduled; the last few locks. |
| `python aniki.py test 30` | Rehearsal: a real lock that opens by itself after 30 seconds. The warden starts it, exactly as it starts the scheduled one. |
| `python aniki.py lock-now` | Engage a real lock immediately. |
| `python aniki.py stop` / `start` | Stop or start the warden. |
| `python aniki.py uninstall` | Remove the add-on and the logon entry. History is kept. |

After editing anything, run `python aniki.py install` again: it copies the
add-on and restarts the warden. Restart Anki too if `addon/` or `common/`
changed.

## Emergency hatch

**Ctrl + Alt + Shift + F12**, then type the phrase shown (default:
`I am choosing to skip my Japanese study today`) and press Enter. Pasting is
disabled. The lock opens for the rest of the day and the skip is recorded in
the lock history.

If the hatch itself is broken: **Ctrl + Alt + Del → Task Manager → end
`pythonw.exe`**, or sign out. Windows does not let any program block
Ctrl + Alt + Del, so this always works.

## How the lock decides

- It counts **new words learned today**: cards of the deck seen for the first
  time this study day (Anki's day, which turns over at 4 AM) that have also
  finished their learning steps today. With steps of `1m 10m` that is a Good
  at the 1-minute step and another at the 10-minute step; Again starts the
  steps over. A card seen but left part-way through its steps counts on no
  day. The count comes from Anki's review log and the cards' state, so an
  undo takes a word back off.
- Words learned **before the lock time count**. If Anki is open and the day's
  goal is already met when the lock is due, the screen stays as it is, there is
  no countdown, and the day is recorded as *goal already met*. If Anki is
  closed then, the lock engages, starts Anki and opens as soon as the add-on
  reports in.
- Anki's own **New cards/day** for the deck (deck options) must be at least
  the goal: Anki will not introduce more new cards than that. Settings warns
  when it is lower.
- It also opens when the deck has **nothing left to study today**, so it can
  never ask for more cards than Anki will give you.
- A rehearsal (`aniki.py test`) counts only from the moment it engaged, so it
  can be run on a day whose goal is already met.
- It opens with a recorded *fault* if the deck does not exist, or if the add-on
  stays silent for five minutes while Anki is open.
- The goal and deck are frozen when the lock engages; changing settings
  mid-lock does not shorten it.
- If the computer is off or asleep at the lock time, the lock engages when it
  comes back, any time before midnight. A lock interrupted by a shutdown
  resumes at the next logon within 12 hours.
- The lock opens on Anki's main window. Anki is started if it is not running
  (and again if you close it); the other allowed programs are started once if
  they have no window.
- The dashboard is put away for the duration and comes back afterwards. It is
  for after the day's words; during a lock the *Aniki* link in Anki's top bar
  shows the count of new words learned instead (`Aniki 7 / 20`).
- A banner at the top of every monitor counts down to the lock five minutes
  ahead, and again for the whole last minute. It is the warden's own window,
  not a Windows notification, so notification settings do not affect it.
- During a lock: Alt + Tab cycles between the allowed windows; the Win key,
  Alt + Esc and Ctrl (+ Shift) + Esc are swallowed.
- Allowed windows can be minimized and stay minimized; Alt + Tab brings them
  back (the taskbar is covered, so that is the way back).
- **Ctrl + Alt + M** opens the Windows volume mixer (or brings it back). It
  stays usable above the black, so a video left playing in a browser can be
  silenced without using the hatch. Change it with `mixer_hotkey`. The
  shortcut is shown in the line at the bottom of the screen.

## The notepad

A plain text pad inside Anki (Tools → **Anki Aniki notepad**), in the
dashboard's colours, for writing kana to yourself.

- As a lock engages it opens on monitor 2 (`notepad.monitor`), without taking
  the keyboard from Anki. Move or resize it and it reopens there next time, as
  long as that spot is on the same monitor. Alt + Tab reaches it like any
  allowed window.
- What you write is saved to `%APPDATA%\AnkiAniki\notepad.txt` a moment
  after you stop typing. It survives closing the pad and restarting Anki or
  the computer.
- **Each time a card's question comes up** (Anki showing *Show Answer*), the
  pad is wiped, and so is the file, so notes from one card are never on screen
  when a later card asks for them. Typing while a question is up is fine; it
  stays until the next card.

## Settings

Tools → **Anki Aniki dashboard** → Settings in Anki, or edit
`%APPDATA%\AnkiAniki\config.json`. Changes apply within seconds.

| Key | Default | Meaning |
|---|---|---|
| `goal` | `20` | New words to learn each day (10 light, 20 steady, 30 intensive) |
| `lock_time` | `"18:00"` | Local time on this computer |
| `lock_days` | all | `0` = Monday … `6` = Sunday |
| `deck` | `"Kaishi 1.5k"` | Sub-decks included |
| `allowed_apps` | `anki.exe`, `foobar2000.exe` | Executables that stay usable; the first is Anki |
| `min_answer_seconds` | `0` | A word whose final learning answer was faster doesn't count (anti-speedrun) |
| `warn_minutes` | `5` | Countdown banner this long before the lock, plus one for the last minute; `0` turns both off |
| `hatch_hotkey`, `hatch_phrase` | see above | The emergency hatch |
| `mixer_hotkey` | `"ctrl+alt+m"` | Opens the volume mixer during a lock; `""` turns it off |
| `notepad.open_on_lock`, `notepad.monitor` | `true`, `2` | Open the notepad as a lock engages, on this monitor (1 = primary) |
| `session_gap_minutes` | `15` | Idle time that splits two sessions in the stats |
| `internalized_days` | `21` | Review interval at which a word enters the quiz pool |
| `quiz_seconds` | `8` | Time to answer each quiz question; no answer by then counts as wrong. `0` turns the limit off. The clock stops while the dashboard is minimized or put away for a lock |
| `backdrop.color`, `backdrop.widgets` | `#000000`, `["status_line"]` | What is drawn behind the allowed windows |

## The space behind the windows

Each monitor gets a black canvas. Anything drawn on it is a **widget**: a small
module in `warden/widgets/`, listed in `backdrop.widgets`. The interface is
documented at the top of `warden/widgets/status_line.py` (the dim progress line
at the bottom of the primary monitor); `clock.py` is a second example, off by
default. Set `"widgets": []` for pure black.

## Layout

```
aniki.py            command line
common/             config, paths and history database shared by both halves
warden/             the process that owns the screen (system Python, tkinter + ctypes)
  main.py           daemon: watches the clock, runs and re-runs the lock
  lock.py           one lock session
  tkwin.py          why the first window must be a decoy (read before adding windows)
  keyhook.py        keyboard hook
  backdrop.py       the black windows; loads widgets/
addon/              the Anki add-on (copied to Anki2/addons21/anki_aniki)
  bridge.py         reports lock progress (and, between locks, today's new words) to the warden
  buttons.py        Again red, Good blue in the reviewer
  cues.py           新しい on a new card; on later ones, the sentence hidden (C), the seconds to Show Answer, logged
  stats.py          all dashboard numbers, and what counts as a new word learned, from Anki's review log
  dashboard.py      the dashboard window; web/ holds its page
  notepad.py        the notepad window (web/notepad.*); notepad.txt holds its text
  zoom.py           default zoom: dashboard 1.2, quiz questions and the reviewer 1.4
tests/              test_stats.py, test_new_words.py, test_cues.py, dry_run_lock.py, preview.py
```

## Testing

| Test | Touches the screen? | What it covers |
|---|---|---|
| `python tests/test_stats.py <copy of collection.anki2>` | no | The stats engine against real data |
| `python tests/test_new_words.py` | no | What counts as a new word learned, case by case, lock and dashboard alike |
| `python tests/test_cues.py` | no | The reviewer's routine: which cards carry 新しい, lose their sentence, are timed and logged; C; the dashboard's time-to-recall summary |
| `python tests/preview.py <stats.json> <out.html> [tab]` | no | The dashboard in an ordinary browser |
| `python tests/dry_run_lock.py` (set `ANIKI_DATA_DIR` to a scratch folder) | no | Lock logic: completed, deck finished, timeout, faults |
| `python tests/rehearse_lock.py <scratch folder>` | **yes, ~30 s** | The real lock, started from the background like the warden does, with Character Map and Paint standing in for Anki and foobar2000: stacking, focus, minimizing, the dashboard rule, shortcuts, hatch |
| `python tests/rehearse_lock.py <scratch folder> --no-blackout` | focus jumps, screens stay visible | The same checks with the backdrops moved off-screen |
| `python aniki.py test 30` | **yes, 30 s** | The real lock with real Anki and foobar2000, started by the running warden |

To test the add-on inside Anki without touching your profile, run a second,
isolated Anki: build a throwaway base folder with `tests/make_test_base.py
<copy of collection.anki2> <base folder>`, copy `tests/anki_selftest` into its
`addons21`, then launch Anki with `-b <base folder>` and these environment
variables: `ANKI_SINGLE_INSTANCE_KEY=anything` (lets a second Anki run),
`ANIKI_ANKI_BASE=<base folder>` when installing, `ANIKI_DATA_DIR=<scratch>` and
`ANIKI_SELFTEST_OUT=<folder for results.json>`.

Data lives in `%APPDATA%\AnkiAniki`: `config.json`, `aniki.db` (lock history,
quiz answers, recall times), `warden.log`, `apps.json` (where the allowed programs were last
seen, so a lock can start them), `notepad.txt`. Nothing here writes to your
Anki collection.

A lock that misbehaves leaves a trail in `warden.log`: what it pushed away, and
a line whenever the black was out of place for more than two seconds and why.

## Limits

This is a commitment device, not a security boundary. You own the machine, so
you can always get out: Ctrl + Alt + Del, signing out, or stopping the warden
ahead of time. Programs running as administrator (Task Manager, for one) can
appear over the lock and cannot be pushed away by a normal process.
