"""Everything the dashboard shows, computed from Anki's own review log (time to
recall: cues.py's log, read against it).

No aqt imports: `db` only needs `.all(sql, *args)` (Anki's DBProxy has it, and
the tests wrap sqlite3 the same way), so this runs outside Anki too.

Anki answer buttons: ease 1 = Again, 2 = Hard, 3 = Good, 4 = Easy.
Review-log types:    0 = learning, 1 = review, 2 = relearning, 3 = cram/filtered.
Card types:          0 = new, 1 = learning, 2 = review, 3 = relearning.

A "new word learned" on a study day is a card answered for the first time that
day that also finished its learning steps that day (graduated to review). The
lock counts these, and the dashboard's goal, streak and charts count the same.
"""
from __future__ import annotations

import datetime as dt
import html
import math
import re
import time

MATURE_DAYS = 21
ANSWER_TYPES = (0, 1, 2, 3)
RECALL_LIMIT_S = 5      # the routine: if nothing comes within about five seconds, show the answer
RECALL_DAYS = 30        # how far back the dashboard's time-to-recall line goes

_TAG = re.compile(r"<[^>]+>")
_SOUND = re.compile(r"\[sound:[^\]]*\]")


def plain(text: str) -> str:
    text = _SOUND.sub("", text or "")
    text = re.sub(r"<br\s*/?>", " ", text, flags=re.I)
    return html.unescape(_TAG.sub("", text)).strip()


def deck_ids(db, deck_name: str) -> list[int]:
    """The deck and its sub-decks. Anki stores 'A::B' as 'A\\x1fB'."""
    want = deck_name.replace("::", "\x1f").lower()
    ids = []
    for did, name in db.all("select id, name from decks"):
        low = (name or "").lower()
        if low == want or low.startswith(want + "\x1f"):
            ids.append(int(did))
    return ids


def _in(ids) -> str:
    return "(" + ",".join(str(int(i)) for i in ids) + ")"


def category(ctype: int, queue: int, ivl: int) -> str:
    if queue == -1:
        return "suspended"
    if ctype == 0:
        return "new"
    if ctype in (1, 3):
        return "learning"
    return "mature" if ivl >= MATURE_DAYS else "young"


def _field_map(db) -> dict:
    out: dict = {}
    for ntid, ord_, name in db.all("select ntid, ord, name from fields"):
        out.setdefault(int(ntid), {})[(name or "").lower()] = int(ord_)
    return out


def _pick(fields: list, fmap: dict, names: tuple, fallback) -> str:
    for name in names:
        if name in fmap and fmap[name] < len(fields):
            return plain(fields[fmap[name]])
    if fallback is not None and fallback < len(fields):
        return plain(fields[fallback])
    return ""


def anki_day(ts_ms: int, rollover: int) -> dt.date:
    """The 'study day' a timestamp falls in (Anki's day turns over at 4am by default)."""
    return dt.datetime.fromtimestamp(ts_ms / 1000 - rollover * 3600).date()


def day_start_ms(ts_ms: int, rollover: int) -> int:
    """When the study day containing `ts_ms` began, in epoch ms."""
    start = dt.datetime.combine(anki_day(ts_ms, rollover), dt.time()) + dt.timedelta(hours=rollover)
    return int(start.timestamp() * 1000)


def new_learned(db, ids: list[int], since_ms: int, min_answer_ms: int = 0) -> int:
    """New words learned since `since_ms`: cards of the deck answered for the first
    time at or after it that have since left learning (graduated to review).

    The answer that graduated a card is its last learning-type answer; it must
    have taken at least `min_answer_ms`. Reads the review log and the cards'
    current state rather than counting button presses, so an undo in Anki takes
    the word back off the tally."""
    if not ids:
        return 0
    rows = db.all(
        "select count(*) from revlog r join ("
        "  select l.cid, max(l.id) as grad from revlog l join cards c on c.id = l.cid"
        "  where l.id >= ? and l.type = 0 and l.ease between 1 and 4"
        "  and c.type in (2, 3) and (c.did in %s or c.odid in %s)"
        "  and not exists (select 1 from revlog p where p.cid = l.cid and p.id < ?"
        "                  and p.type in (0,1,2,3) and p.ease between 1 and 4)"
        "  group by l.cid"
        ") g on r.id = g.grad where r.time >= ?" % (_in(ids), _in(ids)),
        int(since_ms),
        int(since_ms),
        int(min_answer_ms),
    )
    return int(rows[0][0] or 0) if rows else 0


def _median(values: list) -> float | None:
    values = sorted(values)
    n = len(values)
    if not n:
        return None
    return values[n // 2] if n % 2 else (values[n // 2 - 1] + values[n // 2]) / 2


def _r1(x: float | None) -> float | None:
    return None if x is None else round(x, 1)


def recall_summary(revlog: list, rows: list, rollover: int, today: dt.date) -> dict:
    """Time to recall (question drawn to Show Answer, logged by cues.py) for the dashboard.

    `revlog` is the deck's review log as build() reads it, (id, cid, ease, ms, type);
    `rows` are cues.py's log, {revlog_id, ms, peeked}. Only rows whose answer is still
    in the review log count: answers to other decks, and answers Anki undid, drop out.
    "Whole" is Anki's own time for the same answers, question to grade (capped by the
    deck's maximum answer time, 60 s unless changed)."""
    answers = {rid: (ease, typ, ms) for rid, _cid, ease, ms, typ in revlog}
    timed = []
    for row in rows:
        hit = answers.get(int(row["revlog_id"]))
        if not hit:
            continue
        ease, typ, whole_ms = hit
        timed.append({
            "day": anki_day(int(row["revlog_id"]), rollover),
            "s": int(row["ms"]) / 1000, "whole": whole_ms / 1000,
            "kind": {0: "learn", 2: "relearn"}.get(typ, "review"),
            "pass": ease > 1, "peeked": bool(row["peeked"]),
        })
    out: dict = {"limit": RECALL_LIMIT_S, "first": None, "daily": [], "week": None,
                 "by_day": {}, "by_week": {}}
    if not timed:
        return out
    first = min(t["day"] for t in timed)
    out["first"] = first.isoformat()

    by_day: dict = {}
    by_week: dict = {}
    for t in timed:
        by_day.setdefault(t["day"], []).append(t)
        if t["day"] <= today:
            # weeks end on today, 7 days back, and so on: the same weeks the answers chart groups by
            end = today - dt.timedelta(days=(today - t["day"]).days // 7 * 7)
            by_week.setdefault(end, []).append(t)

    def brief(ts: list) -> dict:
        return {"n": len(ts), "median": _r1(_median([t["s"] for t in ts])),
                "whole": _r1(_median([t["whole"] for t in ts]))}

    # every day and week with a timed answer, for the line over the answers-per-day chart
    out["by_day"] = {d.isoformat(): brief(ts) for d, ts in by_day.items()}
    out["by_week"] = {d.isoformat(): brief(ts) for d, ts in by_week.items()}
    d = max(first, today - dt.timedelta(days=RECALL_DAYS - 1))
    while d <= today:
        ts = by_day.get(d, [])
        out["daily"].append({
            "d": d.isoformat(), "n": len(ts),
            "median": _r1(_median([t["s"] for t in ts])),
            "over": sum(t["s"] > RECALL_LIMIT_S for t in ts),
            "whole": _r1(_median([t["whole"] for t in ts])),
        })
        d += dt.timedelta(days=1)

    week = [t for t in timed if (today - t["day"]).days < 7]

    def kind(name: str) -> dict:
        ts = [t for t in week if t["kind"] == name]
        return {"n": len(ts), "median": _r1(_median([t["s"] for t in ts])),
                "whole": _r1(_median([t["whole"] for t in ts]))}

    over = [t for t in week if t["s"] > RECALL_LIMIT_S]
    peeks = [t for t in week if t["peeked"]]
    out["week"] = {
        "n": len(week), "review": kind("review"), "learn": kind("learn"), "relearn": kind("relearn"),
        "over": len(over), "over_pass": sum(t["pass"] for t in over),
        "peeks": len(peeks), "peek_pass": sum(t["pass"] for t in peeks),
    }
    return out


def build(db, cfg: dict, rollover: int = 4, crt: int | None = None, now: float | None = None,
          locks: list | None = None, quiz_rows: list | None = None, recall_rows: list | None = None) -> dict:
    now = now or time.time()
    now_ms = int(now * 1000)
    goal = int(cfg.get("goal", 20))
    min_answer_ms = int(float(cfg.get("min_answer_seconds", 0) or 0) * 1000)
    internal_days = int(cfg.get("internalized_days", 21))
    gap_ms = int(cfg.get("session_gap_minutes", 15)) * 60000
    lock_days = set(cfg.get("lock_days", range(7)))
    ids = deck_ids(db, cfg.get("deck", ""))
    out: dict = {
        "deck": cfg.get("deck", ""),
        "deck_found": bool(ids),
        "goal": goal,
        "generated": now_ms,
        "internalized_days": internal_days,
    }
    if not ids:
        return out
    where = "(c.did in %s or c.odid in %s)" % (_in(ids), _in(ids))

    # ---- cards + notes ---------------------------------------------------
    fmaps = _field_map(db)
    notes = {}
    for nid, mid, flds in db.all(
        "select n.id, n.mid, n.flds from notes n where n.id in "
        "(select c.nid from cards c where %s)" % where
    ):
        fields = (flds or "").split("\x1f")
        fmap = fmaps.get(int(mid), {})
        notes[int(nid)] = (
            _pick(fields, fmap, ("word", "expression", "front", "vocab"), 0),
            _pick(fields, fmap, ("word reading", "reading", "kana"), None),
            _pick(fields, fmap, ("word meaning", "meaning", "back", "english", "definition"), 1),
        )

    cards = {}
    cats = {"new": 0, "learning": 0, "young": 0, "mature": 0, "suspended": 0}
    for cid, nid, ctype, queue, ivl, factor, reps, lapses, due in db.all(
        "select c.id, c.nid, c.type, c.queue, c.ivl, c.factor, c.reps, c.lapses, c.due "
        "from cards c where %s" % where
    ):
        cat = category(int(ctype), int(queue), int(ivl))
        cats[cat] += 1
        cards[int(cid)] = {
            "nid": int(nid), "type": int(ctype), "queue": int(queue), "ivl": int(ivl),
            "factor": int(factor), "reps": int(reps), "lapses": int(lapses),
            "due": int(due), "cat": cat,
        }
    total_cards = len(cards)

    # ---- review log ------------------------------------------------------
    revlog = [
        (int(i), int(cid), int(ease), int(t), int(typ))
        for i, cid, ease, t, typ in db.all(
            "select r.id, r.cid, r.ease, r.time, r.type from revlog r "
            "where r.cid in (select c.id from cards c where %s) "
            "and r.ease between 1 and 4 and r.type in (0,1,2,3) order by r.id" % where
        )
    ]

    per_card: dict = {}
    days: dict = {}
    for rid, cid, ease, ms, typ in revlog:
        pc = per_card.setdefault(cid, {"n": 0, "pass": 0, "again": 0, "ms": 0, "last": 0,
                                       "rev_n": 0, "rev_pass": 0,
                                       # the first run of learning answers, while the card was new
                                       "first": rid, "from_new": typ == 0, "learning": typ == 0,
                                       "left": False, "learn_last": None, "learn_ms": 0})
        pc["n"] += 1
        pc["pass"] += ease > 1
        pc["again"] += ease == 1
        pc["ms"] += ms
        pc["last"] = rid
        if pc["learning"]:
            if typ == 0:
                pc["learn_last"], pc["learn_ms"] = rid, ms
            elif typ in (1, 2):                 # a review or a lapse: it had graduated
                pc["learning"], pc["left"] = False, True
        if typ == 1:
            pc["rev_n"] += 1
            pc["rev_pass"] += ease > 1
        d = anki_day(rid, rollover)
        day = days.setdefault(d, {"e": [0, 0, 0, 0], "new": 0, "seen": 0, "ms": 0,
                                  "rev_n": 0, "rev_pass": 0, "lapsed": [],
                                  "learned_ids": [], "seen_ids": []})
        day["e"][ease - 1] += 1
        day["ms"] += ms
        if typ == 1:
            day["rev_n"] += 1
            day["rev_pass"] += ease > 1
            if ease == 1 and cid not in day["lapsed"]:     # a lapse: a review graded Again
                day["lapsed"].append(cid)

    # ---- new words: first seen and graduated on the same study day -------
    learned_at: dict = {}                       # cid -> id of the answer that graduated it
    for cid, pc in per_card.items():
        if not pc["from_new"]:
            continue
        first_day = anki_day(pc["first"], rollover)
        days[first_day]["seen"] += 1
        card = cards.get(cid)
        graduated = pc["left"] or (card is not None and card["type"] in (2, 3))
        if (graduated and pc["learn_last"] and pc["learn_ms"] >= min_answer_ms
                and anki_day(pc["learn_last"], rollover) == first_day):
            days[first_day]["new"] += 1
            days[first_day]["learned_ids"].append(cid)
            learned_at[cid] = pc["learn_last"]
        else:
            days[first_day]["seen_ids"].append(cid)

    today = anki_day(now_ms, rollover)

    # ---- daily series, first study day -> today --------------------------
    daily = []
    if days:
        d = min(days)
        while d <= today:
            day = days.get(d)
            daily.append({
                "d": d.isoformat(),
                "e": day["e"] if day else [0, 0, 0, 0],
                "new": day["new"] if day else 0,
                "seen": day["seen"] if day else 0,
                "min": round(day["ms"] / 60000, 1) if day else 0,
            })
            d += dt.timedelta(days=1)

    # ---- streaks: consecutive lock days on which the goal was met --------
    def met(d: dt.date) -> bool:
        return d in days and days[d]["new"] >= goal

    def counts(d: dt.date) -> bool:
        return d.weekday() in lock_days

    streak = 0
    d = today
    if not met(d):
        d -= dt.timedelta(days=1)          # today is still open; don't punish it yet
    first = min(days) if days else today
    while d >= first:
        if met(d):
            streak += 1
        elif counts(d):
            break
        d -= dt.timedelta(days=1)
    best = run = 0
    d = first
    while d <= today:
        if met(d):
            run += 1
            best = max(best, run)
        elif counts(d):
            run = 0
        d += dt.timedelta(days=1)

    # ---- retention -------------------------------------------------------
    def retention(n_days: int | None):
        n = p = 0
        for d, day in days.items():
            if n_days is None or (today - d).days < n_days:
                n += day["rev_n"]
                p += day["rev_pass"]
        return {"n": n, "rate": round(p / n, 4) if n else None}

    # ---- words -----------------------------------------------------------
    words = []
    for cid, pc in per_card.items():
        card = cards.get(cid)
        if not card:
            continue
        word, reading, meaning = notes.get(card["nid"], ("?", "", ""))
        n = pc["n"]
        avg_s = pc["ms"] / n / 1000 if n else 0
        p_adj = (pc["pass"] + 1) / (n + 2)
        ivl = max(0, card["ivl"]) if card["type"] == 2 else 0
        ivl_part = min(1.0, math.log1p(ivl) / math.log1p(180))
        speed_part = max(0.0, min(1.0, (20 - avg_s) / 15))
        mastery = 100 * (0.45 * p_adj + 0.40 * ivl_part + 0.15 * speed_part) - 8 * card["lapses"]
        words.append({
            "cid": cid, "word": word, "reading": reading, "meaning": meaning,
            "cat": card["cat"], "ivl": ivl, "ease": round(card["factor"] / 10),
            "n": n, "again": pc["again"], "lapses": card["lapses"],
            "pass": round(pc["pass"] / n, 3) if n else 0,
            "sec": round(avg_s, 1), "last": pc["last"],
            "mastery": int(round(max(0.0, min(100.0, mastery)))),
            "internalized": card["cat"] != "suspended" and card["type"] == 2 and ivl >= internal_days,
        })
    words.sort(key=lambda w: (-w["mastery"], w["word"]))

    # ---- sessions --------------------------------------------------------
    sessions = []
    cur = None
    for rid, cid, ease, ms, typ in revlog:
        if cur is None or rid - cur["end"] > gap_ms:
            cur = {"start": rid - min(ms, 60000), "end": rid, "n": 0, "cids": set(),
                   "new": 0, "again": 0, "ok": 0, "ms": 0}
            sessions.append(cur)
        cur["end"] = rid
        cur["n"] += 1
        cur["cids"].add(cid)
        cur["ok"] += ease > 1
        cur["again"] += ease == 1
        cur["ms"] += ms
        cur["new"] += learned_at.get(cid) == rid      # a new word counts in the session it graduated in
    locks = locks or []
    sess_out = []
    for s in sessions:
        lock = None
        for lk in locks:
            if lk.get("kind") == "test":
                continue
            lk_end = lk.get("ended") or now_ms
            if s["start"] <= lk_end and s["end"] >= lk["started"]:
                lock = lk.get("outcome") or "active"
                break
        sess_out.append({
            "start": s["start"], "end": s["end"],
            "min": round((s["end"] - s["start"]) / 60000, 1),
            "n": s["n"], "words": len(s["cids"]), "new": s["new"],
            "again": s["again"], "acc": round(s["ok"] / s["n"], 3),
            "sec": round(s["ms"] / s["n"] / 1000, 1), "lock": lock,
        })

    def averages(rows):
        if not rows:
            return None
        k = len(rows)
        return {
            "count": k,
            "min": round(sum(r["min"] for r in rows) / k, 1),
            "n": round(sum(r["n"] for r in rows) / k, 1),
            "words": round(sum(r["words"] for r in rows) / k, 1),
            "new": round(sum(r["new"] for r in rows) / k, 1),
            "acc": round(sum(r["acc"] * r["n"] for r in rows) / max(1, sum(r["n"] for r in rows)), 3),
            "sec": round(sum(r["sec"] * r["n"] for r in rows) / max(1, sum(r["n"] for r in rows)), 1),
        }

    # ---- forecast: reviews coming due over the next two weeks -------------
    forecast = [0] * 14
    if crt:
        today_idx = int((now - crt) // 86400)
        for card in cards.values():
            if card["queue"] == -1:
                continue
            if card["type"] == 2:
                off = card["due"] - today_idx
                if off < 14:
                    forecast[max(0, off)] += 1
            elif card["type"] in (1, 3):
                forecast[0] += 1

    # ---- quiz history ----------------------------------------------------
    quiz_rows = quiz_rows or []
    q_by_card: dict = {}
    q_by_quiz: dict = {}
    for row in quiz_rows:
        qc = q_by_card.setdefault(row["cid"], [0, 0])
        qc[0] += 1
        qc[1] += row["correct"]
        qq = q_by_quiz.setdefault(row["quiz_id"], {"id": row["quiz_id"], "mode": row["mode"],
                                                   "n": 0, "ok": 0, "ms": 0})
        qq["n"] += 1
        qq["ok"] += row["correct"]
        qq["ms"] += row["ms"]
    for w in words:
        qc = q_by_card.get(w["cid"])
        w["quiz_n"] = qc[0] if qc else 0
        w["quiz_ok"] = qc[1] if qc else 0
    quizzes = sorted(q_by_quiz.values(), key=lambda q: -q["id"])

    studied = len(per_card)
    total_ms = sum(r[3] for r in revlog)
    today_row = days.get(today)
    out.update({
        "total_cards": total_cards,
        "studied": studied,
        "internalized": sum(1 for w in words if w["internalized"]),
        "categories": cats,
        "today": {
            "new": today_row["new"] if today_row else 0,
            "seen": today_row["seen"] if today_row else 0,
            "reviews": sum(today_row["e"]) if today_row else 0,
            "min": round(today_row["ms"] / 60000, 1) if today_row else 0,
        },
        "streak": {"current": streak, "best": best},
        "retention": {"d30": retention(30), "all": retention(None)},
        "totals": {
            "reviews": len(revlog),
            "hours": round(total_ms / 3600000, 1),
            "days": len(days),
            "eases": [sum(1 for r in revlog if r[2] == k) for k in (1, 2, 3, 4)],
        },
        "daily": daily,
        "words": words,
        "sessions": sess_out[::-1][:400],
        "session_avg": {"recent": averages(sess_out[-30:]), "all": averages(sess_out)},
        "forecast": forecast,
        "locks": sorted(locks, key=lambda lk: -lk["started"])[:200],
        "quizzes": quizzes[:50],
        "quiz_total": {"n": len(quiz_rows), "ok": sum(r["correct"] for r in quiz_rows)},
        # the words behind each day's bars, for the dashboard's drill-down: new words learned,
        # new cards seen but not learned that day, and reviews that lapsed (graded Again)
        "day_words": {
            d.isoformat(): {"learned": day["learned_ids"], "seen": day["seen_ids"], "lapsed": day["lapsed"]}
            for d, day in days.items() if day["learned_ids"] or day["seen_ids"] or day["lapsed"]
        },
        "recall": recall_summary(revlog, recall_rows or [], rollover, today),
    })
    return out
