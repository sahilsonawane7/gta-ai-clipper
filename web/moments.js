// Moments review: every moment the detection found (live + finished videos) - approve, reject or generate.
const $ = (s) => document.querySelector(s);
const esc = (s) => window.Shared.esc(s);
const call = window.Shared.call, say = window.Shared.say;
const FN = {entertainment: "Entertainment", intensity: "Intensity", context: "Context", uniqueness: "Uniqueness", short_form: "Short-form"};
const hms = (t) => { if (t == null) return "–"; t = Math.max(0, Math.round(t)); const h = Math.floor(t / 3600), m = Math.floor(t % 3600 / 60), s = t % 60;
  return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(s).padStart(2, "0"); };
const ago = (t) => { const d = Date.now() / 1000 - t; return d < 90 ? "just now" : d < 3600 ? Math.round(d / 60) + " min ago" : d < 86400 ? Math.round(d / 3600) + " h ago" : new Date(t * 1000).toLocaleDateString(); };
let show = new URLSearchParams(location.search).get("show") || "waiting", lastH = "", RET = {enabled: true, hours: 24};
if (show === "rejected_old") show = "filtered";
const left = (t) => { const s = t - Date.now() / 1000; if (s <= 0) return "deleted at the next check (within 10 min)";
  const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60); return "deleted in " + (h ? `${h} h ${m} min` : `${m} min`); };

function stateText(m) {
  if (m.state === "candidate") return ["wait", "Waiting for your approval"];
  if (m.rejected_by_you) return ["bad", "Rejected by you"];
  if (m.state === "skipped") return ["bad", "Filtered: " + m.reason];
  if (m.state === "ready") return ["ok", "Clip made"];
  if (["rendering", "thinking", "waiting_ai", "listening", "saving", "copying"].includes(m.state)) return ["busy", "Being made…"];
  return ["", m.state];
}
function card(m) {
  const [k, st] = stateText(m);
  const f = m.factors ? Object.entries(FN).map(([id, l]) => `<div class="mf"><span>${l}</span><i><b style="width:${(m.factors[id] || 0) * 10}%"></b></i><em>${m.factors[id]}</em></div>`).join("") : "";
  const acts = [];
  if (m.rejected_by_you) {
    acts.push(`<button class="primary" data-act="restore" title="Back to All moments, as it was before">Restore</button>`,
      `<button class="bad" data-act="delete" title="Delete now: its own files only - never the original recording or footage other clips use">Delete permanently</button>`);
    if (m.has_raw && m.state !== "ready") acts.push(`<button class="ghost" data-act="preview">Preview</button>`);
  } else {
    if (m.state === "candidate") acts.push(`<button class="primary" data-act="approve">Approve</button>`);
    if (m.state === "skipped") acts.push(`<button class="primary" data-act="generate" ${m.has_raw ? "" : "disabled title=\"The footage of this moment is gone\""}>Generate Clip</button>`);
    if (m.has_raw && m.state !== "ready") acts.push(`<button class="ghost" data-act="preview">Preview</button>`);
    if (m.state === "ready") acts.push(`<a class="btn ghost" href="/?clip=${esc(m.id)}">Open clip</a>`);
    if (m.can_reject) acts.push(`<button class="bad" data-act="reject" title="Move to Rejected moments (you can restore or delete it there)">Reject</button>`);
  }
  const rj = m.rejected_by_you ? `<div class="mrej small"><b>Rejected ${esc(new Date(m.rejected_at * 1000).toLocaleString([], {day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"}))}</b> · ${m.delete_at ? esc(left(m.delete_at)) : "kept (automatic deletion is off)"}</div>` : "";
  return `<article class="mcard card" data-id="${esc(m.id)}" data-a="${m.start ?? ""}" data-b="${m.end ?? ""}">
    <div class="mthumb"><img loading="lazy" alt="" src="/api/moments/${encodeURIComponent(m.id)}/thumb" onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'mnothumb',textContent:'No picture (footage gone)'}))">
      <span class="msc">${m.score == null ? "–" : m.score}/10</span>${m.duration ? `<span class="mdur">${m.duration} s</span>` : ""}</div>
    <div class="mbody">
      <div class="mtop"><b class="mcat">${esc(m.category_label || "Moment")}</b>${m.also.map((a) => `<span class="pill">${esc(a)}</span>`).join("")}<span class="mst ${k}">${esc(st)}</span></div>
      <div class="mtitle">${esc(m.title || "")}</div>
      <div class="mwhy">${esc(m.why)}</div>
      <div class="mmeta muted small">${m.source === "live" ? "Live stream" : esc(m.source_name || "Finished video")} · ${m.at != null ? "at " + hms(m.at) : ""} · ${m.start != null ? hms(m.start) + "–" + hms(m.end) + " in the footage" : ""} · detected by ${esc(m.detected_by)}${m.confidence != null ? ` · confidence ${Math.round(m.confidence * 100)}%` : ""} · ${ago(m.created)}</div>
      ${f ? `<div class="mfactors">${f}</div>` : ""}
      ${rj}<div class="mprev"></div>
      <div class="row macts">${acts.join("")}</div>
    </div></article>`;
}
async function load(force) {
  let list, stats;
  try { [list, stats] = await Promise.all([call("/api/moments?show=" + show), call("/api/moments/stats")]); } catch (e) { return; }
  $("#mStatus").textContent = `${stats.status} · last 24 h: ${stats.detected} detected, ${stats.approved} approved, ${stats.generated} clips made, ${stats.rejected} rejected · live: ${stats.live_mode === "manual" ? "manual approval" : "automatic"}, finished videos: ${stats.finished_mode === "manual" ? "manual approval" : "automatic"}`;
  $("#nWait").textContent = stats.waiting || "";
  $("#nRej").textContent = stats.rejected_by_you || "";
  if (stats.retention) RET = stats.retention;
  $("#rjBar").classList.toggle("hidden", show !== "rejected");
  if (show === "rejected") {
    $("#rjInfo").textContent = RET.enabled ? `Rejected moments are deleted ${RET.hours} h after you reject them (Settings → Cleanup). Restore brings one back.` : "Automatic deletion is off - rejected moments stay until you delete them.";
    const cats = [...new Set(list.map((m) => m.category_label || "Moment"))].sort(), cur = $("#rjCat").value;
    const ch = `<option value="">All categories</option>` + cats.map((c) => `<option ${c === cur ? "selected" : ""}>${esc(c)}</option>`).join("");
    if ($("#rjCat").dataset.h !== ch) { $("#rjCat").dataset.h = ch; $("#rjCat").innerHTML = ch; }
    const cat = $("#rjCat").value, so = $("#rjSort").value;
    if (cat) list = list.filter((m) => (m.category_label || "Moment") === cat);
    const k = {new: (m) => -m.rejected_at, old: (m) => m.rejected_at, soon: (m) => m.delete_at || 9e12, score: (m) => -(m.score || 0), cat: (m) => m.category_label || ""}[so];
    list = [...list].sort((a, b) => { const x = k(a), y = k(b); return x < y ? -1 : x > y ? 1 : 0; });
  }
  if (document.querySelector(".mcard video")) return;                  // don't redraw while you watch a preview
  const h = list.length ? list.map(card).join("") : `<div class="empty muted">${show === "waiting" ? "Nothing is waiting. In Manual mode, new moments appear here for your approval." : show === "rejected" ? "No rejected moments. Press Reject on a moment to move it here." : "No moments here yet."}</div>`;
  if (h !== lastH || force) { $("#mList").innerHTML = h; lastH = h; }
}
$("#mList").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-act]"); if (!b) return;
  const c = b.closest(".mcard"), id = c.dataset.id, a = b.dataset.act;
  if (a === "preview") {
    const box = c.querySelector(".mprev");
    if (box.querySelector("video")) { box.innerHTML = ""; return load(true); }
    b.disabled = true; b.textContent = "Preparing…";
    try {
      const r = await call(`/api/clip/${encodeURIComponent(id)}/trim-video`, {a: Number(c.dataset.a), b: Number(c.dataset.b)});
      box.innerHTML = `<video src="${r.url}" controls autoplay playsinline></video>`;
    } catch (err) { say(err.message); }
    b.disabled = false; b.textContent = "Preview";
    return;
  }
  // Reject happens at once (no question): it can be undone with Restore in Rejected moments
  // Delete permanently (Rejected moments) happens at once, no question - you asked for that
  b.disabled = true;
  try {
    const r = a === "delete" ? await call(`/api/clip/${encodeURIComponent(id)}/delete`, {}) : await call(`/api/moments/${encodeURIComponent(id)}/${a}`, {});
    say(a === "delete" ? "Deleted permanently" + (r.note ? " - " + r.note : "") : (r.message || "Done"));
  } catch (err) { say(err.message); b.disabled = false; }
  load(true);
});
document.querySelectorAll("input[name=mf]").forEach((r) => { r.checked = r.value === show; r.onchange = () => { show = r.value; history.replaceState(null, "", "?show=" + show); load(true); }; });
$("#rjSort").onchange = () => load(true); $("#rjCat").onchange = () => load(true);
load(true);
setInterval(load, 4000);
