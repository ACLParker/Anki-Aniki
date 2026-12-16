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
    wordPage: 0, wordPer: 50,
    drill: null,             // the day (or week) whose words are open under a chart: {src, key, days, title}
    quiz: null, quizSetup: { pool: "internalized", mode: "w2m", len: 10 }, saved: "",
    scroll: {},              // each tab's scroll position, kept across tab switches
  };
  let WORD = new Map();      // cid -> word, rebuilt with the stats

  const RATINGS = [["Again", "--again"], ["Hard", "--hard"], ["Good", "--good"], ["Easy", "--easy"]];
  const STAGES = [["new", "New", "--new"], ["learning", "Learning", "--learning"], ["young", "Young", "--young"],
                  ["mature", "Mature", "--mature"], ["suspended", "Suspended", "--suspended"]];
  const STAGE_LABEL = Object.fromEntries(STAGES.map((s) => [s[0], s[1]]));
  const STAGE_VAR = Object.fromEntries(STAGES.map((s) => [s[0], s[2]]));
  const LOCK_LABEL = { completed: "Lock · completed", early: "Lock · goal met before", exhausted: "Lock · deck finished",
                       escaped: "Lock · hatch used", active: "Lock · active", fault: "Lock · fault", abandoned: "Lock · abandoned" };

  // ---------------------------------------------------------------- tooltip
  function showTip(evt, title, rows, note) {
    tip.innerHTML = '<div class="t">' + esc(title) + "</div>" + rows.map((r) =>
      '<div class="r"><span>' + (r[2] ? '<i style="background:var(' + r[2] + ')"></i>' : "") + esc(r[0]) +
      "</span><b>" + esc(r[1]) + "</b></div>").join("") + (note ? '<div class="n">' + esc(note) + "</div>" : "");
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

  const secs = (v) => (v == null ? "–" : v.toFixed(1) + " s");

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
     series: [[name, cssVar], ...] stacked bottom-up in the order given
     opts.line: {v: [..one per row, null for none..], name, fmt, unit} drawn over the bars on its
       own scale, labelled on the right-hand axis
     opts.onPick(i): a click on a bar; opts.picked: the index shown as picked                    */
  function columns(host, rows, series, opts) {
    opts = opts || {};
    const L = opts.line;
    const W = Math.max(280, host.clientWidth), H = opts.height || 200;
    const pl = 36, pr = L ? 44 : 6, pt = 10, pb = 22, iw = W - pl - pr, ih = H - pt - pb;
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
    });
    if (opts.goal) {
      g += '<line class="goal" x1="' + pl + '" x2="' + (W - pr) + '" y1="' + y(opts.goal) + '" y2="' + y(opts.goal) + '"/>' +
        '<text x="' + (W - pr) + '" y="' + (y(opts.goal) - 5) + '" text-anchor="end">' + esc(opts.goalLabel || "goal") + "</text>";
    }
    // the overlaid line: its ticks sit on the bars' gridlines, so the right axis reads across them
    let ly = null;
    if (L) {
      const ticks = Math.max(1, Math.round(scale.top / scale.step));
      const lmax = Math.max(0.1, ...L.v.filter((v) => v != null));
      const raw = lmax / ticks, mag = Math.pow(10, Math.floor(Math.log10(raw)));
      const lstep = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw - 1e-9);
      const ltop = lstep * ticks;
      ly = (v) => pt + ih - (v / ltop) * ih;
      for (let t = 0; t <= ticks; t++) {
        g += '<text class="axis2" x="' + (W - pr + 8) + '" y="' + (y(t * scale.step) + 4) + '">' + num(+(t * lstep).toFixed(2)) + (L.unit || "") + "</text>";
      }
      const lx = (i) => pl + slot * i + slot / 2, has = (i) => i >= 0 && i < rows.length && L.v[i] != null;
      let d = "";
      L.v.forEach((v, i) => { if (has(i)) d += (has(i - 1) ? "L" : "M") + lx(i) + "," + ly(v); });
      g += '<path class="halo" d="' + d + '"/><path class="line2" d="' + d + '"/>';
      L.v.forEach((v, i) => {
        if (has(i) && !has(i - 1) && !has(i + 1)) g += '<circle class="pt2" cx="' + lx(i) + '" cy="' + ly(v) + '" r="4"/>';
      });
      g += '<circle class="pt2" id="cp" r="4" visibility="hidden"/>';
    }
    if (opts.onPick) {
      // drawn again on top, so the picked band shows over the bars
      rows.forEach((r, i) => {
        if (i === opts.picked) g += '<rect class="picked" x="' + (pl + slot * i) + '" y="' + pt + '" width="' + slot + '" height="' + ih + '"/>';
      });
    }
    host.innerHTML = '<svg viewBox="0 0 ' + W + " " + H + '" height="' + H + '" role="img" aria-label="' + esc(opts.label || "chart") + '">' + g + "</svg>";
    // the hit areas last, above everything
    const svg = host.querySelector("svg");
    rows.forEach((r, i) => {
      const b = document.createElementNS("http://www.w3.org/2000/svg", "rect");
      b.setAttribute("class", "band" + (opts.onPick ? " pick" : ""));
      b.dataset.i = i;
      b.setAttribute("x", pl + slot * i); b.setAttribute("y", pt); b.setAttribute("width", slot); b.setAttribute("height", ih);
      svg.appendChild(b);
    });
    const dot = host.querySelector("#cp");
    host.querySelectorAll(".band").forEach((b) => {
      b.addEventListener("mousemove", (e) => {
        const i = +b.dataset.i, r = rows[i];
        const lines = series.length > 1
          ? series.map((s, k) => [s[0], num(r.v[k]), s[1]]).reverse()
          : [[series[0][0], num(r.v[0]), series[0][1]]];
        if (L) {
          const v = L.v[i];
          lines.push([L.name, v == null ? "–" : (L.fmt || num)(v), "--ink"]);
          if (v != null) { dot.setAttribute("cx", pl + slot * i + slot / 2); dot.setAttribute("cy", ly(v)); dot.setAttribute("visibility", "visible"); }
          else dot.setAttribute("visibility", "hidden");
        }
        showTip(e, r.title || r.label, lines.concat(r.extra || []), opts.onPick ? (i === opts.picked ? "Click to close the words" : "Click to see the words") : "");
      });
      b.addEventListener("mouseleave", () => { hideTip(); if (dot) dot.setAttribute("visibility", "hidden"); });
      if (opts.onPick) b.addEventListener("click", () => { hideTip(); opts.onPick(+b.dataset.i); });
    });
  }

  /* One series over time. rows: [{label, title, v: number|null, extra: [[name, value], ...]}];
     a null v is a day with nothing to show, and the line breaks there.
     opts: name (the series, for the tooltip), fmt (value -> text), unit (axis), ref + refLabel
     (a reference line), height, label (for screen readers).                                    */
  function line(host, rows, opts) {
    opts = opts || {};
    const fmt = opts.fmt || num;
    const W = Math.max(280, host.clientWidth), H = opts.height || 180;
    const pl = 36, pr = 6, pt = 10, pb = 22, iw = W - pl - pr, ih = H - pt - pb;
    const scale = niceScale(Math.max(1, opts.ref || 0, ...rows.map((r) => r.v || 0)));
    const y = (v) => pt + ih - (v / scale.top) * ih;
    const slot = iw / Math.max(1, rows.length);
    const x = (i) => pl + slot * i + slot / 2;
    const has = (i) => i >= 0 && i < rows.length && rows[i].v != null;
    let g = "";
    for (let t = 0; t <= scale.top + 1e-9; t += scale.step) {
      g += '<line class="' + (t === 0 ? "baseline" : "gridline") + '" x1="' + pl + '" x2="' + (W - pr) + '" y1="' + y(t) + '" y2="' + y(t) + '"/>' +
        '<text x="' + (pl - 8) + '" y="' + (y(t) + 4) + '" text-anchor="end">' + num(t) + (opts.unit || "") + "</text>";
    }
    if (opts.ref) {
      g += '<line class="goal" x1="' + pl + '" x2="' + (W - pr) + '" y1="' + y(opts.ref) + '" y2="' + y(opts.ref) + '"/>' +
        '<text x="' + (W - pr) + '" y="' + (y(opts.ref) - 5) + '" text-anchor="end">' + esc(opts.refLabel || "") + "</text>";
    }
    let d = "", last = -1;
    rows.forEach((r, i) => {
      if (!has(i)) return;
      d += (has(i - 1) ? "L" : "M") + x(i) + "," + y(r.v);
      last = i;
    });
    g += '<path class="line" d="' + d + '"/>';
    // a marker where there is no line to see (a day on its own), and on the latest day, which is labelled
    rows.forEach((r, i) => {
      if (has(i) && ((!has(i - 1) && !has(i + 1)) || i === last)) g += '<circle class="pt" cx="' + x(i) + '" cy="' + y(r.v) + '" r="4"/>';
    });
    if (last >= 0) {
      // above the point, unless that would sit on the reference line's label (drawn above that line)
      const ly = y(rows[last].v), clash = opts.ref && Math.abs(ly - y(opts.ref)) < 16;
      g += '<text class="end" x="' + (x(last) - 8) + '" y="' + (clash ? ly + 20 : ly - 10) +
        '" text-anchor="end">' + esc(fmt(rows[last].v)) + "</text>";
    }
    const every = Math.max(1, Math.ceil(rows.length / Math.max(2, Math.floor(iw / 70))));
    rows.forEach((r, i) => {
      if (r.label && i % every === 0) g += '<text x="' + x(i) + '" y="' + (H - 6) + '" text-anchor="middle">' + esc(r.label) + "</text>";
    });
    g += '<line class="cross" id="lx" x1="0" x2="0" y1="' + pt + '" y2="' + (pt + ih) + '" visibility="hidden"/>' +
      '<circle class="pt" id="lp" r="4" visibility="hidden"/>';
    rows.forEach((r, i) => {
      g += '<rect class="band" data-i="' + i + '" x="' + (pl + slot * i) + '" y="' + pt + '" width="' + slot + '" height="' + ih + '"/>';
    });
    host.innerHTML = '<svg viewBox="0 0 ' + W + " " + H + '" height="' + H + '" role="img" aria-label="' + esc(opts.label || "chart") + '">' + g + "</svg>";
    const cross = host.querySelector("#lx"), dot = host.querySelector("#lp");
    host.querySelectorAll(".band").forEach((b) => {
      b.addEventListener("mousemove", (e) => {
        const i = +b.dataset.i, r = rows[i];
        cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
        if (has(i)) { dot.setAttribute("cx", x(i)); dot.setAttribute("cy", y(r.v)); dot.setAttribute("visibility", "visible"); }
        else dot.setAttribute("visibility", "hidden");
        showTip(e, r.title || r.label, [[opts.name || "", has(i) ? fmt(r.v) : "–", "--accent"]].concat(r.extra || []));
      });
      b.addEventListener("mouseleave", () => { hideTip(); cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); });
    });
  }

  function legend(items, extra) {
    return '<div class="legend">' + items.map((it) =>
      '<span><i style="background:var(' + it[1] + ')"></i>' + esc(it[0]) + (it[2] != null ? " <b>" + esc(it[2]) + "</b>" : "") + "</span>").join("") +
      (extra || "") + "</div>";
  }

  // --------------------------------------------------------------- overview
  const dayWords = (iso) => (S.day_words && S.day_words[iso]) || { learned: [], seen: [], lapsed: [] };
  const recallOf = (iso, weekly) => {
    const R = S.recall || {};
    return ((weekly ? R.by_week : R.by_day) || {})[iso] || null;
  };

  /* The answers-per-day bars: a bar a day up to 120 days, past that a bar a week. Weeks are
     counted back from today (the latest bar is the last 7 days), as stats.py groups the recall
     medians. Each row keeps its days, for the drill-down.                                      */
  function dailyRows(range) {
    let days = S.daily;
    if (range && days.length > range) days = days.slice(-range);
    if (days.length <= 120) {
      return days.map((d) => {
        const dd = dayDate(d.d), rt = recallOf(d.d, false);
        return { label: fmtDay(dd), title: fmtDayLong(dd), v: d.e, key: d.d, days: [d.d], rt: rt,
                 extra: [["New words learned", d.new + " / " + S.goal], ["New cards seen", d.seen],
                         ["Lapsed", dayWords(d.d).lapsed.length], ["Time", fmtMin(d.min)]] };
      });
    }
    const out = [];
    for (let end = days.length; end > 0; end -= 7) {
      const wk = days.slice(Math.max(0, end - 7), end), e = [0, 0, 0, 0], last = wk[wk.length - 1].d;
      wk.forEach((d) => d.e.forEach((v, k) => { e[k] += v; }));
      out.unshift({ label: fmtDay(dayDate(wk[0].d)), title: "Week of " + fmtDayLong(dayDate(wk[0].d)), v: e,
                    key: last, days: wk.map((d) => d.d), rt: recallOf(last, true),
                    extra: [["Days goal met", wk.filter((d) => d.new >= S.goal).length + " / " + wk.length],
                            ["New words learned", sum(wk.map((d) => d.new))],
                            ["Lapsed", sum(wk.map((d) => dayWords(d.d).lapsed.length))],
                            ["Time", fmtMin(sum(wk.map((d) => d.min)))]] });
    }
    return out;
  }

  // ------------------------------------------------- drill-down: a day's words
  const DRILL_GROUPS = {
    learned: ["New words learned", "First seen and through every learning step that day"],
    seen: ["New, not yet learned", "First seen that day, but not through every learning step that day"],
    lapsed: ["Lapsed", "Reviews graded Again: words that had been learned and were forgotten"],
  };

  function pickDay(src, row) {
    const D = ui.drill;
    ui.drill = D && D.src === src && D.key === row.key ? null
      : { src: src, key: row.key, days: row.days, title: row.title, scroll: true };
    render();
  }

  function drillCard(src) {
    const D = ui.drill;
    if (!D || D.src !== src) return "";
    const groups = src === "daily" ? ["learned", "seen", "lapsed"] : ["learned", "seen"];
    const lists = {};
    groups.forEach((k) => {
      const seen = new Set();
      lists[k] = [];
      D.days.forEach((iso) => dayWords(iso)[k].forEach((cid) => {
        const w = WORD.get(cid);
        if (w && !seen.has(cid)) { seen.add(cid); lists[k].push(w); }
      }));
    });
    const table = (list, k) => (!list.length ? '<div class="empty">None.</div>'
      : '<div class="drill-list"><table class="fixed">' + cols(["30%", "", "100px", "66px"]) +
        '<thead><tr><th>Word</th><th>Meaning</th><th>Stage now</th><th class="num">Lapses</th></tr></thead><tbody>' +
        list.map((w) => '<tr><td class="word">' + wordCell(w) + '</td><td class="meaning">' + esc(w.meaning) +
          '</td><td><span class="dot" style="background:var(' + STAGE_VAR[w.cat] + ')"></span>' + STAGE_LABEL[w.cat] +
          '</td><td class="num">' + (k !== "lapsed" && w.lapses ? '<span class="badge" title="Has lapsed since">' + w.lapses + "</span>" : w.lapses) +
          "</td></tr>").join("") + "</tbody></table></div>");
    const summary = groups.map((k) => lists[k].length + " " + DRILL_GROUPS[k][0].toLowerCase()).join(" · ");
    return '<div class="card drill" id="drill"><div class="card-head"><div><h2>' + esc(D.title) + "</h2>" +
      '<p class="sub">' + esc(summary) + "</p></div>" +
      '<button class="ghost" id="drillx" title="Close">Close</button></div>' +
      '<div class="grid drill-grid">' + groups.map((k) => '<div><h3>' + DRILL_GROUPS[k][0] + " <small>" + lists[k].length + "</small></h3>" +
        '<p class="sub">' + DRILL_GROUPS[k][1] + "</p>" + table(lists[k], k) + "</div>").join("") + "</div></div>";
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
    const shown = ui.range ? Math.min(ui.range, S.daily.length) : S.daily.length;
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
        (shown > 120 ? ", grouped by week" : "") + ", with the median time to recall over them (right-hand axis) · click a bar for its words</p></div>" +
        '<div class="chips" id="range">' + [[30, "30 days"], [90, "90 days"], [365, "1 year"], [0, "All"]].map((r) =>
          '<button aria-pressed="' + (ui.range === r[0]) + '" data-r="' + r[0] + '">' + r[1] + "</button>").join("") + "</div></div>" +
        '<div id="daily"></div>' + legend(RATINGS, '<span><i class="swatch-line"></i>Median time to recall, seconds (right-hand axis)</span>') + "</div>" +
      drillCard("daily") +
      '<div class="grid two">' +
      '<div class="card"><h2>New words learned per day</h2><p class="sub">First seen and through every learning step on the same day, last 30 days, against the goal of ' + goal + ' · click a bar for its words</p><div id="learned"></div></div>' +
      '<div class="card"><h2>Reviews coming due</h2><p class="sub">Next 14 days; today includes anything overdue</p><div id="forecast"></div></div>' +
      "</div>" +
      drillCard("learned")
    );
  }

  function afterOverview() {
    const D = ui.drill;
    const daily = dailyRows(ui.range);
    columns($("#daily"), daily, RATINGS, {
      height: 220, label: "Answers per day",
      line: { v: daily.map((r) => (r.rt ? r.rt.median : null)), name: "Median time to recall", fmt: secs, unit: " s" },
      onPick: (i) => pickDay("daily", daily[i]),
      picked: D && D.src === "daily" ? daily.findIndex((r) => r.key === D.key) : -1,
    });
    const learned = S.daily.slice(-30).map((d) => {
      const dd = dayDate(d.d);
      return { label: fmtDay(dd), title: fmtDayLong(dd), v: [d.new], key: d.d, days: [d.d],
               extra: [["New cards seen", d.seen], ["Goal", d.new >= S.goal ? "met" : "missed"]] };
    });
    columns($("#learned"), learned, [["New words learned", "--good"]], {
      height: 180, goal: S.goal, goalLabel: "goal " + S.goal, label: "New words learned per day",
      onPick: (i) => pickDay("learned", learned[i]),
      picked: D && D.src === "learned" ? learned.findIndex((r) => r.key === D.key) : -1,
    });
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
    const drill = $("#drill");
    if (drill) {
      $("#drillx").addEventListener("click", () => { ui.drill = null; render(); });
      if (D.scroll) { D.scroll = false; drill.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
    }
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

  function wordList() {
    const q = ui.wordQ.trim().toLowerCase();
    const list = S.words.filter((w) => (ui.wordCat === "all" || w.cat === ui.wordCat) &&
      (!q || (w.word + " " + w.reading + " " + w.meaning).toLowerCase().includes(q)));
    const k = ui.wordSort, dir = ui.wordDir;
    return list.sort((a, b) => (typeof a[k] === "string" ? a[k].localeCompare(b[k], "ja") : a[k] - b[k]) * dir);
  }

  // one page of the word table, and the pager under it
  function wordPage() {
    const list = wordList(), per = ui.wordPer, pages = Math.max(1, Math.ceil(list.length / per));
    ui.wordPage = Math.max(0, Math.min(ui.wordPage, pages - 1));
    const from = ui.wordPage * per, page = list.slice(from, from + per);
    const rows = !page.length ? '<tr><td colspan="10" class="empty">No words match.</td></tr>'
      : page.map((w) => '<tr><td class="word">' + wordCell(w) + '</td><td class="meaning">' + esc(w.meaning) +
        '</td><td><span class="dot" style="background:var(' + STAGE_VAR[w.cat] + ')"></span>' + STAGE_LABEL[w.cat] + "</td><td>" + mastery(w) +
        '</td><td class="num">' + pct(w.pass) + '</td><td class="num">' + w.n + '</td><td class="num">' + w.lapses +
        '</td><td class="num">' + (w.ivl ? ivl(w.ivl) : "–") + '</td><td class="num">' + w.sec + ' s</td><td class="num">' + ago(w.last) + "</td></tr>").join("");
    const at = ui.wordPage, btn = (p, label, off) => '<button class="ghost" data-p="' + p + '"' + (off ? " disabled" : "") + ">" + label + "</button>";
    const pager = (list.length ? "<span>" + num(from + 1) + "–" + num(from + page.length) + " of " + num(list.length) + "</span>" : "<span>0 words</span>") +
      '<span class="pages">' + btn(0, "« First", at === 0) + btn(at - 1, "‹ Previous", at === 0) +
      "<span>Page " + num(at + 1) + " of " + num(pages) + "</span>" +
      btn(at + 1, "Next ›", at >= pages - 1) + btn(pages - 1, "Last »", at >= pages - 1) + "</span>" +
      '<select id="wper" aria-label="Words per page">' + [25, 50, 100].map((n) => '<option value="' + n + '"' + (n === per ? " selected" : "") + ">" + n + " per page</option>").join("") + "</select>";
    return { rows: rows, pager: pager };
  }

  function drawWordPage() {
    const r = wordPage();
    $("#wbody").innerHTML = r.rows;
    $("#wpager").innerHTML = r.pager;
  }

  function viewWords() {
    const ranked = S.words.filter((w) => w.n >= 3 && w.cat !== "suspended");
    const cats = ["all"].concat(STAGES.map((s) => s[0]).filter((k) => S.words.some((w) => w.cat === k)));
    const r = wordPage();
    return (
      '<div class="grid two">' +
      '<div class="card"><h2>Strongest words</h2><p class="sub">Highest mastery — pass rate, interval, speed, minus lapses</p>' + shortTable(ranked.slice(0, 10)) + "</div>" +
      '<div class="card"><h2>Weakest words</h2><p class="sub">Lowest mastery among words answered at least three times</p>' + shortTable(ranked.slice(-10).reverse()) + "</div>" +
      "</div>" +
      '<div class="card" id="wcard"><h2>Every word you have studied</h2><p class="sub">' + num(S.words.length) + ' words · search, filter or click a column to sort</p>' +
      '<div class="toolbar"><input type="search" id="wq" placeholder="Search word, reading or meaning" value="' + esc(ui.wordQ) + '" style="width:280px">' +
      '<div class="chips" id="wcat">' + cats.map((c) => '<button aria-pressed="' + (ui.wordCat === c) + '" data-c="' + c + '">' + (c === "all" ? "All" : STAGE_LABEL[c]) + "</button>").join("") + "</div></div>" +
      '<div class="hscroll"><table class="fixed">' + cols(["19%", "", "104px", "112px", "62px", "82px", "72px", "84px", "86px", "122px"]) +
      '<thead><tr id="whead">' + WORD_COLS.map((c) =>
        '<th class="sortable' + (c[2] ? " num" : "") + '" data-k="' + c[0] + '">' + c[1] + (ui.wordSort === c[0] ? (ui.wordDir < 0 ? " ↓" : " ↑") : "") + "</th>").join("") +
      '</tr></thead><tbody id="wbody">' + r.rows + '</tbody></table></div><div class="pager" id="wpager">' + r.pager + "</div></div>"
    );
  }

  function afterWords() {
    $("#wq").addEventListener("input", (e) => { ui.wordQ = e.target.value; ui.wordPage = 0; drawWordPage(); });
    $("#wcat").addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (b) { ui.wordCat = b.dataset.c; ui.wordPage = 0; render(); }
    });
    $("#whead").addEventListener("click", (e) => {
      const th = e.target.closest("th");
      if (!th) return;
      if (ui.wordSort === th.dataset.k) ui.wordDir = -ui.wordDir;
      else { ui.wordSort = th.dataset.k; ui.wordDir = ["word", "meaning", "cat"].includes(th.dataset.k) ? 1 : -1; }
      ui.wordPage = 0;
      render();
    });
    const pager = $("#wpager");
    pager.addEventListener("click", (e) => {
      const b = e.target.closest("button[data-p]");
      if (!b || b.disabled) return;
      ui.wordPage = +b.dataset.p;
      drawWordPage();
      const card = $("#wcard");
      if (card.getBoundingClientRect().top < 0) card.scrollIntoView({ block: "start" });
    });
    pager.addEventListener("change", (e) => {
      if (e.target.id !== "wper") return;
      const first = ui.wordPage * ui.wordPer;           // keep the first word on screen in view
      ui.wordPer = +e.target.value;
      ui.wordPage = Math.floor(first / ui.wordPer);
      drawWordPage();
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
      "</div>" + recallCard() +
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

  // --------------------------------------------- time to recall (addon/cues.py)

  function recallCard() {
    const R = S.recall;
    const head = '<div class="card"><h2>Time to recall</h2><p class="sub">How long it takes you to come up with the answer: from the card appearing to pressing Show Answer. ' +
      "Only cards you have seen before count. ";
    if (!R || !R.week) {
      return head + '</p><div class="empty">Nothing timed yet. Every Show Answer on a card past its first sight is logged from here on.</div></div>';
    }
    const w = R.week, lim = R.limit;
    const value = (v) => (v == null ? "–" : v.toFixed(1) + " <small>s</small>");
    const answers = (n) => num(n) + " answer" + (n === 1 ? "" : "s");
    const kpi = (label, val, note) => '<div class="tile"><div class="label">' + label + '</div><div class="value">' + val +
      '</div><div class="note">' + note + "</div></div>";
    return head + "The figures cover the last 7 days; the line shows each day’s median against your " + lim + "-second target. " +
      "“Whole answer” is the full time Anki records for the card, from the card appearing until you grade it, so it includes reading the answer.</p>" +
      '<div class="kpis">' +
      kpi("Reviews, median", value(w.review.median),
          w.review.n ? answers(w.review.n) + " · whole answer " + secs(w.review.whole) : "none in the last 7 days") +
      kpi("Learning steps, median", value(w.learn.median),
          (w.learn.n ? answers(w.learn.n) : "none") + " · relearning " + (w.relearn.n ? secs(w.relearn.median) + " (" + num(w.relearn.n) + ")" : "none")) +
      kpi("Over " + lim + " seconds", w.n ? pct(w.over / w.n) : "–",
          w.n ? num(w.over) + " of " + answers(w.n) + (w.over ? " · " + num(w.over_pass) + " still passed" : "") : "none in the last 7 days") +
      kpi("Sentence shown (C)", num(w.peeks),
          w.peeks ? (w.peek_pass ? num(w.peek_pass) + " not graded Again" : "all graded Again") : "the word alone every time") +
      '</div><div id="recallchart"></div></div>';
  }

  function drawRecall() {
    const host = $("#recallchart"), R = S.recall;
    if (!host) return;
    line(host, R.daily.map((d) => {
      const dd = dayDate(d.d);
      return { label: fmtDay(dd), title: fmtDayLong(dd), v: d.median,
               extra: d.n ? [["Answers timed", num(d.n)], ["Over " + R.limit + " s", num(d.over) + " (" + pct(d.over / d.n) + ")"],
                             ["Whole answer (until graded), median", secs(d.whole)]] : [["Answers timed", "none"]] };
    }), { name: "Median time to recall", fmt: secs, unit: " s", ref: R.limit, refLabel: R.limit + " s", height: 180,
          label: "Median time to recall per day, last " + R.daily.length + " days" });
  }

  function afterSessions() {
    drawRecall();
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
    lapsed: ["Lapsed — forgotten at least once", (w) => w.lapses > 0 && w.cat !== "suspended"],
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
    // the time limit is the one set when the quiz starts; 0 means none
    const limit = Math.max(0, +(CFG && CFG.quiz_seconds) || 0) * 1000;
    ui.quiz = { id: Date.now(), mode: mode, qs: qs, i: 0, answers: [], picked: null, t0: performance.now(), done: false, limit: limit };
    redraw("quiz");
    armQuestion();
  }

  const QUIZ_PAUSE_MS = 3000;       // how long the answer stays up before the next question
  const TIMED_OUT = -1;             // Q.picked when the clock ran out before an answer

  // the clock on the question now on screen: when it runs out, the question counts as wrong
  function armQuestion() {
    const Q = ui.quiz;
    clearInterval(Q.ticker);
    if (!Q.limit) return;
    const id = setInterval(() => {
      if (ui.quiz !== Q || Q.done || Q.picked != null) { clearInterval(id); return; }
      if (document.hidden) return;              // stopped while the window is away: see visibilitychange
      const left = Q.limit - (performance.now() - Q.t0);
      if (left <= 0) { timeOut(); return; }
      const el = $("#qleft");
      if (el) el.textContent = Math.ceil(left / 1000);
    }, 100);
    Q.ticker = id;
  }

  function pick(k) {
    const Q = ui.quiz;
    if (!Q || Q.done || Q.picked != null) return;
    const q = Q.qs[Q.i], chosen = q.opts[k];
    if (!chosen) return;
    if (Q.limit && performance.now() - Q.t0 >= Q.limit) { timeOut(); return; }   // too late, if only just
    reveal(k, chosen.cid === q.w.cid, Math.round(performance.now() - Q.t0), answerOf(chosen, Q.mode));
  }

  function timeOut() {
    const Q = ui.quiz;
    if (!Q || Q.done || Q.picked != null) return;
    reveal(TIMED_OUT, false, Q.limit, null);
  }

  // an answer is in (or the time is up): show the right one, read the word, and move on after a pause
  function reveal(k, ok, ms, chose) {
    const Q = ui.quiz, q = Q.qs[Q.i];
    Q.picked = k;
    Q.answers.push({ cid: q.w.cid, correct: ok ? 1 : 0, ms: ms, chose: chose });
    Q.pausedAt = performance.now();
    call("play_audio", { cid: q.w.cid });           // the word's own pronunciation clip
    redraw("quiz");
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
    redraw("quiz");
  }

  function nextQ() {
    const Q = ui.quiz;
    if (!Q || Q.done || Q.picked == null) return;
    clearInterval(Q.ticker);
    Q.i++; Q.picked = null; Q.t0 = performance.now();
    if (Q.i >= Q.qs.length) finishQuiz(); else { redraw("quiz"); armQuestion(); }
  }

  function endQuiz() {
    const Q = ui.quiz;
    if (!Q) return;
    clearInterval(Q.ticker);
    if (Q.answers.length && !Q.done) finishQuiz();   // keep what was answered
    else { ui.quiz = null; redraw("quiz"); }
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
            (missed ? (a.chose == null ? '<td class="late">Time ran out</td>' : '<td class="meaning">' + esc(a.chose) + "</td>") : '<td class="num">' + (a.ms / 1000).toFixed(1) + " s</td>") + "</tr>";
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
      const q = Q.qs[Q.i], mode = Q.mode, shown = Q.picked != null, late = Q.picked === TIMED_OUT;
      const prompt = mode === "m2w" ? q.w.meaning : q.w.word;
      const last = Q.i === Q.qs.length - 1;
      const elapsed = Math.round(performance.now() - (shown ? Q.pausedAt : Q.t0));
      const clock = !shown && Q.limit;      // the question's own time limit, running
      return '<div class="card quiz"><div class="prompt"><div class="big' + (mode === "m2w" ? " en" : "") + '">' + esc(prompt) + "</div>" +
        '<div class="hint">' + (shown ? esc(q.w.word + (q.w.reading && q.w.reading !== q.w.word ? " · " + q.w.reading : "") + " — " + q.w.meaning) : MODES[mode]) + "</div></div>" +
        '<div class="opts" id="opts">' + q.opts.map((o, k) => {
          const right = o.cid === q.w.cid, cls = shown ? (right ? "right" : k === Q.picked ? "wrong" : "") : "";
          return '<button data-k="' + k + '" class="' + cls + '"' + (shown ? " disabled" : "") + "><kbd>" + (k + 1) + "</kbd><span>" + esc(answerOf(o, mode)) +
            "</span>" + (shown && right ? '<span class="mark">✓ correct answer</span>' : shown && k === Q.picked ? '<span class="mark">✕ your answer</span>' : "") + "</button>";
        }).join("") + "</div>" +
        '<div class="foot"><span>Question ' + (Q.i + 1) + " of " + Q.qs.length + " · " + Q.answers.filter((a) => a.correct).length + " correct" +
        (late ? ' · <b class="late">time ran out</b>' : "") + "</span>" +
        (shown
          ? '<span class="next">' + (last ? "Results" : "Next question") + ' in <b id="qcount">' + Math.max(1, Math.ceil((QUIZ_PAUSE_MS - elapsed) / 1000)) +
            '</b> s<button class="ghost" id="qnext">Skip (Enter)</button></span>'
          : '<span class="next">' + (clock ? '<span><b id="qleft">' + Math.max(1, Math.ceil((Q.limit - elapsed) / 1000)) + "</b> s left</span>" : "") +
            '<button class="ghost" id="qquit">End quiz</button></span>') + "</div>" +
        (shown ? '<div class="drain"><i style="animation-duration:' + QUIZ_PAUSE_MS + "ms;animation-delay:-" + elapsed + 'ms"></i></div>'
          : clock ? '<div class="drain clock"><i style="animation-duration:' + Q.limit + "ms;animation-delay:-" + elapsed + 'ms"></i></div>' : "") + "</div>";
    }
    const counts = Object.fromEntries(Object.keys(POOLS).map((k) => [k, S.words.filter((w) => POOLS[k][1](w) && usable(w, set.mode)).length]));
    const enough = counts[set.pool] >= 4;
    const shaky = S.words.filter((w) => w.quiz_n >= 2 && w.quiz_ok / w.quiz_n < 0.75).sort((a, b) => a.quiz_ok / a.quiz_n - b.quiz_ok / b.quiz_n).slice(0, 10);
    const qt = S.quiz_total;
    const sel = (id, opts, cur) => '<select id="' + id + '">' + opts.map((o) => '<option value="' + o[0] + '"' + (String(o[0]) === String(cur) ? " selected" : "") + ">" + esc(o[1]) + "</option>").join("") + "</select>";
    const limit = CFG.quiz_seconds;
    return '<div class="card"><h2>Reinforcement quiz</h2><p class="sub">Multiple choice on words you already know' +
      (limit ? ", " + limit + " second" + (limit === 1 ? "" : "s") + " for each question: no answer by then counts as wrong" : "") +
      ". After each answer the word is read aloud and the next question follows in " + (QUIZ_PAUSE_MS / 1000) +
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

  /* A question's clock stops while the dashboard is out of sight (minimized, or put away as a
     lock engages), so a quiz left running is not marked wrong question by question meanwhile.
     Coming back, the clock is moved on by the time away and picks up where it stopped. */
  let hiddenAt = null;
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) { hiddenAt = performance.now(); return; }
    const Q = ui.quiz;
    if (hiddenAt != null && Q && !Q.done && Q.picked == null && Q.limit) {
      const now = performance.now();
      Q.t0 += now - Math.max(hiddenAt, Q.t0);   // the question may have come up while away
      redraw("quiz");                            // its bar is a CSS animation: redraw it at the right point
    }
    hiddenAt = null;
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
      "</div></div>" +
      '<div class="card"><h2>Quiz</h2><p class="sub">The reinforcement quizzes on the Quiz tab</p><div class="form">' +
      row("Time per question", "Seconds to answer each question. No answer by then counts as wrong; 0 turns the limit off. A quiz already running keeps the limit it started with.",
        '<input type="number" id="f_quizsec" min="0" max="120" value="' + c.quiz_seconds + '" style="width:90px">') +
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
        quiz_seconds: +$("#f_quizsec").value,
        mixer_hotkey: $("#f_mixer").value.trim().toLowerCase(),
        notepad: +$("#f_pad").value > 0 ? { open_on_lock: true, monitor: +$("#f_pad").value }
                                        : { open_on_lock: false, monitor: (CFG.notepad || {}).monitor || 2 },
      });
      call("save_config", next, () => {
        ui.saved = "Saved.";
        const el = $("#saved");
        if (el) el.textContent = ui.saved;      // shown even when nothing changed, so nothing is redrawn
        load(true);
      });
    });
  }

  // ------------------------------------------------------------------ shell
  const VIEWS = {
    overview: ["Overview", viewOverview, afterOverview], words: ["Words", viewWords, afterWords],
    sessions: ["Sessions", viewSessions, afterSessions], quiz: ["Quiz", viewQuiz, afterQuiz],
    settings: ["Settings", viewSettings, afterSettings],
  };

  /* Each tab is built into its own pane and kept. Switching tabs shows the kept pane; it is
     built again only when the data behind it changed (GEN, bumped by load) or the window was
     resized (the charts are drawn to the width). render() rebuilds the tab on screen.          */
  let GEN = 0;
  let VERSION = null;      // the stats version from dashboard.py, sent back so an unchanged load skips them
  let META = "";
  const panes = {};

  function header() {
    const tabs = Object.keys(VIEWS).map((k) => '<button role="tab" aria-selected="' + (ui.tab === k) + '" data-tab="' + k + '">' + VIEWS[k][0] + "</button>").join("");
    $("#head").innerHTML = '<h1>Anki Aniki<small>' + esc(S.deck) + '</small></h1><nav role="tablist">' + tabs +
      '</nav><button class="ghost" id="refresh" title="Reload from Anki">Refresh</button>';
  }

  function shell() {
    if ($("#panes")) return;
    $("#app").innerHTML = '<header id="head"></header><div id="panes"></div>';
    $("#head").addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      if (b.id === "refresh") load("force");
      else if (b.dataset.tab) showTab(b.dataset.tab);
    });
  }

  function pane(tab) {
    if (!panes[tab]) {
      panes[tab] = document.createElement("div");
      panes[tab].className = "pane";
      $("#panes").appendChild(panes[tab]);
    }
    Object.keys(panes).forEach((k) => { panes[k].hidden = k !== tab; });
    return panes[tab];
  }

  function render() {
    hideTip();
    hidePeek();
    if (!S) return;
    shell();
    header();
    const keep = document.activeElement && document.activeElement.id;
    const p = pane(ui.tab);           // shown first: the charts measure it
    const live = S.deck_found || ui.tab === "settings";
    p.innerHTML = live ? VIEWS[ui.tab][1]()
      : '<div class="card"><div class="empty">No deck called “' + esc(S.deck) + "” in this collection. Set the deck name under Settings.</div></div>";
    p.dataset.gen = GEN;
    if (live) VIEWS[ui.tab][2]();
    if (keep === "wq") { const el = $("#wq"); if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); } }
    syncZoom();
  }

  /* A quiz question on screen is zoomed in further than the rest of the dashboard. The window
     does the zooming (dashboard.py, zoom.py); the page only says when to switch. The resize
     that follows redraws the tab, which picks up the question and its clock where they are. */
  let zoomedForQuiz = false;
  function syncZoom() {
    const want = ui.tab === "quiz" && !!ui.quiz && !ui.quiz.done;
    if (want === zoomedForQuiz) return;
    zoomedForQuiz = want;
    call("zoom", { quiz: want });
  }

  function showTab(tab) {
    if (!VIEWS[tab]) return;
    ui.scroll[ui.tab] = scrollY;
    ui.tab = tab;
    ui.saved = "";
    const p = panes[tab];
    if (p && +p.dataset.gen === GEN) {
      hideTip(); hidePeek(); header(); pane(tab);
      const saved = $("#saved");
      if (saved) saved.textContent = "";
      syncZoom();
    } else {
      render();
    }
    scrollTo(0, ui.scroll[tab] || 0);
  }

  // a change to a tab that may not be on screen (the quiz's timer runs on): draw it now, or mark it stale
  function redraw(tab) {
    if (ui.tab === tab) render();
    else if (panes[tab]) panes[tab].dataset.gen = -1;
  }

  /* mode: false on opening; true after a save; "soft" when the window comes back into focus
     (leaves a question in progress alone); "force" for the Refresh button (rebuilds the stats).  */
  function load(mode) {
    call("load", { have: mode === "force" ? null : VERSION, force: mode === "force" }, (res) => {
      if (!res) return;
      const meta = JSON.stringify([res.config, res.warden, res.theme, res.deck_new_limit]);
      if (res.same && S && meta === META && mode !== "force") return;      // nothing changed: every tab stays as it is
      if (!res.same || !S) {
        S = res.stats;
        VERSION = res.version || null;
        WORD = new Map((S.words || []).map((w) => [w.cid, w]));
        if (ui.drill && !ui.drill.days.some((d) => S.day_words && S.day_words[d])) ui.drill = null;
      }
      META = meta;
      CFG = res.config; WARDEN = res.warden; DECK_LIMIT = res.deck_new_limit == null ? null : res.deck_new_limit;
      root.dataset.theme = res.theme === "light" ? "light" : "dark";
      document.body.style.background = res.theme === "light" ? "#f9f9f7" : "#0d0d0d";
      GEN++;
      if (!mode) ui.quiz = null;
      // don't yank the screen out from under a question in progress
      if (!(ui.tab === "quiz" && ui.quiz && !ui.quiz.done && mode === "soft")) render();
    });
  }

  let resizeTimer = null;
  addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(() => { GEN++; render(); }, 120); });
  window.anikiRefresh = () => load("soft");
  window.anikiTab = (t) => showTab(t);
  window.anikiQuizDemo = (kind) => {            // used by tests/preview.py
    showTab("quiz"); ui.quizSetup.pool = "all"; startQuiz();
    if (kind !== "results") { pick(0); return; }
    const Q = ui.quiz;
    clearInterval(Q.ticker);
    Q.qs.forEach((q, i) => {
      const o = i % 3 === 1 ? q.opts.find((x) => x.cid !== q.w.cid) : q.w;
      Q.answers.push({ cid: q.w.cid, correct: o.cid === q.w.cid ? 1 : 0, ms: 1500 + i * 240, chose: answerOf(o, Q.mode) });
    });
    Q.i = Q.qs.length; Q.done = true; render();
  };
  load(false);
})();
