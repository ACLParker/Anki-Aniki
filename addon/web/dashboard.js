/* Anki Aniki dashboard. Talks to the add-on through Anki's pycmd bridge:
     pycmd("aniki:<command>:<json>", callback)                                  */
(function () {
  "use strict";
  const $ = (sel, el) => (el || document).querySelector(sel);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const sum = (a) => a.reduce((x, y) => x + y, 0);
  const pct = (x) => (x == null ? "–" : Math.round(x * 100) + "%");
  const num = (x) => Number(x).toLocaleString("en-US");
  const call = (cmd, payload, cb) => pycmd("aniki:" + cmd + ":" + JSON.stringify(payload == null ? null : payload), cb);

  const root = $("#aniki");
  const tip = $("#tip");
  let S = null;            // stats
  let CFG = null;          // config
  let WARDEN = null;
  let DECK_LIMIT = null;   // Anki's own New cards/day for the deck
  const ui = {
    tab: "overview", range: 90, wordCat: "all", wordSort: "mastery", wordDir: -1, wordQ: "",
    quiz: null, quizSetup: { pool: "internalized", mode: "w2m", len: 10 }, saved: "",
  };

  const RATINGS = [["Again", "--again"], ["Hard", "--hard"], ["Good", "--good"], ["Easy", "--easy"]];
  const STAGES = [["new", "New", "--new"], ["learning", "Learning", "--learning"], ["young", "Young", "--young"],
                  ["mature", "Mature", "--mature"], ["suspended", "Suspended", "--suspended"]];
  const STAGE_LABEL = Object.fromEntries(STAGES.map((s) => [s[0], s[1]]));
  const STAGE_VAR = Object.fromEntries(STAGES.map((s) => [s[0], s[2]]));
  const LOCK_LABEL = { completed: "Lock · completed", early: "Lock · goal met before", exhausted: "Lock · deck finished",
                       escaped: "Lock · hatch used", active: "Lock · active", fault: "Lock · fault", abandoned: "Lock · abandoned" };

  // ---------------------------------------------------------------- tooltip
  function showTip(evt, title, rows) {
    tip.innerHTML = '<div class="t">' + esc(title) + "</div>" + rows.map((r) =>
      '<div class="r"><span>' + (r[2] ? '<i style="background:var(' + r[2] + ')"></i>' : "") + esc(r[0]) +
      "</span><b>" + esc(r[1]) + "</b></div>").join("");
    tip.style.display = "block";
    const w = tip.offsetWidth, h = tip.offsetHeight;
    let x = evt.clientX + 14, y = evt.clientY + 14;
    if (x + w > innerWidth - 8) x = evt.clientX - w - 14;
    if (y + h > innerHeight - 8) y = evt.clientY - h - 14;
    tip.style.left = Math.max(8, x) + "px";
    tip.style.top = Math.max(8, y) + "px";
  }
  const hideTip = () => { tip.style.display = "none"; };

  // ------------------------------------------------- overlay for cut-off text
  const peek = $("#peek");
  let peekFor = null;
  function hidePeek() { peekFor = null; peek.classList.remove("on"); }
  document.addEventListener("mouseover", (e) => {
    const el = e.target.closest ? e.target.closest("td.meaning, td.word") : null;
    if (el === peekFor) return;
    peekFor = el;
    if (!el || el.scrollWidth <= el.clientWidth + 1) { peek.classList.remove("on"); return; }
    peek.innerHTML = el.innerHTML;
    const r = el.getBoundingClientRect();
    peek.style.minWidth = Math.min(480, Math.round(r.width) + 11) + "px";
    // sits exactly over the cell, so the text appears to unfold in place
    peek.style.left = Math.max(8, Math.min(r.left - 11, innerWidth - peek.offsetWidth - 8)) + "px";
    peek.style.top = Math.max(8, Math.min(r.top - 1, innerHeight - peek.offsetHeight - 8)) + "px";
    peek.classList.add("on");
  });
  document.addEventListener("scroll", hidePeek, true);

  // ----------------------------------------------------------------- dates
  const dayDate = (iso) => new Date(iso + "T12:00:00");
  const fmtDay = (d) => d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
  const fmtDayLong = (d) => d.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", year: "numeric" });
  const fmtTime = (ms) => new Date(ms).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
  const fmtMin = (m) => (m >= 60 ? Math.floor(m / 60) + "h " + Math.round(m % 60) + "m" : (m < 10 ? m.toFixed(1) : Math.round(m)) + " min");
  function ago(ms) {
    const d = Math.floor((Date.now() - ms) / 86400000);
    return d <= 0 ? "today" : d === 1 ? "yesterday" : d < 60 ? d + " days ago" : Math.round(d / 30) + " months ago";
  }

  // ---------------------------------------------------------- column chart
  function niceScale(max) {
    if (max <= 4) return { top: 4, step: 1 };
    const raw = max / 4, mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw);
    return { top: Math.ceil(max / step) * step, step: step };
  }

  /* rows: [{label, title, v: [..per series..], extra: [[name, value], ...]}]
     series: [[name, cssVar], ...] stacked bottom-up in the order given            */
  function columns(host, rows, series, opts) {
    opts = opts || {};
    const W = Math.max(280, host.clientWidth), H = opts.height || 200;
    const pl = 36, pr = 6, pt = 10, pb = 22, iw = W - pl - pr, ih = H - pt - pb;
    const scale = niceScale(Math.max(1, opts.goal || 0, ...rows.map((r) => sum(r.v))));
    const y = (v) => pt + ih - (v / scale.top) * ih;
    const slot = iw / Math.max(1, rows.length);
    const bw = Math.max(1, Math.min(24, slot >= 5 ? slot - 2 : slot));
    const gap = bw >= 6 ? 2 : 0;
    let g = "";
    for (let t = 0; t <= scale.top + 1e-9; t += scale.step) {
      g += '<line class="' + (t === 0 ? "baseline" : "gridline") + '" x1="' + pl + '" x2="' + (W - pr) + '" y1="' + y(t) + '" y2="' + y(t) + '"/>' +
        '<text x="' + (pl - 8) + '" y="' + (y(t) + 4) + '" text-anchor="end">' + num(t) + "</text>";
    }
    const every = Math.max(1, Math.ceil(rows.length / Math.max(2, Math.floor(iw / 70))));
    rows.forEach((r, i) => {
      const cx = pl + slot * i + slot / 2, x0 = cx - bw / 2;
      let acc = 0;
      const live = r.v.map((v, k) => [v, k]).filter((p) => p[0] > 0);
      live.forEach((p, n) => {
        const top = n === live.length - 1;
        const y1 = y(acc), y0 = y(acc + p[0]);
        let h = y1 - y0 - (top ? 0 : gap);
        if (h < 1) h = 1;
        const yy = y1 - h, rad = top ? Math.min(4, bw / 2, h) : 0;
        g += '<path fill="var(' + series[p[1]][1] + ')" d="M' + x0 + "," + (yy + h) + "V" + (yy + rad) +
          "Q" + x0 + "," + yy + " " + (x0 + rad) + "," + yy + "H" + (x0 + bw - rad) +
          "Q" + (x0 + bw) + "," + yy + " " + (x0 + bw) + "," + (yy + rad) + "V" + (yy + h) + 'Z"/>';
        acc += p[0];
      });
      if (r.label && (i % every === 0)) {
        g += '<text x="' + cx + '" y="' + (H - 6) + '" text-anchor="middle">' + esc(r.label) + "</text>";
      }
      g += '<rect class="band" data-i="' + i + '" x="' + (pl + slot * i) + '" y="' + pt + '" width="' + slot + '" height="' + ih + '"/>';
    });
    if (opts.goal) {
      g += '<line class="goal" x1="' + pl + '" x2="' + (W - pr) + '" y1="' + y(opts.goal) + '" y2="' + y(opts.goal) + '"/>' +
        '<text x="' + (W - pr) + '" y="' + (y(opts.goal) - 5) + '" text-anchor="end">' + esc(opts.goalLabel || "goal") + "</text>";
    }
    host.innerHTML = '<svg viewBox="0 0 ' + W + " " + H + '" height="' + H + '" role="img" aria-label="' + esc(opts.label || "chart") + '">' + g + "</svg>";
    host.querySelectorAll(".band").forEach((b) => {
      b.addEventListener("mousemove", (e) => {
        const r = rows[+b.dataset.i];
        const lines = series.length > 1
          ? series.map((s, k) => [s[0], num(r.v[k]), s[1]]).reverse()
          : [[series[0][0], num(r.v[0]), series[0][1]]];
        showTip(e, r.title || r.label, lines.concat(r.extra || []));
      });
      b.addEventListener("mouseleave", hideTip);
    });
  }

  function legend(items) {
    return '<div class="legend">' + items.map((it) =>
      '<span><i style="background:var(' + it[1] + ')"></i>' + esc(it[0]) + (it[2] != null ? " <b>" + esc(it[2]) + "</b>" : "") + "</span>").join("") + "</div>";
  }

  // --------------------------------------------------------------- overview
  function dailyRows(range) {
    let days = S.daily;
    if (range && days.length > range) days = days.slice(-range);
    if (days.length <= 120) {
      return days.map((d) => {
        const dd = dayDate(d.d);
        return { label: fmtDay(dd), title: fmtDayLong(dd), v: d.e,
                 extra: [["New words learned", d.new + " / " + S.goal], ["New cards seen", d.seen], ["Time", fmtMin(d.min)]] };
      });
    }
    const out = [];
    for (let i = 0; i < days.length; i += 7) {
      const wk = days.slice(i, i + 7), e = [0, 0, 0, 0];
      wk.forEach((d) => d.e.forEach((v, k) => { e[k] += v; }));
      out.push({ label: fmtDay(dayDate(wk[0].d)), title: "Week of " + fmtDayLong(dayDate(wk[0].d)), v: e,
                 extra: [["Days goal met", wk.filter((d) => d.new >= S.goal).length + " / " + wk.length],
                         ["New words learned", sum(wk.map((d) => d.new))],
                         ["Time", fmtMin(sum(wk.map((d) => d.min)))]] });
    }
    return out;
  }

  function viewOverview() {
    const t = S.today, goal = S.goal, done = Math.min(t.new, goal);
    const last30 = S.daily.slice(-30), hit = last30.filter((d) => d.new >= goal).length;
    const r30 = S.retention.d30, rAll = S.retention.all;
    const total = S.total_cards, cats = S.categories;
    const seg = STAGES.filter((s) => cats[s[0]] > 0).map((s) => {
      const share = cats[s[0]] / total, label = share >= 0.06 ? Math.round(share * 100) + "%" : "";
      const dark = s[0] === "mature" && root.dataset.theme === "light";
      return '<div class="' + (dark ? "dark-label" : "") + '" style="flex:' + cats[s[0]] + ' 1 0;background:var(' + s[2] + ')" data-stage="' + s[0] + '">' + label + "</div>";
    }).join("");
    const lock = WARDEN && WARDEN.lock && WARDEN.lock.active;
    return (
      (lock ? '<div class="banner"><b>Lock active.</b> ' + esc(WARDEN.lock.done || 0) + " of " + esc(WARDEN.lock.goal) +
        " new words learned " + (WARDEN.lock.kind === "test" ? "since " + fmtTime(WARDEN.lock.started) : "today") + ".</div>" : "") +
      (WARDEN && !WARDEN.running ? '<div class="banner"><b>The warden is not running</b>, so the lock will not engage. Start it with <code>python aniki.py start</code> in the project folder.</div>' : "") +
      '<div class="grid tiles">' +
      '<div class="card tile hero"><div class="label">Words studied</div><div class="value">' + num(S.studied) +
        " <small>/ " + num(total) + '</small></div><div class="note">' + num(S.internalized) + " internalized (interval ≥ " + S.internalized_days + " days)</div></div>" +
      '<div class="card tile"><div class="label">New words learned today</div><div class="value">' + t.new + " <small>/ " + goal + "</small></div>" +
        '<div class="meter' + (t.new >= goal ? " done" : "") + '"><i style="width:' + (done / goal * 100) + '%"></i></div>' +
        '<div class="note">' + (t.new >= goal ? "✓ Goal met" : (goal - t.new) + " to go") + " · " + t.seen + " new seen · " + t.reviews + " answers, " + fmtMin(t.min) + "</div></div>" +
      '<div class="card tile"><div class="label">Goal streak</div><div class="value">' + S.streak.current + " <small>day" + (S.streak.current === 1 ? "" : "s") + "</small></div>" +
        '<div class="note">Best ' + S.streak.best + " · goal met on " + hit + " of the last " + last30.length + " days</div></div>" +
      '<div class="card tile"><div class="label">Retention, last 30 days</div><div class="value">' + pct(r30.rate) + "</div>" +
        '<div class="note">' + (r30.n ? r30.n + " reviews · " : "") + "all-time " + pct(rAll.rate) + "</div></div>" +
      '<div class="card tile"><div class="label">Time studied</div><div class="value">' + S.totals.hours + " <small>h</small></div>" +
        '<div class="note">' + num(S.totals.reviews) + " answers over " + S.totals.days + " days</div></div>" +
      "</div>" +
      '<div class="card"><h2>Where the deck stands</h2><p class="sub">Share of all ' + num(total) + " cards in each stage</p>" +
        '<div class="seg" id="seg">' + seg + "</div>" +
        legend(STAGES.filter((s) => cats[s[0]] > 0).map((s) => [s[1], s[2], num(cats[s[0]]) + " · " + (cats[s[0]] / total * 100).toFixed(1) + "%"])) + "</div>" +
      '<div class="card"><div class="card-head"><div><h2>Answers per day</h2><p class="sub">By button pressed' +
        (ui.range && S.daily.length > ui.range && ui.range > 120 || (!ui.range && S.daily.length > 120) ? ", grouped by week" : "") + "</p></div>" +
        '<div class="chips" id="range">' + [[30, "30 days"], [90, "90 days"], [365, "1 year"], [0, "All"]].map((r) =>
          '<button aria-pressed="' + (ui.range === r[0]) + '" data-r="' + r[0] + '">' + r[1] + "</button>").join("") + "</div></div>" +
        '<div id="daily"></div>' + legend(RATINGS) + "</div>" +
      '<div class="grid two">' +
      '<div class="card"><h2>New words learned per day</h2><p class="sub">First seen and through every learning step on the same day, last 30 days, against the goal of ' + goal + '</p><div id="learned"></div></div>' +
      '<div class="card"><h2>Reviews coming due</h2><p class="sub">Next 14 days; today includes anything overdue</p><div id="forecast"></div></div>' +
      "</div>"
    );
  }

  function afterOverview() {
    columns($("#daily"), dailyRows(ui.range), RATINGS, { height: 220, label: "Answers per day" });
    columns($("#learned"), S.daily.slice(-30).map((d) => {
      const dd = dayDate(d.d);
      return { label: fmtDay(dd), title: fmtDayLong(dd), v: [d.new],
               extra: [["New cards seen", d.seen], ["Goal", d.new >= S.goal ? "met" : "missed"]] };
    }), [["New words learned", "--good"]], { height: 180, goal: S.goal, goalLabel: "goal " + S.goal, label: "New words learned per day" });
    const start = new Date();
    columns($("#forecast"), S.forecast.map((n, i) => {
      const d = new Date(start.getTime() + i * 86400000);
      return { label: i === 0 ? "Today" : fmtDay(d), title: i === 0 ? "Today (incl. overdue)" : fmtDayLong(d), v: [n] };
    }), [["Reviews due", "--accent"]], { height: 180, label: "Reviews coming due" });
    $("#range").addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (b) { ui.range = +b.dataset.r; render(); }
    });
    $("#seg").querySelectorAll("div").forEach((el) => {
      el.addEventListener("mousemove", (e) => {
        const k = el.dataset.stage, n = S.categories[k];
        showTip(e, STAGE_LABEL[k], [["Cards", num(n)], ["Share", (n / S.total_cards * 100).toFixed(1) + "%"]]);
      });
      el.addEventListener("mouseleave", hideTip);
    });
  }

  // ------------------------------------------------------------------ words
  const wordCell = (w) => '<span class="jp">' + esc(w.word) + "</span>" + (w.reading && w.reading !== w.word ? '<span class="rd">' + esc(w.reading) + "</span>" : "");
  const mastery = (w) => '<span class="mini"><i style="width:' + w.mastery + '%"></i></span>' + w.mastery;
  const cols = (widths) => "<colgroup>" + widths.map((w) => "<col" + (w ? ' style="width:' + w + '"' : "") + ">").join("") + "</colgroup>";
  const ivl = (d) => (d >= 365 ? (d / 365).toFixed(1) + " y" : d >= 60 ? Math.round(d / 30) + " mo" : d + " d");

  function shortTable(list) {
    if (!list.length) return '<div class="empty">Not enough reviews yet — a word needs three answers to be ranked.</div>';
    return '<table class="fixed">' + cols(["32%", "", "112px", "58px", "66px"]) +
      "<thead><tr><th>Word</th><th>Meaning</th><th>Mastery</th><th class='num'>Pass</th><th class='num'>Lapses</th></tr></thead><tbody>" +
      list.map((w) => '<tr><td class="word">' + wordCell(w) + '</td><td class="meaning">' + esc(w.meaning) +
        "</td><td>" + mastery(w) + '</td><td class="num">' + pct(w.pass) + '</td><td class="num">' + w.lapses + "</td></tr>").join("") + "</tbody></table>";
  }

  const WORD_COLS = [["word", "Word"], ["meaning", "Meaning"], ["cat", "Stage"], ["mastery", "Mastery"], ["pass", "Pass", 1],
                     ["n", "Answers", 1], ["lapses", "Lapses", 1], ["ivl", "Interval", 1], ["sec", "Avg time", 1], ["last", "Last seen", 1]];

  function wordRows() {
    const q = ui.wordQ.trim().toLowerCase();
    let list = S.words.filter((w) => (ui.wordCat === "all" || w.cat === ui.wordCat) &&
      (!q || (w.word + " " + w.reading + " " + w.meaning).toLowerCase().includes(q)));
    const k = ui.wordSort, dir = ui.wordDir;
    list = list.slice().sort((a, b) => (typeof a[k] === "string" ? a[k].localeCompare(b[k], "ja") : a[k] - b[k]) * dir);
    if (!list.length) return '<tr><td colspan="10" class="empty">No words match.</td></tr>';
    return list.map((w) => '<tr><td class="word">' + wordCell(w) + '</td><td class="meaning">' + esc(w.meaning) +
      '</td><td><span class="dot" style="background:var(' + STAGE_VAR[w.cat] + ')"></span>' + STAGE_LABEL[w.cat] + "</td><td>" + mastery(w) +
      '</td><td class="num">' + pct(w.pass) + '</td><td class="num">' + w.n + '</td><td class="num">' + w.lapses +
      '</td><td class="num">' + (w.ivl ? ivl(w.ivl) : "–") + '</td><td class="num">' + w.sec + ' s</td><td class="num">' + ago(w.last) + "</td></tr>").join("");
  }

  function viewWords() {
    const ranked = S.words.filter((w) => w.n >= 3 && w.cat !== "suspended");
    const cats = ["all"].concat(STAGES.map((s) => s[0]).filter((k) => S.words.some((w) => w.cat === k)));
    return (
      '<div class="grid two">' +
      '<div class="card"><h2>Strongest words</h2><p class="sub">Highest mastery — pass rate, interval, speed, minus lapses</p>' + shortTable(ranked.slice(0, 10)) + "</div>" +
      '<div class="card"><h2>Weakest words</h2><p class="sub">Lowest mastery among words answered at least three times</p>' + shortTable(ranked.slice(-10).reverse()) + "</div>" +
      "</div>" +
      '<div class="card"><h2>Every word you have studied</h2><p class="sub">' + num(S.words.length) + ' words · click a column to sort</p>' +
      '<div class="toolbar"><input type="search" id="wq" placeholder="Search word, reading or meaning" value="' + esc(ui.wordQ) + '" style="width:280px">' +
      '<div class="chips" id="wcat">' + cats.map((c) => '<button aria-pressed="' + (ui.wordCat === c) + '" data-c="' + c + '">' + (c === "all" ? "All" : STAGE_LABEL[c]) + "</button>").join("") + "</div></div>" +
      '<div class="scroll"><table class="fixed">' + cols(["19%", "", "104px", "112px", "62px", "82px", "72px", "84px", "86px", "122px"]) +
      '<thead><tr id="whead">' + WORD_COLS.map((c) =>
        '<th class="sortable' + (c[2] ? " num" : "") + '" data-k="' + c[0] + '">' + c[1] + (ui.wordSort === c[0] ? (ui.wordDir < 0 ? " ↓" : " ↑") : "") + "</th>").join("") +
      '</tr></thead><tbody id="wbody">' + wordRows() + "</tbody></table></div></div>"
    );
  }

  function afterWords() {
    $("#wq").addEventListener("input", (e) => { ui.wordQ = e.target.value; $("#wbody").innerHTML = wordRows(); });
    $("#wcat").addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (b) { ui.wordCat = b.dataset.c; render(); }
    });
    $("#whead").addEventListener("click", (e) => {
      const th = e.target.closest("th");
      if (!th) return;
      if (ui.wordSort === th.dataset.k) ui.wordDir = -ui.wordDir;
      else { ui.wordSort = th.dataset.k; ui.wordDir = ["word", "meaning", "cat"].includes(th.dataset.k) ? 1 : -1; }
      render();
    });
  }

  // --------------------------------------------------------------- sessions
  function viewSessions() {
    const a = S.session_avg.recent, all = S.session_avg.all;
    if (!a) return '<div class="card"><div class="empty">No study sessions yet.</div></div>';
    const tile = (label, value, unit, note) => '<div class="card tile"><div class="label">' + label + '</div><div class="value">' + value +
      (unit ? " <small>" + unit + "</small>" : "") + '</div><div class="note">' + note + "</div></div>";
    const locks = S.locks.filter((l) => l.kind !== "test");
    return (
      '<div class="grid tiles">' +
      tile("Average session", a.min, "min", "all-time " + all.min + " min") +
      tile("Answers per session", a.n, "", "all-time " + all.n) +
      tile("New words per session", a.new, "", "of " + a.words + " words seen · all-time " + all.new) +
      tile("Accuracy", pct(a.acc), "", "not Again · all-time " + pct(all.acc)) +
      tile("Time per answer", a.sec, "s", "all-time " + all.sec + " s") +
      "</div>" +
      '<div class="card"><h2>Session length</h2><p class="sub">Minutes, most recent ' + Math.min(40, S.sessions.length) + ' sessions · averages above cover the last ' + a.count + '</p><div id="sesschart"></div></div>' +
      '<div class="card"><h2>Session history</h2><p class="sub">A session ends after ' + CFG.session_gap_minutes + " minutes without an answer · " + num(all.count) + " sessions in total</p>" +
      '<div class="scroll"><table><thead><tr><th>Date</th><th>Started</th><th class="num">Length</th><th class="num">Answers</th><th class="num">Words</th>' +
      '<th class="num">New learned</th><th class="num">Again</th><th class="num">Accuracy</th><th class="num">Per answer</th><th></th></tr></thead><tbody>' +
      S.sessions.map((s) => "<tr><td>" + fmtDayLong(new Date(s.start)) + "</td><td>" + fmtTime(s.start) + '</td><td class="num">' + fmtMin(s.min) +
        '</td><td class="num">' + s.n + '</td><td class="num">' + s.words + '</td><td class="num">' + s.new + '</td><td class="num">' + s.again +
        '</td><td class="num">' + pct(s.acc) + '</td><td class="num">' + s.sec + " s</td><td>" + (s.lock ? '<span class="badge">' + (LOCK_LABEL[s.lock] || s.lock) + "</span>" : "") + "</td></tr>").join("") +
      "</tbody></table></div></div>" +
      '<div class="card"><h2>Lock history</h2><p class="sub">Every time the screen lock engaged, and how it ended</p>' +
      (locks.length ? '<table><thead><tr><th>Date</th><th>Engaged</th><th class="num">Held for</th><th class="num">Words</th><th>Ended by</th><th class="num">Other apps pushed away</th></tr></thead><tbody>' +
        locks.map((l) => "<tr><td>" + fmtDayLong(new Date(l.started)) + "</td><td>" + fmtTime(l.started) + '</td><td class="num">' +
          (l.ended ? fmtMin((l.ended - l.started) / 60000) : "–") + '</td><td class="num">' + l.done + " / " + l.goal + "</td><td>" +
          esc(({ completed: "Goal reached", early: "Goal already met — screen left open", exhausted: "Deck finished for the day",
            escaped: "Emergency hatch", fault: "Fault — released",
            abandoned: "Abandoned — computer went off", skipped: "Skipped — installed after lock time" })[l.outcome] || "Still active") +
          '</td><td class="num">' + l.strays + "</td></tr>").join("") + "</tbody></table>"
        : '<div class="empty">The lock has not engaged yet.</div>') + "</div>"
    );
  }

  function afterSessions() {
    const host = $("#sesschart");
    if (!host) return;
    columns(host, S.sessions.slice(0, 40).reverse().map((s) => ({
      label: fmtDay(new Date(s.start)), title: fmtDayLong(new Date(s.start)) + ", " + fmtTime(s.start), v: [s.min],
      extra: [["Answers", s.n], ["New words learned", s.new], ["Accuracy", pct(s.acc)]],
    })), [["Minutes", "--accent"]], { height: 180, label: "Session length" });
  }

  // ------------------------------------------------------------------- quiz
  const POOLS = {
    internalized: ["Internalized", (w) => w.internalized],
    learned: ["Young and mature", (w) => w.cat === "young" || w.cat === "mature"],
    all: ["Everything studied", (w) => w.cat !== "suspended"],
  };
  const MODES = { w2m: "Word → meaning", m2w: "Meaning → word", w2r: "Word → reading" };
  const shuffle = (a) => { a = a.slice(); for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; };
  const usable = (w, mode) => w.word && w.meaning && (mode !== "w2r" || (w.reading && w.reading !== w.word));
  const answerOf = (w, mode) => (mode === "w2m" ? w.meaning : mode === "m2w" ? w.word : w.reading);

  function startQuiz() {
    const set = ui.quizSetup, mode = set.mode;
    const pool = S.words.filter((w) => POOLS[set.pool][1](w) && usable(w, mode));
    const others = S.words.filter((w) => usable(w, mode));
    const qs = shuffle(pool).slice(0, set.len).map((w) => {
      const right = answerOf(w, mode), seen = new Set([right]), opts = [w];
      for (const d of shuffle(pool.length >= 12 ? pool : others)) {
        const a = answerOf(d, mode);
        if (!seen.has(a)) { seen.add(a); opts.push(d); }
        if (opts.length === 4) break;
      }
      return { w: w, opts: shuffle(opts) };
    });
    ui.quiz = { id: Date.now(), mode: mode, qs: qs, i: 0, answers: [], picked: null, t0: performance.now(), done: false };
    render();
  }

  const QUIZ_PAUSE_MS = 3000;       // how long the answer stays up before the next question

  function pick(k) {
    const Q = ui.quiz;
    if (!Q || Q.done || Q.picked != null) return;
    const q = Q.qs[Q.i], chosen = q.opts[k];
    if (!chosen) return;
    const ok = chosen.cid === q.w.cid;
    Q.picked = k;
    Q.answers.push({ cid: q.w.cid, correct: ok ? 1 : 0, ms: Math.round(performance.now() - Q.t0), chose: answerOf(chosen, Q.mode) });
    Q.pausedAt = performance.now();
    call("play_audio", { cid: q.w.cid });           // the word's own pronunciation clip
    render();
    clearInterval(Q.ticker);
    Q.ticker = setInterval(() => {
      const left = QUIZ_PAUSE_MS - (performance.now() - Q.pausedAt);
      if (left <= 0) { nextQ(); return; }
      const el = $("#qcount");
      if (el) el.textContent = Math.ceil(left / 1000);
    }, 100);
  }

  function finishQuiz() {
    const Q = ui.quiz;
    clearInterval(Q.ticker);
    Q.done = true;
    Q.picked = null;
    call("quiz_save", { quiz_id: Q.id, mode: Q.mode, answers: Q.answers.map((a) => ({ cid: a.cid, correct: a.correct, ms: a.ms })) }, () => load(true));
    render();
  }

  function nextQ() {
    const Q = ui.quiz;
    if (!Q || Q.done || Q.picked == null) return;
    clearInterval(Q.ticker);
    Q.i++; Q.picked = null; Q.t0 = performance.now();
    if (Q.i >= Q.qs.length) finishQuiz(); else render();
  }

  function endQuiz() {
    const Q = ui.quiz;
    if (!Q) return;
    clearInterval(Q.ticker);
    if (Q.answers.length && !Q.done) finishQuiz();   // keep what was answered
    else { ui.quiz = null; render(); }
  }

  function quizResults(Q) {
    const byCid = Object.fromEntries(Q.qs.map((q) => [q.w.cid, q.w]));
    const right = Q.answers.filter((a) => a.correct), wrong = Q.answers.filter((a) => !a.correct);
    const skipped = Q.qs.length - Q.answers.length;
    const table = (list, missed) => (!list.length
      ? '<div class="empty">' + (missed ? "Nothing — a clean sheet." : "None this time.") + "</div>"
      : '<table class="fixed">' + cols(missed ? ["30%", "", "34%"] : ["34%", "", "70px"]) + "<thead><tr><th>Word</th><th>Meaning</th>" +
        (missed ? "<th>You chose</th>" : '<th class="num">Time</th>') + "</tr></thead><tbody>" +
        list.map((a) => {
          const w = byCid[a.cid];
          return '<tr><td class="word">' + wordCell(w) + '</td><td class="meaning">' + esc(w.meaning) + "</td>" +
            (missed ? '<td class="meaning">' + esc(a.chose) + "</td>" : '<td class="num">' + (a.ms / 1000).toFixed(1) + " s</td>") + "</tr>";
        }).join("") + "</tbody></table>");
    return '<div class="card"><div class="result-head"><div class="tile"><div class="label">Quiz finished · ' + MODES[Q.mode] + "</div>" +
      '<div class="value">' + right.length + " <small>/ " + Q.answers.length + " correct" + (skipped ? " · " + skipped + " not reached" : "") + "</small></div></div>" +
      '<div class="actions"><button class="primary" id="qagain">Quiz again</button><button class="ghost" id="qdone">Back to quiz setup</button></div></div></div>' +
      '<div class="grid two">' +
      '<div class="card"><h2 class="verdict bad">Got wrong · ' + wrong.length + '</h2><p class="sub">With the answer you picked instead</p>' + table(wrong, true) + "</div>" +
      '<div class="card"><h2 class="verdict good">Got right · ' + right.length + '</h2><p class="sub">In the order they were asked</p>' + table(right, false) + "</div></div>";
  }

  function viewQuiz() {
    const Q = ui.quiz, set = ui.quizSetup;
    if (Q && Q.done) return quizResults(Q);
    if (Q) {
      const q = Q.qs[Q.i], mode = Q.mode, shown = Q.picked != null;
      const prompt = mode === "m2w" ? q.w.meaning : q.w.word;
      const last = Q.i === Q.qs.length - 1;
      const elapsed = shown ? Math.round(performance.now() - Q.pausedAt) : 0;
      return '<div class="card quiz"><div class="prompt"><div class="big' + (mode === "m2w" ? " en" : "") + '">' + esc(prompt) + "</div>" +
        '<div class="hint">' + (shown ? esc(q.w.word + (q.w.reading && q.w.reading !== q.w.word ? " · " + q.w.reading : "") + " — " + q.w.meaning) : MODES[mode]) + "</div></div>" +
        '<div class="opts" id="opts">' + q.opts.map((o, k) => {
          const right = o.cid === q.w.cid, cls = shown ? (right ? "right" : k === Q.picked ? "wrong" : "") : "";
          return '<button data-k="' + k + '" class="' + cls + '"' + (shown ? " disabled" : "") + "><kbd>" + (k + 1) + "</kbd><span>" + esc(answerOf(o, mode)) +
            "</span>" + (shown && right ? '<span class="mark">✓ correct answer</span>' : shown && k === Q.picked ? '<span class="mark">✕ your answer</span>' : "") + "</button>";
        }).join("") + "</div>" +
        '<div class="foot"><span>Question ' + (Q.i + 1) + " of " + Q.qs.length + " · " + Q.answers.filter((a) => a.correct).length + " correct</span>" +
        (shown
          ? '<span class="next">' + (last ? "Results" : "Next question") + ' in <b id="qcount">' + Math.max(1, Math.ceil((QUIZ_PAUSE_MS - elapsed) / 1000)) +
            '</b> s<button class="ghost" id="qnext">Skip (Enter)</button></span>'
          : '<button class="ghost" id="qquit">End quiz</button>') + "</div>" +
        (shown ? '<div class="drain"><i style="animation-duration:' + QUIZ_PAUSE_MS + "ms;animation-delay:-" + elapsed + 'ms"></i></div>' : "") + "</div>";
    }
    const counts = Object.fromEntries(Object.keys(POOLS).map((k) => [k, S.words.filter((w) => POOLS[k][1](w) && usable(w, set.mode)).length]));
    const enough = counts[set.pool] >= 4;
    const shaky = S.words.filter((w) => w.quiz_n >= 2 && w.quiz_ok / w.quiz_n < 0.75).sort((a, b) => a.quiz_ok / a.quiz_n - b.quiz_ok / b.quiz_n).slice(0, 10);
    const qt = S.quiz_total;
    const sel = (id, opts, cur) => '<select id="' + id + '">' + opts.map((o) => '<option value="' + o[0] + '"' + (String(o[0]) === String(cur) ? " selected" : "") + ">" + esc(o[1]) + "</option>").join("") + "</select>";
    return '<div class="card"><h2>Reinforcement quiz</h2><p class="sub">Multiple choice on words you already know. After each answer the word is read aloud and the next question follows in ' + (QUIZ_PAUSE_MS / 1000) +
      " seconds. Quizzes never change Anki’s scheduling and do not count toward the lock.</p>" +
      '<div class="toolbar">' + sel("qpool", Object.keys(POOLS).map((k) => [k, POOLS[k][0] + " (" + counts[k] + ")"]), set.pool) +
      sel("qmode", Object.entries(MODES), set.mode) + sel("qlen", [[10, "10 questions"], [20, "20 questions"], [40, "40 questions"]], set.len) +
      '<button class="primary" id="qstart"' + (enough ? "" : " disabled") + ">Start quiz</button></div>" +
      (enough ? "" : '<div class="note" style="color:var(--muted)">This pool needs at least four words. Words become internalized once their interval reaches ' + S.internalized_days + " days — pick a wider pool for now.</div>") + "</div>" +
      '<div class="grid two"><div class="card"><h2>Quiz history</h2><p class="sub">' + (qt.n ? qt.ok + " of " + qt.n + " answers correct overall (" + pct(qt.ok / qt.n) + ")" : "No quizzes taken yet") + "</p>" +
      (S.quizzes.length ? '<table><thead><tr><th>When</th><th>Type</th><th class="num">Score</th><th class="num">Per answer</th></tr></thead><tbody>' +
        S.quizzes.slice(0, 12).map((q) => "<tr><td>" + fmtDayLong(new Date(q.id)) + ", " + fmtTime(q.id) + "</td><td>" + esc(MODES[q.mode] || q.mode) + '</td><td class="num">' + q.ok + " / " + q.n +
          '</td><td class="num">' + (q.ms / q.n / 1000).toFixed(1) + " s</td></tr>").join("") + "</tbody></table>" : "") + "</div>" +
      '<div class="card"><h2>Shaky in quizzes</h2><p class="sub">Quizzed at least twice, right less than three times in four</p>' +
      (shaky.length ? '<table class="fixed">' + cols(["30%", "", "96px", "90px"]) + '<thead><tr><th>Word</th><th>Meaning</th><th class="num">Quiz score</th><th>Stage</th></tr></thead><tbody>' + shaky.map((w) =>
        '<tr><td class="word">' + wordCell(w) + '</td><td class="meaning">' + esc(w.meaning) + '</td><td class="num">' + w.quiz_ok + " / " + w.quiz_n + "</td><td>" + STAGE_LABEL[w.cat] + "</td></tr>").join("") + "</tbody></table>"
        : '<div class="empty">Nothing here yet.</div>') + "</div></div>";
  }

  function afterQuiz() {
    const opts = $("#opts");
    if (opts) opts.addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) pick(+b.dataset.k); });
    const on = (id, ev, fn) => { const el = $(id); if (el) el.addEventListener(ev, fn); };
    on("#qnext", "click", nextQ);
    on("#qquit", "click", endQuiz);
    on("#qstart", "click", startQuiz);
    on("#qagain", "click", startQuiz);
    on("#qdone", "click", () => { ui.quiz = null; render(); });
    on("#qpool", "change", (e) => { ui.quizSetup.pool = e.target.value; render(); });
    on("#qmode", "change", (e) => { ui.quizSetup.mode = e.target.value; render(); });
    on("#qlen", "change", (e) => { ui.quizSetup.len = +e.target.value; });
  }

  document.addEventListener("keydown", (e) => {
    const Q = ui.quiz;
    if (ui.tab !== "quiz" || !Q || Q.done || e.target.matches("input, select")) return;
    if (e.key >= "1" && e.key <= "4") { pick(+e.key - 1); e.preventDefault(); }
    else if ((e.key === "Enter" || e.key === " ") && Q.picked != null) { nextQ(); e.preventDefault(); }
  });

  // --------------------------------------------------------------- settings
  function viewSettings() {
    const c = CFG, dn = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"];
    const pad = c.notepad || { open_on_lock: true, monitor: 2 };
    const row = (label, help, control) => "<label>" + label + '</label><div>' + control + (help ? '<div class="help">' + help + "</div>" : "") + "</div>";
    const short = DECK_LIMIT != null && DECK_LIMIT < c.goal;
    const goalHelp = "A new word counts once it is first seen and taken through every learning step on the same day " +
      "(with steps of 1m 10m: Good at each). 10 a day is a light pace, 20 a steady one, 30 an intensive one. " +
      "Words learned before the lock count too; if the goal is already met when it is due, the screen stays open." +
      '</div><div class="help' + (short ? " warn" : "") + '">' + (DECK_LIMIT == null ? "" :
        "Anki gives this deck " + DECK_LIMIT + " new cards a day (deck options → New cards/day)" +
        (short ? ", fewer than this goal: raise it to at least " + c.goal + ", or on most days the lock will only open once every due card is done."
               : "."));
    return '<div class="card"><h2>Lock</h2><p class="sub">Changes apply within a minute; no restart needed. ' +
      (WARDEN && WARDEN.running ? "The warden is running." : "The warden is <b>not</b> running.") + "</p>" +
      '<div class="form" id="form">' +
      row("Lock enabled", "", '<input type="checkbox" id="f_enabled"' + (c.enabled ? " checked" : "") + ">") +
      row("Deck", "Sub-decks are included.", '<input type="text" id="f_deck" value="' + esc(c.deck) + '" style="width:260px">') +
      row("New words per day", goalHelp, '<input type="number" id="f_goal" min="1" max="500" value="' + c.goal + '" style="width:90px">') +
      row("Lock time", "Local time on this computer.", '<input type="time" id="f_time" value="' + esc(c.lock_time) + '">') +
      row("Days", "", '<div class="chips days" id="f_days">' + dn.map((d, i) => '<button type="button" aria-pressed="' + c.lock_days.includes(i) + '" data-d="' + i + '">' + d + "</button>").join("") + "</div>") +
      row("Warning before lock", "Minutes of notice; 0 turns it off.", '<input type="number" id="f_warn" min="0" max="120" value="' + c.warn_minutes + '" style="width:90px">') +
      row("Minimum answer time", "Seconds. Faster answers do not count toward the goal; 0 turns it off.", '<input type="number" id="f_minans" min="0" max="60" step="0.5" value="' + c.min_answer_seconds + '" style="width:90px">') +
      row("Emergency hatch phrase", "Press " + esc(c.hatch_hotkey.split("+").map((k) => k[0].toUpperCase() + k.slice(1)).join(" + ")) + " during a lock, then type this exactly. Using it is recorded.", '<input type="text" id="f_phrase" value="' + esc(c.hatch_phrase) + '" style="width:100%">') +
      row("Volume mixer shortcut", "Opens the Windows volume mixer during a lock, to silence something other than foobar2000. Modifiers plus one key, like ctrl+alt+m; empty turns it off.", '<input type="text" id="f_mixer" value="' + esc(c.mixer_hotkey || "") + '" style="width:200px">') +
      row("Notepad on monitor", "Where the notepad opens as a lock engages: 1 is the primary monitor; 0 does not open it. It is wiped each time a card&#39;s question comes up.", '<input type="number" id="f_pad" min="0" max="16" value="' + (pad.open_on_lock ? pad.monitor : 0) + '" style="width:90px">') +
      "</div></div>" +
      '<div class="card"><h2>Statistics</h2><p class="sub">How the dashboard reads your history</p><div class="form">' +
      row("Session gap", "Minutes without an answer that end a session.", '<input type="number" id="f_gap" min="1" max="240" value="' + c.session_gap_minutes + '" style="width:90px">') +
      row("Internalized after", "Days of review interval before a word enters the quiz pool.", '<input type="number" id="f_intern" min="1" max="3650" value="' + c.internalized_days + '" style="width:90px">') +
      '</div></div><button class="primary" id="save">Save settings</button><span class="saved" id="saved">' + esc(ui.saved) + "</span>";
  }

  function afterSettings() {
    $("#f_days").addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (b) b.setAttribute("aria-pressed", b.getAttribute("aria-pressed") !== "true");
    });
    $("#save").addEventListener("click", () => {
      const days = Array.from($("#f_days").querySelectorAll('button[aria-pressed="true"]')).map((b) => +b.dataset.d);
      const next = Object.assign({}, CFG, {
        enabled: $("#f_enabled").checked, deck: $("#f_deck").value.trim(), goal: +$("#f_goal").value,
        lock_time: $("#f_time").value, lock_days: days, warn_minutes: +$("#f_warn").value,
        min_answer_seconds: +$("#f_minans").value, hatch_phrase: $("#f_phrase").value,
        session_gap_minutes: +$("#f_gap").value, internalized_days: +$("#f_intern").value,
        mixer_hotkey: $("#f_mixer").value.trim().toLowerCase(),
        notepad: +$("#f_pad").value > 0 ? { open_on_lock: true, monitor: +$("#f_pad").value }
                                        : { open_on_lock: false, monitor: (CFG.notepad || {}).monitor || 2 },
      });
      call("save_config", next, () => { ui.saved = "Saved."; load(true); });
    });
  }

  // ------------------------------------------------------------------ shell
  const VIEWS = {
    overview: ["Overview", viewOverview, afterOverview], words: ["Words", viewWords, afterWords],
    sessions: ["Sessions", viewSessions, afterSessions], quiz: ["Quiz", viewQuiz, afterQuiz],
    settings: ["Settings", viewSettings, afterSettings],
  };

  function render() {
    hideTip();
    hidePeek();
    if (!S) return;
    const tabs = Object.keys(VIEWS).map((k) => '<button role="tab" aria-selected="' + (ui.tab === k) + '" data-tab="' + k + '">' + VIEWS[k][0] + "</button>").join("");
    let body;
    if (!S.deck_found && ui.tab !== "settings") {
      body = '<div class="card"><div class="empty">No deck called “' + esc(S.deck) + "” in this collection. Set the deck name under Settings.</div></div>";
    } else {
      body = VIEWS[ui.tab][1]();
    }
    const keep = document.activeElement && document.activeElement.id;
    $("#app").innerHTML = '<header><h1>Anki Aniki<small>' + esc(S.deck) + '</small></h1><nav role="tablist">' + tabs +
      '</nav><button class="ghost" id="refresh" title="Reload from Anki">Refresh</button></header>' + body;
    $("nav").addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (b) { ui.tab = b.dataset.tab; ui.saved = ""; render(); scrollTo(0, 0); }
    });
    $("#refresh").addEventListener("click", () => load(true));
    if (S.deck_found || ui.tab === "settings") VIEWS[ui.tab][2]();
    if (keep === "wq") { const el = $("#wq"); el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
  }

  function load(keepQuiz) {
    call("load", null, (res) => {
      if (!res) return;
      S = res.stats; CFG = res.config; WARDEN = res.warden; DECK_LIMIT = res.deck_new_limit == null ? null : res.deck_new_limit;
      root.dataset.theme = res.theme === "light" ? "light" : "dark";
      document.body.style.background = res.theme === "light" ? "#f9f9f7" : "#0d0d0d";
      if (!keepQuiz) ui.quiz = null;
      // don't yank the screen out from under a question in progress
      if (!(ui.tab === "quiz" && ui.quiz && !ui.quiz.done && keepQuiz === "soft")) render();
    });
  }

  let resizeTimer = null;
  addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(render, 120); });
  window.anikiRefresh = () => load("soft");
  window.anikiTab = (t) => { if (VIEWS[t]) { ui.tab = t; render(); } };
  window.anikiQuizDemo = (kind) => {            // used by tests/preview.py
    ui.tab = "quiz"; ui.quizSetup.pool = "all"; startQuiz();
    if (kind !== "results") { pick(0); return; }
    const Q = ui.quiz;
    Q.qs.forEach((q, i) => {
      const o = i % 3 === 1 ? q.opts.find((x) => x.cid !== q.w.cid) : q.w;
      Q.answers.push({ cid: q.w.cid, correct: o.cid === q.w.cid ? 1 : 0, ms: 1500 + i * 240, chose: answerOf(o, Q.mode) });
    });
    Q.i = Q.qs.length; Q.done = true; render();
  };
  load(false);
})();
