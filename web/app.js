// GTA 6 AI Clipper review page. Talks only to this PC (127.0.0.1).
const $ = (s) => document.querySelector(s);
const api = async (url, body) => {
  const r = await fetch(url, body === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch (e) {} const err = new Error(m); err.status = r.status; throw err; }
  return r.json();
};
// Upload page > Edit video: this page runs inside it and shows only the editor of one video (?clip=<id>&embed=1)
const EMBED = new URLSearchParams(location.search).has("embed") && parent !== window;
if (EMBED) document.body.classList.add("embed");
let UI = {hide_below_score: 5, max_auto: 70, privacy: "private", schedule: true, default_tab: "best"}, uiFirst = true;
// Uploads you start: Public / Unlisted only after "Are you sure?". Nothing uploads by itself.
async function uploadCall(url, body) {
  try { return await api(url, body); }
  catch (e) {
    if (e.status !== 409 || !String(e.message).startsWith("CONFIRM:")) throw e;
    const p = e.message.split(":")[1];
    if (!confirm(`Upload this clip as ${p.toUpperCase()} on YouTube?

${p === "public" ? "Everyone can see it right away." : "Anyone with the link can see it."}
(Settings > YouTube > Default upload privacy)

Are you sure?`)) {
      const err = new Error("Not uploaded"); err.cancelled = true; throw err;
    }
    return api(url, {...body, confirm_privacy: p});
  }
}
const toast = (t) => { const e = $("#toast"); e.textContent = t; e.style.display = "block"; clearTimeout(e._t); e._t = setTimeout(() => e.style.display = "none", 2600); };
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const LAMP_NAMES = {obs: "Capture", mic: "Mic", replay: "Replay", chat: "Chat", ai: "Gemini", youtube: "YouTube"};
const STATE_TEXT = {saving: "Saving replay", copying: "Copying", listening: "Listening", thinking: "Gemini", waiting_ai: "Waiting for Gemini",
  rendering: "Rendering", ready: "Ready", failed: "Failed", ai_failed: "Gemini failed"};

let clips = [], current = null, pend = {}, looks = [], GAME = "", LAST = null;
let still = null, stillFor = null, fcFor = null, editTab = "trim", trSpan = null, trView = null, trCur = null, trPick = null;
const camVid = {for: null, from: 0, ready: false, raf: 0};
const trv = {for: null, from: 0, to: 0, fps: 60, ready: false, loading: null, msg: "", badge: "", edge: null, mode: "trim", raf: 0};   // Trim > preview   // Camera > Play: the footage video
const IC = (n, c) => Shared.icon(n, c);
document.querySelectorAll(".dash, section.clips").forEach((el) => { el.innerHTML = el.innerHTML.replace(/ICON_(\w+)/g, (m, n) => IC(n)); });
const cssVar = (n, d) => getComputedStyle(document.documentElement).getPropertyValue(n).trim() || d;
const dur = (s) => { s = Math.max(0, Math.round(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
const hm = (s) => { s = Math.round(s || 0); if (s < 60) return s + " s"; const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60); return h ? `${h} h ${m} m` : `${m} m`; };
let LIVE_SINCE = null;
function liveDurShow() {            // stream duration (from the live stream's real start time), only while live
  const e = $("#liveDur"); if (!e) return;
  if (!LIVE_SINCE) { e.classList.add("hidden"); return; }
  const d = Math.max(0, Math.floor(Date.now() / 1000 - LIVE_SINCE)), p = (n) => String(n).padStart(2, "0");
  e.textContent = `${Math.floor(d / 3600)}:${p(Math.floor(d % 3600 / 60))}:${p(d % 60)}`; e.classList.remove("hidden");
}
const longDur = (s) => { s = Math.round(s || 0); return s < 60 ? s + "s" : s < 3600 ? Math.round(s / 60) + "m" : (s / 3600).toFixed(1) + "h"; };

// ---------------------------------------------------------------- status + hype meter
async function pollStatus() {
  try {
    const s = await api("/api/status");
    $("#handle").textContent = s.config.handle;
    if (s.ui) {
      UI = s.ui;
      if (uiFirst) { uiFirst = false; const r = document.querySelector(`input[name=f][value="${UI.default_tab}"]`); if (r) { r.checked = true; pollClips(); } }
    }
    if (window.Shared) Shared.onStatus(s);
    showGame(s.game);
    GAME = (s.game && s.game.using && s.game.using.name) || s.config.game || "";
    $("#doing").textContent = s.doing; $("#doingIdle").textContent = s.doing;
    const hk = s.capture_mode !== "obs" && s.config.hotkey;          // the PC clip key (YouTube mode); hidden when unknown
    $("#clipKey").hidden = !hk; if (hk) { $("#clipKey").textContent = hk; $("#clipNow").setAttribute("aria-keyshortcuts", hk); }
    const live = s.lamps.obs && s.lamps.obs.color === "green";      // capture running = you are live
    $("#meterCard").classList.toggle("idle", !live);
    $("#liveTitle").textContent = live ? "Live" : "Not Live";
    $("#meterCard").classList.toggle("islive", live);
    const short = (t) => String(t || "–").split(" · ")[0];
    $("#hsCap").textContent = s.capture_mode === "obs" ? "OBS" + (s.lamps.obs ? " · " + short(s.lamps.obs.text).replace(/^Connected /, "") : "") : "YouTube (PS5)";
    $("#hsReplay").textContent = s.lamps.replay ? Shared.lampState("replay", s.lamps.replay) : "–";
    $("#hsReplay").title = s.lamps.replay ? s.lamps.replay.text : "";
    $("#hsLast").textContent = Shared.ago(s.last_clip);
    $("#hsGame").textContent = GAME || "–";
    LIVE_SINCE = live && s.live_since ? s.live_since : null; liveDurShow();
    // not live: a short waiting state instead of an empty card (the capture source is shown next to it)
    $("#idleHint").innerHTML = live ? "" : s.gen_stopped
      ? `${IC("stop")}<span><b>Clip generation is stopped.</b> Press <b>Resume clip generation</b> to make new clips again.</span>`
      : `${IC("clock")}<span>Clipping starts by itself when you go live${s.capture_mode === "obs" ? " in OBS" : ""}. Old stream? Use <b>Clip a Finished Video</b>.</span>`;
    if (s.totals) {
      const t = s.totals;
      $("#stTotal").textContent = t.clips; $("#stApproved").textContent = t.approved; $("#stPending").textContent = t.pending;
      $("#stPublished").textContent = t.published; $("#stTime").textContent = hm(t.seconds);
    }
    const q = s.queue || {};
    $("#hsProc").textContent = q.active ? `${q.active} clip${q.active > 1 ? "s" : ""}` : q.uploading ? "Uploading" : "Idle";
    if (s.today) {
      $("#tClips").textContent = s.today.clips; $("#tUp").textContent = s.today.uploaded;
      $("#tSched").textContent = s.today.scheduled; $("#tTime").textContent = longDur(s.today.seconds);
    }
    $("#events").innerHTML = s.events.map((e) => `<div>${e.t}<b>${esc(e.text)}</b></div>`).join("");
    $("#uploads").textContent = "Nothing uploads by itself. Press Upload or Schedule on a clip.";
    const mb = $("#markBtn");
    mb.textContent = s.marking ? "Mark end" : "Mark start";
    mb.classList.toggle("marking", s.marking);
    if (live) { drawMic(s); drawChat(s); }
  } catch (e) { $("#doing").textContent = "Clipper is not running. Start start-clipper.bat"; }
}

function canvasCtx(c) {
  const dpr = window.devicePixelRatio || 1, w = c.clientWidth;
  if (!c._h) c._h = c.height;
  c.width = w * dpr; c.height = c._h * dpr; c.style.height = c._h + "px";
  const x = c.getContext("2d"); x.setTransform(dpr, 0, 0, dpr, 0, 0); return [x, w, c._h];
}

function drawMic(s) {
  const [x, w, h] = canvasCtx($("#mic"));
  const lo = -60, hi = 0, span = 120, y = (v) => h - ((Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo)) * h, X = (t) => w + (t / span) * w;
  x.strokeStyle = cssVar("--border", "#292E35"); x.lineWidth = 1; x.font = "10px Segoe UI"; x.fillStyle = cssVar("--text-disabled", "#626B76");
  for (let v = -50; v <= -10; v += 10) { x.beginPath(); x.moveTo(0, y(v)); x.lineTo(w, y(v)); x.stroke(); x.fillText(v + " dB", 4, y(v) - 2); }
  if (s.mic.length) {
    x.strokeStyle = cssVar("--accent-secondary", "#8FAECC"); x.lineWidth = 2; x.beginPath();
    s.mic.forEach(([t, v], i) => i ? x.lineTo(X(t), y(v)) : x.moveTo(X(t), y(v))); x.stroke();
  }
  if (s.clip_line_db != null) {
    x.strokeStyle = cssVar("--accent-primary", "#DCE2E8"); x.setLineDash([6, 4]); x.beginPath(); x.moveTo(0, y(s.clip_line_db)); x.lineTo(w, y(s.clip_line_db)); x.stroke(); x.setLineDash([]);
    x.fillStyle = cssVar("--accent-primary", "#DCE2E8"); x.fillText("clip line " + s.clip_line_db + " dB", w - 100, y(s.clip_line_db) - 4);
  }
  const last = s.mic.length ? s.mic[s.mic.length - 1][1] : null;
  hypeBar(last, s.clip_line_db);
  $("#meterInfo").textContent = last == null ? "no voice level yet (starts when you go live)" : `voice now ${last} dB`;
}

// segmented level bar (pattern from 21st "Energy Meter" / "Meter"): lit segments = voice now, hot segments = above the clip line
function hypeBar(db, line) {
  const el = $("#hypeBar"), N = 24, at = (v) => Math.round(((Math.max(-60, Math.min(0, v)) + 60) / 60) * N);
  if (!el.children.length) el.innerHTML = "<i></i>".repeat(N) + `<b class="hbline" aria-hidden="true"></b>`;
  const lit = db == null ? 0 : at(db), cut = line == null ? N + 1 : at(line);
  [...el.querySelectorAll("i")].forEach((s, i) => { s.className = i < lit ? (i >= cut ? "hot" : "on") : ""; });
  el.querySelector(".hbline").style.left = line == null ? "-99px" : `calc(${(cut / N) * 100}% - 1px)`;
  el.setAttribute("aria-valuenow", db == null ? -60 : db);
  el.setAttribute("aria-valuetext", db == null ? "no level yet" : `${db} dB${line != null ? (db >= line ? ", above the clip line" : ", below the clip line") : ""}`);
}

function drawChat(s) {
  const [x, w, h] = canvasCtx($("#chat"));
  const span = 300, X = (t) => w + (t / span) * w;
  const max = Math.max(10, s.chat_line || 0, ...s.chat.map((c) => c[1])) * 1.15;
  x.fillStyle = cssVar("--accent-blue", "#6686A5");
  s.chat.forEach(([t, v]) => { const bh = (v / max) * h; x.fillRect(X(t) - 3, h - bh, 5, bh); });
  if (s.chat_line) { const yy = h - (s.chat_line / max) * h; x.strokeStyle = cssVar("--text-muted", "#9299A3"); x.setLineDash([6, 4]); x.beginPath(); x.moveTo(0, yy); x.lineTo(w, yy); x.stroke(); x.setLineDash([]); }
  if (!s.chat.length) { x.fillStyle = "#59607a"; x.font = "11px Segoe UI"; x.fillText("chat speed shows here when you are live on YouTube", 8, h / 2); }
}

// ---------------------------------------------------------------- game (decided once per stream)
const SRC_TEXT = {title: "from stream title", OBS: "from OBS scene", picture: "from the picture", you: "set by you",
  default: "default", nothing: "not found yet", name: "from file name"};
function showGame(g) {
  if (!g) return;
  const box = $("#gameBox"), sel = $("#gameSel");
  const unsure = !!g.needs_confirm;
  box.classList.toggle("unsure", unsure);
  if (unsure) {
    const sug = g.suggested && g.source === "picture" ? `${g.suggested.name}? (${Math.round(g.confidence * 100)}% sure)` : "not sure";
    $("#gameName").textContent = sug;
    $("#gameSrc").textContent = `${SRC_TEXT[g.source] || g.source} · using ${g.using.name} until you confirm`;
  } else {
    $("#gameName").textContent = g.using.name;
    $("#gameSrc").textContent = SRC_TEXT[g.source] || g.source;
  }
  box.title = (g.detail || "") + ((g.history || []).length ? "\n\nLast changes:\n" + g.history.slice(-5).map((h) => h.t + "  " + h.what).join("\n") : "");
  if (document.activeElement !== sel) {
    const want = unsure && g.suggested ? g.suggested.key : g.using.key;
    if (sel.options.length !== g.options.length) sel.innerHTML = g.options.map((o) => `<option value="${o.key}">${esc(o.name)}</option>`).join("");
    sel.value = want;
  }
}
async function setGame(key) {
  try { const g = await api("/api/game", {key}); showGame(g); toast("Game: " + g.using.name + " - new clips use it"); } catch (e) { toast(e.message); }
}
$("#gameSel").onchange = () => setGame($("#gameSel").value);
$("#gameOk").onclick = () => setGame($("#gameSel").value);

// ---------------------------------------------------------------- tiles
async function pollClips() {
  try { clips = await api("/api/clips" + (EMBED ? "?only=" + encodeURIComponent(new URLSearchParams(location.search).get("clip")) : "")); } catch (e) { return; }
  const f = document.querySelector("input[name=f]:checked").value;
  const showLow = $("#showLow").checked;
  const isLow = (c) => c.state === "ready" && c.score != null && c.score < UI.hide_below_score && !c.below_min;
  let list = clips.slice();
  const lowN = list.filter(isLow).length;
  $("#lowCount").textContent = lowN ? `(${lowN} hidden)` : "";
  if (showLow) $("#lowCount").textContent = "";
  if (!showLow) list = list.filter((c) => !isLow(c));
  const todoN = clips.filter((c) => c.state === "ready" && c.approved == null && !(c.approved === false)).length;
  $("#todoCount").textContent = todoN || "";
  if (f === "todo") list = list.filter((c) => c.approved == null);
  if (f === "rejected") list = list.filter((c) => c.approved === false).sort((a, b) => (a.delete_at || 9e12) - (b.delete_at || 9e12));
  const rejN = clips.filter((c) => c.approved === false).length;
  if ($("#rejCount")) $("#rejCount").textContent = rejN || "";
  const qy = $("#search").value.trim().toLowerCase();
  if (qy) list = list.filter((c) => (c.title || "").toLowerCase().includes(qy) || (c.mood || "").toLowerCase().includes(qy)
    || (c.hashtags || []).join(" ").toLowerCase().includes(qy));
  if (f === "best") list.sort((a, b) => (b.score ?? 99) - (a.score ?? 99));
  if (f === "new") list.sort((a, b) => b.created - a.created);
  if (f === "scheduled") list = list.filter((c) => c.publish_at && new Date(c.publish_at) > new Date())
    .sort((a, b) => new Date(a.publish_at) - new Date(b.publish_at));
  list = f === "rejected" ? list : dedupe(list);
  const html = list.map(tile).join("") || (f === "rejected" ? `<div class="empty">No rejected clips. A clip you Reject stays here. Restore brings it back, Delete removes it for good.</div>` : "") || (qy ? `<div class="empty">No clip matches "${esc(qy)}".</div>` : "") || (f === "scheduled" ? `<div class="empty">Nothing scheduled yet. Hover a clip and press Schedule.</div>` : "") || `<div class="empty">No clips here yet.</div>`;
  const g = $("#grid");
  if (g.dataset.h !== html && !g.querySelector(".tile.previewing, .tmenu:not(.hidden)")) { g.dataset.h = html; g.innerHTML = html; }
  if (current) {   // refresh the open clip when its render finishes
    const c = clips.find((x) => x.id === current.id);
    if (c && c.rendered_at !== current.rendered_at) openClip(c.id, true);
    if (EMBED && c) embedState(c);
    if (c && c.rendered_at === current.rendered_at) { $("#mState").textContent = STATE_TEXT[c.state] + " · " + (c.status || ""); $("#mUpload").textContent = upText(c); }
  }
}

function upText(c) {
  if (c.youtube_id) return `On YouTube as PRIVATE: https://youtu.be/${c.youtube_id} - make it public in YouTube Studio.`;
  return c.upload_msg || (c.upload_state ? "Upload: " + c.upload_state : "");
}

function tileStatus(c) {
  if (c.state !== "ready") return [STATE_TEXT[c.state] || c.state, ""];
  if (c.publish_at && new Date(c.publish_at) > new Date()) return ["Scheduled · " + fmtTime(c.publish_at), "sch"];
  if (c.publish_at) return ["Public", ""];
  if (c.youtube_id) return ["Private", ""];
  if (c.upload_state === "uploading") return ["Uploading…", ""];
  if (c.approved === false) return ["Rejected", ""];
  return ["Not uploaded", ""];
}

// time until a rejected clip is deleted (from the server's real deadline)
function leftTxt(t) {
  const s = t - Date.now() / 1000;
  if (s <= 0) return "deleting at the next check";
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return "deleted in " + (h >= 48 ? `${Math.round(h / 24)} days` : h ? `${h} h ${m} min` : `${m} min`);
}
function tileActs(c) {
  if (c.approved === false && c.state === "ready")
    return `<div class="acts"><button onclick="tileAct(event,'${c.id}','restore')">Restore</button><button class="danger" onclick="tileAct(event,'${c.id}','delnow')">Delete permanently</button></div>`;
  if (c.state !== "ready" || c.approved === false) return "";
  const live = c.publish_at && new Date(c.publish_at) > new Date();
  if (c.publish_at && !live) return "";
  const b = [];
  if (!c.approved && !c.youtube_id) b.push(`<button onclick="tileAct(event,'${c.id}','approve')">Approve</button>`);
  if (c.approved && !c.youtube_id && !["queued", "uploading"].includes(c.upload_state)) b.push(`<button onclick="tileAct(event,'${c.id}','upload')">Upload</button>`);
  if (UI.schedule !== false || live) b.push(`<button class="primary" onclick="tileAct(event,'${c.id}','schedule')">${live ? "Change" : "Schedule"}</button>`);
  if (live) b.push(`<button onclick="tileAct(event,'${c.id}','cancel')">Cancel</button>`);
  return `<div class="acts">${b.join("")}</div>`;
}

const MOOD = {funny: "Funny", shock: "Shock", fail: "Fails", action: "Action", hype: "Hype", chaos: "Chaos", wholesome: "Wholesome", rage: "Rage"};
function tileLines(c) {
  const sched = c.publish_at && new Date(c.publish_at) > new Date();
  let a;
  if (c.state === "failed" || c.state === "ai_failed") a = `<div class="st bad">${IC("x")}${esc(STATE_TEXT[c.state])}</div>`;
  else if (c.state !== "ready") a = `<div class="st busy">${IC("clock")}${esc(STATE_TEXT[c.state] || c.state)}…</div>`;
  else if (sched) a = `<div class="st sch">${IC("calendar")}<span>Scheduled<small>${esc(fmtTime(c.publish_at))}</small></span></div>`;
  else if (c.upload_state === "uploading") a = `<div class="st busy">${IC("upload")}Uploading…</div>`;
  else if (c.approved === false) a = `<div class="st ${c.delete_error ? "bad" : ""}" title="${esc(c.delete_error ? "Delete failed: " + c.delete_error : c.rejected_at ? "Rejected " + new Date(c.rejected_at * 1000).toLocaleString() : "")}">${IC("x")}<span>Rejected${c.delete_at ? `<small>${esc(leftTxt(c.delete_at))}</small>` : c.rejected_at ? "<small>kept (auto-delete off)</small>" : ""}</span></div>`;
  else a = `<div class="st ok">${IC("check")}Ready</div>`;
  const pub = c.publish_at && !sched;
  const b = c.youtube_id ? (pub ? `<div class="st">${IC("globe")}Public</div>` : `<div class="st">${IC("lock")}Private</div>`)
    : "";                                   // not uploaded = the normal state: no line for it
  return a + b;
}
// the same clip twice (a copy: same source video + same part of it) = one card; the other copies are in its menu
const dupKey = (c) => {
  const a = (c.edits && c.edits.start != null ? c.edits.start : c.window && c.window.start), b = (c.edits && c.edits.end != null ? c.edits.end : c.window && c.window.end);
  return a == null || b == null ? c.id : `${c.source_name || c.source || ""}|${Math.round(a * 2)}|${Math.round(b * 2)}`;
};
const dupRank = (c) => (c.state === "ready" ? 4 : 0) + (c.youtube_id ? 2 : 0) + (c.approved ? 1 : 0);
function dedupe(list) {
  const by = new Map(), out = [];
  for (const c of list) {
    const k = dupKey(c), g = by.get(k);
    if (!g) { const e = {...c, copies: []}; by.set(k, e); out.push(e); continue; }
    const sa = c.score ?? -1, sb = g.score ?? -1;           // better: ready / uploaded / approved, then score, then the original (older)
    const better = dupRank(c) > dupRank(g) || (dupRank(c) === dupRank(g) && (sa > sb || (sa === sb && (c.created || 0) < (g.created || 0))));
    if (better) { const keep = {...c, copies: [...g.copies, g]}; delete keep.copies[keep.copies.length - 1].copies; out[out.indexOf(g)] = keep; by.set(k, keep); }
    else g.copies.push(c);
  }
  return out;
}
function tileState(c) {          // one line: making / ready / scheduled ... + YouTube
  return `<div class="tstat">${tileLines(c)}</div>`;
}
function tile(c) {
  const sc = c.score == null ? "" : `<div class="sc ${c.score >= 6 ? "good" : ""}">${IC("star")}${c.score}/10</div>${c.below_min ? `<div class="scweak" title="${esc(c.below_min)}">Below your minimum</div>` : ""}`;
  const th = c.has_video || c.space_freed ? `style="background-image:url(/media/${c.id}/thumb.jpg?${c.rendered_at || ""})"` : "";
  const d = c.has_video && c.duration ? `<div class="dur">${IC("play")}${dur(c.duration)}</div>` : "";
  const cp = c.copies && c.copies.length ? `<div class="copies" title="${c.copies.length + 1} copies of the same clip - the others are in the ⋯ menu">${c.copies.length + 1} copies</div>` : "";
  const tags = [(c.game && typeof c.game === "object" ? c.game.name : c.game) || GAME, MOOD[c.mood] || (c.mood ? c.mood[0].toUpperCase() + c.mood.slice(1) : "")].filter(Boolean);
  const pv = c.has_video ? `<button class="tpv" onclick="tilePreview(event,'${c.id}')" title="Quick preview (plays here)" aria-label="Quick preview: ${esc(c.title || "clip")}">${IC("play")}</button>` : "";
  const more = [`<button onclick="tileMenuGo(event,'${c.id}','open')">${IC("preview")}Open details</button>`,
    c.has_video ? `<button onclick="tileMenuGo(event,'${c.id}','text')">${IC("text")}Edit text</button>` : "",
    c.has_video ? `<button onclick="tileMenuGo(event,'${c.id}','cam')">${IC("camera-crop")}Edit camera / crop</button>` : "",
    c.title ? `<button onclick="tileMenuGo(event,'${c.id}','copy')">${IC("duplicate")}Copy title</button>` : "",
    ...(c.copies || []).map((x) => `<button onclick="tileMenuGo(event,'${x.id}','open')">${IC("layers")}Other copy · ${esc(x.score != null ? x.score + "/10 · " : "")}${esc(new Date(x.created * 1000).toLocaleString([], {day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"}))}</button>`),
    `<button class="tmdel" onclick="tileMenuGo(event,'${c.id}','delete')" title="Delete this clip permanently (asks first; your original recordings are kept)">${IC("delete")}Delete clip</button>`].join("");
  return `<div class="tile ${c.approved === false ? "rej" : ""}" data-id="${c.id}" onclick="openClip('${c.id}')" tabindex="0" onkeydown="if(event.key==='Enter'&&event.target===this)openClip('${c.id}')">
    <div class="th" ${th}>${c.has_video ? "" : c.space_freed ? "On YouTube. Files removed to save space" : esc(STATE_TEXT[c.state] || c.state)}${sc}${cp}${d}${pv}${tileActs(c)}</div>
    <div class="meta"><div class="t" title="${esc(c.title || "")}">${esc(c.title || "(no title yet)")}</div>
    <div class="tags">${tags.map((t, i) => `<span class="tg ${i ? "mood" : ""}">${esc(t)}</span>`).join("")}</div>
    ${tileState(c)}
    <div class="tbar">
      <button class="tbtn tplay" ${c.has_video ? "" : "disabled"} onclick="tilePreview(event,'${c.id}')" title="Quick preview" aria-label="Quick preview">${IC("play")}</button>
      ${tileNext(c)}
      <button class="tbtn tedit ${tileNext(c) ? "slim" : ""}" ${c.has_video ? "" : "disabled"} onclick="tileMenuGo(event,'${c.id}','edit')" title="Open the editor (Trim / Text / Camera)">${IC("pencil")}<span>Edit</span></button>
      <button class="tbtn tmorebtn" onclick="tileMenu(event,'${c.id}')" title="More actions" aria-label="More actions" aria-haspopup="menu">${IC("more")}</button>
      <div class="tmenu hidden" role="menu">${more}</div>
    </div></div></div>`;
}
// the one next step for this clip; it only opens the clip, so nothing is approved or uploaded by a misclick
function tileNext(c) {
  if (c.state !== "ready" || c.youtube_id || c.approved === false || ["queued", "uploading"].includes(c.upload_state)) return "";
  return c.approved
    ? `<button class="tbtn tnext" onclick="event.stopPropagation();openClip('${c.id}')" title="Opens the clip: press Upload or Schedule there">${IC("upload")}<span>Upload…</span></button>`
    : `<button class="tbtn tnext" onclick="event.stopPropagation();openClip('${c.id}')" title="Watch it, then approve or reject">${IC("preview")}<span>Review</span></button>`;
}
// quick preview: the clip plays inside its card (with sound controls); Esc / click elsewhere / the end stops it
function tilePreviewStop() {
  document.querySelectorAll(".tile.previewing").forEach((t) => { t.classList.remove("previewing"); const v = t.querySelector("video"); if (v) { v.pause(); v.remove(); } });
}
function tilePreview(ev, id) {
  ev.stopPropagation();
  const t = document.querySelector(`.tile[data-id="${id}"]`); if (!t) return;
  if (t.classList.contains("previewing")) return tilePreviewStop();
  tilePreviewStop(); tileMenuClose();
  const c = clips.find((x) => x.id === id);
  const v = document.createElement("video");
  v.src = `/media/${id}/clip.mp4?${(c && c.rendered_at) || ""}`; v.controls = true; v.autoplay = true; v.playsInline = true; v.className = "tvid";
  v.addEventListener("click", (e) => e.stopPropagation());
  v.addEventListener("ended", tilePreviewStop);
  t.querySelector(".th").appendChild(v); t.classList.add("previewing");
  v.play().catch(() => { v.muted = true; v.play().catch(() => {}); });
}
function tileMenuClose() { document.querySelectorAll(".tmenu:not(.hidden)").forEach((m) => { m.classList.add("hidden"); m.closest(".tile").classList.remove("menuon"); }); }
function tileMenu(ev, id) {
  ev.stopPropagation();
  const t = document.querySelector(`.tile[data-id="${id}"]`), m = t && t.querySelector(".tmenu"); if (!m) return;
  const was = !m.classList.contains("hidden"); tileMenuClose();
  if (!was) { m.classList.remove("hidden"); t.classList.add("menuon"); const b = m.querySelector("button"); if (b) b.focus(); }
}
async function tileMenuGo(ev, id, what) {
  ev.stopPropagation(); tileMenuClose(); tilePreviewStop();
  if (what === "delete") {                         // same confirm + central deletion service as everywhere else
    const c = clips.find((x) => x.id === id); if (c) deleteClips([c]);
    return;
  }
  if (what === "copy") {
    const c = clips.find((x) => x.id === id);
    try { await navigator.clipboard.writeText(c.title); toast("Title copied"); } catch (e) { toast("Could not copy: " + e.message); }
    return;
  }
  try {
    await openClip(id);
    if (what === "edit") showEdit(true, "trim"); else if (what === "text" || what === "cam") showEdit(true, what);
  } catch (e) { toast(e.message); }
}
document.addEventListener("click", (e) => { if (!e.target.closest(".tmenu, .tmorebtn")) tileMenuClose(); if (!e.target.closest(".tile.previewing")) tilePreviewStop(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") { tileMenuClose(); tilePreviewStop(); } });

// ---------------------------------------------------------------- dashboard: processing queue panel
async function pollQueue() {
  if (document.body.classList.contains("view-clips")) return;
  try {
    const q = await api("/api/queue");
    const items = [...q.active.map((a) => ({t: `${a.stage}: ${a.title}`, pct: a.pct, ic: a.step === 3 ? "film" : a.step === 2 ? "spark" : "clock", eta: a.eta})),
      ...q.uploads.map((u) => ({t: `${u.upload_state === "uploading" ? "Uploading" : "Waiting to upload"}: ${u.title}`, pct: u.pct, ic: "upload", eta: u.eta}))];
    const n = items.length + q.failed.length;
    $("#dqCount").textContent = n ? `${items.length} in queue${q.failed.length ? ` · ${q.failed.length} failed` : ""}` : "nothing waiting";
    $("#dqList").innerHTML = items.slice(0, 3).map((x) => `<div class="dq">${IC(x.ic)}<span class="dqt">${esc(x.t)}</span>
        <span class="pbar ${x.pct == null ? "busy" : ""}"><span style="${x.pct == null ? "" : `width:${Math.round(x.pct * 100)}%`}"></span></span>
        <b>${x.pct == null ? (x.eta ? "~" + longDur(x.eta) : "…") : Math.round(x.pct * 100) + "%"}</b></div>`).join("")
      + (q.failed.length ? `<div class="dq bad">${IC("x")}<span class="dqt">${q.failed.length} failed - open the queue to retry</span></div>` : "")
      || `<div class="muted small dqempty">No clips are being processed. New moments show up here while they are made.</div>`;
  } catch (e) { $("#dqCount").textContent = ""; }
}

// ---------------------------------------------------------------- clip editor
async function openClip(id, keepEdits) {
  const c = await api("/api/clip/" + id);
  const sameClip = current && current.id === id;
  current = c;
  if (!sameClip) showEdit(false);
  if (!keepEdits || !sameClip) { fcFor = null; trSpan = null; }
  if (!sameClip) { camVidReset(); trvReset(); if (typeof camPlan !== "undefined") { camPlan = null; camPlanKey = ""; camKeySel = -1; } }
  if (!keepEdits || !sameClip) pend = {};
  $("#tRecapMsg").textContent = ""; $("#retryAi").style.display = c.source === "ranking" ? "none" : "";
  $("#modal").classList.remove("hidden");
  const v = $("#player");
  if (c.has_video) { const src = `/media/${c.id}/clip.mp4?${c.rendered_at}`; if (!v.src.endsWith(src)) { v.src = src; } } else { v.removeAttribute("src"); v.load(); }
  $("#mScore").textContent = c.score == null ? "–" : c.score + "/10";
  $("#mMood").textContent = c.mood || "";
  $("#mState").textContent = (STATE_TEXT[c.state] || c.state) + " · " + (c.status || "");
  $("#mReason").textContent = c.reason || "";
  $("#mTitle").value = c.title || ""; $("#mTags").value = (c.hashtags || []).join(" "); $("#mHook").value = c.hook || "";
  drawCopy(c);
  $("#mLook").innerHTML = looks.map((l) => `<option value="${l.id}" ${l.id === c.look ? "selected" : ""}>${esc(l.name)}</option>`).join("");
  $("#mUpload").textContent = upText(c);
  showSchedule(c);
  $("#tTitle").checked = !!c.show_title; $("#tCaps").checked = !!c.show_captions; $("#tHook").checked = !!c.show_hook;
  $("#tMusic").checked = !!c.show_music; $("#tSfx").checked = !!c.show_sfx;
  const mu = c.music_used, auto = (d) => d && d !== "set by you" ? ` (auto: ${d})` : "";
  $("#musicInfo").innerHTML = (mu ? `${IC("music", "bi")}${esc(mu.name)}${mu.credit ? " · credit goes in the description" : ""}`
    : "No music" + esc(auto(c.music_decision))) + " · " + ((c.sfx_used || []).length ? `${c.sfx_used.length} meme sound(s)` : "No meme sounds" + esc(auto(c.sfx_decision)));
  renderWords();
  camFill(c);
  if (window.TextEd) TextEd.load(c);
  if (!keepEdits || !sameClip) histReset();             // Undo / Redo start fresh for each clip
}

// ------------------------------------------------------------------ Camera (Smart Crop) with live preview
const MODE_NAME = {auto: "Auto", action: "Action focus", face: "Face track", multi: "Multi-subject", cinematic: "Cinematic", manual: "Manual", facecam: "Facecam + gameplay", simple: "Simple crop"};
const CAM_DEF = {mode: "auto", priority: "auto", sensitivity: 50, x: 0, y: 0, zoom: 1, mx: 0.5, my: 0.45,
                 lock: true, bw: null, bh: null, rot: 0, smooth: true, safe: false, smart: false, stab: false, keys: []};
const camM = {mx: 0.5, my: 0.45};          // manual camera: centre of the box (0..1 of the original picture)
// Camera / crop extras (same names as smartcrop.clean): free box, rotation, smart controls, keyframes
const camE = {lock: true, bw: null, bh: null, rot: 0, smooth: true, safe: false, smart: false, stab: false, keys: []};
function camVals() {
  return {mode: camManual() ? "manual" : $("#camMode").value, priority: $("#camPrio").value, sensitivity: +$("#camS").value,
          x: +$("#camX").value, y: +$("#camY").value, zoom: +$("#camZ").value, mx: camM.mx, my: camM.my,
          lock: camE.lock, bw: camE.lock ? null : camE.bw, bh: camE.lock ? null : camE.bh, rot: camE.rot,
          smooth: camE.smooth, safe: camE.safe, smart: camE.smart, stab: camE.stab, keys: JSON.parse(JSON.stringify(camE.keys))};
}
// the same comparison as the server: a clip saved before these settings existed has them at their defaults
const camSame = (a, b) => JSON.stringify({...CAM_DEF, ...a}) === JSON.stringify({...CAM_DEF, ...b});
function camLabels() {
  const v = camVals(), pc = (n) => (n > 0 ? "+" : "") + Math.round(n * 100) + "%";
  $("#camXv").textContent = pc(v.x); $("#camYv").textContent = pc(v.y);
  $("#camZv").textContent = v.zoom.toFixed(2) + "x"; $("#camSv").textContent = v.sensitivity;
  if (typeof camBoxDraw === "function") camBoxDraw();
}
// "Facecam + gameplay" in the dropdown = the split is on (face top / bottom) + you place the gameplay frame
const fcOn = () => ["top", "bottom"].includes(fcState().pos);
const camManual = () => ["manual", "facecam"].includes($("#camMode").value);
let camModeWas = "auto";
function camModeSync() {
  const m = $("#camMode").value;
  if (m === "manual" && fcOn()) $("#camMode").value = "facecam";
  else if (m === "facecam" && !fcOn()) $("#camMode").value = "manual";
  camModeWas = $("#camMode").value;
  if (fcOn()) $("#camFcPos").value = fcState().pos;
  $("#camFcPos").style.display = $("#fcDefaultRow").style.display = $("#camMode").value === "facecam" ? "" : "none";
}
function camSet(v) {
  v = {...CAM_DEF, ...v};
  $("#camMode").value = v.mode; camModeSync(); $("#camPrio").value = v.priority; $("#camS").value = v.sensitivity;
  $("#camX").value = v.x; $("#camY").value = v.y; $("#camZ").value = v.zoom;
  camM.mx = v.mx ?? 0.5; camM.my = v.my ?? 0.45;
  Object.assign(camE, {lock: v.lock !== false, bw: v.bw ?? null, bh: v.bh ?? null, rot: +v.rot || 0, smooth: v.smooth !== false,
                       safe: !!v.safe, smart: !!v.smart, stab: !!v.stab, keys: JSON.parse(JSON.stringify(v.keys || []))});
  if (camE.lock || !camE.bw) { camE.lock = true; camE.bw = camE.bh = null; }
  camLabels();
  if (typeof camUi === "function") camUi();
}
function camFill(c) {
  camSet(pend.crop || c.crop || CAM_DEF);
  const ci = c.crop_info;
  $("#camInfo").textContent = ci ? (ci.mode === "simple" ? "· simple crop (smart crop failed)"
    : `· ${ci.wanted === "auto" ? "auto chose " : ""}${MODE_NAME[ci.mode] || ci.mode} · ${[...new Set(ci.layouts || [])].join(" + ")}`) : "";
  $("#camShots").innerHTML = ""; $("#camNote").textContent = "";
  if ($("#cam").open) camPreview();
}
let camTimer = null, camSeq = 0;
async function camPreview() {
  if (!current) return;
  const seq = ++camSeq, id = current.id;
  $("#camNote").textContent = $("#camShots").innerHTML ? "updating…" : "Looking at the clip (first time takes a few seconds)…";
  try {
    const r = await api(`/api/clip/${id}/crop-preview`, {crop: camVals(), aspect: camAspKey()});
    if (seq !== camSeq || !current || current.id !== id) return;
    $("#camShots").innerHTML = r.frames.map((f) => `<div class="camshot"><img class="out" src="${f.out}" alt="Short at ${f.t}s" title="${f.t}s · ${f.layout}">
      <img class="src" src="${f.src}" alt="Full frame at ${f.t}s" title="gold box = what the Short shows"><span>${f.t}s · ${f.layout}</span></div>`).join("");
    const changed = !camSame(camVals(), current.crop || CAM_DEF) || pend.aspect != null;
    $("#camNote").textContent = `${MODE_NAME[r.mode]}${$("#camMode").value === "auto" ? " (auto)" : ""}` +
      (changed ? " · not saved yet - press Save + re-render" : "");
  } catch (e) { if (seq === camSeq) $("#camNote").textContent = e.message; }
}
function camChanged() {
  camLabels();
  const v = camVals();
  if (camSame(v, current.crop || CAM_DEF)) delete pend.crop; else pend.crop = v;
  clearTimeout(camTimer); camTimer = setTimeout(camPreview, 350);
  if (typeof camUi === "function") { camUi(); camPlanSoon(); }
}
$("#camPrio").addEventListener("change", camChanged);
$("#camMode").addEventListener("change", () => {
  const m = $("#camMode").value;
  fcFill();
  if (m === "facecam" && !fcOn()) camFace($("#camFcPos").value || "top");      // turn the split on
  else if (m !== "facecam" && camModeWas === "facecam" && fcOn()) camFace("off"); // left Facecam mode: gameplay only again
  camModeSync(); camChanged();
});
$("#camFcPos").addEventListener("change", () => { fcFill(); camFace($("#camFcPos").value); camChanged(); });
function camFace(pos) {            // the same switch as the Facecam tab (they stay in step)
  $("#fcPos").value = pos; fcChanged();
}
["#camX", "#camY", "#camZ", "#camS"].forEach((s) => $(s).addEventListener("input", camChanged));
$("#cam").addEventListener("toggle", () => { if ($("#cam").open && !$("#camShots").innerHTML) camPreview(); });
$("#camReset").onclick = () => { camSet({...CAM_DEF, mode: "auto", priority: "auto"}); camChanged(); };

function curStart() { return pend.start ?? current.edits.start ?? current.window.start; }
function curEnd() { return pend.end ?? current.edits.end ?? current.window.end; }
function renderedStart() { return current.edits.start ?? current.window.start; }

// a clip has two caption versions: "built" (words the app hears) and "ai" (written by Gemini); capTrack = the one the list edits
let capTrack = "built";
const CAP_KEY = {built: "captions", ai: "captions_ai"};
const capList = (t = capTrack) => (pend[CAP_KEY[t]] || (current && current[CAP_KEY[t]]) || []);
function capSet(list, t = capTrack) { pend[CAP_KEY[t]] = list.map((x) => ({...x})).sort((a, b) => a.s - b.s); renderWords(); }
function renderWords() {
  const base = current.window.start, s = curStart(), e = curEnd();
  const caps = pend.captions || current.captions || [];
  $("#words").innerHTML = caps.map((w, i) => {
    const a = base + w.s, out = a < s || a > e;
    return `<span data-i="${i}" class="${out ? "out" : ""} ${pend.captions && pend.captions[i].w !== (current.captions[i] || {}).w ? "edited" : ""}" title="${a.toFixed(2)} s">${esc(w.w)}</span>`;
  }).join("") || `<span class="muted">No captions yet</span>`;
  trimDraw();
}

$("#words").addEventListener("click", (ev) => {
  const sp = ev.target.closest("span[data-i]"); if (!sp) return;
  const i = +sp.dataset.i, caps = pend.captions || current.captions, w = caps[i], base = current.window.start;
  const mode = $("#wordMode").value;
  if (mode === "start") { pend.start = +(base + w.s - 0.1).toFixed(2); renderWords(); }
  else if (mode === "end") { pend.end = +(base + w.e + 0.2).toFixed(2); renderWords(); }
  else {
    const t = prompt("Fix this word:", w.w); if (t === null) return;
    pend.captions = (pend.captions || current.captions).map((x) => ({...x}));
    pend.captions[i].w = t.trim(); if (!pend.captions[i].w) pend.captions.splice(i, 1);
    renderWords(); if (window.TextEd) TextEd.redraw();
  }
});

$("#startHere").onclick = () => { trSet("start", trPhTime()); toast("Start set at the playhead"); };
$("#endHere").onclick = () => { trSet("end", trPhTime()); toast("End set at the playhead"); };

// ---------------------------------------------------------------- written text (ChatGPT / Gemini, Settings -> AI Providers)
const COPY_NAMES = {title: "title", hashtags: "hashtags", hook: "hook", description: "description", instagram: "Instagram caption",
  caption_fix: "caption fixes", thumb_ideas: "thumbnail ideas"};
function byText(b) {
  if (!b) return "";
  return (b.p === "chatgpt" ? "ChatGPT" : "Gemini") + (b.m ? " · " + b.m.replace(/^models\//, "") : "")
    + (b.review ? ` · reviewed by ${b.review.split("+").map((x) => x.startsWith("chatgpt") ? "ChatGPT" : "Gemini").join(" + ")}` : "");
}
const CAP_STYLE = {curiosity: "Curiosity", funny: "Funny", suspense: "Suspense", shock: "Shock", relatable: "Relatable", bold: "Bold", story: "Story", viral: "Viral"};
function drawCapOpts(c) {
  const cc = (c.copy || {}).captions, box = $("#capOpts");
  if (!cc || !(cc.options || []).length) { box.hidden = true; return; }
  box.hidden = false;
  const f = cc.final || {}, rv = cc.judges || [];
  const prov = (p) => p === "chatgpt" ? "ChatGPT" : "Gemini";
  $("#capSum").textContent = `· ${cc.options.length} written by ${Object.keys(cc.writers || {}).map(prov).join(" + ") || "AI"}${rv.length ? ", reviewed by " + rv.map(prov).join(" + ") : ""}`;
  $("#capWhy").textContent = f.title ? `Picked: ${CAP_STYLE[f.style] || f.style} by ${prov(f.p)}${cc.why ? " - " + cc.why : ""}` : "";
  const opts = [...cc.options].sort((a, b) => (b.score || 0) - (a.score || 0));
  if (f.title && !opts.some((o) => o.title === f.title)) opts.unshift(Object.assign({}, f, {picked: true}));
  $("#capList").innerHTML = opts.map((o, i) => {
    const picked = o.title === f.title, bad = (o.problems || []).length, inacc = o.accurate === false;
    return `<li class="${picked ? "picked" : ""}${bad || inacc ? " weak" : ""}">
      <div class="capt">${esc(o.title)}</div>
      <div class="capm"><span class="pill">${esc(CAP_STYLE[o.style] || o.style || "")}</span> ${prov(o.p)}${o.score != null ? ` · ${o.score}/10` : ""}${picked ? " · <b>picked</b>" : ""}
        ${o.hook ? ` · hook <i>${esc(o.hook)}</i>` : ""}${inacc ? ` · <span class="bad">not accurate</span>` : ""}${bad ? ` · <span class="bad" title="${esc((o.problems || []).join("; "))}">too close to a recent caption</span>` : ""}</div>
      <div class="capb"><button class="ghost small" data-capuse="${i}" title="Put this title (and its hook) in the editor - then Save">Use</button><button class="ghost small" data-capcopy="${i}">Copy</button></div></li>`;
  }).join("");
  $("#capList").onclick = (e) => {
    const u = e.target.closest("[data-capuse]"), k = e.target.closest("[data-capcopy]");
    if (u) { const o = opts[+u.dataset.capuse]; $("#mTitle").value = o.title; if (o.hook) $("#mHook").value = o.hook;
      $("#mTitle").dispatchEvent(new Event("input", {bubbles: true})); toast("Put in the editor - press Save to keep it"); }
    if (k) { const o = opts[+k.dataset.capcopy]; navigator.clipboard.writeText(o.title).then(() => toast("Copied"), () => toast("Could not copy")); }
  };
}
function drawCopy(c) {
  const cp = c.copy || {by: {}, pending: []}, by = cp.by || {}, ed = c.edits || {};
  const put = (id, k, mine) => { const el = $("#" + id), b = by[k];
    el.textContent = mine ? "edited by you" : b ? byText(b) : "";
    el.className = "aiby" + (mine ? " you" : b ? " " + b.p : "");
    el.title = mine ? "You changed this" : b ? `Written by ${byText(b)}${b.note ? " - " + b.note : ""}` : ""; };
  put("byTitle", "title", "title" in ed); put("byTags", "hashtags", "hashtags" in ed); put("byHook", "hook", "hook" in ed);
  put("byDesc", "description", "description" in ed); put("byInsta", "instagram", "instagram" in ed); put("byThumb", "thumb_ideas", false);
  put("byTiktok", "tiktok", "tiktok" in ed);
  $("#mDesc").value = c.description || ""; $("#mInsta").value = c.instagram || ""; $("#mTiktok").value = c.tiktok || "";
  drawCapOpts(c);
  $("#mThumbs").innerHTML = (cp.thumb_ideas || []).map((t) => `<li><b>${esc(t.text || "")}</b> ${esc(t.idea || "")}</li>`).join("") || `<li class="muted">None yet</li>`;
  const pend = (cp.pending || []).map((k) => COPY_NAMES[k] || k);
  $("#mCopyState").textContent = c.writing ? "Writing the text now…"
    : pend.length ? `Waiting: ${pend.join(", ")}${cp.error ? " - " + cp.error : ""}. Tried again by itself when it works, or press Write again.`
    : cp.caption_fixes ? `Caption correction fixed ${cp.caption_fixes} word${cp.caption_fixes === 1 ? "" : "s"} (${byText(by.caption_fix)}).` : "";
  $("#aiTextSum").textContent = c.writing ? "· writing…" : pend.length ? "· waiting for ChatGPT" : (c.description || c.instagram) ? "" : "· not written yet";
  $("#mRewrite").disabled = !!c.writing; $("#capRegen").disabled = !!c.writing;
}
$("#capRegen").onclick = () => $("#mRewrite").click();
$("#tRecap").onclick = async () => {
  if (!current || !confirm("Are you sure? The captions of this clip are replaced by the words that are really said. The video changes after you render it again.")) return;
  const b = $("#tRecap"), m = $("#tRecapMsg"); b.disabled = true; m.textContent = "Listening…";
  try {
    const r = await api(`/api/clip/${current.id}/recaption`, {});
    toast(`${r.words} words matched to the voices. Render the clip to see them`); m.textContent = ""; openClip(current.id);
  } catch (e) { m.textContent = /not found/i.test(e.message) ? "Works after the app has been restarted" : e.message; }
  b.disabled = false;
};
$("#mRewrite").onclick = async () => {
  if (!current) return;
  const b = $("#mRewrite"); b.disabled = true; $("#mCopyState").textContent = "Writing…";
  try {
    const r = await api(`/api/clip/${current.id}/copy`, {});
    toast(r.ok ? "Text written again" : `Not written: ${(r.error || "").slice(0, 120)}`);
  } catch (e) { toast(e.message); }
  const keep = {t: $("#mTitle").value, h: $("#mTags").value};
  const c = await api("/api/clip/" + current.id); current = c;
  if (!("title" in (c.edits || {}))) $("#mTitle").value = c.title || ""; else $("#mTitle").value = keep.t;
  if (!("hashtags" in (c.edits || {}))) $("#mTags").value = (c.hashtags || []).join(" "); else $("#mTags").value = keep.h;
  drawCopy(c);
};
$("#mDescSave").onclick = async () => {
  if (!current) return;
  const body = {};
  if ($("#mDesc").value !== (current.description || "")) body.description = $("#mDesc").value;
  if ($("#mInsta").value !== (current.instagram || "")) body.instagram = $("#mInsta").value;
  if ($("#mTiktok").value !== (current.tiktok || "")) body.tiktok = $("#mTiktok").value;
  if (!Object.keys(body).length) return toast("Nothing changed");
  try { await api(`/api/clip/${current.id}/edit`, body); current = await api("/api/clip/" + current.id); drawCopy(current); toast("Saved (no re-render)"); }
  catch (e) { toast(e.message); }
};

async function saveRerender() {
  const body = {...pend};
  body.title = $("#mTitle").value.trim();
  body.hashtags = $("#mTags").value.split(/\s+/).filter(Boolean).map((t) => t.startsWith("#") ? t : "#" + t);
  if ($("#mHook").value !== (current.hook || "")) body.hook = $("#mHook").value.trim();
  if ($("#mLook").value !== current.look) body.look = $("#mLook").value;
  if (window.TextEd && current.show_cap_built !== undefined) Object.assign(body, TextEd.shown());
  body.show_title = $("#tTitle").checked; body.show_captions = $("#tCaps").checked; body.show_hook = $("#tHook").checked;
  if ($("#tMusic").checked !== !!current.show_music) body.show_music = $("#tMusic").checked;   // only when YOU change it
  if ($("#tSfx").checked !== !!current.show_sfx) body.show_sfx = $("#tSfx").checked;
  const tx = window.TextEd ? TextEd.pending() : null;
  if (tx && tx.changed) body.text = tx.text;
  try {
    await api(`/api/clip/${current.id}/edit`, body); if (pend.captions) current.captions = pend.captions; if (pend.captions_ai) current.captions_ai = pend.captions_ai; pend = {};
    let more = "";
    if (tx && (tx.scope || tx.asDefault)) {
      const r = await api("/api/text/apply", {text: tx.text, scope: tx.scope || "ids", ids: [], from: current.id, as_default: tx.asDefault});
      more = (tx.scope ? ` + same text on ${r.count} more clips` : "") + (tx.asDefault ? " + saved for new clips" : "");
    }
    if (window.TextEd) TextEd.saved();
    histReset();                                          // saved: Undo starts again from here
    toast("Saved. Re-rendering..." + more); pollClips();
  }
  catch (e) { toast(e.message); }
}
$("#rerender").onclick = saveRerender;
$("#newSong").onclick = async () => {
  try { await api(`/api/clip/${current.id}/edit`, {music_new: true}); toast("Picking another song. Re-rendering..."); pollClips(); }
  catch (e) { toast(e.message); }
};
$("#approve").onclick = () => decide(true);
$("#reject").onclick = () => decide(false);
async function decide(ok) {
  try { await api(`/api/clip/${current.id}/approve`, {approved: ok}); }
  catch (e) { return toast(e.message); }
  toast(ok ? "Approved. Not uploaded: press Upload or Schedule when you want it on YouTube" : "Rejected - see the Rejected tab (Restore is possible until it is deleted)"); pollClips(); next(1);
}
$("#export").onclick = async () => { try { const r = await api(`/api/clip/${current.id}/export`, {}); toast("Exported: " + r.path); } catch (e) { toast(e.message); } };
$("#upload").onclick = async () => {
  try { await uploadCall(`/api/clip/${current.id}/upload`, {}); toast(`Queued for upload (${UI.privacy})`); } catch (e) { toast(e.message); }
};
$("#retryAi").onclick = async () => { await api(`/api/clip/${current.id}/retry_ai`, {}); toast("Asking Gemini again"); };
$("#del").onclick = async () => { if (await deleteClips([current])) { if (EMBED) parent.postMessage({edit: "deleted"}, location.origin); else closeModal(); } };
// Upload page: "Use this video" = back to the upload form with the edited video
function embedState(c) {
  const busy = c.state === "rendering", bad = c.state === "failed";
  $("#useVideo").disabled = busy || bad;
  Shared.label($("#useVideo"), busy ? "loop" : "apply", busy ? "Making your video…" : "Use this video");
}
const unsaved = () => Object.keys(pend).length > 0 || !!(window.TextEd && (TextEd.pending() || {}).changed) || !!current.text_needs_render
  || [["#tTitle", "show_title"], ["#tCaps", "show_captions"], ["#tHook", "show_hook"], ["#tMusic", "show_music"], ["#tSfx", "show_sfx"]].some(([s, k]) => $(s).checked !== !!current[k])
  || $("#mTitle").value.trim() !== (current.title || "") || $("#mHook").value !== (current.hook || "") || (!!current.look && $("#mLook").value !== current.look);
function embedLeave(use) {
  if (!current) return parent.postMessage({edit: "close"}, location.origin);
  if (unsaved() && !confirm("Are you sure? Your last changes are not in the video yet. Press Save + re-render first to keep them.")) return;
  parent.postMessage({edit: use ? "use" : "close", id: current.id}, location.origin);
}
$("#useVideo").onclick = () => embedLeave(true);
// ONE delete flow for one or many clips: "Are you sure?" with what is deleted and what is kept, then the server's real result
async function deleteClips(list, ask = true) {
  if (!list.length) return false;
  const names = list.slice(0, 6).map((c) => `• ${(c.title || c.id).slice(0, 60)}${c.score != null ? ` (${c.score}/10)` : ""}`).join("\n") + (list.length > 6 ? `\n• … and ${list.length - 6} more` : "");
  const up = list.filter((c) => c.youtube_id).length;
  if (ask && !confirm(`Are you sure? Permanently delete ${list.length} clip${list.length > 1 ? "s" : ""}?\n\n${names}\n\n` +
      `Deleted: the clip video, thumbnail, previews and its record. This cannot be undone.\n` +
      `Kept: your original stream recordings and source videos` + (up ? `, and the ${up} video${up > 1 ? "s" : ""} already on YouTube (delete those in YouTube Studio)` : "") + ".")) return false;
  let r;
  try { r = list.length === 1 ? await api(`/api/clip/${list[0].id}/delete`, {}).then((x) => ({deleted: [x], failed: []})) : await api("/api/clips/delete", {ids: list.map((c) => c.id)}); }
  catch (e) { toast("Not deleted: " + e.message); pollClips(); return false; }
  const nd = r.deleted.length, nf = r.failed.length;
  toast(nf ? `${nd} deleted, ${nf} NOT deleted: ${r.failed.map((x) => x.error).slice(0, 2).join(" · ")}` : `${nd} clip${nd > 1 ? "s" : ""} deleted`);
  pollClips();
  if (window.GSel) window.GSel.after(r);
  return nf === 0;
}
document.querySelectorAll(".copy").forEach((b) => b.onclick = () => { navigator.clipboard.writeText($("#" + b.dataset.copy).value); toast("Copied"); });
$("#close").onclick = closeModal;
$("#modal").onclick = (e) => { if (e.target.id === "modal" && !EMBED) closeModal(); };
function closeModal() { if (EMBED) return embedLeave(false); if (typeof camWs === "function") { $("#cam").open = false; camWs(false); } $("#modal").classList.add("hidden"); $("#player").pause(); camVidReset(); trvReset(); if (window.TextEd) TextEd.close(); current = null; pend = {}; }
function next(d) {
  if (!current || EMBED) return; const i = clips.findIndex((c) => c.id === current.id);
  const n = clips[i + d]; if (n) openClip(n.id); else closeModal();
}

document.addEventListener("keydown", (e) => {
  if (!current || ["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName)) return;
  if (!$("#schedPop").classList.contains("hidden")) { if (e.key === "Escape") closeSchedule(); return; }
  const v = $("#player");
  const k = e.key.toLowerCase();
  if (k === "escape") closeModal();
  else if (k === " ") { e.preventDefault(); v.paused ? v.play() : v.pause(); }
  else if (k === "a") { if (!EMBED) decide(true); }
  else if (k === "r") { if (!EMBED) decide(false); }
  else if (k === "s") $("#startHere").click();
  else if (k === "d") $("#endHere").click();
  else if (trimOpen() && k === "c") trSplitHere();
  else if (trimOpen() && k === "delete") trDelPart();
  else if (trimOpen() && (k === "," || k === ".")) { e.preventDefault(); trStep(k === "," ? -1 : 1); }
  else if (k === "e") $("#export").click();
  else if (k === "enter") saveRerender();
  else if (k === "arrowright") next(1);
  else if (k === "arrowleft") next(-1);
});

// ---------------------------------------------------------------- schedule public (timezone from config.toml)
let SCHED = {offset_minutes: 330, tz_name: "IST", slots: ["12:00 PM", "6:00 PM", "9:00 PM"], min_minutes_ahead: 5, days_ahead: 14};
const pad = (n) => String(n).padStart(2, "0");
const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"], MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const offMs = () => SCHED.offset_minutes * 60000;
const offStr = () => { const m = Math.abs(SCHED.offset_minutes); return (SCHED.offset_minutes < 0 ? "-" : "+") + pad(Math.floor(m / 60)) + ":" + pad(m % 60); };
function tzParts(date) {           // wall-clock time in your timezone (IST) for this moment
  const d = new Date(date.getTime() + offMs());
  return {y: d.getUTCFullYear(), mo: d.getUTCMonth(), d: d.getUTCDate(), wd: d.getUTCDay(), h: d.getUTCHours(), mi: d.getUTCMinutes(), s: d.getUTCSeconds()};
}
function fmtTime(iso) {
  const p = tzParts(new Date(iso)), h12 = p.h % 12 || 12;
  return `${DAYS[p.wd]} ${p.d} ${MONTHS[p.mo]}, ${h12}:${pad(p.mi)} ${p.h < 12 ? "AM" : "PM"} ${SCHED.tz_name}`;
}
function fillScheduleDropdowns() {
  const now = tzParts(new Date());
  let html = "";
  for (let i = 0; i < 60; i++) {
    const d = tzParts(new Date(Date.UTC(now.y, now.mo, now.d + i, 12) - offMs()));
    const label = (i === 0 ? "Today" : i === 1 ? "Tomorrow" : DAYS[d.wd]) + ` - ${d.d} ${MONTHS[d.mo]} ${d.y}`;
    html += `<option value="${d.y}-${pad(d.mo + 1)}-${pad(d.d)}">${label}</option>`;
  }
  $("#sDay").innerHTML = html;
  $("#sHour").innerHTML = Array.from({length: 12}, (_, i) => `<option value="${i + 1}">${i + 1}</option>`).join("");
  const sixty = Array.from({length: 60}, (_, i) => `<option value="${i}">${pad(i)}</option>`).join("");
  $("#sMin").innerHTML = sixty; $("#sSec").innerHTML = sixty;
}
function setDropdowns(dayIdx, h24, mi, sec) {
  $("#sDay").selectedIndex = dayIdx;
  $("#sHour").value = String(h24 % 12 || 12); $("#sAmPm").value = h24 < 12 ? "AM" : "PM";
  $("#sMin").value = String(mi); $("#sSec").value = String(sec);
}
function dropdownsToIso() {
  let h = +$("#sHour").value % 12; if ($("#sAmPm").value === "PM") h += 12;
  return `${$("#sDay").value}T${pad(h)}:${pad(+$("#sMin").value)}:${pad(+$("#sSec").value)}${offStr()}`;
}
let schedFor = null;   // clip id the popup is for
function openSchedule(c) {
  schedFor = c.id;
  fillScheduleDropdowns();
  $("#tzName").textContent = `(${SCHED.tz_name})`;
  $("#spTitle").textContent = c.title || "";
  if (c.publish_at && new Date(c.publish_at) > new Date()) {
    const p = tzParts(new Date(c.publish_at)), key = `${p.y}-${pad(p.mo + 1)}-${pad(p.d)}`;
    setDropdowns(Math.max(0, [...$("#sDay").options].findIndex((o) => o.value === key)), p.h, p.mi, p.s);
  } else {                                    // default: the next full hour
    const nh = tzParts(new Date(Date.now() + 3600 * 1000));
    setDropdowns(nh.d === tzParts(new Date()).d ? 0 : 1, nh.h, 0, 0);
  }
  $("#schedPop").classList.remove("hidden");
}
function closeSchedule() { $("#schedPop").classList.add("hidden"); schedFor = null; }
async function setSchedule(id, iso) {
  try {
    const r = await api(`/api/clip/${id}/schedule`, {publish_at: iso});
    toast(r.message); closeSchedule(); await pollClips();
    if (current && current.id === id) { current = await api("/api/clip/" + id); showSchedule(current); }
  } catch (e) { toast(e.message); }
}
function showSchedule(c) {
  const live = c.publish_at && new Date(c.publish_at) > new Date();
  $("#mSched").textContent = live ? "Change" : "Schedule";
  $("#mSched").style.display = UI.schedule === false && !live ? "none" : "";
  $("#mSchedCancel").style.display = live ? "" : "none";
  $("#schedInfo").textContent = c.publish_at
    ? (live ? `Goes PUBLIC ${fmtTime(c.publish_at)}` : `Went public ${fmtTime(c.publish_at)}`)
    : "Not scheduled - stays private";
}
$("#spSave").onclick = () => {
  const iso = dropdownsToIso();
  if (new Date(iso) < new Date(Date.now() + SCHED.min_minutes_ahead * 60000))
    return toast(`That time has passed - pick at least ${SCHED.min_minutes_ahead} minutes from now (${SCHED.tz_name})`);
  setSchedule(schedFor, iso);
};
$("#spClose").onclick = closeSchedule;
$("#schedPop").onclick = (e) => { if (e.target.id === "schedPop") closeSchedule(); };
$("#mSched").onclick = () => openSchedule(current);
$("#mSchedCancel").onclick = () => setSchedule(current.id, null);
document.querySelectorAll("[data-q]").forEach((b) => b.onclick = () => {
  const [day, hh, mm] = b.dataset.q.split(":").map(Number);
  const now = tzParts(new Date());
  if (day === 0 && now.h * 60 + now.mi >= hh * 60 + mm - SCHED.min_minutes_ahead) return toast("That time already passed today - pick another");
  setDropdowns(day, hh, mm, 0);
});
// tile buttons (they must not open the editor)
async function tileAct(ev, id, what) {
  ev.stopPropagation();
  const c = clips.find((x) => x.id === id); if (!c) return;
  if (what === "upload") {
    try { await uploadCall(`/api/clip/${id}/upload`, {}); toast(`Uploading as ${UI.privacy}`); pollClips(); } catch (e) { toast(e.message); }
  } else if (what === "approve") {
    try { await api(`/api/clip/${id}/approve`, {approved: true}); toast("Approved. Not uploaded: press Upload when you want it on YouTube"); pollClips(); } catch (e) { toast(e.message); }
  }
  else if (what === "restore") {
    try { await api(`/api/clip/${id}/restore`, {}); toast("Restored - it will not be deleted"); pollClips(); } catch (e) { toast(e.message); }
  }
  else if (what === "delnow") deleteClips([c], false);          // Rejected tab: no question (you asked for that)
  else if (what === "schedule") openSchedule(c);
  else if (what === "cancel") setSchedule(id, null);
}
// auto-fill
$("#autofillBtn").onclick = () => {
  $("#fillSlots").value = SCHED.slots.join(", "); $("#fillResult").textContent = "";
  document.querySelectorAll(".tzn").forEach((e) => e.textContent = SCHED.tz_name);
  $("#fillPop").classList.remove("hidden"); $("#more").open = false;
};
$("#fillClose").onclick = () => $("#fillPop").classList.add("hidden");
$("#fillGo").onclick = async () => {
  const slots = $("#fillSlots").value.split(",").map((x) => x.trim()).filter(Boolean);
  $("#fillResult").textContent = "Working...";
  try {
    const r = await api("/api/schedule/autofill", {slots});
    $("#fillResult").innerHTML = esc(r.message) + "<br>" + (r.done || []).map((d) => `${IC("timing")} ${esc(d.when)} - ${esc(d.title)}`).join("<br>")
      + ((r.errors || []).length ? "<br><span style='color:#E5534B'>" + r.errors.map(esc).join("<br>") + "</span>" : "");
    pollClips();
  } catch (e) { $("#fillResult").textContent = e.message; }
};

// ---------------------------------------------------------------- top buttons
$("#clipNow").onclick = async () => { try { await api("/api/clip-now", {}); toast("Clipping! Ready in about a minute"); } catch (e) { toast(e.message); } };
$("#markBtn").onclick = async () => {
  const which = $("#markBtn").textContent.includes("start") ? "start" : "end";
  try { await api("/api/mark/" + which, {}); toast(which === "start" ? "Start marked - press Mark end when done (max 85 s)" : "Saving that part"); pollStatus(); } catch (e) { toast(e.message); }
};
$("#offGo").onclick = async () => {
  const src = $("#offSrc").value.trim(); if (!src) return toast("Paste a file path or a link first");
  try { const r = await api("/api/offline", {source: src}); toast(r.live ? "That stream is LIVE - the clipper is now watching it" : "Working on it - clips will appear below"); } catch (e) { toast(e.message); }
};
document.querySelectorAll("input[name=f]").forEach((r) => r.onchange = pollClips);
$("#showLow").onchange = pollClips;
$("#search").oninput = () => { clearTimeout($("#search")._t); $("#search")._t = setTimeout(() => { pollClips(); searchList(); }, 150); };
// search dropdown (pattern from 21st Searchbar / Autocomplete): up to 6 matching clips, arrows + Enter open one, Esc closes
let sIdx = -1;
function searchHits() {
  const q = $("#search").value.trim().toLowerCase();
  if (!q) return [];
  return clips.filter((c) => (c.title || "").toLowerCase().includes(q) || (c.mood || "").toLowerCase().includes(q)
    || (c.hashtags || []).join(" ").toLowerCase().includes(q)).sort((a, b) => (b.score ?? -1) - (a.score ?? -1)).slice(0, 6);
}
function searchClose() { $("#searchList").classList.add("hidden"); $("#search").setAttribute("aria-expanded", "false"); $("#search").removeAttribute("aria-activedescendant"); sIdx = -1; }
function searchList() {
  const q = $("#search").value.trim(), hits = searchHits(), ul = $("#searchList");
  if (!q || document.activeElement !== $("#search")) return searchClose();
  const mark = (t) => { const i = t.toLowerCase().indexOf(q.toLowerCase()); return i < 0 ? esc(t) : esc(t.slice(0, i)) + "<mark>" + esc(t.slice(i, i + q.length)) + "</mark>" + esc(t.slice(i + q.length)); };
  ul.innerHTML = hits.length ? hits.map((c, i) => `<li role="option" id="sopt${i}" data-id="${c.id}" aria-selected="false">
      <span class="sth" ${c.has_video ? `style="background-image:url(/media/${c.id}/thumb.jpg?${c.rendered_at || ""})"` : ""}></span>
      <span class="stt"><span class="stn">${mark(c.title || "(no title yet)")}</span><small>${c.score != null ? c.score + "/10 · " : ""}${esc(tileStatus(c)[0])}</small></span></li>`).join("")
    : `<li class="snone" role="option" aria-disabled="true">No clip matches "${esc(q)}"</li>`;
  sIdx = -1; ul.classList.remove("hidden"); $("#search").setAttribute("aria-expanded", "true");
}
function searchMove(d) {
  const opts = [...$("#searchList").querySelectorAll("li[data-id]")]; if (!opts.length) return;
  sIdx = (sIdx + d + opts.length) % opts.length;
  opts.forEach((o, i) => o.setAttribute("aria-selected", i === sIdx ? "true" : "false"));
  $("#search").setAttribute("aria-activedescendant", opts[sIdx].id); opts[sIdx].scrollIntoView({block: "nearest"});
}
$("#search").onkeydown = (e) => {
  const open = !$("#searchList").classList.contains("hidden");
  if (e.key === "ArrowDown") { e.preventDefault(); if (!open) searchList(); searchMove(1); }
  else if (e.key === "ArrowUp" && open) { e.preventDefault(); searchMove(-1); }
  else if (e.key === "Enter" && open && sIdx >= 0) { e.preventDefault(); const id = $("#searchList").querySelectorAll("li[data-id]")[sIdx].dataset.id; searchClose(); openClip(id); }
  else if (e.key === "Escape" && open) { e.preventDefault(); e.stopPropagation(); searchClose(); }
};
$("#search").onfocus = searchList;
$("#search").onblur = () => setTimeout(searchClose, 150);   // after a click on an option
$("#searchList").onmousedown = (e) => { const li = e.target.closest("li[data-id]"); if (li) { e.preventDefault(); searchClose(); openClip(li.dataset.id); } };
const setSize = (big) => { document.body.classList.toggle("bigcards", big); localStorage.setItem("bigcards", big ? "1" : ""); $("#gridSize").innerHTML = IC(big ? "grid" : "big"); };
$("#gridSize").onclick = () => setSize(!document.body.classList.contains("bigcards"));
setSize(!!localStorage.getItem("bigcards"));

(async () => {
  looks = await api("/api/looks").catch(() => []);
  SCHED = await api("/api/schedule/config").catch(() => SCHED);
  pollStatus(); pollClips(); pollQueue();
  setInterval(pollStatus, 1000); setInterval(pollClips, 2500); setInterval(pollQueue, 2000);
})();

// link: /?clip=<id> opens that clip, &cam also opens its Camera
(() => {
  const q = new URLSearchParams(location.search), id = q.get("clip");
  if (!id) return;
  const tab = q.has("cam") || q.has("face") ? "cam" : q.has("text") ? "text" : q.has("edit") ? "trim" : null;
  setTimeout(() => openClip(id).then(() => { if (tab) showEdit(true, tab); }).catch((e) => { toast(e.message); if (EMBED) parent.postMessage({edit: "close"}, location.origin); }), 600);
})();


// ---- Edit button in the clip popup: Trim / Text / Camera, shown only when you want them
function editShowTab(t) {
  if (t === "face") t = "cam";          // the Facecam tab lives in Camera / crop now
  editTab = t;
  document.querySelectorAll(".edtabs button").forEach((b) => b.classList.toggle("on", b.dataset.t === t));
  $("#edTrim").style.display = t === "trim" ? "" : "none";
  $("#edText").style.display = t === "text" ? "" : "none";
  $("#edCam").style.display = t === "cam" ? "" : "none";
  $("#txt").open = t === "text" && $("#txt").style.display !== "none";   // text editor on the video only in the Text tab
  $("#cam").open = t === "cam";
  $("#edFace").style.display = t === "face" ? "" : "none";
  if (t === "cam" || t === "face") { fcFill(); loadStill(); }
  if (t === "trim") { trimDraw(); trStrip(); trWave(); trvEnsure(true); }
  else $("#trVid").pause();
  if (t !== "cam") $("#camVid").pause();
  $("#edTextNone").style.display = $("#txt").style.display === "none" ? "" : "none";
}
function showEdit(on, tab) {
  $("#editBox").style.display = on ? "" : "none";
  $("#editBtn").classList.toggle("on", on);
  Shared.label($("#editBtn"), "layers", on ? "Editing (click to close)" : "Edit");
  if (on) editShowTab(tab || editTab);
  else { $("#txt").open = false; $("#cam").open = false; $("#trVid").pause(); }
}
document.querySelectorAll(".edtabs button").forEach((b) => { b.onclick = () => editShowTab(b.dataset.t); });
$("#editBtn").onclick = () => showEdit($("#editBox").style.display === "none");
$("#editDone").onclick = () => showEdit(false);


// ---- the original picture (16:9) with boxes you drag: Camera (what the Short shows) + Facecam (where the webcam is)
async function loadStill() {
  if (!current) return;
  const id = current.id;
  if (stillFor === id) { camBoxDraw(); fcDraw(); return; }
  stillFor = id; still = null;
  ["#camPic", "#fcPic"].forEach((s) => $(s).removeAttribute("src"));
  ["#camBox", "#fcBox"].forEach((s) => $(s).style.display = "none");
  ["#camPicMsg", "#fcPicMsg"].forEach((s) => { $(s).style.display = ""; $(s).textContent = "Loading the picture…"; });
  try {
    const r = await api(`/api/clip/${id}/source-still`);
    if (!current || current.id !== id) return;
    still = r; still.abs = renderedStart() + r.t;      // its moment in the recording
    $("#camPic").src = r.img; $("#fcPic").src = r.img;
    camVidLoad();
    ["#camPicMsg", "#fcPicMsg"].forEach((s) => $(s).style.display = "none");
    camBoxDraw(); fcDraw();
    if (typeof camUi === "function") { camUi(); camPlanSoon(); camMainDraw(); }
  } catch (e) {
    if (current && current.id === id) ["#camPicMsg", "#fcPicMsg"].forEach((s) => $(s).textContent = e.message);
  }
}
const clamp01 = (v, lo = 0, hi = 1) => Math.max(lo, Math.min(hi, v));
function place(el, r) {           // r = {x, y, w, h} in 0..1 of the picture
  Object.assign(el.style, {display: "", left: r.x * 100 + "%", top: r.y * 100 + "%", width: r.w * 100 + "%", height: r.h * 100 + "%"});
}
// Camera box: same maths as the renderer (smartcrop.manual_box)
// facecam split on (Facecam tab): the box frames only the gameplay part, which is wider than 9:16
function fcSplit() {               // (only vertical Shorts get the split - same rule as the renderer)
  const p = fcState().pos;
  return (p === "top" || p === "bottom") && still && still.split && camOutAspect() < 1 ? still.split[p] : 0;
}
function camAspect() { return camOutAspect() / (1 - fcSplit()); }
// the manual frame (0..1 of the picture) - same maths as smartcrop.manual_box / box_size / key_at
function camBoxAt(mx, my, z) {
  const {vw, vh, keep} = still, aspect = camAspect();
  let ch = Math.min(vh, vh * keep / z), cw = ch * aspect;
  if (cw > vw) { cw = vw; ch = cw / aspect; }
  const w = cw / vw, h = ch / vh;
  return {x: clamp01(mx - w / 2, 0, 1 - w), y: clamp01(my - h / 2, 0, 1 - h), w, h};
}
function camRect(t) {
  if (camE.keys.length && camE.lock && camManual() && !fcSplit()) {
    const k = camKeyAt(t ?? camNow());
    return camBoxAt(k.mx, k.my, Math.max(camZoomFloor(), k.zoom));
  }
  if (!camE.lock && camE.bw && camManual() && !fcSplit()) {
    const w = camE.bw, h = camE.bh;
    return {x: clamp01(camM.mx - w / 2, 0, 1 - w), y: clamp01(camM.my - h / 2, 0, 1 - h), w, h};
  }
  return camBoxAt(camM.mx, camM.my, +$("#camZ").value);
}
function camBoxDraw() {
  if (!still || !current) return;
  const split = fcSplit();
  $("#camWrap").style.display = "";
  $("#camDragHint").textContent = (split ? "Facecam split is on: the box is the GAMEPLAY part of the Short (your face is the other part). " : "") +
    "Drag the box to move it, drag its sides or corners to make it bigger / smaller. The Short on the right changes at once. (The camera then stays still there.)";
  const b = $("#camBox"), manual = camManual();
  camModeSync();
  if (split) { place($("#camFace"), fcRect()); } else $("#camFace").style.display = "none";
  ["#camX", "#camY", "#camS", "#camPrio"].forEach((q) => { const el = $(q).closest(".camsl") || $(q);
    el.style.display = manual && !(camE.smart && (q === "#camS" || q === "#camPrio")) ? "none" : ""; });
  place(b, camRect());
  b.classList.toggle("auto", !manual);
  b.classList.toggle("gp", manual && !!split);
  if (split && manual) $("#camDragHint").textContent = "Two frames: GOLD = the gameplay part of the Short, BLUE = your webcam (the face part). Drag a frame to move it, drag its sides or corners to change its size. The Short on the right changes at once.";
  camLiveDraw();
  b.querySelector("span").textContent = manual ? (split ? "Gameplay" : "Short (manual)") : split ? "Auto: gameplay framed next to your webcam - drag to place it yourself"
    : "Auto camera moves by itself - drag to place it yourself";
}
// generic drag: move (and resize with the corner handle) a box inside its picture
function dragBox(area, box, get, set, done) {
  box.addEventListener("pointerdown", (e) => {
    if (!still) return;
    e.preventDefault();
    const R = area.getBoundingClientRect(), r0 = get(), x0 = e.clientX, y0 = e.clientY;
    const resize = e.target.classList.contains("hdl");
    box.setPointerCapture(e.pointerId);
    const move = (ev) => {
      const dx = (ev.clientX - x0) / R.width, dy = (ev.clientY - y0) / R.height;
      if (resize) set({x: r0.x, y: r0.y, w: clamp01(r0.w + dx, 0.03, 1 - r0.x), h: clamp01(r0.h + dy, 0.03, 1 - r0.y)});
      else set({x: clamp01(r0.x + dx, 0, 1 - r0.w), y: clamp01(r0.y + dy, 0, 1 - r0.h), w: r0.w, h: r0.h});
    };
    const up = () => { box.removeEventListener("pointermove", move); box.removeEventListener("pointerup", up); done && done(); };
    box.addEventListener("pointermove", move); box.addEventListener("pointerup", up);
  });
}
// Camera box: drag inside = move, drag a side / corner handle = size (always the Short's shape, never outside the picture)
$("#camBox").addEventListener("pointerdown", (e) => {
  if (!still) return;
  e.preventDefault(); e.stopPropagation();
  const box = $("#camBox"), R = $("#camDrag").getBoundingClientRect(), {vw, vh, keep} = still;
  const d = e.target.dataset.d || "";
  if (!camManual()) camTakeOver();                    // you took over the camera (from where Auto has it now)
  const aspect = camAspect(), r0 = camRect();
  const X = r0.x * vw, Y = r0.y * vh, CW = r0.w * vw, CH = r0.h * vh;
  const chMin = vh * keep / 3.0, chMax = Math.min(vh, vw / aspect);
  const p0x = (e.clientX - R.left) / R.width * vw, p0y = (e.clientY - R.top) / R.height * vh;
  const free = !camE.lock && !fcSplit();
  box.setPointerCapture(e.pointerId);
  const move = (ev) => {
    const px = (ev.clientX - R.left) / R.width * vw, py = (ev.clientY - R.top) / R.height * vh;
    if (free) {                                        // ratio unlocked: every side on its own
      let x0 = X, y0 = Y, x1 = X + CW, y1 = Y + CH;
      const dx = px - p0x, dy = py - p0y, MIN = 16;
      if (!d) { x0 += dx; x1 += dx; y0 += dy; y1 += dy;
        const sx = x0 < 0 ? -x0 : x1 > vw ? vw - x1 : 0; x0 += sx; x1 += sx;
        const sy = y0 < 0 ? -y0 : y1 > vh ? vh - y1 : 0; y0 += sy; y1 += sy; }
      else {
        if (d.includes("e")) x1 = Math.max(x0 + MIN, Math.min(vw, X + CW + dx));
        if (d.includes("w")) x0 = Math.min(x1 - MIN, Math.max(0, X + dx));
        if (d.includes("s")) y1 = Math.max(y0 + MIN, Math.min(vh, Y + CH + dy));
        if (d.includes("n")) y0 = Math.min(y1 - MIN, Math.max(0, Y + dy));
      }
      camE.bw = +((x1 - x0) / vw).toFixed(4); camE.bh = +((y1 - y0) / vh).toFixed(4);
      camM.mx = +(((x0 + x1) / 2) / vw).toFixed(4); camM.my = +(((y0 + y1) / 2) / vh).toFixed(4);
      camLabels();
      return;
    }
    let nx, ny, ch, z = null;
    if (!d) {                                          // move
      ch = CH; nx = X + px - p0x; ny = Y + py - p0y;
    } else {                                           // resize from the opposite side / corner
      const sx = d.includes("e") ? 1 : d.includes("w") ? -1 : 0, sy = d.includes("s") ? 1 : d.includes("n") ? -1 : 0;
      const ax = sx > 0 ? X : sx < 0 ? X + CW : X + CW / 2, ay = sy > 0 ? Y : sy < 0 ? Y + CH : Y + CH / 2;
      const c = [];
      if (sy) c.push(sy * (py - ay));
      if (sx) c.push(sx * (px - ax) / aspect);
      ch = Math.max(chMin, Math.min(chMax, Math.max(...c)));
      const cw = ch * aspect;
      nx = sx > 0 ? ax : sx < 0 ? ax - cw : ax - cw / 2;
      ny = sy > 0 ? ay : sy < 0 ? ay - ch : ay - ch / 2;
      z = Math.max(0.6, Math.min(3, keep * vh / ch));
    }
    const cw = ch * aspect;
    nx = Math.max(0, Math.min(vw - cw, nx)); ny = Math.max(0, Math.min(vh - ch, ny));
    camApply({mx: +((nx + cw / 2) / vw).toFixed(4), my: +((ny + ch / 2) / vh).toFixed(4), zoom: z});
  };
  const up = () => { box.removeEventListener("pointermove", move); box.removeEventListener("pointerup", up); camChanged(); };
  box.addEventListener("pointermove", move); box.addEventListener("pointerup", up);
});
// the Short, live: the picture inside the box, drawn in the browser (no waiting for the server)
function camLiveDraw() {
  if (!still) return;
  camDrawOut($("#camLive"), camNow());              // camedit.js: exactly what the export shows at this moment
  camMainDraw();
  const manual = camManual();
  $("#camLiveTag").textContent = manual ? `Short · live · ${(+$("#camZ").value).toFixed(2)}x` : "Auto: the camera follows the action";
  $("#camLive").classList.toggle("auto", !manual);
}

// ---- Facecam: face on top / bottom (or no split), and where the webcam is in the picture
const FC_BOX = {x: 0.72, y: 0.62, w: 0.26, h: 0.33};      // a webcam in the bottom-right corner
function fcState() {
  if (pend.facecam) return pend.facecam;
  const e = current && (current.edits || {}).facecam;
  if (e) return e;
  if (current && current.facecam_obs) return {pos: "obs"};
  return (current && current.facecam_default) || {pos: "off"};
}
function fcFill() {
  if (!current || fcFor === current.id) return;
  fcFor = current.id;
  const st = fcState();
  $("#fcPos").innerHTML = (current.facecam_obs ? '<option value="obs">As set in OBS (Settings)</option>' : "") +
    '<option value="off">No facecam split (gameplay only)</option><option value="top">Face on top, gameplay below</option><option value="bottom">Gameplay on top, face below</option>';
  $("#fcPos").value = st.pos;
  $("#fcBox").dataset.r = JSON.stringify(st.w ? {x: st.x, y: st.y, w: st.w, h: st.h} : FC_BOX);
  $("#fcDefault").checked = false;
  fcNote(); fcDraw();
}
function fcRect() { return JSON.parse($("#fcBox").dataset.r || JSON.stringify(FC_BOX)); }
function fcDraw() {
  if (!still) return;
  const on = ["top", "bottom"].includes($("#fcPos").value);
  $("#fcDrag").classList.toggle("off", !on);
  place($("#fcBox"), fcRect());
  $("#fcBox").style.display = on ? "" : "none";
}
function fcNote() {
  const p = $("#fcPos").value;
  $("#fcNote").textContent = (pend.facecam ? "Not saved yet - press Save + re-render. " : "") +
    (p === "off" ? "" : p === "obs" ? "Using the facecam box from OBS." : "The Short: " + (p === "top" ? "your face on top, gameplay below." : "gameplay on top, your face below."));
}
function fcChanged() {
  const p = $("#fcPos").value;
  if (p === "obs") { delete pend.facecam; delete pend.facecam_default; }
  else {
    pend.facecam = p === "off" ? {pos: "off"} : {pos: p, ...fcRect()};
    if ($("#fcDefault").checked) pend.facecam_default = true; else delete pend.facecam_default;
  }
  fcNote(); fcDraw(); camBoxDraw();
  if (current) { const v = camVals(); if (camSame(v, current.crop || CAM_DEF)) delete pend.crop; else pend.crop = v; }
}
$("#fcPos").addEventListener("change", fcChanged);
$("#fcDefault").addEventListener("change", fcChanged);
dragBox($("#fcDrag"), $("#fcBox"), fcRect, (r) => {
  const q = (v) => +v.toFixed(4);
  $("#fcBox").dataset.r = JSON.stringify({x: q(r.x), y: q(r.y), w: q(r.w), h: q(r.h)});
  fcDraw();
}, fcChanged);


$("#camFace").addEventListener("pointerdown", (e) => {
  if (!still) return;
  e.preventDefault(); e.stopPropagation();
  fcFill();
  const box = $("#camFace"), R = $("#camDrag").getBoundingClientRect(), r0 = fcRect(), d = e.target.dataset.d || "";
  const x0 = e.clientX, y0 = e.clientY, MIN = 0.03, q = (v) => +v.toFixed(4);
  box.setPointerCapture(e.pointerId);
  const move = (ev) => {
    const dx = (ev.clientX - x0) / R.width, dy = (ev.clientY - y0) / R.height;
    let {x, y, w, h} = r0;
    if (!d) { x = clamp01(x + dx, 0, 1 - w); y = clamp01(y + dy, 0, 1 - h); }
    else {
      if (d.includes("e")) w = clamp01(r0.w + dx, MIN, 1 - r0.x);
      if (d.includes("s")) h = clamp01(r0.h + dy, MIN, 1 - r0.y);
      if (d.includes("w")) { x = clamp01(r0.x + dx, 0, r0.x + r0.w - MIN); w = r0.x + r0.w - x; }
      if (d.includes("n")) { y = clamp01(r0.y + dy, 0, r0.y + r0.h - MIN); h = r0.y + r0.h - y; }
    }
    $("#fcBox").dataset.r = JSON.stringify({x: q(x), y: q(y), w: q(w), h: q(h)});
    place(box, fcRect()); fcDraw(); camLiveDraw();
  };
  const up = () => { box.removeEventListener("pointermove", move); box.removeEventListener("pointerup", up); fcChanged(); };
  box.addEventListener("pointermove", move); box.addEventListener("pointerup", up);
});


const trimOpen = () => current && editTab === "trim" && $("#editBox").style.display !== "none";
// ---- Trim: a timeline with a start + end handle (same pending start / end as before: Save + re-render uses them)
//      + zoom, frame steps, split / delete parts (edits.splits + edits.cuts), waveform, preview speed, fades (edits.fade)
const TR_PAD = 30, TR_MIN = 3;          // seconds shown around the AI's moment; shortest clip (the server's rule)
const renderedEnd = () => current.edits.end ?? current.window.end;
const trFps = () => current.raw_fps || 30;
const trSnap = (t) => { const f = trFps(); return +(Math.round(t * f) / f).toFixed(3); };   // on the footage's frames
function trFrame(t, d) {        // the next (d = 1) / previous (d = -1) frame of the footage
  const f = trFps(); let n = t * f;
  if (Math.abs(n - Math.round(n)) < 0.05) n = Math.round(n);          // already on a frame (times are kept to 1 ms)
  return +((d > 0 ? Math.floor(n) + d : Math.ceil(n) + d) / f).toFixed(3);
}
const trSame = (x, y) => JSON.stringify(x) === JSON.stringify(y);
function trInit() {
  const W = current.window, hi = current.raw_duration || W.end + TR_PAD;
  if (!current.raw_ok) trSpan = {a: renderedStart(), b: renderedEnd()};          // footage gone: only what was rendered
  else trSpan = {a: 0, b: hi};                                                     // the entire video ("Fit video")
  trView = trClipView(); trCur = null; trPick = null;
}
function trClipView() {         // the clip with 30 s around it ("Fit clip", and how the timeline opens)
  if (!current.raw_ok) return {...trSpan};
  const W = current.window;
  return {a: Math.max(trSpan.a, Math.min(W.start, curStart()) - TR_PAD), b: Math.min(trSpan.b, Math.max(W.end, curEnd()) + TR_PAD)};
}
const trX = (t) => (t - trView.a) / (trView.b - trView.a) * 100;
function trFmt(t) {             // seconds in the recording -> 01:23.45 (1:02:03.45 past an hour)
  t = Math.max(0, t);
  const h = Math.floor(t / 3600), m = Math.floor(t % 3600 / 60), s = (t % 60).toFixed(2).padStart(5, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${String(m).padStart(2, "0")}:${s}`;
}
function trParse(txt) {         // "1:02:03.4", "01:23.4" or "83.4" -> seconds in the recording (null = not a time)
  const p = String(txt).trim().split(":");
  if (p.length > 3 || !p.every((x, i) => (i === p.length - 1 ? /^\d+(\.\d+)?$/ : /^\d+$/).test(x))) return null;
  return p.reduce((acc, x) => acc * 60 + parseFloat(x), 0);
}
// ---- parts: split points cut the selected range into parts; a deleted part = a cut (recording seconds)
const curSplits = () => pend.splits ?? current.edits.splits ?? [];
const curCuts = () => pend.cuts ?? current.edits.cuts ?? [];
const curFade = () => pend.fade ?? current.edits.fade ?? {vin: 0, vout: 0, ain: 0, aout: 0};
function trSegs() {
  const s = curStart(), e = curEnd(), cuts = curCuts();
  const pts = [s, ...[...curSplits()].filter((t) => t > s + 0.01 && t < e - 0.01).sort((x, y) => x - y), e];
  const out = [];
  for (let i = 0; i < pts.length - 1; i++) {
    const a = pts[i], b = pts[i + 1], m = (a + b) / 2;
    out.push({a, b, del: cuts.some(([x, y]) => m > x && m < y)});
  }
  return out;
}
function trStore(splits, segs) {   // pending split points + deleted parts (nothing pending when it is the saved state)
  const cuts = [];
  for (const g of segs) if (g.del) {
    const l = cuts[cuts.length - 1];
    if (l && Math.abs(l[1] - g.a) < 0.001) l[1] = g.b; else cuts.push([g.a, g.b]);
  }
  splits = [...new Set(splits)].sort((x, y) => x - y);
  if (trSame(splits, current.edits.splits || [])) delete pend.splits; else pend.splits = splits;
  if (trSame(cuts, current.edits.cuts || [])) delete pend.cuts; else pend.cuts = cuts;
}
const trKept = (segs) => segs.reduce((n, g) => n + (g.del ? 0 : g.b - g.a), 0);
function trSet(k, t) {          // one end, kept inside the video and at least TR_MIN from the other end
  if (!current) return;
  if (!trSpan) trInit();
  if (!current.raw_ok) { toast("The original footage of this clip is gone (kept 7 days), so the trim can't change."); trimDraw(); return; }
  const segs0 = trSegs();
  t = trSnap(t);
  if (k === "start") t = Math.max(trSpan.a, Math.min(curEnd() - TR_MIN, t));
  else t = Math.min(trSpan.b, Math.max(curStart() + TR_MIN, t));
  t = +t.toFixed(3);
  const saved = k === "start" ? renderedStart() : renderedEnd(), was = pend[k];
  if (Math.abs(t - saved) < 0.0005) delete pend[k]; else pend[k] = t;
  if (curCuts().length) {         // deleted parts stay deleted; a part the new start / end cuts off is gone
    const segs = trSegs().map((g) => ({...g, del: segs0.some((o) => o.del && (g.a + g.b) / 2 > o.a && (g.a + g.b) / 2 < o.b)}));
    if (trKept(segs) < TR_MIN) {    // too short with the deleted parts: keep the old end
      if (was == null) delete pend[k]; else pend[k] = was;
      trimDraw(); return;
    }
    trStore(curSplits(), segs);
  }
  if (t < trView.a || t > trView.b) trPanTo(t - (trView.b - trView.a) / 2);
  renderWords();
  trvEdge(k);                     // the preview shows the new start / end frame at once
}
// ---- what is in the rendered video (the saved deleted parts are already out of it)
function savedCuts() {
  const rs = renderedStart(), re = renderedEnd();
  return (current.edits.cuts || []).map(([a, b]) => [Math.max(a, rs), Math.min(b, re)]).filter(([a, b]) => b - a >= 0.03).sort((x, y) => x[0] - y[0]);
}
function vid2rec(v) { let t = renderedStart(), r = v; for (const [a, b] of savedCuts()) { if (t + r <= a) break; r -= a - t; t = b; } return t + r; }
function rec2vid(x) { let v = x - renderedStart(); for (const [a, b] of savedCuts()) { if (x >= b) v -= b - a; else if (x > a) v -= x - a; } return v; }
const inVideo = (x) => x >= renderedStart() - 0.01 && x <= renderedEnd() + 0.01 && !savedCuts().some(([a, b]) => x > a + 0.01 && x < b - 0.01);
const trPhTime = () => trCur ?? vid2rec($("#player").currentTime || 0);
function trimDraw() {
  if (!current || !$("#tl")) return;
  if (!trSpan) trInit();
  const s = curStart(), e = curEnd(), cl = (x) => Math.max(0, Math.min(100, x)), xs = trX(s), xe = trX(e);
  $("#tlStart").style.left = xs + "%"; $("#tlEnd").style.left = xe + "%";
  $("#tlStart").style.display = xs < -0.5 || xs > 100.5 ? "none" : "";
  $("#tlEnd").style.display = xe < -0.5 || xe > 100.5 ? "none" : "";
  Object.assign($("#tlSel").style, {left: cl(xs) + "%", width: (cl(xe) - cl(xs)) + "%"});
  $("#tlShadeL").style.width = cl(xs) + "%";
  Object.assign($("#tlShadeR").style, {left: cl(xe) + "%", width: (100 - cl(xe)) + "%"});
  if (document.activeElement !== $("#trStart")) $("#trStart").value = trFmt(s);
  if (document.activeElement !== $("#trEnd")) $("#trEnd").value = trFmt(e);
  const segs = trSegs(), kept = trKept(segs), ndel = segs.filter((g) => g.del).length;
  $("#trDur").textContent = kept.toFixed(2) + " seconds" + (ndel ? ` (${ndel} part${ndel > 1 ? "s" : ""} deleted)` : "");
  // parts: deleted = striped, split points = white lines, the selected part = yellow outline
  const pick = trPickSeg(segs);
  let h = "";
  segs.forEach((g) => {
    const a = cl(trX(g.a)), b = cl(trX(g.b));
    if (b <= a) return;
    if (g.del) h += `<div class="tlcut" style="left:${a}%;width:${b - a}%"></div>`;
    if (segs.length > 1 && g === pick) h += `<div class="tlpick" style="left:${a}%;width:${b - a}%"></div>`;
  });
  segs.slice(1).forEach((g) => { const x = trX(g.a); if (x >= 0 && x <= 100) h += `<div class="tlsplit" style="left:${x}%"></div>`; });
  $("#tlSegs").innerHTML = h;
  Shared.label($("#trDel"), pick && pick.del ? "reset" : "delete", pick && pick.del ? "Restore part" : "Delete part");
  $("#trDel").disabled = segs.length < 2 || !current.raw_ok;
  $("#tlA").textContent = trFmt(trView.a); $("#tlB").textContent = trFmt(trView.b);
  const span = trSpan.b - trSpan.a, w = trView.b - trView.a;
  $("#tlPan").style.display = w < span - 0.01 ? "" : "none";
  if (w < span - 0.01) $("#tlPan").value = Math.round((trView.a - trSpan.a) / (span - w) * 1000);
  const f = curFade();
  [["#fdVin", "vin"], ["#fdVout", "vout"], ["#fdAin", "ain"], ["#fdAout", "aout"]].forEach(([q, k]) => { if (document.activeElement !== $(q)) $(q).value = f[k] || 0; });
  const fl = [f.vin && `video in ${f.vin}s`, f.vout && `video out ${f.vout}s`, f.ain && `sound in ${f.ain}s`, f.aout && `sound out ${f.aout}s`].filter(Boolean);
  $("#fadeInfo").textContent = fl.length ? "· " + fl.join(" · ") : "· off";
  const changed = ["start", "end", "splits", "cuts", "fade"].some((k) => pend[k] != null);
  const outside = s < renderedStart() - 0.05 || e > renderedEnd() + 0.05;
  $("#tlNote").textContent = current.raw_ok ? (w < span - 0.01 ? `zoom: ${w < 60 ? w.toFixed(1) + " s" : trFmt(w)} shown` : "entire video")
    : "original footage gone: trim can't change";
  $("#trimInfo").textContent = !changed ? "" : "Not saved yet - press Save + re-render." +
    (outside ? " The added part shows in the video after the re-render." : "") +
    (pend.cuts ? " Preview skips the deleted parts." : "");
  ["#startHere", "#endHere", "#trReset", "#trStart", "#trEnd", "#trSplit", "#phPrev", "#phNext", "#fdVin", "#fdVout", "#fdAin", "#fdAout"]
    .forEach((q) => $(q).disabled = !current.raw_ok);
  document.querySelectorAll("[data-fr]").forEach((b) => b.disabled = !current.raw_ok);
  trPh(); trWaveDraw(); trvUi(); trvEnsure();
}
function trPickSeg(segs) {      // the selected part: the one you clicked (or where the playhead is)
  segs = segs || trSegs();
  const t = trPick ?? trPhTime();
  return segs.find((g) => t >= g.a && t < g.b) || segs[segs.length - 1];
}
function trPh() {               // playhead (white line) + its time
  if (!current || !trSpan) return;
  const t = trPhTime(), x = trX(t);
  $("#tlPh").style.left = Math.max(0, Math.min(100, x)) + "%";
  $("#tlPh").style.display = x < 0 || x > 100 ? "none" : "";
  $("#phTime").textContent = trFmt(t);
  const cut = curCuts().some(([a, b]) => t > a && t < b);
  $("#phNote").textContent = !inVideo(t) ? "· not in the video yet (Save + re-render shows it)" : cut ? "· deleted part" : "";
}
let trStripFor = "", trStripT = 0;
function trStrip() {
  if (!current || !trSpan) return;
  clearTimeout(trStripT);
  trStripT = setTimeout(() => {
    const n = Math.max(6, Math.min(20, Math.round($("#tl").clientWidth / 60) || 12));
    const url = `/api/clip/${current.id}/trim-strip?a=${trView.a.toFixed(1)}&b=${trView.b.toFixed(1)}&n=${n}`;
    if (trStripFor === url) return;
    trStripFor = url;
    const img = new Image();                      // swap only when loaded: no empty flash while zooming
    img.onload = () => { if (trStripFor === url) $("#tlStrip").style.backgroundImage = `url("${url}")`; };
    img.src = url;
  }, 150);
}
function trSeek(t) {            // the playhead to t; the player shows it when that moment is in the video
  trCur = t;
  if (inVideo(t)) { const v = $("#player"), rel = rec2vid(t); if (rel >= 0 && rel <= (v.duration || 1e9)) { trOwnSeek = rel; v.currentTime = rel; } trCur = t; }
  trPh();
}
// ---- zoom + scroll the timeline
function trPanTo(a) {
  const w = trView.b - trView.a;
  a = Math.max(trSpan.a, Math.min(trSpan.b - w, a));
  trView = {a, b: a + w}; trimDraw(); trStrip(); trWave();
}
function trZoom(f, at) {        // f < 1 = zoom in (around `at`, else the playhead / the middle)
  if (!current || !trSpan) return;
  const span = trSpan.b - trSpan.a, w = trView.b - trView.a;
  const nw = Math.max(Math.min(2, span), Math.min(span, w * f));
  if (at == null) { const p = trPhTime(); at = p >= trView.a && p <= trView.b ? p : (trView.a + trView.b) / 2; }
  const k = (at - trView.a) / w;
  trView = {a: at - k * nw, b: at - k * nw + nw};
  trPanTo(trView.a);
}
$("#tlZoomIn").onclick = () => trZoom(0.5);
$("#tlZoomOut").onclick = () => trZoom(2);
$("#tlFitClip").onclick = () => { trView = trClipView(); trPanTo(trView.a); };
$("#tlFitAll").onclick = () => { trView = {...trSpan}; trPanTo(trView.a); };
$("#tlPan").addEventListener("input", () => {
  const w = trView.b - trView.a;
  trPanTo(trSpan.a + (+$("#tlPan").value / 1000) * (trSpan.b - trSpan.a - w));
});
$("#tl").addEventListener("wheel", (e) => {
  if (!current || !trSpan) return;
  const R = $("#tl").getBoundingClientRect(), w = trView.b - trView.a;
  if (e.ctrlKey) { e.preventDefault(); trZoom(e.deltaY > 0 ? 1.25 : 0.8, trView.a + (e.clientX - R.left) / R.width * w); }
  else if (w < trSpan.b - trSpan.a - 0.01) { e.preventDefault(); trPanTo(trView.a + (e.deltaX || e.deltaY) / 600 * w); }
}, {passive: false});
// drag a handle, or click / drag on the timeline to move the playhead (+ select that part); double-click a split = remove it
$("#tl").addEventListener("pointerdown", (ev) => {
  if (!current || !trSpan) return;
  ev.preventDefault();
  const R = $("#tl").getBoundingClientRect(), h = ev.target.dataset.h;
  const at = (x) => trView.a + Math.max(0, Math.min(1, (x - R.left) / R.width)) * (trView.b - trView.a);
  const v = $("#player"); trPrev = null; v.pause();
  const move = (e2) => {
    const t = at(e2.clientX);
    if (h) { trSet(h, t); trSeek(h === "start" ? curStart() : curEnd()); }     // live: the player shows that frame
    else {
      trSeek(trSnap(t)); trPick = trCur;
      if (trv.ready && trCur >= trv.from && trCur <= trv.to) {   // the preview shows that moment too
        $("#trVid").pause(); trv.badge = "";
        trvGo(trv.mode === "trim" ? Math.max(curStart(), Math.min(trvLast(), trCur)) : trCur);
      }
      trimDraw();
    }
  };
  move(ev);
  $("#tl").setPointerCapture(ev.pointerId);
  const up = () => { $("#tl").removeEventListener("pointermove", move); $("#tl").removeEventListener("pointerup", up); };
  $("#tl").addEventListener("pointermove", move); $("#tl").addEventListener("pointerup", up);
});
$("#tl").addEventListener("dblclick", (ev) => {
  if (!current || !trSpan || ev.target.dataset.h) return;
  const R = $("#tl").getBoundingClientRect(), segs = trSegs(), px = (t) => R.left + trX(t) / 100 * R.width;
  const i = segs.findIndex((g, k) => k > 0 && Math.abs(px(g.a) - ev.clientX) < 7);
  if (i < 1) return;
  const L = segs[i - 1], Rt = segs[i], t = Rt.a;
  segs.splice(i - 1, 2, {a: L.a, b: Rt.b, del: L.del && Rt.del});
  trStore(curSplits().filter((x) => Math.abs(x - t) > 0.0005), segs);
  toast("Split removed"); renderWords();
});
// exact times + one frame back / forward
["#trStart", "#trEnd"].forEach((q) => {
  const k = q === "#trStart" ? "start" : "end";
  const apply = () => {
    const t = trParse($(q).value);
    if (t == null) { toast("Write the time like 01:12.50"); $(q).blur(); trimDraw(); return; }
    trSet(k, t); $(q).value = trFmt(k === "start" ? curStart() : curEnd());
  };
  $(q).addEventListener("change", apply);
  $(q).addEventListener("keydown", (e) => { if (e.key === "Enter") { apply(); $(q).blur(); } if (e.key === "Escape") { $(q).blur(); trimDraw(); } });
});
document.querySelectorAll("[data-fr]").forEach((b) => b.addEventListener("click", () => {
  const [k, d] = b.dataset.fr.split(":");
  trSet(k, trFrame(k === "start" ? curStart() : curEnd(), +d));
  trSeek(k === "start" ? curStart() : curEnd());
}));
function trStep(d) {
  $("#player").pause(); $("#trVid").pause(); trPrev = null; trSeek(trFrame(trPhTime(), d)); trPick = trCur;
  if (trv.ready && trCur >= trv.from && trCur <= trv.to) { const t = trCur; trv.badge = ""; trvGo(t); }
  trimDraw();
}
$("#phPrev").onclick = () => trStep(-1);
$("#phNext").onclick = () => trStep(1);
// split at the playhead / delete (or restore) the selected part
function trSplitHere() {
  if (!current || !current.raw_ok) return;
  const t = trSnap(trPhTime()), segs = trSegs(), g = segs.find((x) => t > x.a && t < x.b), fr = 1.5 / trFps();
  if (!g || t - g.a < fr || g.b - t < fr) { toast("Put the playhead inside the selected part (not on a split / the start / the end)"); return; }
  segs.splice(segs.indexOf(g), 1, {a: g.a, b: t, del: g.del}, {a: t, b: g.b, del: g.del});
  trStore([...curSplits().filter((x) => x > curStart() && x < curEnd()), t], segs);
  trPick = t + 0.001;                               // the part after the split is selected
  toast(`Split at ${trFmt(t)} - select a part and press Delete part`); renderWords();
}
function trDelPart() {
  if (!current || !current.raw_ok) return;
  const segs = trSegs();
  if (segs.length < 2) { toast("Split first (Split at the playhead), then delete a part"); return; }
  const g = trPickSeg(segs);
  g.del = !g.del;
  if (trKept(segs) < TR_MIN) { toast(`The clip must stay at least ${TR_MIN} seconds long`); return; }
  trStore(curSplits(), segs);
  toast(g.del ? "Part deleted - Save + re-render takes it out" : "Part restored"); renderWords();
}
$("#trSplit").onclick = trSplitHere;
$("#trDel").onclick = trDelPart;
// Reset: first back to the saved trim, then (click again) back to the AI's original trim (no splits / deleted parts)
$("#trReset").onclick = () => {
  if (["start", "end", "splits", "cuts", "fade"].some((k) => pend[k] != null)) {
    ["start", "end", "splits", "cuts", "fade"].forEach((k) => delete pend[k]); toast("Back to the saved trim");
  } else if (renderedStart() !== current.window.start || renderedEnd() !== current.window.end || (current.edits.cuts || []).length || (current.edits.splits || []).length) {
    pend.start = current.window.start; pend.end = current.window.end; pend.splits = []; pend.cuts = [];
    toast("Back to the AI's original trim - press Save + re-render");
  } else toast("This is already the original trim");
  renderWords();
};
// ---- waveform (sound of the original footage) under the pictures
let trWaveFor = "", trWaveData = null, trWaveMsg = "", trWaveT = 0;
$("#tlWaveOn").checked = localStorage.getItem("trWave") !== "0";
$("#tlWaveOn").addEventListener("change", () => { localStorage.setItem("trWave", $("#tlWaveOn").checked ? "1" : "0"); trWave(); });
function trWave() {
  const on = $("#tlWaveOn").checked;
  $("#tlWave").style.display = on ? "" : "none";
  if (!on || !current || !trView) return;
  clearTimeout(trWaveT);
  trWaveT = setTimeout(async () => {
    if (!current.raw_ok) { trWaveData = null; trWaveMsg = "No sound: the original footage is gone"; trWaveDraw(); return; }
    const n = Math.max(100, Math.round($("#tlWave").clientWidth / 2) || 300), id = current.id;
    const key = `${id}|${trView.a.toFixed(2)}|${trView.b.toFixed(2)}|${n}`;
    if (key === trWaveFor) return trWaveDraw();
    trWaveFor = key; trWaveMsg = trWaveData ? "" : "Loading the sound…"; trWaveDraw();
    try {
      const r = await api(`/api/clip/${id}/waveform?a=${trView.a.toFixed(3)}&b=${trView.b.toFixed(3)}&n=${n}`);
      if (trWaveFor !== key) return;
      trWaveData = r; trWaveMsg = "";
    } catch (e) { if (trWaveFor === key) { trWaveData = null; trWaveMsg = e.message; } }
    trWaveDraw();
  }, 200);
}
function trWaveDraw() {
  const cv = $("#tlWave");
  if (!current || !trView || cv.style.display === "none") return;
  const dpr = window.devicePixelRatio || 1, W = Math.round(cv.clientWidth * dpr), H = Math.round(cv.clientHeight * dpr);
  if (!W) return;
  if (cv.width !== W || cv.height !== H) { cv.width = W; cv.height = H; }
  const g = cv.getContext("2d"); g.clearRect(0, 0, W, H);
  if (!trWaveData) { g.fillStyle = "#777"; g.font = `${11 * dpr}px sans-serif`; g.fillText(trWaveMsg || "", 8 * dpr, H / 2 + 4 * dpr); return; }
  const {a, b, peaks} = trWaveData, s = curStart(), e = curEnd(), cuts = curCuts(), n = peaks.length;
  for (let i = 0; i < n; i++) {
    const t = a + (b - a) * (i + 0.5) / n, x0 = trX(a + (b - a) * i / n) / 100 * W, x1 = trX(a + (b - a) * (i + 1) / n) / 100 * W;
    if (x1 < 0 || x0 > W) continue;
    const h = Math.max(1, peaks[i] * (H - 2));
    g.fillStyle = t < s || t > e ? "#4a4d55" : cuts.some(([p, q]) => t > p && t < q) ? "#b45555" : "#5b9dff";
    g.fillRect(x0, (H - h) / 2, Math.max(1, x1 - x0 - (x1 - x0 > 3 ? 1 : 0)), h);
  }
}
window.addEventListener("resize", () => { if (current && editTab === "trim") { trStrip(); trWave(); } });
// ---- fades (pending until Save + re-render; ▶ Preview shows them)
[["#fdVin", "vin"], ["#fdVout", "vout"], ["#fdAin", "ain"], ["#fdAout", "aout"]].forEach(([q, k]) => $(q).addEventListener("input", () => {
  const f = {...{vin: 0, vout: 0, ain: 0, aout: 0}, ...curFade()};
  f[k] = Math.round(Math.max(0, Math.min(5, +$(q).value || 0)) * 100) / 100;
  if (trSame(f, {vin: 0, vout: 0, ain: 0, aout: 0, ...(current.edits.fade || {})})) delete pend.fade; else pend.fade = f;
  trimDraw();
}));
// ---- preview speed
document.querySelectorAll("[data-rate]").forEach((b) => b.addEventListener("click", () => {
  const v = $("#player"); v.playbackRate = v.defaultPlaybackRate = +b.dataset.rate;
  document.querySelectorAll("[data-rate]").forEach((x) => x.classList.toggle("on", x === b));
}));
// Preview: play only the selected part (what is in the rendered video), skipping deleted parts, with the fades
let trPrev = null, trPrevRaf = 0, trVol = 1;
$("#trPlay").onclick = () => {
  const v = $("#player"), s = Math.max(curStart(), renderedStart()), e = Math.min(curEnd(), renderedEnd());
  const a = rec2vid(s), b = rec2vid(e);
  if (b - a < 0.3) { toast("The selected part isn't in the video yet - press Save + re-render"); return; }
  trCur = null; trPrev = b; trVol = v.volume; v.currentTime = a; v.play();
  cancelAnimationFrame(trPrevRaf); trPrevRaf = requestAnimationFrame(trPrevTick);
};
function trPrevTick() {
  const v = $("#player");
  if (trPrev == null) { v.style.opacity = ""; v.volume = trVol; return; }
  const x = vid2rec(v.currentTime), cut = curCuts().find(([a, b]) => x >= a && x < b - 0.02);
  if (cut && !v.paused) v.currentTime = rec2vid(cut[1]) + 0.001;          // a deleted part (not saved yet): jump over it
  if (!pend.fade) { v.style.opacity = ""; v.volume = trVol; }
  else {                                                                    // fades not saved yet: shown on the player
    const S = curStart(), segs = trSegs(), L = trKept(segs), f = curFade();
    const o = segs.reduce((n, g) => n + (g.del ? 0 : Math.max(0, Math.min(x, g.b) - g.a)), 0) + Math.min(0, x - S);
    const ramp = (din, dout) => Math.max(0, Math.min(1, din ? o / din : 1, dout ? (L - o) / dout : 1));
    v.style.opacity = ramp(f.vin, f.vout); v.volume = trVol * ramp(f.ain, f.aout);
  }
  trPrevRaf = requestAnimationFrame(trPrevTick);
}
$("#player").addEventListener("timeupdate", () => {
  if (trCur != null && Math.abs(rec2vid(trCur) - $("#player").currentTime) > 0.05 && !$("#player").paused) trCur = null;
  trPh();
  if (trPrev != null && $("#player").currentTime >= trPrev) { $("#player").pause(); trPrev = null; }
});
let trOwnSeek = null;
$("#player").addEventListener("seeking", () => {       // moved in the player itself: the playhead follows it
  if (trOwnSeek == null || Math.abs($("#player").currentTime - trOwnSeek) > 0.01) trCur = null;
  trOwnSeek = null; trPh();
});
$("#player").addEventListener("play", () => { trCur = null; });
$("#player").addEventListener("pause", () => { if (trPrev != null && $("#player").currentTime < trPrev - 0.3) trPrev = null; });


// ---- Trim > preview: plays the ORIGINAL footage of exactly the selected part (start .. end, deleted parts skipped,
//      fades shown) from a light copy at the export's frame rate - no re-render. "Original Video" = the footage around it.
function trvReset() {
  const v = $("#trVid"); v.pause(); v.removeAttribute("src"); v.load(); v.style.opacity = "";
  cancelAnimationFrame(trv.raf);
  Object.assign(trv, {for: null, from: 0, to: 0, fps: 60, ready: false, loading: null, msg: "", badge: "", edge: null});
  trvUi();
}
const trvCovers = (a, b) => trv.ready && trv.for === current.id && a >= trv.from - 0.001 && b <= trv.to + 0.001;
let trvT = 0;
function trvEnsure(now) {         // a copy that covers the selection (+ a little): ask for a new one only when the trim leaves it
  if (!current || !trSpan || editTab !== "trim" || $("#editBox").style.display === "none") return;
  if (!current.raw_ok) { trv.msg = "The original footage of this clip is gone (kept 7 days), so it can't be previewed."; trvUi(); return; }
  if (trvCovers(Math.max(trSpan.a, curStart() - 1), Math.min(trSpan.b, curEnd() + 1))) return;
  clearTimeout(trvT); trvT = setTimeout(trvLoad, now ? 0 : 450);
}
async function trvLoad() {
  if (!current || !trSpan) return;
  const id = current.id, a = Math.max(trSpan.a, curStart() - 30), b = Math.min(trSpan.b, curEnd() + 30);
  const key = `${id}|${a.toFixed(2)}|${b.toFixed(2)}`;
  if (trv.loading === key) return;
  trv.loading = key; trv.msg = "Preparing the preview… (a few seconds, only the first time / when the trim moves far)"; trvUi();
  try {
    const r = await api(`/api/clip/${id}/trim-video`, {a, b});
    if (!current || current.id !== id || trv.loading !== key) return;
    const v = $("#trVid"), keep = trv.ready ? trv.from + v.currentTime : null;
    Object.assign(trv, {ready: false, for: id, from: r.from, to: r.to, fps: r.fps || 60});
    v.addEventListener("loadeddata", () => {
      if (trv.loading !== key) return;
      Object.assign(trv, {ready: true, loading: null, msg: ""});
      if (trv.edge) trvEdge(trv.edge);
      else trvGo(keep != null && keep >= r.from && keep <= r.to && trv.mode === "orig" ? keep : curStart());
    }, {once: true});
    v.src = r.url;
  } catch (e) { if (trv.loading === key) { trv.loading = null; trv.msg = e.message; trvUi(); } }
}
// the trimmed clip's own time (0 .. its length) <-> recording time
const trvLen = () => trKept(trSegs());
function trvO2R(o) { for (const g of trSegs()) { if (g.del) continue; if (o <= g.b - g.a) return g.a + o; o -= g.b - g.a; } return curEnd(); }
function trvR2O(x) { let o = 0; for (const g of trSegs()) { if (g.del) continue; if (x >= g.b) o += g.b - g.a; else { if (x > g.a) o += x - g.a; break; } } return o; }
const trvLast = () => curEnd() - 1 / trv.fps;          // the last frame IN the clip (the end time itself is not)
const trvNow = () => trv.from + $("#trVid").currentTime;
function trvGo(x) {               // show recording time x (its exact frame) in the preview, and on the timeline
  if (!trv.ready) return;
  x = Math.max(trv.from, Math.min(trv.to - 1 / trv.fps, x));
  $("#trVid").currentTime = x - trv.from + 0.0005;
  trCur = x; trPh(); trvUi();
}
function trvEdge(k) {             // you moved the start / end: show that frame at once
  const v = $("#trVid");
  trv.edge = k;
  if (!v.paused) v.pause();
  if (!trv.ready || !trvCovers(curStart(), curEnd())) { trvEnsure(); return; }
  trv.edge = null;
  trvGo(k === "start" ? curStart() : trvLast());
  trv.badge = k === "start" ? "Start frame" : "End frame (last frame of the clip)";
  trvUi();
}
function trvMode(m) {
  trv.mode = m;
  document.querySelectorAll("[data-trv]").forEach((b) => b.classList.toggle("on", b.dataset.trv === m));
  const v = $("#trVid"); v.style.opacity = ""; v.volume = 1;
  if (m === "trim" && trv.ready) { const x = trvNow(); if (x < curStart() || x > trvLast() || curCuts().some(([a, b]) => x >= a && x < b)) trvGo(curStart()); }
  trv.badge = ""; trvUi();
}
document.querySelectorAll("[data-trv]").forEach((b) => b.addEventListener("click", () => trvMode(b.dataset.trv)));
function trvPlay(fromStart) {
  const v = $("#trVid");
  if (!trv.ready) return;
  if (!v.paused && !fromStart) { v.pause(); return; }
  $("#player").pause();
  const x = trvNow();
  if (trv.mode === "trim" && (fromStart || x < curStart() - 0.01 || x >= trvLast() - 0.5 / trv.fps)) trvGo(curStart());
  if (trv.mode === "orig" && fromStart) trvGo(trv.from);
  trv.badge = ""; v.play();
  cancelAnimationFrame(trv.raf); trv.raf = requestAnimationFrame(trvTick);
}
$("#trvPlay").onclick = () => trvPlay(false);
$("#trvReplay").onclick = () => trvPlay(true);
function trvTick() {
  const v = $("#trVid"), x = trvNow();
  if (trv.mode === "trim") {
    const cut = curCuts().find(([a, b]) => x >= a - 0.25 / trv.fps && x < b);
    if (x < curStart() - 0.02) v.currentTime = curStart() - trv.from + 0.0005;
    else if (cut && cut[1] < curEnd()) v.currentTime = cut[1] - trv.from + 0.0005;          // a deleted part: jump over it
    else if (cut || x >= curEnd() - 0.5 / trv.fps) { v.pause(); v.currentTime = trvLast() - trv.from + 0.0005; trv.badge = "End"; }
    const f = curFade(), L = trvLen(), o = trvR2O(trvNow());                                // the fades, as exported
    const ramp = (din, dout) => Math.max(0, Math.min(1, din ? o / din : 1, dout ? (L - o) / dout : 1));
    v.style.opacity = ramp(f.vin, f.vout); v.volume = ramp(f.ain, f.aout);
  }
  trCur = trvNow(); trPh(); trvUi();
  if (!v.paused) trv.raf = requestAnimationFrame(trvTick);
}
$("#trvSeek").addEventListener("input", () => {
  const v = $("#trVid"), val = +$("#trvSeek").value;
  if (!trv.ready) return;
  trv.badge = "";
  if (trv.mode === "trim") trvGo(Math.min(trvO2R(val), trvLast())); else trvGo(trv.from + val);
  if (!v.paused) { cancelAnimationFrame(trv.raf); trv.raf = requestAnimationFrame(trvTick); }
});
$("#trVid").addEventListener("seeked", trvUi);
$("#trVid").addEventListener("pause", trvUi);
$("#player").addEventListener("play", () => $("#trVid").pause());
function trvUi() {
  if (!current || !trSpan) return;
  const v = $("#trVid"), ok = trv.ready && !!current.raw_ok, trim = trv.mode === "trim";
  $("#trvMsg").textContent = trv.msg || (ok ? "" : current.raw_ok ? "Preparing the preview…" : "");
  $("#trvMsg").style.display = trv.msg || !ok ? "" : "none";
  ["#trvPlay", "#trvReplay", "#trvSeek"].forEach((q) => $(q).disabled = !ok);
  Shared.label($("#trvPlay"), v.paused ? "play" : "pause", !v.paused ? "Pause" : trim ? "Preview Trimmed Clip" : "Play Original Video");
  const L = trvLen();
  $("#trvInfo").textContent = `Start ${trFmt(curStart())} · End ${trFmt(curEnd())} · Duration ${L.toFixed(2)} s`;
  if (!ok) { $("#trvBadge").textContent = ""; return; }
  const x = trvNow(), del = curCuts().some(([a, b]) => x >= a && x < b), inside = x >= curStart() - 0.001 && x < curEnd() - 0.001;
  if (trim) {
    $("#trvSeek").max = L.toFixed(3); $("#trvSeek").value = trvR2O(x).toFixed(3);
    $("#trvTime").textContent = `${trFmt(trvR2O(x))} / ${trFmt(L)}`;
    $("#trvBadge").textContent = v.paused ? trv.badge : "";
    $("#trvBadge").classList.remove("out");
  } else {
    $("#trvSeek").max = (trv.to - trv.from).toFixed(3); $("#trvSeek").value = (x - trv.from).toFixed(3);
    $("#trvTime").textContent = `${trFmt(x)} / ${trFmt(trv.to)}`;
    $("#trvBadge").textContent = !inside ? "Cut off - not in the clip" : del ? "Deleted part - not in the clip" : "In the clip";
    $("#trvBadge").classList.toggle("out", !inside || del);
  }
}


// ---- Undo / Redo in every Edit tab. Each tab has its own history: one drag / slider move / typed time / button = one step
const UNDO = {
  trim: {get: () => { const o = {}; ["start", "end", "splits", "cuts", "fade"].forEach((k) => o[k] = pend[k] ?? null); return JSON.parse(JSON.stringify(o)); },
         set: (v) => { ["start", "end", "splits", "cuts", "fade"].forEach((k) => { if (v[k] == null) delete pend[k]; else pend[k] = JSON.parse(JSON.stringify(v[k])); }); renderWords(); }},
  text: {get: () => ({own: window.TextEd ? TextEd.state() : {}, caps: capList("built"), ai: capList("ai"), shown: window.TextEd ? TextEd.shown() : null}),
         set: (v) => {
           if (JSON.stringify(v.caps) !== JSON.stringify(capList("built"))) capSet(v.caps, "built");
           if (JSON.stringify(v.ai) !== JSON.stringify(capList("ai"))) capSet(v.ai, "ai");
           if (window.TextEd) { TextEd.show(v.shown); TextEd.restore(v.own); }
         }},
  cam:  {get: () => ({crop: pend.crop || null, fc: pend.facecam || null, aspect: pend.aspect ?? null}),
         set: (v) => {
           if (v.aspect != null) pend.aspect = v.aspect; else delete pend.aspect;
           if (v.fc) pend.facecam = JSON.parse(JSON.stringify(v.fc)); else delete pend.facecam;
           fcFor = null; fcFill(); fcNote();
           if (v.crop) pend.crop = JSON.parse(JSON.stringify(v.crop)); else delete pend.crop;
           camSet(v.crop || current.crop || CAM_DEF);
           clearTimeout(camTimer); camTimer = setTimeout(camPreview, 350);
         }},
  face: {get: () => ({fc: pend.facecam || null, def: !!pend.facecam_default}),
         set: (v) => {
           if (v.fc) pend.facecam = JSON.parse(JSON.stringify(v.fc)); else delete pend.facecam;
           if (v.def) pend.facecam_default = true; else delete pend.facecam_default;
           fcFor = null; fcFill(); $("#fcDefault").checked = !!v.def; fcNote(); camBoxDraw();
         }},
};
const HIST = {};
function histReset() {
  for (const k in UNDO) HIST[k] = {u: [], r: [], cur: current ? JSON.stringify(UNDO[k].get()) : "null"};
  histButtons();
}
function histCommit() {          // after every change: remember the state before it
  if (!current || !HIST.trim) return;
  for (const k in UNDO) {
    const now = JSON.stringify(UNDO[k].get()), h = HIST[k];
    if (now === h.cur) continue;
    h.u.push(h.cur); if (h.u.length > 100) h.u.shift();
    h.r = []; h.cur = now;
  }
  histButtons();
}
function histStep(k, back) {
  const h = HIST[k]; if (!h) return;
  histCommit();                  // anything not remembered yet counts as a step first
  const from = back ? h.u : h.r, to = back ? h.r : h.u;
  if (!from.length) { toast(back ? "Nothing to undo here" : "Nothing to redo here"); return; }
  to.push(h.cur); h.cur = from.pop();
  UNDO[k].set(JSON.parse(h.cur));
  h.cur = JSON.stringify(UNDO[k].get());
  histButtons();
}
function histButtons() {
  document.querySelectorAll("[data-undo]").forEach((b) => { const h = HIST[b.dataset.undo]; b.disabled = !h || !h.u.length; });
  document.querySelectorAll("[data-redo]").forEach((b) => { const h = HIST[b.dataset.redo]; b.disabled = !h || !h.r.length; });
}
document.querySelectorAll("[data-undo]").forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); histStep(b.dataset.undo, true); }));
document.querySelectorAll("[data-redo]").forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); histStep(b.dataset.redo, false); }));
// every way of changing something ends in one of these: remember the change a moment later
["pointerup", "change", "keyup", "click"].forEach((ev) => document.addEventListener(ev, (e) => {
  if (e.target && e.target.closest && e.target.closest("[data-undo],[data-redo]")) return;
  setTimeout(histCommit, 40);
}, true));
// Ctrl+Z / Ctrl+Y (Ctrl+Shift+Z) = undo / redo in the open Edit tab
document.addEventListener("keydown", (e) => {
  if (!current || !(e.ctrlKey || e.metaKey) || $("#editBox").style.display === "none") return;
  if (["INPUT", "TEXTAREA"].includes(document.activeElement.tagName) && document.activeElement.type !== "range" && document.activeElement.type !== "checkbox") return;
  const k = e.key.toLowerCase();
  if (k === "z" || k === "y") { e.preventDefault(); e.stopPropagation(); histStep(editTab, k === "z" && !e.shiftKey); }
}, true);


// ---- Camera > Play: the original footage plays under your box and the live Short shows the whole clip with your frame
function camVidReset() {
  const v = $("#camVid"); v.pause(); v.removeAttribute("src"); v.load();
  Object.assign(camVid, {for: null, from: 0, ready: false});
  $("#camDrag").classList.remove("vid");
  $("#camPlay").disabled = true; Shared.label($("#camPlay"), "cam-play-preview", "Preparing the video…"); $("#camSeek").disabled = true;
}
async function camVidLoad() {
  if (!current || camVid.for === current.id) return;
  const id = current.id; camVid.for = id;
  try {
    const r = await api(`/api/clip/${id}/source-video`, {});
    if (!current || current.id !== id) return;
    camVid.from = r.from;
    const v = $("#camVid"); v.src = r.url;
    v.addEventListener("loadeddata", () => {
      if (!current || current.id !== id) return;
      camVid.ready = true;
      v.currentTime = Math.max(0, curStart() - camVid.from);     // ready at the start of the clip: Play shows all of it
      $("#camDrag").classList.add("vid");
      $("#camPlay").disabled = false; Shared.label($("#camPlay"), "cam-play-preview", "Play the clip"); $("#camSeek").disabled = false;
      camTimeShow();
    }, {once: true});
  } catch (e) {
    if (current && current.id === id) { Shared.label($("#camPlay"), "cam-play-preview", "Video not available"); toast(e.message); }
  }
}
const camClip = () => ({a: curStart() - camVid.from, b: curEnd() - camVid.from});   // the selected clip, in video time
const fmtT = (t) => { t = Math.max(0, t); const m = Math.floor(t / 60); return `${m}:${(t - m * 60).toFixed(1).padStart(4, "0")}`; };
function camTimeShow() {
  const v = $("#camVid"), {a, b} = camClip(), t = v.currentTime - a;
  $("#camSeek").max = (b - a).toFixed(2); $("#camSeek").value = Math.max(0, Math.min(b - a, t)).toFixed(2);
  $("#camTime").textContent = `${fmtT(t)} / ${fmtT(b - a)}`;
}
function camTick() {
  const v = $("#camVid"), {a, b} = camClip();
  if (v.currentTime >= b - 0.03) { v.pause(); v.currentTime = a; }                   // end of the clip: back to its start
  camLiveDraw(); camTimeShow();
  if (!v.paused) camVid.raf = requestAnimationFrame(camTick);
}
$("#camPlay").onclick = () => {
  const v = $("#camVid"), {a, b} = camClip();
  if (!camVid.ready) return;
  if (!v.paused) { v.pause(); return; }
  if (v.currentTime < a - 0.05 || v.currentTime >= b - 0.1) v.currentTime = a;       // play the selected clip
  $("#player").pause();
  v.play();
};
$("#camVid").addEventListener("play", () => { Shared.label($("#camPlay"), "cam-pause-preview", "Pause"); cancelAnimationFrame(camVid.raf); camVid.raf = requestAnimationFrame(camTick); });
$("#camVid").addEventListener("pause", () => { Shared.label($("#camPlay"), "cam-play-preview", "Play the clip"); camLiveDraw(); camTimeShow(); });
$("#camVid").addEventListener("seeked", () => { camLiveDraw(); camTimeShow(); });
$("#camSeek").addEventListener("input", () => { const v = $("#camVid"); v.currentTime = camClip().a + +$("#camSeek").value; });
