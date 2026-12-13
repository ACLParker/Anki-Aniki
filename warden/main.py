"""The warden process.

    pythonw warden/main.py              the resident daemon (started at logon)
    python  warden/main.py --lock ID    one lock session (spawned by the daemon)
    python  warden/main.py --test SECS  a rehearsal lock that opens by itself after SECS
    python  warden/main.py --warn LOCK_EPOCH SECS TEXT   a heads-up with a countdown to the lock

The daemon has no window. It wakes every few seconds, and when the lock time
has come it runs the lock in a child process and stays behind as its watchdog:
if the child is killed, it is started again.
"""
from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
import threading
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "common")]

import aniki_common as common  # noqa: E402

MAIN = os.path.abspath(__file__)
RESUME_WITHIN_MS = 12 * 3600 * 1000     # an interrupted lock is picked up again within this
MAX_CHILD_CRASHES = 5                   # within two minutes, then give up for the day
WARN_SHOW_S = 20                        # how long the early warning stays on screen
TODAY_FRESH_MS = 30_000                 # the add-on reports today's new words every 10 s while Anki is open
TEST_REQUEST_PATH = os.path.join(common.DATA_DIR, "test_request.json")


def log(message: str) -> None:
    try:
        common.ensure_data_dir()
        if os.path.exists(common.LOG_PATH) and os.path.getsize(common.LOG_PATH) > 1_000_000:
            os.replace(common.LOG_PATH, common.LOG_PATH + ".old")
        with open(common.LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write("%s [%d] %s\n" % (dt.datetime.now().isoformat(sep=" ", timespec="seconds"),
                                       os.getpid(), message))
    except OSError:
        pass


def new_row(kind: str, cfg: dict, outcome: str | None = None, done: int = 0) -> int:
    con = common.open_db()
    try:
        with con:
            now = common.now_ms()
            cur = con.execute(
                "insert into locks (day, kind, started, ended, goal, deck, done, outcome) values (?,?,?,?,?,?,?,?)",
                (dt.date.today().isoformat(), kind, now, now if outcome else None,
                 int(cfg["goal"]), cfg["deck"], int(done), outcome))
            return int(cur.lastrowid)
    finally:
        con.close()


def learned_today(cfg: dict) -> int | None:
    """Today's new words in the configured deck, as the add-on last reported them;
    None unless Anki is open, idle and reporting on this deck and this study day."""
    status = common.read_json(common.STATUS_PATH) or {}
    today = status.get("today") or {}
    now = common.now_ms()
    if not status.get("idle") or now - int(status.get("heartbeat") or 0) > TODAY_FRESH_MS:
        return None
    if today.get("deck") != cfg["deck"]:
        return None
    if not int(today.get("day_start") or 0) <= now < int(today.get("day_end") or 0):
        return None
    return int(today.get("new") or 0)


def get_row(row_id: int) -> dict | None:
    con = common.open_db()
    try:
        row = con.execute("select * from locks where id=?", (row_id,)).fetchone()
        return dict(row) if row else None
    finally:
        con.close()


def close_row(row_id: int, outcome: str) -> None:
    con = common.open_db()
    try:
        with con:
            con.execute("update locks set ended=?, outcome=? where id=? and ended is null",
                        (common.now_ms(), outcome, row_id))
    finally:
        con.close()
    lock = common.read_json(common.LOCK_PATH) or {}
    if lock.get("id") == row_id and lock.get("active"):
        lock.update(active=False, outcome=outcome)
        common.write_json(common.LOCK_PATH, lock)


# --------------------------------------------------------------------------
# children
# --------------------------------------------------------------------------

def run_lock(row_id: int, test_seconds: float | None = None) -> int:
    from warden import win32
    from warden.lock import LockSession

    row = get_row(row_id)
    if not row or row["ended"]:
        return 0
    if win32.single_instance("Local\\AnkiAnikiLockSession") is None:
        log("another lock session is already on screen; not starting a second one")
        return 0
    if test_seconds is not None:
        # belt and braces for rehearsals: this process cannot outlive its time limit
        killer = threading.Timer(test_seconds + 10, lambda: os._exit(3))
        killer.daemon = True
        killer.start()
    outcome = LockSession(common.load_config(), row, log, test_seconds).run()
    return 0 if outcome else 1


def run_warn(lock_epoch: float, seconds: float, detail: str) -> int:
    """A heads-up at the top of every monitor with a live countdown to the lock.

    These are the warden's own windows, not Windows notifications, so they show
    whatever the notification centre and Focus Assist are set to. They never take
    the keyboard; a click dismisses them."""
    import tkinter as tk

    from warden import tkwin, win32

    win32.set_dpi_aware()
    root = tk.Tk()
    root.withdraw()
    decoy = tkwin.make_decoy(root)          # first window: lets the real ones rise above other programs
    closes_at = min(time.time() + seconds, lock_epoch)
    counters, hwnds = [], []
    for mx, my, mw, _mh in win32.monitors():
        top = tk.Toplevel(root)
        top.overrideredirect(True)
        top.configure(bg="#1a1a19", highlightbackground="#3987e5", highlightthickness=2)
        frame = tk.Frame(top, bg="#1a1a19", padx=30, pady=18)
        frame.pack()
        tk.Label(frame, text=common.APP_NAME, bg="#1a1a19", fg="#898781", font=("Segoe UI", 10)).pack()
        counter = tk.Label(frame, text="", bg="#1a1a19", fg="#f0efec", font=("Segoe UI", 20, "bold"))
        counter.pack(pady=(2, 2))
        tk.Label(frame, text=detail, bg="#1a1a19", fg="#c3c2b7", font=("Segoe UI", 11), justify="center",
                 wraplength=520).pack()
        tk.Label(frame, text="click to dismiss", bg="#1a1a19", fg="#5f5e5a", font=("Segoe UI", 9)).pack(pady=(8, 0))
        for widget in (top, frame, *frame.winfo_children()):
            widget.bind("<Button-1>", lambda _e: root.destroy())
        counters.append(counter)
        left = max(0, int(lock_epoch - time.time()))
        counter.configure(text="Screen lock in %d:%02d" % divmod(left, 60))
        top.update_idletasks()
        w, h = top.winfo_reqwidth(), top.winfo_reqheight()
        hwnd = tkwin.hwnd_of(top)
        tkwin.float_on_top(hwnd, mx + (mw - w) // 2, my + 48, w, h)
        hwnds.append(hwnd)

    def tick() -> None:
        if time.time() >= closes_at:
            root.destroy()
            return
        left = max(0, int(lock_epoch - time.time()))
        for counter in counters:
            counter.configure(text="Screen lock in %d:%02d" % divmod(left, 60))
        tkwin.park_activation(decoy)
        for hwnd in hwnds:                  # stay above whatever opened since
            if not win32.ex_style(hwnd) & win32.WS_EX_TOPMOST:
                win32.set_topmost(hwnd, True)
        root.after(250, tick)

    root.after(250, tick)
    root.mainloop()
    return 0


def spawn(*args: str) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, MAIN, *args], cwd=ROOT, close_fds=True)


# --------------------------------------------------------------------------
# daemon
# --------------------------------------------------------------------------

def beat(extra: dict | None = None) -> None:
    data = {"heartbeat": common.now_ms(), "pid": os.getpid()}
    data.update(extra or {})
    common.write_json(common.DAEMON_PATH, data)


def hold(row_id: int) -> None:
    """Keep a lock session on screen until its row is closed."""
    crashes: list[float] = []
    while True:
        child = spawn("--lock", str(row_id))
        while child.poll() is None:
            beat({"locking": row_id})
            time.sleep(2)
        row = get_row(row_id)
        if not row or row["ended"]:
            return
        now = time.monotonic()
        crashes = [t for t in crashes if now - t < 120] + [now]
        log("lock session %d ended without finishing (exit %s); restarting it" % (row_id, child.returncode))
        if len(crashes) >= MAX_CHILD_CRASHES:
            log("lock session %d keeps dying; releasing as fault" % row_id)
            close_row(row_id, "fault")
            return
        time.sleep(1)


def step(cfg: dict, warned: set) -> float:
    """One look at the clock. Returns how long to sleep."""
    now = dt.datetime.now()
    day = now.date().isoformat()
    con = common.open_db()
    try:
        open_row = con.execute(
            "select * from locks where ended is null and kind != 'test' order by id desc limit 1").fetchone()
        had_today = con.execute(
            "select 1 from locks where day=? and kind='scheduled' limit 1", (day,)).fetchone() is not None
    finally:
        con.close()

    # a lock.json left "active" by a session that no longer exists would mislead the add-on
    lock = common.read_json(common.LOCK_PATH) or {}
    if lock.get("active"):
        row = get_row(int(lock.get("id") or 0))
        if row is None or row["ended"]:
            lock.update(active=False)
            common.write_json(common.LOCK_PATH, lock)
        elif row["kind"] == "test" and common.now_ms() - row["started"] > 11 * 60000:
            close_row(int(row["id"]), "test")

    if open_row is not None:
        if common.now_ms() - open_row["started"] < RESUME_WITHIN_MS:
            hold(int(open_row["id"]))
        else:
            log("lock %d was never finished; closing it as abandoned" % open_row["id"])
            close_row(int(open_row["id"]), "abandoned")
        return 1

    if not cfg["enabled"] or now.weekday() not in cfg["lock_days"] or had_today:
        return 5
    hh, mm = common.parse_hhmm(cfg["lock_time"])
    lock_at = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    learned = learned_today(cfg)
    met = learned is not None and learned >= cfg["goal"]
    if now >= lock_at:
        if met:
            # the day's new words are already in: nothing for the lock to ask
            row_id = new_row("scheduled", cfg, outcome="early", done=learned)
            log("lock time reached with today's goal already met in Anki (%d/%d new words); "
                "lock %d not engaged" % (learned, cfg["goal"], row_id))
            return 5
        row_id = new_row("scheduled", cfg)
        log("lock time reached; engaging lock %d" % row_id)
        hold(row_id)
        return 1

    pause = max(0.5, min(5.0, (lock_at - now).total_seconds()))
    if met:
        return pause                        # no countdown for a lock that will not engage
    minutes_left = (lock_at - now).total_seconds() / 60
    due = [t for t in {int(cfg["warn_minutes"]), 1} if 0 < t and minutes_left <= t and (day, t) not in warned]
    if due and cfg["warn_minutes"] > 0:
        for t in {int(cfg["warn_minutes"]), 1}:
            if minutes_left <= t:
                warned.add((day, t))
        seconds_left = (lock_at - now).total_seconds()
        # the early warning shows for a while; the last-minute one stays until the lock
        stay = seconds_left if minutes_left <= 1 else WARN_SHOW_S
        if learned:
            detail = "%d more new words of %s open it again (%d of %d learned today). Save your work." % (
                cfg["goal"] - learned, cfg["deck"], learned, cfg["goal"])
        else:
            detail = "%d new words of %s open it again. Save your work." % (cfg["goal"], cfg["deck"])
        spawn("--warn", "%.0f" % lock_at.timestamp(), "%.0f" % stay, detail)
        log("warned: lock in %d:%02d" % divmod(int(seconds_left), 60))
    return pause


def rehearse_if_asked() -> None:
    """`aniki.py test` leaves a request here so that the rehearsal is started by this
    process, exactly as a scheduled lock is. A lock started from a console window
    gets privileges from Windows that the real one never has."""
    request = common.read_json(TEST_REQUEST_PATH)
    if not request:
        return
    try:
        os.remove(TEST_REQUEST_PATH)
    except OSError:
        return
    if common.now_ms() - int(request.get("asked") or 0) > 60_000:
        return
    seconds = max(5.0, min(600.0, float(request.get("seconds") or 30)))
    log("rehearsal requested (%.0f s)" % seconds)
    child = spawn("--test", "%.0f" % seconds)
    while child.poll() is None:
        beat({"rehearsing": True})
        time.sleep(1)


def run_daemon() -> int:
    from warden import win32

    if win32.single_instance("Local\\AnkiAnikiWardenDaemon") is None:
        return 0
    log("daemon started (python %s)" % sys.version.split()[0])
    warned: set = set()
    while True:
        pause = 5.0
        try:
            cfg = common.load_config()
            beat({"lock_time": cfg["lock_time"], "enabled": cfg["enabled"]})
            rehearse_if_asked()
            pause = step(cfg, warned)
        except Exception:
            log("daemon error:\n" + traceback.format_exc())
        time.sleep(pause)


def main(argv: list[str]) -> int:
    try:
        if len(argv) >= 2 and argv[0] == "--lock":
            return run_lock(int(argv[1]))
        if len(argv) >= 2 and argv[0] == "--test":
            seconds = max(5.0, min(600.0, float(argv[1])))
            return run_lock(new_row("test", common.load_config()), test_seconds=seconds)
        if len(argv) >= 4 and argv[0] == "--warn":
            return run_warn(float(argv[1]), float(argv[2]), argv[3])
        return run_daemon()
    except Exception:
        log("fatal:\n" + traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
