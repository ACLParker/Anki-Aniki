"""Anki Aniki command line.

    python aniki.py install      copy the add-on into Anki, start the warden at every logon, start it now
    python aniki.py uninstall    undo all of that (your history in %APPDATA%\\AnkiAniki is kept)
    python aniki.py start|stop   start or stop the warden daemon
    python aniki.py status       what is installed, running and scheduled
    python aniki.py test [SECS]  rehearse the lock; it opens by itself after SECS (default 30)
    python aniki.py lock-now     engage a real lock immediately
    python aniki.py config       print the settings file path and its current contents
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
import winreg

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [ROOT, os.path.join(ROOT, "common")]

import aniki_common as common  # noqa: E402

MAIN = os.path.join(ROOT, "warden", "main.py")
ADDON_SRC = os.path.join(ROOT, "addon")
ADDON_NAME = "anki_aniki"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "AnkiAniki"


def addons_dir() -> str:
    return os.path.join(os.environ.get("ANIKI_ANKI_BASE")
                        or os.path.join(os.environ["APPDATA"], "Anki2"), "addons21")


def pythonw() -> str:
    """The windowless interpreter next to the one running this script."""
    candidate = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return candidate if os.path.exists(candidate) else sys.executable


def daemon_pid() -> int | None:
    info = common.read_json(common.DAEMON_PATH) or {}
    if common.now_ms() - int(info.get("heartbeat") or 0) < 30_000:
        return int(info.get("pid") or 0) or None
    return None


def install_addon() -> str:
    dest = os.path.join(addons_dir(), ADDON_NAME)
    os.makedirs(dest, exist_ok=True)
    for name in os.listdir(dest):                       # replace our files, keep Anki's meta.json
        if name in ("meta.json", "__pycache__"):
            continue
        path = os.path.join(dest, name)
        shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
    for name in os.listdir(ADDON_SRC):
        if name == "__pycache__":
            continue
        src = os.path.join(ADDON_SRC, name)
        if os.path.isdir(src):
            shutil.copytree(src, os.path.join(dest, name), ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy2(src, dest)
    shutil.copy2(os.path.join(ROOT, "common", "aniki_common.py"), dest)
    return dest


def cmd_install(args: list[str]) -> int:
    cfg = common.load_config()
    if not os.path.exists(common.CONFIG_PATH):
        common.save_config(cfg)
    print("Add-on copied to   ", install_addon())
    print("Settings file      ", common.CONFIG_PATH)
    if "--addon-only" in args:
        return 0
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, '"%s" "%s"' % (pythonw(), MAIN))
    print("Warden starts at logon (HKCU\\...\\Run\\%s)" % RUN_VALUE)

    hh, mm = common.parse_hhmm(cfg["lock_time"])
    now = dt.datetime.now()
    if now >= now.replace(hour=hh, minute=mm, second=0, microsecond=0) and now.weekday() in cfg["lock_days"]:
        # installing in the evening must not black out the screen this very second
        con = common.open_db()
        seen = con.execute("select 1 from locks where day=? and kind='scheduled'", (now.date().isoformat(),)).fetchone()
        if not seen:
            with con:
                ms = common.now_ms()
                con.execute("insert into locks (day, kind, started, ended, goal, deck, outcome) values (?,?,?,?,?,?,?)",
                            (now.date().isoformat(), "scheduled", ms, ms, cfg["goal"], cfg["deck"], "skipped"))
            print("It is already past %s, so the first lock will be tomorrow." % cfg["lock_time"])
        con.close()
    if daemon_pid():
        # a running warden keeps the code it started with: restart it, unless that would drop a lock
        if (common.read_json(common.LOCK_PATH) or {}).get("active"):
            print("A lock is on screen, so the running warden was left alone. Run install again afterwards.")
        else:
            cmd_stop([])
    cmd_start([])
    print("\nRestart Anki once so it loads the add-on (Tools > Anki Aniki dashboard).")
    print("Lock: %s daily until %d new words of %s are learned. Emergency hatch: %s, then type the phrase." % (
        cfg["lock_time"], cfg["goal"], cfg["deck"], cfg["hatch_hotkey"]))
    return 0


def cmd_uninstall(_args: list[str]) -> int:
    cmd_stop([])
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, RUN_VALUE)
        print("Removed the logon entry.")
    except FileNotFoundError:
        pass
    dest = os.path.join(addons_dir(), ADDON_NAME)
    if os.path.isdir(dest):
        shutil.rmtree(dest)
        print("Removed the add-on from", dest)
    print("History and settings are still in", common.DATA_DIR)
    return 0


def cmd_start(_args: list[str]) -> int:
    if daemon_pid():
        print("Warden already running (pid %d)." % daemon_pid())
        return 0
    subprocess.Popen([pythonw(), MAIN], cwd=ROOT, close_fds=True,
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    for _ in range(40):
        time.sleep(0.25)
        if daemon_pid():
            print("Warden started (pid %d)." % daemon_pid())
            return 0
    print("The warden did not report in. See", common.LOG_PATH)
    return 1


def cmd_stop(_args: list[str]) -> int:
    pid = daemon_pid()
    if not pid:
        print("Warden is not running.")
        return 0
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    try:
        os.remove(common.DAEMON_PATH)
    except OSError:
        pass
    print("Warden stopped (pid %d). Any lock on screen is gone with it." % pid)
    return 0


def cmd_status(_args: list[str]) -> int:
    cfg = common.load_config()
    pid = daemon_pid()
    addon = os.path.join(addons_dir(), ADDON_NAME, "__init__.py")
    status = common.read_json(common.STATUS_PATH) or {}
    age = (common.now_ms() - int(status.get("heartbeat") or 0)) / 1000
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            run = winreg.QueryValueEx(key, RUN_VALUE)[0]
    except FileNotFoundError:
        run = None
    print("Warden daemon   :", "running, pid %d" % pid if pid else "NOT running")
    print("Starts at logon :", "yes" if run else "no")
    print("Add-on in Anki  :", "installed" if os.path.exists(addon) else "NOT installed")
    print("Add-on heartbeat:", "%.0f s ago" % age if status else "never seen (is Anki running, restarted since install?)")
    print("Lock            : %s, %s at %s on days %s, %d new words of %s a day" % (
        "enabled" if cfg["enabled"] else "DISABLED", "daily" if len(cfg["lock_days"]) == 7 else "some days",
        cfg["lock_time"], cfg["lock_days"], cfg["goal"], cfg["deck"]))
    today = status.get("today") or {}
    if status.get("idle") and age < 30 and today.get("deck") == cfg["deck"]:
        print("New words today : %d of %d%s" % (today.get("new") or 0, cfg["goal"],
                                               " (goal met)" if (today.get("new") or 0) >= cfg["goal"] else ""))
    print("Allowed programs:", ", ".join(cfg["allowed_apps"]))
    print("Hatch           : %s, then type: %s" % (cfg["hatch_hotkey"], cfg["hatch_phrase"]))
    con = common.open_db()
    rows = con.execute("select * from locks order by id desc limit 5").fetchall()
    con.close()
    for r in rows:
        print("  lock %-3d %s %-9s %-10s %d/%d" % (
            r["id"], dt.datetime.fromtimestamp(r["started"] / 1000).strftime("%Y-%m-%d %H:%M"),
            r["kind"], r["outcome"] or "ACTIVE", r["done"], r["goal"]))
    return 0


def cmd_test(args: list[str]) -> int:
    seconds = max(5.0, min(600.0, float(args[0]) if args else 30.0))
    print("Rehearsal lock for %.0f s. Hatch: %s. It also opens early if the goal is met." % (
        seconds, common.load_config()["hatch_hotkey"]))
    if not daemon_pid():
        # Not the real thing: a lock started from this console gets focus privileges
        # from Windows that the warden's own lock does not have.
        print("The warden is not running, so the rehearsal starts from this window instead.")
        return subprocess.call([sys.executable, MAIN, "--test", "%.0f" % seconds], cwd=ROOT)

    def last_test() -> tuple[int, str | None]:
        con = common.open_db()
        row = con.execute("select id, outcome from locks where kind='test' order by id desc limit 1").fetchone()
        con.close()
        return (int(row["id"]), row["outcome"]) if row else (0, None)

    before, _ = last_test()
    common.write_json(os.path.join(common.DATA_DIR, "test_request.json"),
                      {"asked": common.now_ms(), "seconds": seconds})
    print("Asked the warden to start it, the same way it starts the 6 PM lock. A few seconds...")
    deadline = time.time() + seconds + 40
    while time.time() < deadline:
        time.sleep(0.5)
        row_id, outcome = last_test()
        if row_id > before and outcome:
            print("Rehearsal over: %s." % outcome)
            return 0
    print("The rehearsal did not report back. See", common.LOG_PATH)
    return 1


def cmd_lock_now(_args: list[str]) -> int:
    cfg = common.load_config()
    con = common.open_db()
    with con:
        con.execute("insert into locks (day, kind, started, goal, deck) values (?,?,?,?,?)",
                    (dt.date.today().isoformat(), "manual", common.now_ms(), cfg["goal"], cfg["deck"]))
    con.close()
    if daemon_pid():
        print("Lock requested; the warden engages it within a few seconds.")
        return 0
    print("The warden is not running, so nothing will engage the lock. Run: python aniki.py start")
    return 1


def cmd_config(_args: list[str]) -> int:
    print(common.CONFIG_PATH)
    print(json.dumps(common.load_config(), indent=2, ensure_ascii=False))
    return 0


COMMANDS = {"install": cmd_install, "uninstall": cmd_uninstall, "start": cmd_start, "stop": cmd_stop,
            "status": cmd_status, "test": cmd_test, "lock-now": cmd_lock_now, "config": cmd_config}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        sys.exit(2)
    sys.exit(COMMANDS[sys.argv[1]](sys.argv[2:]))
