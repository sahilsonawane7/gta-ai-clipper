// Creator Analytics. READ ONLY: every number comes from /api/analytics (YouTube numbers saved by the app every 2 hours
// + the clipper's own clips). One request; changing the date range recalculates here, without asking YouTube again.
// No line charts anywhere: bars, a donut, a heatmap, ranked lists and KPI cards.
const $ = (s) => document.querySelector(s);
const esc = (s) => window.Shared.esc(s);
const call = window.Shared.call, say = window.Shared.say;
const num = (n) => n == null ? "–" : Math.abs(n) >= 1e6 ? (n / 1e6).toFixed(1).replace(/\.0$/, "") + "M" : Math.abs(n) >= 1e4 ? (n / 1e3).toFixed(1).replace(/\.0$/, "") + "K" : Math.round(n).toLocaleString();
const pct = (a, b) => b ? Math.round(100 * a / b) : 0;
const dur = (s) => s ? `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}` : "–";
const tip = $("#tip");
function showTip(e, html) { tip.innerHTML = html; tip.hidden = false; tip.style.left = Math.min(innerWidth - 260, e.clientX + 14) + "px"; tip.style.top = (e.clientY + 14) + "px"; }
const hideTip = () => { tip.hidden = true; };
function tipOn(root) { root.querySelectorAll("[data-tip]").forEach((el) => { el.onmousemove = (e) => showTip(e, el.dataset.tip); el.onmouseleave = hideTip; }); }

let R = null, TZ = undefined, RANGE = {from: 0, to: 0, prev: null, label: ""};
const ICON = {
  subs: '<path d="M16 19v-1a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v1"/><circle cx="9" cy="7" r="3.5"/><path d="M22 19v-1a4 4 0 0 0-3-3.9M16 3.1a3.5 3.5 0 0 1 0 6.8"/>',
  views: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="m10 9 5 3-5 3z"/>',
  made: '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M20 4 8.1 15.9M14.5 14.5 20 20M8.1 8.1 12 12"/>',
  sviews: '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M7 3v18M17 3v18M3 8h4M3 16h4M17 8h4M17 16h4"/>',
  avg: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
  score: '<path d="M12 3 14.5 9 21 9.5 16 13.8 17.6 20.2 12 16.8 6.4 20.2 8 13.8 3 9.5 9.5 9z"/>',
  style: '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="m13 7 4 4"/>',
  time: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  month: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  mix: '<path d="M12 3a9 9 0 1 0 9 9h-9z"/><path d="M15 3.5A9 9 0 0 1 20.5 9H15z"/>',
  heat: '<rect x="3" y="3" width="5" height="5" rx="1"/><rect x="10" y="3" width="5" height="5" rx="1"/><rect x="17" y="3" width="4" height="5" rx="1"/><rect x="3" y="10" width="5" height="5" rx="1"/><rect x="10" y="10" width="5" height="5" rx="1"/><rect x="3" y="17" width="5" height="4" rx="1"/>',
  top: '<path d="M8 21h8M12 17v4M7 4h10v5a5 5 0 0 1-10 0z"/><path d="M17 5h3v2a3 3 0 0 1-3 3M7 5H4v2a3 3 0 0 0 3 3"/>',
  cal: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
  recent: '<path d="M4 6h16M4 12h16M4 18h10"/>',
  ext: '<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
};
const svg = (k, c = "") => `<svg class="cai ${c}" viewBox="0 0 24 24" aria-hidden="true">${ICON[k] || ""}</svg>`;
document.querySelectorAll(".caic[data-k]").forEach((e) => { e.innerHTML = svg(e.dataset.k); });

// ---------------------------------------------------------------- time in YOUR timezone (Settings -> schedule timezone)
const fmtCache = {};
function parts(t) {
  const key = TZ || "local";
  const f = fmtCache[key] ||= new Intl.DateTimeFormat("en-GB", {timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", hourCycle: "h23", weekday: "short"});
  const o = {}; for (const p of f.formatToParts(new Date(t * 1000))) o[p.type] = p.value;
  return {y: +o.year, m: +o.month, d: +o.day, h: +o.hour % 24, wd: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].indexOf(o.weekday)};
}
const dayStr = (t) => t ? new Date(t * 1000).toLocaleDateString(undefined, {timeZone: TZ, day: "numeric", month: "short", year: (new Date().getFullYear() !== parts(t).y ? "numeric" : undefined)}) : "–";
const hm = (t) => new Date(t * 1000).toLocaleTimeString(undefined, {timeZone: TZ, hour: "2-digit", minute: "2-digit"});
const hourTxt = (h) => `${(h % 12) || 12}:00 ${h < 12 ? "AM" : "PM"}`;
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// ---------------------------------------------------------------- date range
function setRange() {
  const v = $("#caRange").value, now = Date.now() / 1000;
  $("#caCustom").classList.toggle("hidden", v !== "custom");
  let from, to = now, label;
  if (["7", "30", "90"].includes(v)) { from = now - +v * 86400; label = `last ${v} days`; }
  else if (v === "year") { from = new Date(new Date().getFullYear(), 0, 1).getTime() / 1000; label = "this year"; }
  else if (v === "all") { from = 0; label = "all time"; }
  else {
    const a = $("#caFrom").value, b = $("#caTo").value;
    if (!a || !b) { from = now - 30 * 86400; label = "pick both dates"; }
    else { from = new Date(a + "T00:00").getTime() / 1000; to = new Date(b + "T23:59:59").getTime() / 1000; label = `${a} → ${b}`; }
    if (to < from) [from, to] = [to, from];
  }
  RANGE = {from, to, label, prev: from > 0 ? {from: from - (to - from), to: from} : null};
  $("#caRangeTxt").textContent = "Showing: " + label;
}
const inR = (t, r = RANGE) => t != null && t >= r.from && t <= r.to;

// ---------------------------------------------------------------- the data sets
const shorts = () => (R.channel_all?.videos || []);                      // every Short on the channel (YouTube)
const postT = (v) => v.privacy === "public" && v.publish_at ? Math.min(v.publish_at, R.now || 9e12) : v.uploaded;   // when it went public
const pubIn = (r = RANGE) => shorts().filter((v) => v.privacy === "public" && inR(postT(v), r));
const madeIn = (r = RANGE) => (R.rows || []).filter((c) => c.state === "ready" && inR(c.made, r));   // clips the clipper made

// ---------------------------------------------------------------- KPI cards
function histAt(t, i) {                     // channel number at time t from the saved snapshots (null = no data that old)
  const h = R.channel?.history || []; let best = null;
  for (const p of h) if (p[0] <= t) best = p; else break;
  return best ? best[i] : null;
}
function change(cur, old, prevLabel) {
  if (cur == null || old == null) return `<span class="kch na" title="${esc(prevLabel || "")}">Not enough data</span>`;
  const d = cur - old, p = old ? Math.round(100 * d / old) : null;
  return `<span class="kch ${d > 0 ? "up" : d < 0 ? "down" : ""}">${d > 0 ? "▲" : d < 0 ? "▼" : "•"} ${d > 0 ? "+" : ""}${num(d)}${p != null ? ` (${p > 0 ? "+" : ""}${p}%)` : old === 0 && d > 0 ? " (new)" : ""}</span>`;
}
function kpis() {
  const c = R.channel || {}, h = c.history || [], first = h.length ? h[0][0] : null;
  const since = first ? `History saved since ${dayStr(first)}` : "No history saved yet";
  const growth = (i) => {                    // change during the selected period, from the snapshots
    const cur = h.length ? h[h.length - 1][i] : null;
    if (!RANGE.from) return {html: first ? change(cur, h[0][i]) : change(null, null, since), note: first ? `since ${dayStr(first)}` : since};
    const old = histAt(RANGE.from, i);
    return {html: change(cur, old, since), note: old == null ? since : `in the ${RANGE.label}`};
  };
  const sv = (r) => r.reduce((a, v) => a + (v.views || 0), 0);
  const P = pubIn(), PP = RANGE.prev ? pubIn(RANGE.prev) : null;
  const M = madeIn(), MP = RANGE.prev ? madeIn(RANGE.prev) : null;
  const up = M.filter((x) => x.youtube_id), pub = up.filter((x) => x.privacy === "public").length;
  const avg = P.length ? sv(P) / P.length : null, avgP = PP && PP.length ? sv(PP) / PP.length : null;
  const chAvg = c.videos ? c.views / c.videos : null;
  const prevTxt = RANGE.prev ? "vs the previous period of the same length" : "no earlier period for All Time";
  const g1 = growth(1), g2 = growth(2);
  const cards = [
    ["subs", "Subscribers", c.hidden_subs ? "Hidden" : num(c.subs), g1.html, g1.note],
    ["views", "Channel Views", num(c.views), g2.html, g2.note],
    ["made", "Shorts Created", num(M.length), MP ? change(M.length, MP.length) : change(null, null, prevTxt),
      `${up.length} uploaded · ${pub} public · ${up.length - pub} private`],
    ["sviews", "Shorts Views", num(sv(P)), PP ? change(sv(P), sv(PP)) : change(null, null, prevTxt),
      `on ${P.length} public Short${P.length === 1 ? "" : "s"} posted ${RANGE.from ? "in this period" : "so far"}`],
    ["avg", "Avg. Views / Short", avg == null ? "–" : num(avg), PP ? change(avg == null ? null : Math.round(avg), avgP == null ? null : Math.round(avgP), "No public Shorts in one of the periods") : change(null, null, prevTxt),
      chAvg != null ? `Channel average per video: ${num(chAvg)}` : "public Shorts only"],
  ];
  $("#kpis").innerHTML = cards.map(([k, t, v, ch, s], i) => `<div class="kpi k${i}" role="group" aria-label="${esc(t)}">
      <div class="kpih">${svg(k, "big")}<span>${t}</span></div><div class="kpiv">${v}</div><div class="kpic">${ch}</div><div class="kpis2">${esc(s)}</div></div>`).join("");
  $("#kpis").title = "Shorts Created = clips the clipper made. Shorts Views / Avg = public Shorts posted in the period (private views are only your own). Comparisons: the previous period of the same length - older Shorts have had more time to collect views.";
}

// ---------------------------------------------------------------- horizontal bars
const empty = (t) => `<div class="caempty">${t}</div>`;
function hbars(rows, max) {
  return rows.map((r) => `<div class="hb" data-tip="${esc(r.tip)}"><span class="hbl">${esc(r.label)}</span>
    <span class="hbt"><i style="width:${Math.max(2, 100 * r.v / (max || 1))}%"></i></span><span class="hbv">${r.val}</span></div>`).join("");
}
function byScore() {
  const P = pubIn().filter((v) => v.clip_id && v.score != null);
  if (!P.length) return $("#byScore").innerHTML = empty("No public clipper Shorts with an AI score in this period yet.");
  const B = [["8 – 10", (s) => s >= 8], ["6 – 7.9", (s) => s >= 6 && s < 8], ["Below 6", (s) => s < 6]].map(([label, f]) => {
    const x = P.filter((v) => f(v.score)), views = x.reduce((a, v) => a + (v.views || 0), 0);
    return {label, n: x.length, views, avg: x.length ? views / x.length : 0};
  });
  const max = Math.max(...B.map((b) => b.avg));
  $("#byScore").innerHTML = hbars(B.map((b) => ({label: b.label, v: b.avg,
    val: b.n ? `<b>${num(b.avg)}</b> avg · ${b.n} (${pct(b.n, P.length)}%)` : `<span class="muted">no Shorts</span>`,
    tip: `${b.label}: ${b.n} Short${b.n === 1 ? "" : "s"} (${pct(b.n, P.length)}% of them), ${b.views.toLocaleString()} views in total, ${Math.round(b.avg).toLocaleString()} views per Short`})), max) +
    `<p class="canote">Based on ${P.length} public Short${P.length === 1 ? "" : "s"} made by the clipper. It shows a pattern, not proof that the score causes the views.${P.length < 6 ? " <b>Too few Shorts to tell yet.</b>" : ""}</p>`;
  tipOn($("#byScore"));
}
const LOOK = (k) => k ? k.charAt(0).toUpperCase() + k.slice(1).replace(/_/g, " ") : "Unknown";
function byLook() {
  const P = pubIn().filter((v) => v.clip_id && v.look);
  const g = {}; for (const v of P) { const x = g[v.look] ||= {n: 0, views: 0}; x.n++; x.views += v.views || 0; }
  const rows = Object.entries(g).map(([k, x]) => ({k, n: x.n, views: x.views, avg: x.views / x.n})).sort((a, b) => b.avg - a.avg);
  if (!rows.length) return $("#byLook").innerHTML = empty("No public clipper Shorts with a known style in this period yet.");
  const tot = rows.reduce((a, r) => a + r.views, 0), max = rows[0].avg;
  $("#byLook").innerHTML = hbars(rows.map((r) => ({label: LOOK(r.k), v: r.avg, val: `<b>${num(r.avg)}</b> avg · ${r.n} Short${r.n === 1 ? "" : "s"}`,
    tip: `${LOOK(r.k)}: ${r.n} Short${r.n === 1 ? "" : "s"}, ${r.views.toLocaleString()} views (${pct(r.views, tot)}% of these views), ${Math.round(r.avg).toLocaleString()} per Short`})), max) +
    `<p class="canote">Average views per public Short in each style${rows.length < 2 ? " - only one style has public Shorts so far" : ""}. ${P.length < 6 ? "<b>Small sample.</b>" : ""}</p>`;
  tipOn($("#byLook"));
}
const MIN_HOUR = 3;
function byHour() {
  const P = pubIn(), g = {};
  for (const v of P) { const h = parts(postT(v)).h, x = g[h] ||= {n: 0, views: 0}; x.n++; x.views += v.views || 0; }
  const ok = Object.entries(g).filter(([, x]) => x.n >= MIN_HOUR).map(([h, x]) => ({h: +h, n: x.n, avg: x.views / x.n})).sort((a, b) => b.avg - a.avg);
  const tz = TZ ? ` (${TZ.split("/").pop().replace(/_/g, " ")} time)` : "";
  if (!ok.length) return $("#byHour").innerHTML = empty(`Not enough data yet: a time is only recommended when at least ${MIN_HOUR} public Shorts went up at that hour. ` +
    `This period has ${P.length} public Short${P.length === 1 ? "" : "s"} spread over ${Object.keys(g).length} different hour${Object.keys(g).length === 1 ? "" : "s"}.`);
  $("#byHour").innerHTML = `<div class="besttimes">${ok.slice(0, 2).map((x, i) => `<div class="bt ${i ? "" : "first"}">
      <b>${hourTxt(x.h)}</b><span>${i ? "2nd best" : "Highest avg. views"}</span><small>${num(x.avg)} avg views · ${x.n} Shorts</small></div>`).join("")}</div>
    <p class="canote">Hour the Short went public${tz}. Only hours with ${MIN_HOUR}+ Shorts count.${ok.length < 2 ? " Only one hour has enough Shorts so far." : ""}</p>`;
}

// ---------------------------------------------------------------- views by month (vertical bars)
function months() {
  const P = pubIn(), g = {};
  for (const v of P) { const p = parts(postT(v)), k = `${p.y}-${String(p.m).padStart(2, "0")}`; const x = g[k] ||= {n: 0, views: 0}; x.n++; x.views += v.views || 0; }
  const ks = Object.keys(g).sort().slice(-18);
  if (!ks.length) return $("#months").innerHTML = empty("No public Shorts posted in this period.");
  const max = Math.max(...ks.map((k) => g[k].views), 1);
  $("#months").innerHTML = `<div class="vbars" role="list">${ks.map((k) => { const x = g[k], [y, m] = k.split("-");
    const lab = `${MON[+m - 1]} ${y.slice(2)}`;
    return `<button class="vb" role="listitem" data-k="${k}" data-tip="${esc(`${MON[+m - 1]} ${y}: ${x.n} public Short${x.n === 1 ? "" : "s"} posted, ${x.views.toLocaleString()} views so far`)}" aria-label="${lab}: ${x.views} views, ${x.n} Shorts">
      <span class="vbv">${num(x.views)}</span><span class="vbc"><i style="height:${Math.max(2, 100 * x.views / max)}%"></i></span><span class="vbl">${lab}</span><span class="vbn">${x.n} Short${x.n === 1 ? "" : "s"}</span></button>`; }).join("")}</div>
    <div class="canote" id="monthPick">Views are the total so far of the Shorts posted that month. Click a month for its Shorts.</div>`;
  tipOn($("#months"));
  $("#months").querySelectorAll(".vb").forEach((b) => b.onclick = () => {
    $("#months").querySelectorAll(".vb").forEach((x) => x.classList.toggle("on", x === b));
    const list = P.filter((v) => { const p = parts(postT(v)); return `${p.y}-${String(p.m).padStart(2, "0")}` === b.dataset.k; }).sort((a, z) => (z.views || 0) - (a.views || 0));
    $("#monthPick").innerHTML = `<b>${b.querySelector(".vbl").textContent}:</b> ` + list.slice(0, 4).map((v) => `${esc(v.title.slice(0, 40))} (${num(v.views)})`).join(" · ") + (list.length > 4 ? ` · +${list.length - 4} more` : "");
  });
}

// ---------------------------------------------------------------- content mix (donut)
const MIXC = ["#8FAECC", "#DCE2E8", "#22C55E", "#F59E0B", "#A78BFA", "#6B7280"];
function mix() {
  const M = madeIn(), g = {};
  for (const c of M) g[c.category || "Other"] = (g[c.category || "Other"] || 0) + 1;
  let rows = Object.entries(g).sort((a, b) => b[1] - a[1]);
  if (!rows.length) return $("#mix").innerHTML = empty("The clipper made no clips in this period.");
  if (rows.length > 6) {                    // the 5 biggest named types, everything else together as Other
    const top = rows.filter((r) => r[0] !== "Other").slice(0, 5), n = top.reduce((a, r) => a + r[1], 0);
    rows = [...top, ["Other", M.length - n]];
  }
  const tot = M.length, R0 = 15.9155, C = 100;   // circumference 100 -> dasharray in %
  let off = 25;
  const segs = rows.map(([k, n], i) => { const p = 100 * n / tot, s = `<circle r="${R0}" cx="21" cy="21" fill="none" stroke="${MIXC[i % MIXC.length]}" stroke-width="6" stroke-dasharray="${Math.max(0, p - 0.6)} ${C - Math.max(0, p - 0.6)}" stroke-dashoffset="${off}" data-tip="${esc(`${k}: ${n} clip${n === 1 ? "" : "s"} (${Math.round(p)}%)`)}"></circle>`; off -= p; return s; }).join("");
  $("#mix").innerHTML = `<div class="donutw"><svg viewBox="0 0 42 42" class="donut" role="img" aria-label="Content mix of ${tot} clips">
      <circle r="${R0}" cx="21" cy="21" fill="none" stroke="#1D2229" stroke-width="6"></circle>${segs}
      <text x="21" y="21" text-anchor="middle" class="dn1">${tot}</text><text x="21" y="26.5" text-anchor="middle" class="dn2">Shorts</text></svg>
    <ul class="dleg">${rows.map(([k, n], i) => `<li><i style="background:${MIXC[i % MIXC.length]}"></i><span>${esc(k)}</span><b>${pct(n, tot)}%</b><small>${n}</small></li>`).join("")}</ul></div>
    <p class="canote">Category from the moment detector (or the AI's mood). Clips with neither are Other.</p>`;
  tipOn($("#mix"));
}

// ---------------------------------------------------------------- upload activity heatmap (Mon-Sun x weeks)
function heat() {
  const now = Date.now() / 1000, all = shorts().filter((v) => v.uploaded);
  let from = RANGE.from || Math.min(...all.map((v) => v.uploaded), now - 28 * 86400);
  const to = Math.min(RANGE.to, now);
  from = Math.max(from, to - 52 * 7 * 86400);               // at most a year of weeks
  const dayKey = (t) => { const p = parts(t); return `${p.y}-${p.m}-${p.d}`; };
  const g = {}; for (const v of all) if (inR(v.uploaded, {from, to})) { const k = dayKey(v.uploaded), x = g[k] ||= {n: 0, views: 0}; x.n++; x.views += v.views || 0; }
  // columns = weeks (Monday first) from the week of "from" to the week of "to"
  const startWd = parts(from).wd, start = from - startWd * 86400;
  const weeks = Math.ceil((to - start) / (7 * 86400)) || 1;
  const lvl = (n) => n === 0 ? 0 : n === 1 ? 1 : n <= 3 ? 2 : 3;
  let cells = "";
  for (let d = 0; d < 7; d++) {
    cells += `<span class="hml">${["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][d]}</span>`;
    for (let w = 0; w < weeks; w++) {
      const t = start + (w * 7 + d) * 86400 + 43200, out = t < from - 43200 || t > to + 43200;
      const x = g[dayKey(t)] || {n: 0, views: 0};
      cells += out ? `<i class="hm out"></i>` : `<i class="hm l${lvl(x.n)}" data-tip="${esc(`${dayStr(t)}: ${x.n} upload${x.n === 1 ? "" : "s"}${x.n ? `, ${x.views.toLocaleString()} views` : ""}`)}"></i>`;
    }
  }
  const days = Object.keys(g).length, tot = Object.values(g).reduce((a, x) => a + x.n, 0);
  $("#heat").innerHTML = `<div class="hmw"><div class="hmg" style="grid-template-columns:34px repeat(${weeks}, minmax(8px, 22px))">${cells}</div>
    <div class="hmleg"><span><i class="hm l3"></i>High (4+)</span><span><i class="hm l2"></i>Medium (2-3)</span><span><i class="hm l1"></i>Low (1)</span><span><i class="hm l0"></i>None</span></div></div>
    <p class="canote">${tot} Short${tot === 1 ? "" : "s"} uploaded on ${days} day${days === 1 ? "" : "s"} (${weeks} week${weeks === 1 ? "" : "s"} shown${RANGE.from ? "" : ", the last year at most"}).</p>`;
  tipOn($("#heat"));
}

// ---------------------------------------------------------------- top performing Shorts
function topList() {
  const s = $("#topSort").value;
  let P = pubIn();
  if (s === "like_rate") P = P.filter((v) => (v.views || 0) >= 20);
  const k = {views: (v) => v.views || 0, likes: (v) => v.likes || 0, like_rate: (v) => v.like_rate || 0, recent: (v) => postT(v) || 0}[s];
  P = [...P].sort((a, b) => k(b) - k(a)).slice(0, 5);
  if (!P.length) return $("#top").innerHTML = empty(s === "like_rate" ? "Best like rate needs public Shorts with 20+ views in this period." : "No public Shorts posted in this period.");
  $("#top").innerHTML = `<ol class="toplist2">${P.map((v, i) => `<li>
      <b class="rk">${i + 1}</b>
      <a class="tth" href="https://youtu.be/${esc(v.youtube_id)}" target="_blank" rel="noopener" aria-label="Open on YouTube: ${esc(v.title)}">${v.thumb ? `<img src="${esc(v.thumb)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : ""}<span>${dur(v.seconds)}</span></a>
      <div class="tti"><span class="ttt">${v.clip_id ? `<a href="/?clip=${esc(v.clip_id)}" title="Open the clip in the app">${esc(v.title)}</a>` : esc(v.title)}</span>
        <small>${num(v.views)} views · ${num(v.likes)} likes${v.like_rate != null ? ` · ${v.like_rate}%` : ""} · ${dayStr(postT(v))}</small></div>
      <a class="ttx" href="https://youtu.be/${esc(v.youtube_id)}" target="_blank" rel="noopener" title="Open on YouTube" aria-label="Open on YouTube">${svg("ext")}</a></li>`).join("")}</ol>`;
}
$("#topSort").onchange = topList;
$("#topAll").onclick = () => {
  const s = $("#topSort").value;
  T.sort = s === "recent" ? "posted" : s; T.dir = -1; T.filter = s === "recent" ? "" : "public"; T.page = 0; table();
  $("#shorts").scrollIntoView({behavior: "smooth", block: "start"});
};

// ---------------------------------------------------------------- Recent Shorts table
const T = {sort: "posted", dir: -1, filter: "", q: "", page: 0, per: 15};
const STATUS = {public: "Public", private: "Private", scheduled: "Scheduled", unlisted: "Unlisted", unuploaded: "Not uploaded"};
function tableRows() {
  const now = Date.now() / 1000, out = [];
  for (const v of shorts()) {
    const st = v.privacy === "private" && v.publish_at && v.publish_at > now ? "scheduled" : v.privacy === "public" ? "public" : v.privacy === "unlisted" ? "unlisted" : "private";
    const t = st === "public" ? postT(v) : v.uploaded;
    if (!inR(t) && !(st === "scheduled" && inR(v.uploaded))) continue;
    out.push({title: v.title, status: st, posted: st === "scheduled" ? v.publish_at : t, seconds: v.seconds, views: v.views, views_24h: v.views_24h, views_7d: v.views_7d,
      likes: v.likes, like_rate: v.like_rate, comments: v.comments, clip_id: v.clip_id, yt: v.youtube_id});
  }
  for (const c of R.rows || []) {
    if (c.state !== "ready" || c.youtube_id || !inR(c.made)) continue;
    out.push({title: c.title, status: "unuploaded", posted: null, made: c.made, seconds: c.seconds, views: null, views_24h: null, views_7d: null,
      likes: null, like_rate: null, comments: null, clip_id: c.id, yt: null});
  }
  return out;
}
const TCOLS = [["title", "Short / Title", ""], ["status", "Status", ""], ["posted", "Posted", ""], ["seconds", "Duration", "n hide-s"], ["views", "Views", "n"],
  ["views_24h", "Last 24 Hours", "n hide-m"], ["views_7d", "Last 7 Days", "n hide-m"], ["likes", "Likes", "n hide-s"], ["like_rate", "Like %", "n hide-s"], ["comments", "Comments", "n hide-m"]];
function table() {
  const all = tableRows();
  const counts = {"": all.length}; for (const r of all) counts[r.status === "unlisted" ? "private" : r.status] = (counts[r.status === "unlisted" ? "private" : r.status] || 0) + 1;
  $("#sFilter").innerHTML = [["", "All"], ["public", "Public"], ["private", "Private"], ["scheduled", "Scheduled"], ["unuploaded", "Unuploaded"]].map(([k, l]) =>
    `<button class="${T.filter === k ? "on" : ""}" data-f="${k}" aria-pressed="${T.filter === k}">${l} <i>${counts[k] || 0}</i></button>`).join("");
  $("#sFilter").querySelectorAll("button").forEach((b) => b.onclick = () => { T.filter = b.dataset.f; T.page = 0; table(); });
  const q = T.q.toLowerCase();
  let list = all.filter((r) => (!T.filter || (T.filter === "private" ? ["private", "unlisted"].includes(r.status) : r.status === T.filter)) && (!q || r.title.toLowerCase().includes(q)));
  const key = (r) => T.sort === "posted" ? (r.posted || r.made) : r[T.sort];
  list.sort((a, b) => { const x = key(a), y = key(b); if (x == null && y == null) return 0; if (x == null) return 1; if (y == null) return -1;
    return (typeof x === "string" ? x.localeCompare(y) : x - y) * T.dir; });
  const pages = Math.max(1, Math.ceil(list.length / T.per)); T.page = Math.min(T.page, pages - 1);
  const shown = list.slice(T.page * T.per, (T.page + 1) * T.per);
  $("#sInfo").textContent = `${list.length} Short${list.length === 1 ? "" : "s"}`;
  const plus = (n) => n == null ? "–" : n > 0 ? `<span class="pos">+${num(n)}</span>` : "0";
  $("#sTable").innerHTML = `<thead><tr>${TCOLS.map(([k, l, c]) => `<th class="${c} ${k === T.sort ? "on" : ""}" data-k="${k}" scope="col" aria-sort="${k === T.sort ? (T.dir > 0 ? "ascending" : "descending") : "none"}"><button>${l}${k === T.sort ? (T.dir > 0 ? " ▲" : " ▼") : ""}</button></th>`).join("")}</tr></thead>
    <tbody>${shown.map((r) => `<tr tabindex="0" data-clip="${esc(r.clip_id || "")}" data-yt="${esc(r.yt || "")}" title="${r.clip_id ? "Open the clip" : "Open on YouTube"}">
      <td class="tt">${esc(r.title)}</td><td><span class="stb ${r.status}">${STATUS[r.status]}</span></td>
      <td>${r.posted ? dayStr(r.posted) + (r.status === "scheduled" ? " " + hm(r.posted) : "") : `<span class="muted">made ${dayStr(r.made)}</span>`}</td>
      <td class="n hide-s">${dur(r.seconds)}</td><td class="n">${num(r.views)}</td><td class="n hide-m">${plus(r.views_24h)}</td><td class="n hide-m">${plus(r.views_7d)}</td>
      <td class="n hide-s">${num(r.likes)}</td><td class="n hide-s">${r.like_rate == null ? "–" : r.like_rate + "%"}</td><td class="n hide-m">${num(r.comments)}</td></tr>`).join("")
      || `<tr><td colspan="10" class="caempty">${all.length ? "No Short matches the search / filter." : "No Shorts in this period."}</td></tr>`}</tbody>`;
  $("#sTable").querySelectorAll("th").forEach((th) => th.querySelector("button").onclick = () => {
    const k = th.dataset.k; T.dir = k === T.sort ? -T.dir : (k === "title" || k === "status" ? 1 : -1); T.sort = k; table(); });
  const open = (tr) => { if (tr.dataset.clip) location.href = "/?clip=" + encodeURIComponent(tr.dataset.clip); else if (tr.dataset.yt) window.open("https://youtu.be/" + tr.dataset.yt, "_blank", "noopener"); };
  $("#sTable").querySelectorAll("tbody tr[tabindex]").forEach((tr) => { tr.onclick = () => open(tr); tr.onkeydown = (e) => { if (e.key === "Enter") open(tr); }; });
  $("#sPager").innerHTML = pages > 1 ? `<button class="cabtn ghost" ${T.page ? "" : "disabled"} data-p="-1">‹ Previous</button><span>Page ${T.page + 1} of ${pages}</span><button class="cabtn ghost" ${T.page < pages - 1 ? "" : "disabled"} data-p="1">Next ›</button>` : "";
  $("#sPager").querySelectorAll("button").forEach((b) => b.onclick = () => { T.page += +b.dataset.p; table(); });
}
$("#sSearch").oninput = (e) => { T.q = e.target.value.trim(); T.page = 0; table(); };

// ---------------------------------------------------------------- upload calendar (the app's existing schedule data)
let cal = new Date(), calOpen = null;
const KIND = {public: "Public", scheduled: "Scheduled", uploaded: "Private", ready: "Ready to Upload"};
function calendar() {
  const y = cal.getFullYear(), m = cal.getMonth();
  $("#calMonth").textContent = cal.toLocaleDateString(undefined, {month: "long", year: "numeric"});
  const first = new Date(y, m, 1), start = (first.getDay() + 6) % 7, days = new Date(y, m + 1, 0).getDate();
  const byDay = {};
  for (const c of R.calendar || []) { const p = parts(c.t); if (p.y === y && p.m === m + 1) (byDay[p.d] ||= []).push(c); }
  const tp = parts(Date.now() / 1000);
  let h = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((d) => `<div class="cdow">${d}</div>`).join("");
  for (let i = 0; i < start; i++) h += `<div class="cday off"></div>`;
  for (let d = 1; d <= days; d++) {
    const isToday = tp.y === y && tp.m === m + 1 && tp.d === d, ev = (byDay[d] || []).sort((a, b) => a.t - b.t), all = calOpen === d;
    h += `<div class="cday${isToday ? " today" : ""}${all ? " open" : ""}"><div class="cdn">${d}</div>${(all ? ev : ev.slice(0, 2)).map((c) =>
      `<a class="cev ${c.kind}" href="${c.id ? "/?clip=" + encodeURIComponent(c.id) : "https://youtu.be/" + encodeURIComponent(c.yt)}" ${c.id ? "" : 'target="_blank" rel="noopener"'} title="${esc(KIND[c.kind] + " · " + hm(c.t) + " · " + c.title)}"><i class="st ${c.kind}"></i>${esc(c.title)}</a>`).join("")}
      ${ev.length > 2 ? `<button class="cmore" data-d="${d}">${all ? "show less" : `+${ev.length - 2} more`}</button>` : ""}</div>`;
  }
  $("#cal").innerHTML = h;
  $("#cal").querySelectorAll(".cmore").forEach((b) => b.onclick = () => { calOpen = calOpen === +b.dataset.d ? null : +b.dataset.d; calendar(); });
}
$("#calPrev").onclick = () => { cal = new Date(cal.getFullYear(), cal.getMonth() - 1, 1); calOpen = null; calendar(); };
$("#calNext").onclick = () => { cal = new Date(cal.getFullYear(), cal.getMonth() + 1, 1); calOpen = null; calendar(); };
$("#calToday").onclick = () => { cal = new Date(); calOpen = null; calendar(); };

// ---------------------------------------------------------------- draw (each section on its own: one failing never blanks the page)
// ---------------------------------------------------------------- YouTube Analytics (own read-only sign-in)
let YA = null, yaTimer = 0, yaAsk = 0;
const YST = {ok: ["ok", "Connected"], waiting: ["warn", "Waiting for you"], off: ["", "Not connected"], new: ["warn", "Not checked yet"], expired: ["bad", "Login expired"], api_off: ["bad", "API switched off"], quota: ["warn", "Google limit reached"],
  denied: ["bad", "Permission not given"], timeout: ["warn", "Sign-in not finished"], forbidden: ["bad", "Refused by Google"], error: ["bad", "Problem"]};
const isoDay = (t) => { const d = new Date(t * 1000); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
const hrs = (m) => m == null ? null : m >= 600 ? num(m / 60) + " h" : `${Math.floor(m / 60)} h ${Math.round(m % 60)} min`;
function ytaDraw() {
  const s = YA.status, r = YA.report, [cls, name] = YST[s.state] || YST.error, on = s.connected, wait = s.state === "waiting";
  $("#ytaBtns").innerHTML = wait ? "" : on ? `<button class="cabtn ghost" data-ya="sync">Sync now</button><button class="cabtn ghost" data-ya="connect">Reconnect</button><button class="cabtn ghost" data-ya="disconnect">Disconnect</button>` : `<button class="cabtn" data-ya="connect">Connect Google</button>`;
  let h = `<p class="yast"><span class="yadot ${cls}"></span><b>${name}</b>${s.text && s.text !== name ? " · " + esc(s.text) : ""}${/^https:\/\//.test(s.url || "") ? ` <a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">Open the Google page</a>` : ""}</p>
    <details class="yadet"><summary>Connection details</summary><p class="canote">${s.synced ? `Last successful sync: ${dayStr(s.synced)} ${hm(s.synced)}` : "Never synced"} · permission: view YouTube Analytics reports (read only)${on && s.encrypted ? " · login stored encrypted on this PC" : ""}</p></details>`;
  if (r) {
    const t = r.totals, p = r.prev ? r.prev_totals : null, net = (x) => x && x.subscribersGained != null && x.subscribersLost != null ? x.subscribersGained - x.subscribersLost : null;
    const T = [["Views", "views", num], ["Engaged views", "engagedViews", num], ["Watch time", "estimatedMinutesWatched", hrs], ["Average view", "averageViewDuration", dur], ["Subscribers gained", "subscribersGained", num], ["Subscribers lost", "subscribersLost", num], ["Likes", "likes", num], ["Comments", "comments", num], ["Shares", "shares", num]];
    h += `<p class="canote">Reporting period: <b>${r.start} to ${r.end}</b>${r.end < r.asked_end ? " (YouTube has not finished the newer days yet)" : ""}${r.prev ? `, compared with ${r.prev[0]} to ${r.prev[1]}` : ""}</p>`;
    h += r.days.length ? `<div class="yat">${T.map(([n, k, f]) => `<div><span>${n}</span><b>${t[k] == null ? "Not available" : f(t[k])}</b><small>${t[k] == null ? "" : p && p[k] != null ? "before: " + f(p[k]) : "no earlier period"}</small></div>`).join("")}<div><span>Subscribers net</span><b>${net(t) == null ? "Not available" : (net(t) > 0 ? "+" : "") + net(t)}</b><small>${net(p) == null ? "no earlier period" : "before: " + net(p)}</small></div></div>` : empty("YouTube has no numbers for this period.");
    const CT = {shorts: "Shorts", videoOnDemand: "Long videos", liveStream: "Live streams", story: "Stories"}, title = (id) => (shorts().find((v) => v.youtube_id === id) || {}).title || id;
    if (r.types.length) h += `<h3>By type</h3><div class="tablewrap"><table class="catbl"><tr><th>Type</th><th>Views</th><th>Watch time</th><th>Average view</th><th>Watched</th></tr>${r.types.map((x) => `<tr><td>${esc(CT[x.creatorContentType] || x.creatorContentType)}</td><td>${num(x.views)}</td><td>${hrs(x.estimatedMinutesWatched) ?? "–"}</td><td>${dur(x.averageViewDuration)}</td><td>${x.averageViewPercentage == null ? "–" : Math.round(x.averageViewPercentage) + "%"}</td></tr>`).join("")}</table></div>`;
    if (r.videos.length) h += `<h3>Videos in this period</h3><div class="tablewrap yav"><table class="catbl"><tr><th>Video</th><th>Views</th><th>Watch time</th><th>Average view</th><th>Watched</th><th>Subscribers</th><th>Likes</th><th>Comments</th><th>Shares</th></tr>${r.videos.map((x) => `<tr><td><a href="https://www.youtube.com/watch?v=${esc(x.video)}" target="_blank" rel="noopener noreferrer">${esc(title(x.video))}</a></td><td>${num(x.views)}</td><td>${hrs(x.estimatedMinutesWatched) ?? "–"}</td><td>${dur(x.averageViewDuration)}</td><td>${x.averageViewPercentage == null ? "–" : Math.round(x.averageViewPercentage) + "%"}</td><td>${x.subscribersGained == null ? "–" : "+" + x.subscribersGained}</td><td>${num(x.likes)}</td><td>${num(x.comments)}</td><td>${num(x.shares)}</td></tr>`).join("")}</table></div>`;
    if (r.missing.length) h += `<p class="canote">YouTube does not offer these for this view: ${esc(r.missing.join(", "))}.</p>`;
  }
  $("#yta").innerHTML = h;
}
async function yta(sync) {
  const me = ++yaAsk; clearTimeout(yaTimer);
  try {
    const d = await call(`/api/ytanalytics?start=${RANGE.from ? isoDay(RANGE.from) : "2006-01-01"}&end=${isoDay(RANGE.to)}${sync ? "&sync=true" : ""}`);
    if (me !== yaAsk) return;                                  // you picked another period meanwhile
    YA = d; ytaDraw();
    if (YA.status.state === "waiting") yaTimer = setTimeout(() => yta(), 2500);
  } catch (e) { if (me === yaAsk) $("#yta").innerHTML = `<div class="caempty bad">YouTube Analytics could not be loaded: ${esc(e.message)}</div>`; }
}
$("#ytaBtns").onclick = async (e) => {
  const b = e.target.closest("[data-ya]"); if (!b) return; const k = b.dataset.ya;
  if (k === "connect" && !confirm("Google's sign-in page opens in your browser.\n\n1. Pick your Google account and the DrekQuel channel.\n2. If Google says the app is not verified: it is your own app, press Continue.\n3. Allow: View YouTube Analytics reports (read only).\n\nYour upload login is not changed. Continue?")) return;
  if (k === "disconnect" && !confirm("Are you sure? The Analytics login is removed from this PC. Uploads keep working and saved history stays.")) return;
  b.disabled = true;
  try { if (k !== "sync") await call("/api/ytanalytics/" + k, {}); await yta(k === "sync"); if (k === "sync") say(YA.status.state === "ok" ? "Synced with YouTube Analytics" : YA.status.text); } catch (x) { say(x.message); }
  b.disabled = false;
};

function draw() {
  setRange();
  for (const [id, f] of [["kpis", kpis], ["byScore", byScore], ["byLook", byLook], ["byHour", byHour], ["months", months], ["mix", mix], ["heat", heat], ["top", topList], ["sTable", table], ["cal", calendar], ["yta", () => { yta(); }]]) {
    try { f(); } catch (e) { console.error(id, e); const el = $("#" + id); if (el) el.innerHTML = `<div class="caempty bad">This section could not be shown: ${esc(e.message)}</div>`; }
  }
}
async function load() {
  try {
    const d = await call("/api/analytics");
    R = d; TZ = d.tz || undefined;
    try { new Intl.DateTimeFormat("en", {timeZone: TZ}); } catch (e) { TZ = undefined; }
    $("#upd").innerHTML = R.updated ? `<b>${esc(R.channel_name || "Your channel")}</b> · last updated from YouTube ${dayStr(R.updated)} ${hm(R.updated)}` : "No numbers from YouTube yet - press Refresh";
    $("#err").hidden = !R.error; $("#err").textContent = R.error ? R.error + (R.updated ? " - showing the last numbers that worked." : "") : "";
    draw();
  } catch (e) {
    $("#err").hidden = false; $("#err").textContent = "Could not load the analytics: " + e.message;
    if (!R) document.querySelectorAll(".caload").forEach((x) => { x.textContent = "Not loaded - " + e.message; x.classList.add("bad"); });
  }
}
$("#caRange").onchange = () => { if ($("#caRange").value === "custom" && !$("#caFrom").value) {
  const t = new Date(), f = new Date(Date.now() - 30 * 864e5), iso = (x) => x.toISOString().slice(0, 10);
  $("#caFrom").value = iso(f); $("#caTo").value = iso(t); }
  if (R) draw(); else setRange(); };
$("#caFrom").onchange = $("#caTo").onchange = () => { if (R) draw(); };
$("#refresh").onclick = async () => {
  const b = $("#refresh"); b.disabled = true; b.textContent = "Asking YouTube…";
  try { const r = await call("/api/analytics/refresh", {}); await load(); say(r.cached ? "Already up to date (updated less than a minute ago)" : "Numbers updated"); }
  catch (e) { say("Not updated: " + e.message); $("#err").hidden = false; $("#err").textContent = "Refresh failed: " + e.message + " - showing the last numbers that worked."; }
  b.textContent = "Refresh"; setTimeout(() => { b.disabled = false; }, 15000);      // no hammering the YouTube quota
};
setRange();
load();
setInterval(load, 5 * 60 * 1000);          // re-reads the app's saved numbers (YouTube itself is asked every 2 hours)
