// Trends. Shows what the Intelligence Memory holds. Nothing here uploads, publishes, renders or changes a clip.
const $ = (s) => document.querySelector(s);
const {call, say, esc} = window.Shared;
const num = (n) => n == null ? "–" : n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e4 ? (n / 1e3).toFixed(1) + "K" : Math.round(n).toLocaleString();
const day = (t) => t ? new Date(t * 1000).toLocaleDateString(undefined, {day: "numeric", month: "short", year: "numeric"}) : "–";
const when = (t) => t ? day(t) + " " + new Date(t * 1000).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}) : "never";
const link = (u, t) => /^https:\/\//.test(u || "") ? `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(t)}</a>` : esc(t);
const NATURE = {verified: "Verified data", yours: "Added by you", interpretation: "AI interpretation", recommendation: "AI recommendation", hypothesis: "Unverified hypothesis"};
const isAI = (f) => ["interpretation", "recommendation", "hypothesis"].includes(f.nature);
const COLORS = ["#3987e5", "#d95926", "#199e70", "#c98500", "#9085e9"];      // checked for colour-blind safety on this background
const GROUPS = [["Overview", ["overview"]], ["What to make", ["ideas", "topics", "games"]], ["Learn from videos", ["tips", "shorts", "long", "channels"]], ["Saved", ["saved"]], ["History", ["history"]]];
const TABS = [["overview", "Overview"], ["ideas", "Content ideas"], ["topics", "News topics"], ["games", "Trending games"], ["tips", "Tip tests"], ["shorts", "Viral Shorts"],
  ["long", "Viral long videos"], ["channels", "Similar channels"], ["saved", "Saved"], ["history", "History"]];
const count = (k) => ({ideas: D.ideas, topics: D.topics, games: D.games, channels: [...D.channels, ...(D.found_channels || [])], saved: D.saved, shorts: D.videos.filter((v) => !v.body.long), long: D.videos.filter((v) => v.body.long)}[k] || []).length;
const tipState = (f) => {                                  // what the app does with this tip by itself
  const x = D.learning && D.learning.tries, has = (l) => (l || []).some((i) => i.id === f.id);
  if (f.status === "archived") return ["Dismissed", ""];
  if (f.trust === "trusted") return ["In use", "trusted"];
  if (!x) return ["Not used yet", ""];
  return x.now && x.now.id === f.id ? ["Being tested now", "interpretation"] : has(x.helped) ? ["Worked, in use", "trusted"] : has(x.dropped) ? ["Did not help, dropped", "weak"] : has(x.next) ? ["Waits for its test", ""] : ["Idea for you", ""];
};
let D = null, tab = TABS.some((t) => t[0] === location.hash.slice(1)) ? location.hash.slice(1) : "overview", per = "day", drawn = "";

const tags = (f) => `<span class="tg ${f.nature}">${NATURE[f.nature]}</span>` +
  (isAI(f) ? `<span class="tg ${f.trust === "trusted" ? "trusted" : ""}">${f.trust === "trusted" ? "Trusted by you" : "Not reviewed"}</span>` : "") +
  `<span class="tg">Confidence: ${esc(f.confidence || "Low")}</span>`;
const meta = (f) => `<div class="tmeta">First seen ${when(f.first_seen)} · updated ${when(f.last_seen)} · ${esc(f.provider || "app")} · source: ${link(f.source_url, f.source || "–")}${f.origin ? " · " + esc(f.origin) : ""}</div>`;
const acts = (f, extra = "") => `<div class="trow tacts">${extra}
  <button class="cabtn ghost" data-do="${f.saved ? "unsave" : "save"}" data-id="${f.id}">${f.saved ? "Unsave" : "Save"}</button>
  <button class="cabtn ghost" data-do="${f.status === "archived" ? "restore" : "dismiss"}" data-id="${f.id}">${f.status === "archived" ? "Restore" : "Dismiss"}</button>
  <details class="tmore"><summary>More</summary><div><div class="trow">${tags(f)}</div>${meta(f)}<div class="trow">
  ${isAI(f) ? `<button class="cabtn ghost" data-do="${f.trust === "trusted" ? "untrust" : "trust"}" data-id="${f.id}">${f.trust === "trusted" ? "Undo trust" : "Trust"}</button>` : ""}
  <button class="cabtn ghost" data-hist="${f.id}">Full record</button></div></div></details></div>`;
const empty = (t) => `<div class="cacard"><div class="caempty">${t}</div></div>`;
const card = (h, p, b, right = "") => `<section class="cacard"><div class="cach"><div><h2>${h}</h2><p>${p}</p></div><div class="cachr">${right}</div></div>${b}</section>`;
const cards = (l) => `<div class="tcards">${l.join("")}</div>`;
const bars = (rows, unit) => { const m = Math.max(1, ...rows.map((r) => r.v)); return rows.length ? rows.map((r) => `<div class="hb" data-tip="${esc(`${r.n}: ${num(r.v)} ${unit}${r.x ? ", " + r.x : ""}`)}"><span class="hbl">${esc(r.n)}</span><span class="hbt"><i style="width:${100 * r.v / m}%"></i></span><span class="hbv"><b>${num(r.v)}</b>${r.x ? " · " + esc(r.x) : ""}</span></div>`).join("") : '<div class="caempty">No data in this period.</div>'; };

const since = () => +$("#tDays").value ? D.now - $("#tDays").value * 86400 : 0;
const vids = () => D.my_videos.filter((v) => v.at >= since());
function games() {
  const r = $("#tReg").value, o = {Emerging: 0, Growing: 1, Popular: 2, Established: 3, Declining: 4, "New release": 5, Upcoming: 6};
  return D.games.filter((g) => !r || g.body.regions.includes(r)).sort((a, b) => o[a.body.stage] - o[b.body.stage] || (a.body.now.rank || 999) - (b.body.now.rank || 999));
}
const weak = (f) => (f.body.review || {}).verdict === "weak";
const ideas = () => [...D.ideas].sort((a, b) => weak(a) - weak(b) || D.groups.indexOf(a.body.group) - D.groups.indexOf(b.body.group));

function viewBars() {
  const g = new Map(), from = since();
  for (const [d, v] of D.days) {
    const t = new Date(d + "T00:00:00"); if (t / 1000 < from) continue;
    if (per === "week") t.setDate(t.getDate() - (t.getDay() + 6) % 7);
    const k = per === "month" ? t.toLocaleDateString(undefined, {month: "short", year: "numeric"}) : t.toLocaleDateString(undefined, {day: "numeric", month: "short"});
    g.set(k, (g.get(k) || 0) + v);
  }
  const l = [...g], m = Math.max(1, ...l.map((x) => x[1])), step = Math.ceil(l.length / 8);
  return l.length ? `<div class="vbars">${l.map(([k, v], i) => `<div class="vb" data-tip="${esc(`${per === "week" ? "Week from " : ""}${k}: ${num(v)} views`)}">${l.length <= 8 ? `<span class="vbv">${num(v)}</span>` : ""}<span class="vbc"><i style="height:${100 * v / m}%"></i></span><span class="vbl">${i % step ? "" : esc(k)}</span></div>`).join("")}</div>` : '<div class="caempty">No saved numbers in this period.</div>';
}
function donut() {
  const all = D.channel.categories, top = all.filter((c) => c.name !== "Not sorted").slice(0, 5), rest = all.filter((c) => !top.includes(c)).reduce((a, c) => a + c.clips, 0);
  const l = top.map((c, i) => [c.name, c.clips, COLORS[i]]).concat(rest ? [["Other / not sorted", rest, "#7C8694"]] : []), n = D.channel.clips || 1;
  let a = 0; const R = 15.915;
  return `<div class="donutw"><svg class="donut" viewBox="0 0 42 42" role="img" aria-label="Your moments by type">${l.map(([k, v, c]) => { const p = 100 * v / n, s = `<circle cx="21" cy="21" r="${R}" fill="none" stroke="${c}" stroke-width="5" stroke-dasharray="${Math.max(.3, p - .7)} ${100 - Math.max(.3, p - .7)}" stroke-dashoffset="${25 - a}" data-tip="${esc(`${k}: ${v} moments`)}"/>`; a += p; return s; }).join("")}<text x="21" y="21" text-anchor="middle" class="dn1">${D.channel.clips}</text><text x="21" y="25.5" text-anchor="middle" class="dn2">moments</text></svg>
    <ul class="dleg">${l.map(([k, v, c]) => `<li><i style="background:${c}"></i><span>${esc(k)}</span><b>${Math.round(100 * v / n)}%</b><small>${v}</small></li>`).join("")}</ul></div>`;
}
const gameTable = (l) => l.length ? `<div class="twrap"><table class="catbl"><tr><th></th><th>Game</th><th>Stage</th><th>Evidence from Steam</th><th>Updated</th><th></th></tr>${l.map((g) => `<tr><td>${/^https:/.test(g.body.info.image || "") ? `<img src="${esc(g.body.info.image)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : ""}</td><td><b>${link(g.source_url, g.title)}</b><div class="tmeta">${esc(g.body.info.genres.join(", "))}</div></td><td><span class="tg">${esc(g.body.stage)}</span></td><td>${g.body.evidence.map(esc).join("<br>")}<div class="tmeta">Verified data · confidence ${esc(g.confidence)}</div></td><td>${when(g.last_seen)}</td><td><button class="cabtn ghost" data-do="${g.saved ? "unsave" : "save"}" data-id="${g.id}">${g.saved ? "Unsave" : "Save"}</button></td></tr>`).join("")}</table></div>` : '<div class="caempty">No games for this region yet.</div>';
const ideaCard = (f) => `<article class="tcard"><div class="trow"><span class="tg recommendation">${esc(f.body.group)}</span>${weak(f) ? '<span class="tg weak">Weak idea</span>' : ""}</div><h3>${esc(f.title)}</h3>
  <p>${esc(f.body.why)}</p><p><b>Title:</b> ${esc(f.body.title_direction)}<br><b>Start with:</b> ${esc(f.body.hook)}</p>
  <details class="tmore2"><summary>Why the app suggests this</summary><p>${esc(f.body.game || "Any game")}, ${esc(f.body.format)}</p><ul>${f.body.evidence.map((e) => `<li>${esc(e.kind)}: ${link(e.url, e.text)}</li>`).join("")}</ul>
  <p>${f.body.review ? `<b>Second AI:</b> ${esc(f.body.review.verdict)}. ${esc(f.body.review.note)}` : "Not checked by the second AI."}</p></details>${acts(f, `<button class="cabtn" data-find="${f.id}">Find clips</button>`)}</article>`;
const topicCard = (f) => `<article class="tcard"><div class="trow"><span class="tg">${esc(f.body.stage)}</span><span class="tg">${esc(f.body.game)}</span></div><h3>${esc(f.title)}</h3><p>${esc(f.body.why)}</p><details class="tmore2"><summary>${f.body.evidence.length} headline${f.body.evidence.length > 1 ? "s" : ""}</summary><ul>${f.body.evidence.slice(0, 5).map((e) => `<li>${link(e.url, e.title)} (${esc(e.source)}, ${day(e.at)})</li>`).join("")}</ul></details>${acts(f)}</article>`;
const AREA = {title: "titles and captions", hook: "the first seconds", clip: "choosing and cutting clips", content: "what to make next"};
const ANALYSIS = {full: "Whole video watched", partial: "Part of it watched", transcript: "From the spoken words", metadata: "From the title only"};
const tipP = (f) => `<p>${esc(f.body.text)}</p>${f.kind === "video_tip" ? `<p><b>For:</b> ${AREA[f.body.area]}. <b>Based on:</b> ${esc(f.body.seen)}</p>${f.body.check ? `<p><b>Check by ${esc(f.body.check.by)}:</b> ${f.body.check.supported ? "supported" : "not supported"}. ${esc(f.body.check.note)}</p>` : ""}` : "<p>An unproven guess.</p>"}`;
const part = (f) => { const s = f.kind === "video_tip" ? tipState(f) : null; return `<div class="spart">${s ? `<div class="trow"><span class="tg ${s[1]}">${s[0]}</span></div>` : ""}${tipP(f)}${acts(f)}</div>`; };
function studyCard(v) {
  const p = D.video_parts.filter((f) => f.body.study === v.body.study), fact = p.find((f) => f.kind === "video_fact"), b = v.body, of = (k) => p.filter((f) => f.kind === k).map(part).join("");
  const tips = p.filter((f) => f.kind === "video_tip");
  return `<article class="tcard study"><h3>${link(v.source_url, v.title)}</h3><p>${esc(b.short || b.summary)}</p>
    ${tips.length ? `<ul class="tlist">${tips.map((f) => { const s = tipState(f); return `<li><span>${esc(f.body.text)}</span><span class="tg ${s[1]}">${s[0]}</span></li>`; }).join("")}</ul>` : ""}
    <details class="tmore2"><summary>Full analysis</summary><div class="trow"><span class="tg">${ANALYSIS[b.analysis] || "Analysis"}</span>${b.game ? `<span class="tg">${esc(b.game)}</span>` : ""}<span class="tg">${esc(b.kind_of_video || "")}</span></div>
    ${fact ? `<h4>Facts</h4><ul>${fact.body.facts.map((x) => `<li>${esc(x)}</li>`).join("")}</ul><p><b>AIs:</b> ${esc(Object.entries(fact.body.used).map(([k, x]) => `${k} by ${x}`).join(", "))}${Object.keys(fact.body.failed).length ? `. <b>Could not help:</b> ${esc(Object.entries(fact.body.failed).map(([k, x]) => `${k} (${x})`).join(", "))}` : ""}</p>` : ""}
    <h4>What the AI saw</h4>${[["hook", "Opening"], ["format", "Format"], ["structure", "Structure"], ["pacing", "Pacing"], ["title_pattern", "Title pattern"], ["captions", "Text on screen"], ["ending", "Ending"]].map(([k, t]) => `<p><b>${t}:</b> ${esc(b[k] || "not known")}</p>`).join("")}
    ${(b.moments || []).length ? `<p><b>Important moments:</b></p><ul>${b.moments.map((m) => `<li>${m.at ? esc(m.at) + " " : ""}${esc(m.what)}</li>`).join("")}</ul>` : ""}${(b.topics || []).length ? `<p><b>Topics:</b> ${esc(b.topics.join(", "))}</p>` : ""}
    ${b.check ? `<p><b>Check by ${esc(b.check.by)}:</b> ${esc(b.check.verdict)}. ${esc(b.check.note)}</p>` : "<p>Not checked by a second AI.</p>"}
    <h4>Tips</h4>${of("video_tip") || "<p>None left.</p>"}<h4>Guesses, not checked</h4>${of("video_guess") || "<p>None left.</p>"}</details>${acts(v)}</article>`;
}
const plain = (f) => f.kind === "idea" ? ideaCard(f) : f.kind === "topic" ? topicCard(f) : `<article class="tcard"><div class="trow">${tags(f)}</div><h3>${link(f.source_url, f.title)}</h3>${f.kind === "game" ? `<p>${esc(f.body.stage)}. ${f.body.evidence.map(esc).join(", ")}</p>` : f.kind === "channel" ? `<p>${esc(f.body.note || "No note")}</p>` : f.kind === "video" ? ["short", "hook", "structure"].map((k) => `<p>${esc(f.body[k] || "")}</p>`).join("") + `<p>${esc(f.body.seen || "")}</p>` : f.kind === "video_tip" || f.kind === "video_guess" ? tipP(f) : `<p>${esc(f.body.summary || f.body.result || "")}</p>`}${meta(f)}${acts(f)}</article>`;
const RULE = "YouTube does not allow this app to collect other channels' view counts or to rank them without Google's approval. So you see what YouTube's own search found, without numbers.";
const STATE = {waiting: ["Waits for its study", ""], studied: ["Studied", "trusted"], skipped: ["Skipped", "weak"]};
const foundList = (type) => { const l = (D.found || []).filter((v) => v.type === type);
  return l.length ? `<div class="flist">${l.map((v) => `<div class="tm"><div><b>${link(v.url, v.title)}</b><br><small>${esc(v.channel)}, ${esc(v.at)}</small></div><span class="tg ${STATE[v.state][1]}" ${v.why ? `title="${esc(v.why)}"` : ""}>${STATE[v.state][0]}</span></div>`).join("")}</div>` : `<div class="caempty">${D.found ? "The first search starts by itself when the app has been idle for 10 minutes." : "Starts after the app has been restarted with the new version."}</div>`; };
const tipRow = (x, st, cls, note) => `<div class="tm"><div><b>${esc(x.text)}</b><br><small>For ${AREA[x.area]}, from ${x.own ? "your own video" : "another channel's video"}${note ? ". " + note : ""}</small></div><span class="tg ${cls}">${st}</span><button class="cabtn ghost" data-do="dismiss" data-id="${x.id}">Dismiss</button></div>`;
const tipResult = (x) => `Typical views after 3 days: ${num(x.views_with)} with it, ${num(x.views_without)} without`;
function tipCard(small) {
  const x = D.learning && D.learning.tries;
  if (!x) return card("Tip being tested", "Every second new clip uses the tip, the others don't", '<div class="caempty">Starts after the app has been restarted with the new version.</div>');
  const n = x.now, bar = (k, name) => `<div class="tbar2"><span>${name}</span><span class="sbar2"><i style="width:${Math.min(100, 100 * n[k] / n.need)}%"></i></span><b>${n[k]} of ${n.need}</b></div>`;
  return card("Tip being tested", "Every second new clip uses the tip, the others don't. Nothing to press", n ? `<p class="bigtip">${esc(n.text)}</p><small class="tmeta">For ${AREA[n.area]}, from ${n.own ? "your own video" : "another channel's video"}</small>
    ${bar("with", "Published with the tip")}${bar("without", "Published without it")}<p class="canote">A clip counts 3 days after you make it public. ${n.made ? `${n.made} clip${n.made > 1 ? "s" : ""} made in this test so far.` : "No clip has been made in this test yet."}${n.views_with != null ? " " + tipResult(n) + "." : ""}</p>` : '<div class="caempty">No tip is left to test. New ones come from studied videos.</div>', small ? '<button class="cabtn ghost" data-go="tips">All tips</button>' : n ? `<button class="cabtn ghost" data-do="dismiss" data-id="${n.id}">Skip this tip</button>` : "");
}
function tipsTab() {
  const x = D.learning && D.learning.tries; if (!x) return tipCard();
  const use = [...x.helped.map((y) => tipRow(y, "Worked", "trusted", tipResult(y))), ...x.trusted.map((y) => tipRow(y, "Trusted by you", "trusted", ""))];
  return tipCard() + card("In use", "New clips get these tips", use.join("") || '<div class="caempty">None yet. A tip comes here when clips with it did clearly better.</div>')
    + card("Next tests", "One at a time, tips from your own videos first", x.next.map((y, i) => tipRow(y, i ? "Waits" : "Next", "", "")).join("") || '<div class="caempty">None waiting.</div>')
    + (x.dropped.length ? card("Did not help", "No longer used", x.dropped.map((y) => tipRow(y, "Dropped", "weak", tipResult(y))).join("")) : "")
    + '<p class="canote">How sure is this? Views jump around a lot, so a small test can be wrong: by chance about 1 in 7 useless tips passes, and a good tip can be missed. A tip never changes the score of a clip.</p>';
}
const videoTab = (long) => { const l = D.videos.filter((v) => !!v.body.long === long); return card(long ? "Found for you: long videos" : "Found for you: Shorts", `Popular this week for ${D.learning ? esc(D.learning.game) : "your game"}, from YouTube's own search. The app studies one at a time by itself`, foundList(long ? "long" : "short") + `<p class="canote">${RULE}${D.when_closed === false ? ' This runs while the app is open. <a href="/settings.html#general">Also when it is closed</a>' : ""}</p>`)
  + `<details class="cacard tadd"><summary>Study a video you choose</summary>${`<form class="tform" id="fVid"><select name="source" id="sSrc" aria-label="Where the video comes from"><option value="url">Public YouTube link</option><option value="channel">Video from my channel</option><option value="library">Clip from this app</option></select>
    <input name="url" id="sUrl" placeholder="https://www.youtube.com/…" aria-label="Video link"><select name="pick" id="sPick" class="hidden" aria-label="Video"></select><input name="name" placeholder="Your name for it (optional)" aria-label="Name"><button class="cabtn" id="sGo">Study this video</button>
    <details class="swide"><summary>Add a transcript (optional, only if you have one you may use)</summary><textarea name="transcript" rows="4" aria-label="Transcript"></textarea></details></form>
  <div id="sProg" role="status" aria-live="polite" class="hidden"></div>
  <p class="canote">Gemini (lite) watches public videos through Google's YouTube link feature, the first 5 minutes if longer. Nothing is downloaded. Private videos and app clips use this app's transcript. ChatGPT checks the notes. Qwen on this PC only reads text. Uses up to 2 of today's research questions.</p>`}</details>`
  + `<h2 class="th2">${long ? "Long videos" : "Shorts"} already studied</h2>` + (l.length ? `<div class="tcards wide">${l.map(studyCard).join("")}</div>` : '<div class="caempty">None yet.</div>'); };
let picks = null, polling = 0;
async function fillPicks() {
  const s = $("#sSrc"); if (!s) return; const k = s.value;
  $("#sUrl").classList.toggle("hidden", k !== "url"); $("#sPick").classList.toggle("hidden", k === "url"); if (k === "url") return;
  picks ||= await call("/api/study?choices=true");
  $("#sPick").innerHTML = picks[k].map((v) => `<option value="${esc(v.id)}">${day(v.at)} · ${esc(v.title)}${v.privacy && v.privacy !== "public" ? ` (${esc(v.privacy)}: text only)` : ""}</option>`).join("") || "<option value=''>Nothing here yet</option>";
}
async function studyPoll(fresh) {
  clearTimeout(polling); const s = await call("/api/study"), el = $("#sProg"), run = s.state === "running";
  if (el) {
    const r = s.result; el.classList.toggle("hidden", s.state === "idle"); $("#sGo").disabled = run;
    el.innerHTML = s.state === "idle" ? "" : `<div class="sbar ${s.state}"><i style="width:${s.pct || 0}%"></i></div><p><b>${run ? "Working" : s.state === "done" ? "Done" : "Not done"}:</b> ${esc(s.step)}</p>${r ? `<p>${esc(r.analysis)} (${esc(r.got)}). Confidence: ${esc(r.confidence)}. It is in the ${r.long ? "Viral Long Videos" : "Viral Shorts"} tab.</p>` : ""}`;
  }
  if (run) polling = setTimeout(() => studyPoll(true).catch(() => {}), 1500);
  else if (fresh && s.state === "done") { document.activeElement?.blur?.(); await load(true); }
}

const VIEW = {
  overview() {
    const hot = games().filter((g) => ["Emerging", "Growing"].includes(g.body.stage)), n = D.niche, good = ideas().filter((f) => !weak(f));
    const byGame = {}; for (const v of vids()) { const k = v.game || "Other / not named in the title"; (byGame[k] ||= []).push(v.views); }
    const gl = Object.entries(byGame).map(([k, v]) => ({n: k, v: v.reduce((a, b) => a + b, 0), x: `${v.length} video${v.length > 1 ? "s" : ""}`})).sort((a, b) => b.v - a.v).slice(0, 6);
    return `<div class="carow2">${tipCard(true)}
      ${card("What to make next", "Ideas from the AI, not facts", good.slice(0, 4).map((f) => `<div class="tm"><div><b>${esc(f.title)}</b><br><small>${esc(f.body.group)} · confidence ${esc(f.confidence)}</small></div><button class="cabtn ghost" data-find="${f.id}">Find clips</button></div>`).join("") || '<div class="caempty">No ideas yet.</div>', '<button class="cabtn ghost" data-go="ideas">View all</button>')}</div>
    <div class="carow3">${card("Your views", "Verified data: " + esc(D.days_source), viewBars() + (D.analytics_login ? "" : '<p class="canote">Daily history needs YouTube Analytics: a separate, read-only sign-in. Your upload login is not changed. <a href="/analytics.html#yta">Connect on the Analytics page</a></p>'), `<select id="tPer" aria-label="Group by">${["day", "week", "month"].map((x) => `<option value="${x}" ${x === per ? "selected" : ""}>${{day: "Daily", week: "Weekly", month: "Monthly"}[x]}</option>`).join("")}</select>`)}
      ${card("What your moments are", "All moments found in your footage", donut())}${card("Your games by views", "Public videos published in this period; game named in the title", bars(gl, "views"))}</div>
    <div class="carow2">${card("Trending games right now", "Verified data: Steam (PC). A game may not be on PS5", hot.slice(0, 6).map((g) => `<div class="tm"><div><b>${link(g.source_url, g.title)}</b><br><small>${esc(g.body.evidence[0])}</small></div><span class="tg">${esc(g.body.stage)}</span></div>`).join("") || '<div class="caempty">None in this region.</div>', '<button class="cabtn ghost" data-go="games">View all</button>')}
      ${card("Your title styles", "Average views of public videos, all time, by caption style", bars(D.captions.map((c) => ({n: c.style, v: c.avg_views, x: `${c.videos} video${c.videos > 1 ? "s" : ""}`})), "views on average") + '<p class="canote">Under 3 videos says nothing yet.</p>')}
      </div>
    ${!D.learning ? "" : card("What new clips learn from", "Used as background when the AI scores and titles a new " + esc(D.learning.game) + " clip", `<div class="twrap"><table class="catbl"><tr><th>Your data</th><th>Used?</th><th>What there is now</th></tr>${D.learning.sources.map((s) => `<tr><td>${esc(s.name)}</td><td><span class="tg ${s.on ? "trusted" : ""}">${s.on ? "Yes" : "Not yet"}</span></td><td>${esc(s.detail)}</td></tr>`).join("")}</table></div><p class="canote">It settles close calls and wording. It never makes a boring moment pass. Popular videos of other channels only help with titles, never with the score.</p>`)}
    ${n ? `<section class="cacard"><div class="trow">${tags(n)}</div><h2>${esc(n.title)}</h2><p>${esc(n.body.summary)}</p><div class="trow">${n.body.subs.map((s) => `<span class="tg">${esc(s.name)}: ${s.moments}</span>`).join("")}</div>${meta(n)}${acts(n)}</section>` : ""}`;
  },
  games: () => card("Trending games", "Verified data from Steam (PC). The stage compares this week's rank with last week's", gameTable(games())),
  tips: tipsTab, shorts: () => videoTab(false), long: () => videoTab(true),
  channels: () => card("Found for you", `Channels behind popular ${D.learning ? esc(D.learning.game) : ""} videos of the last weeks. ${RULE}`, (D.found_channels || []).length ? `<div class="flist">${D.found_channels.map((c) => `<div class="tm"><div><b>${link(c.url, c.name)}</b><br><small>${c.videos.slice(0, 2).map((v) => esc(v.title)).join(", ")}</small></div></div>`).join("")}</div>` : `<div class="caempty">${D.found ? "The first search starts by itself when the app has been idle for 10 minutes." : "Starts after the app has been restarted with the new version."}</div>`)
    + `<details class="cacard tadd"><summary>Add a channel you choose</summary><form class="tform" id="fCh"><input name="url" required placeholder="https://www.youtube.com/@name" aria-label="Channel link"><input name="name" required placeholder="Channel name" aria-label="Name"><input name="note" placeholder="Your note" aria-label="Note"><button class="cabtn">Add channel</button></form></details>` + (D.channels.length ? '<h2 class="th2">Added by you</h2>' + cards(D.channels.map(plain)) : ""),
  topics: () => D.topics.length ? cards(D.topics.map(topicCard)) : empty("No topics yet."),
  ideas: () => D.ideas.length ? cards(ideas().map(ideaCard)) : empty("No ideas yet."),
  saved: () => D.saved.length ? cards(D.saved.map(plain)) : empty("Nothing saved yet. Press Save on anything you want to keep here."),
  history: () => card("Research Runs", `${D.memory.finding} findings, ${D.memory.revision} older versions, ${D.memory.observation} measurements, ${D.memory.record} original AI answers. Nothing is erased by a refresh`, `<div class="twrap"><table class="catbl"><tr><th>When</th><th>Part</th><th>Result</th></tr>${D.runs.map((r) => `<tr><td>${when(r.at)}</td><td>${esc((D.jobs.find((j) => j.id === r.job) || {}).name || r.job)}</td><td>${r.ok ? "" : "Failed: "}${esc(r.detail)}</td></tr>`).join("")}</table></div>`)
    + (D.experiments.length ? card("Ideas You Tried", "Measured on your channel, at least a week after publishing", D.experiments.map((e) => `<div class="tm"><div><b>${esc(e.title)}</b><br><small>${esc(e.body.result || "Waiting: the clip must be public for 7 days")}</small></div></div>`).join("")) : "") + '<div id="aud"><div class="caload">Loading the audit log…</div></div>',
};
async function audit() {
  const a = await call("/api/trends/audit"), el = $("#aud"); if (!el) return;
  el.innerHTML = card("Original AI Answers", "Question, full answer, model and time, unchanged", a.records.map((r) => `<details><summary>${when(r.at)} · ${esc(r.job)} · ${esc(r.provider)}</summary><pre>${esc(r.question)}</pre><pre>${esc(r.answer)}</pre></details>`).join("") || '<div class="caempty">None yet. The trial\'s answers were not recorded this way; its database is kept in data/backups/research-trials.</div>')
    + card("Audit Log", "The last 300 changes", `<div class="twrap"><table class="catbl">${a.audit.map((r) => `<tr><td>${when(r.at)}</td><td>${esc(r.who)}</td><td>${esc(r.action)}</td><td>${esc(r.target)}</td><td>${esc(r.detail || "")}</td></tr>`).join("")}</table></div>`);
}
function draw() {
  const g = GROUPS.find((x) => x[1].includes(tab)) || GROUPS[0], nm = (k) => TABS.find((x) => x[0] === k)[1];
  $("#tTabs").innerHTML = GROUPS.map(([name, ks]) => `<button role="tab" aria-selected="${ks === g[1]}" class="${ks === g[1] ? "on" : ""}" data-go="${ks[0]}">${name}</button>`).join("");
  $("#tSub").innerHTML = g[1].length > 1 ? g[1].map((k) => `<button class="${k === tab ? "on" : ""}" ${k === tab ? 'aria-current="true"' : ""} data-go="${k}">${nm(k)}${count(k) ? ` <small>${count(k)}</small>` : ""}</button>`).join("") : ""; $("#tSub").hidden = g[1].length < 2;
  const last = Math.max(0, ...D.jobs.map((j) => j.last_ok || 0), ...D.games.map((g) => g.last_seen));
  $("#tStatus").innerHTML = `<span>Last updated <b>${when(last)}</b></span><span>${D.doing ? "Researching: " + esc(D.doing) : D.busy ? "Research waits: " + esc(D.busy) : "Research runs by itself when the PC is free"}</span><span>AI questions today: <b>${D.ai.used}</b> of ${D.ai.max}</span>`;
  $("#tRefresh").disabled = !!(D.doing || D.busy); $("#tRefresh").textContent = D.doing ? "Researching…" : "Refresh";
  const was = draw.tab === tab ? [...$("#tBody").querySelectorAll("details")].map((d) => d.open) : []; draw.tab = tab;
  $("#tBody").innerHTML = VIEW[tab]();
  const now = $("#tBody").querySelectorAll("details"); if (now.length === was.length) now.forEach((d, i) => { d.open = was[i]; });
  if ($("#fVid")) studyPoll().catch(() => {});
  if (tab === "history") audit().catch((e) => say(e.message));
}
async function load(force) {
  try {
    const d = await call("/api/trends"), sig = JSON.stringify({...d, now: 0, youtube_updated: 0});
    $("#err").hidden = true;
    if (!force && (sig === drawn || document.activeElement.closest?.("form"))) return;     // never wipe what you are typing
    D = d; drawn = sig; draw();
  } catch (e) { $("#err").hidden = false; $("#err").textContent = "Could not load Trends: " + e.message; }
}
async function post(what, body, ok) { try { await call("/api/trends/" + what, body || {}); if (ok) say(ok); await load(true); return true; } catch (e) { say(e.message); return false; } }
const dlg = $("#dlg"), open = (h) => { dlg.innerHTML = h + '<p><button class="cabtn ghost" data-close>Close</button></p>'; if (!dlg.open) dlg.showModal(); };
document.addEventListener("click", async (e) => {
  const b = e.target.closest("button"); if (!b) return; const d = b.dataset;
  try {
    if ("close" in d) dlg.close();
    else if (d.go) { tab = d.go; history.replaceState(null, "", "#" + tab); draw(); }
    else if (d.do) { b.disabled = true; await post("decide", {id: +d.id, action: d.do}); b.disabled = false; }
    else if (d.find) {
      const m = (await call("/api/trends/match/" + d.find)).clips;
      open(`<h2>Your footage that fits</h2><p>Unpublished moments only, matched by words in your clip notes. "Use for this idea" only remembers your choice; nothing is uploaded.</p>${m.map((c) => `<div class="tm"><div><b>${esc(c.title)}</b><br><small>${esc(c.category)} · score ${c.score ?? "–"} · ${c.state === "ready" ? "clip ready" : "moment, not made yet"} · fits: ${esc(c.fits.join(", "))}</small></div><a href="${c.state === "ready" ? "/?clip=" + encodeURIComponent(c.id) : "/moments.html"}">Open</a><button class="cabtn ghost" data-use="${esc(c.id)}" data-idea="${+d.find}">Use for this idea</button></div>`).join("") || "<p>No matching footage.</p>"}`);
    } else if (d.use) { if (await post("use", {id: +d.idea, clip: d.use}, "Remembered. Its result is checked a week after you publish it")) b.disabled = true; }
    else if (d.hist) {
      const f = await call("/api/trends/finding/" + d.hist);
      open(`<h2>${esc(f.title)}</h2><div class="trow">${tags(f)}</div>${meta(f)}<h3>Full record</h3><pre>${esc(JSON.stringify(f.body, null, 1))}</pre><h3>Your decisions</h3>${f.decisions.map((x) => `<div>${when(x.at)}: ${esc(x.action)} ${esc(x.note || "")}</div>`).join("") || "None"}<h3>Older versions (${f.revisions.length})</h3>${f.revisions.map((r) => `<details><summary>${when(r.at)} · ${esc(r.provider || "")}</summary><pre>${esc(JSON.stringify(r.body, null, 1))}</pre></details>`).join("") || "None"}`);
    } else if (b.id === "tRefresh") await post("refresh", {}, "Research started. It takes about 4 minutes");
  } catch (x) { say(x.message); }
});
document.addEventListener("submit", async (e) => {
  e.preventDefault(); const f = e.target, v = Object.fromEntries(new FormData(f)), b = f.querySelector("button"); b.disabled = true;
  if (f.id === "fCh") await post("channel", v, "Channel added"); else {
    try { await call("/api/trends/study", {source: v.source, value: v.source === "url" ? v.url : v.pick, name: v.name, transcript: v.transcript}); await studyPoll(true); } catch (x) { say(x.message); b.disabled = false; }
    return;
  }
  b.disabled = false;
});
document.addEventListener("change", (e) => { if (e.target.id === "sSrc") fillPicks().catch((x) => say(x.message)); if (e.target.id === "tPer") per = e.target.value; if (D && ["tPer", "tReg", "tDays"].includes(e.target.id)) draw(); });
document.addEventListener("mousemove", (e) => { const t = e.target.closest?.("[data-tip]"), tip = $("#tip"); tip.hidden = !t; if (t) { tip.textContent = t.dataset.tip; tip.style.left = Math.min(innerWidth - 260, e.clientX + 14) + "px"; tip.style.top = e.clientY + 14 + "px"; } });
load(true); setInterval(() => load(), 15000);
