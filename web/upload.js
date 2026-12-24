// Upload page: your video + your text -> YouTube, or new text for a video that is already there (clipper/ytpost.py).
const $ = (s) => document.querySelector(s);
const {call, say, esc, label} = window.Shared;
let orig = null, sentTitle = "", frame = 0, wantEdit = false;      // orig = the file or download an edited video was made from
let mode = "new", src = null, editing = "", sending = null, timer = 0, drawn = "", mineLoaded = false;
const msg = (t, bad) => { $("#dlMsg").textContent = t; $("#dlMsg").classList.toggle("bad", !!bad); };
const size = (b) => b >= 1e9 ? (b / 1e9).toFixed(2) + " GB" : Math.max(1, Math.round(b / 1e6)) + " MB";
const local = (iso) => { const d = new Date(iso); return new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16); };
const when = (iso) => new Date(iso).toLocaleString([], {day: "numeric", month: "short", hour: "numeric", minute: "2-digit"});
const PV = {private: "Private", unlisted: "Unlisted", public: "Public"};

// YouTube decides by shape and length (post.kind), the app sends the file as it is
const KIND = {video: "Uploads as a normal video, not a Short.", short: "YouTube will show this as a Short: it is upright or square and 3 minutes or shorter. A wide (16:9) video never becomes a Short."};
const chosen = (t, k) => { $("#upChosen").textContent = t; $("#upKind").textContent = KIND[k] || ""; };
function count() { const n = [...$("#upTitle").value].length; $("#upTn").textContent = `${n} / 100`; $("#upTn").classList.toggle("bad", n > 100); }
function look() {
  document.querySelectorAll(".uptabs button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.m === mode));
  $("#upNew").hidden = mode !== "new"; $("#upOld").hidden = mode !== "old";
  $("#upFields").disabled = !!sending || (mode === "old" && !editing);
  $("#upWhenL").hidden = $("#upPv").value !== "schedule";
  $("#upOwnL").hidden = !(mode === "new" && src && (src.download || src.own));
  $("#upEditL").hidden = mode !== "new"; $("#upOrig").hidden = !(src && src.clip && orig); $("#upEdit").disabled = !!sending || !!frame;
  label($("#upEdit"), "layers", src && src.clip ? "Edit again" : "Edit video"); thumb();
  $("#upGo").textContent = mode === "old" ? "Save changes on YouTube" : "Upload to YouTube";
  $("#upGo").disabled = !!sending || (mode === "new" ? !src : !editing);
  label($("#upPick"), sending ? "cancel" : "folder", sending ? "Stop" : "Choose a video from this PC");
  $("#upDl").disabled = !!sending; count();
}
function fill(d) {
  $("#upTitle").value = d.title || ""; $("#upDesc").value = d.description || ""; $("#upTags").value = d.tags || "";
  if (d.category) { if (![...$("#upCat").options].some((o) => o.value === d.category)) $("#upCat").add(new Option("As it is on YouTube", d.category)); $("#upCat").value = d.category; }
  $("#upPv").value = d.privacy || "private"; $("#upWhen").value = d.publish_at ? local(d.publish_at) : ""; $("#upOwn").checked = false; look();
}
function setMode(m) {
  if (m === mode || sending) return;
  mode = m; src = null; orig = null; thClear(); editing = ""; $("#upDl").value = ""; $("#upLink").value = ""; $("#upMine").value = ""; chosen("No video chosen yet."); msg(""); fill({});
  if (m === "old" && !mineLoaded) mine();
}
async function mine() {
  try {
    const d = await call("/api/ytpost/channel"); mineLoaded = true;
    $("#upMine").innerHTML = '<option value="">Choose…</option>' + d.videos.map((v) => `<option value="${esc(v.id)}">${esc(v.title)}${v.privacy ? ` (${esc(v.privacy)})` : ""}</option>`).join("");
  } catch (e) { $("#upMine").innerHTML = '<option value="">Not available</option>'; msg(e.message, true); }
}
async function read(v) {
  msg("Reading it from YouTube…"); editing = ""; src = null; thClear(); look();
  try { const d = await call("/api/ytpost/read", {video: v}); editing = d.id; src = d.src; fill(d); msg("Change what you want, then save. Nothing changes on YouTube before that."); $("#upTitle").focus(); }
  catch (e) { msg(e.message, true); }
}
async function fromDownload(id, n) {
  try {
    const d = await call(`/api/ytpost/download/${encodeURIComponent(id)}?n=${n}`);
    src = {download: id, n}; orig = null; thClear(); chosen(`${d.file} (${size(d.size)}), from ${d.by || d.site}`, d.kind); fill({...d, category: $("#upCat").value}); msg("");
  } catch (e) { src = null; look(); msg(e.message, true); }
}
// the browser only gives the file itself, not its place on the PC, so the app gets a copy (removed after the upload)
function sendFile(f) {
  src = null; orig = null; $("#upDl").value = ""; msg("");
  const x = sending = new XMLHttpRequest();
  if (mode === "new") thClear();
  if (!$("#upTitle").value) $("#upTitle").value = f.name.replace(/\.[^.]+$/, "").slice(0, 100);
  const end = (text, bad) => { sending = null; $("#upFile").value = ""; if (bad) { wantEdit = false; chosen("No video chosen yet."); msg(text, true); } look(); };
  x.upload.onprogress = (e) => { const t = `Getting the file ready: ${Math.floor(e.loaded / f.size * 100)}%`; mode === "old" ? thMsg(t) : chosen(t); };
  x.onload = () => {
    let d = {}; try { d = JSON.parse(x.responseText); } catch (e) {}
    if (x.status !== 200) return end(d.detail || "The file could not be read", true);
    src = {file: d.file}; if (mode === "old") thMsg(""); chosen(`${f.name} (${size(f.size)})`, d.kind); end();
    if (wantEdit && mode === "new") $("#upEdit").click(); wantEdit = false;
  };
  x.onerror = () => end("The app is not answering. Is it still open?", true);
  x.onabort = () => end("Stopped.", true);
  x.open("POST", "/api/ytpost/file?name=" + encodeURIComponent(f.name)); x.send(f); look();
}
$("#upFile").addEventListener("cancel", () => { wantEdit = false; });
$("#upPick").onclick = () => sending ? sending.abort() : $("#upFile").click();
$("#upFile").onchange = () => { const f = $("#upFile").files[0]; if (f) sendFile(f); };
$("#upDl").onchange = () => { const [id, n] = $("#upDl").value.split("|"); if (id === "edit") fromEdit(n); else if (id) fromDownload(id, +n); };
// ---- Edit video: the clip editor (index.html?clip=…&embed=1) on top of this page; the form below keeps what you typed
async function fromEdit(id, keep) {
  try {
    const d = await call(`/api/ytpost/edit/${encodeURIComponent(id)}`);
    if (!d.ready) throw new Error(d.state === "rendering" ? "This video is still being made. Try again in a moment." : "This video is not ready.");
    if (!keep) orig = null;
    src = {clip: d.id, own: d.own_needed}; thClear(); chosen(`${d.title} (${size(d.size)}), edited`, d.kind);
    if (!$("#upTitle").value || (keep && d.title !== sentTitle)) $("#upTitle").value = d.title;
    look(); msg("");
  } catch (e) { msg(e.message, true); }
}
$("#upEdit").onclick = async () => {
  if (frame) return;
  if (!src) { wantEdit = true; $("#upFile").click(); return; }      // no video yet: choose one, then the editor opens by itself
  frame = 1; look(); $("#thVid").pause(); msg("Opening the editor…");
  sentTitle = $("#upTitle").value.trim();
  try {
    const {id} = await call("/api/ytpost/edit", {...src, title: sentTitle}); sentTitle = (await call("/api/ytpost/edit/" + id)).title;
    frame = document.createElement("iframe"); frame.id = "edFrame"; frame.title = "Video editor"; frame.src = `/?clip=${encodeURIComponent(id)}&edit&embed=1`;
    document.body.style.overflow = "hidden"; document.body.append(frame); msg("");
  } catch (e) { frame = 0; msg(e.message, true); }
  look();
};
window.addEventListener("message", async (e) => {
  if (e.origin !== location.origin || !frame || e.source !== frame.contentWindow || !e.data || !e.data.edit) return;
  frame.remove(); frame = 0; document.body.style.overflow = "";
  if (e.data.edit === "use") { if (!src.clip) orig = {src, text: $("#upChosen").textContent, kind: $("#upKind").textContent, dl: $("#upDl").value}; await fromEdit(e.data.id, true); $("#upDl").value = ""; }
  else if (e.data.edit === "deleted" && src && src.clip) { if (orig) back(); else { src = null; thClear(); $("#upDl").value = ""; chosen("No video chosen yet."); } }
  else if (src && src.clip) await fromEdit(src.clip, true);      // it may have been made again
  look(); edits(); $("#upEdit").focus();
});
function back() { src = orig.src; $("#upChosen").textContent = orig.text; $("#upKind").textContent = orig.kind; $("#upDl").value = orig.dl; orig = null; thClear(); }
$("#upOrig").onclick = () => { back(); look(); };
async function edits() {
  try {
    const d = await call("/api/ytpost/edits"), was = $("#upDl").value; $("#upDl optgroup[label='Edited here']")?.remove();
    if (d.items.length) { const g = document.createElement("optgroup"); g.label = "Edited here"; d.items.forEach((x) => g.append(new Option(x.title, "edit|" + x.id))); $("#upDl").append(g); }
    $("#upDl").value = was;
  } catch (e) {}
}
// ---- Thumbnail: stop the video, take the real full-quality frame (clipper/upedit.py shot)
let shots = [], pick = "", thDead = "", thKey = "", thT = 0;
const thMsg = (t, bad) => { $("#thMsg").textContent = t; $("#thMsg").classList.toggle("bad", !!bad); };
function thClear() { shots = []; pick = ""; thMsg(""); }
const clock = (t) => `${Math.floor(t / 60)}:${(t % 60).toFixed(2).padStart(5, "0")}`;
const query = (s) => new URLSearchParams(s.clip ? {clip: s.clip} : s.download ? {download: s.download, n: s.n} : {file: s.file});
function thumb() {
  const v = $("#thVid"), on = mode === "new" || !!editing, key = on && src ? query(src) + "|" + $("#upChosen").textContent : "";
  $("#upThumb").hidden = !on; $("#thTool").hidden = !key || thDead === key; $("#thFile").hidden = !!key; $("#thFile").disabled = !!sending;
  $("#thHelp").textContent = !key && mode === "new" ? "Choose a video first. Then stop it on a good moment and take a screenshot." : !key && on ? "The file of this video is not on this PC any more. Choose it to take a screenshot from it, or leave the thumbnail as it is."
    : "Stop the video on a good moment and take a screenshot." + ($("#upKind").textContent === KIND.short ? " In the Shorts feed YouTube may still show its own picture." : "");
  if (key !== thKey) {
    thKey = key; thT = 0; $("#thSeek").value = 0; $("#thTime").textContent = clock(0); 
    if (key) v.src = "/api/ytpost/video?" + query(src) + "&v=" + Date.now(); else { v.removeAttribute("src"); v.load(); }
  }
  $("#thList").innerHTML = shots.length ? `<li><button type="button" class="thpick thnone" data-t="" aria-pressed="${!pick}">${mode === "old" ? "Keep the one on YouTube" : "None: YouTube picks one"}</button></li>` + shots.map((s) =>
    `<li><button type="button" class="thpick" data-t="${esc(s.thumb)}" aria-pressed="${pick === s.thumb}" aria-label="Use the screenshot at ${clock(s.t)}"><img src="/api/ytpost/shot/${esc(s.thumb)}" alt=""></button><a href="/api/ytpost/shot/${esc(s.thumb)}?save=1">Save to PC</a></li>`).join("") : "";
}
function thSeek(t) {
  const v = $("#thVid"); v.pause(); thT = Math.max(0, Math.min(v.duration || 1e9, t)); v.currentTime = thT;
}
const thShow = () => { thT = $("#thVid").currentTime; if (document.activeElement !== $("#thSeek") || !$("#thVid").paused) $("#thSeek").value = thT; $("#thTime").textContent = clock(thT); };
$("#thVid").onloadedmetadata = () => { $("#thSeek").max = $("#thVid").duration; thShow(); };
$("#thVid").ontimeupdate = $("#thVid").onseeked = thShow;
$("#thVid").onplay = $("#thVid").onpause = () => { const p = $("#thVid").paused; $("#thVid").muted = false; label($("#thPlay"), p ? "play" : "pause", p ? "Play" : "Pause"); };
$("#thVid").onerror = () => {
  if (!$("#thVid").getAttribute("src")) return;
  thDead = thKey; $("#thTool").hidden = true; thMsg("This browser can't play this video format. Press Edit video first, then take the screenshot from the edited video.", true);
};
$("#thSeek").oninput = () => thSeek(+$("#thSeek").value);
$("#thPlay").onclick = () => { const v = $("#thVid"); v.paused ? v.play().catch(() => {}) : v.pause(); };
$("#thPrev").onclick = () => thSeek(thT - 1 / 30); $("#thNext").onclick = () => thSeek(thT + 1 / 30);
$("#thFile").onclick = () => $("#upFile").click();
$("#thShot").onclick = async () => {
  const b = $("#thShot"), key = thKey; $("#thVid").pause(); b.disabled = true; thMsg("Taking the screenshot…");
  try { const d = await call("/api/ytpost/shot", {...src, t: $("#thVid").currentTime}); if (key === thKey) { shots.push(d); pick = d.thumb; thumb(); thMsg(`Screenshot at ${clock(d.t)} taken (${d.w} × ${d.h}). It goes to YouTube with ${mode === "old" ? "Save changes" : "the upload"}.`); } }
  catch (e) { thMsg(e.message, true); }
  b.disabled = false;
};
$("#thList").onclick = (e) => { const b = e.target.closest(".thpick"); if (b) { pick = b.dataset.t; thumb(); thMsg(pick ? "This screenshot is your thumbnail." : ""); } };
document.querySelector(".uptabs").onclick = (e) => { const b = e.target.closest("[data-m]"); if (b) setMode(b.dataset.m); };
$("#upMine").onchange = () => { if ($("#upMine").value) { $("#upLink").value = ""; read($("#upMine").value); } };
$("#upRead").onclick = () => { $("#upMine").value = ""; read($("#upLink").value); };
$("#upLink").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); $("#upRead").click(); } };
$("#upTitle").oninput = count; $("#upPv").onchange = look;
$("#upForm").onsubmit = async (e) => {
  e.preventDefault(); if ($("#upGo").disabled) return;
  const pv = $("#upPv").value, w = $("#upWhen").value;
  const b = {...(src || {}), thumb: pick, title: $("#upTitle").value, description: $("#upDesc").value, tags: $("#upTags").value, category: $("#upCat").value, privacy: pv,
    publish_at: w ? new Date(w).toISOString() : "", mine: $("#upOwn").checked};
  if (pv !== "private" && !confirm(pv === "schedule" ? `Are you sure? "${b.title}" goes public${w ? " on " + when(b.publish_at) : ""}.` : `Are you sure? "${b.title}" will be ${PV[pv].toLowerCase()} on YouTube.`)) return;
  b.confirm = pv; $("#upGo").disabled = true;
  try {
    if (mode === "old") { const r = await call("/api/ytpost/change", {...b, video: editing}); msg(r.note ? "The text is saved. " + r.note : pick ? "Saved on YouTube, with the new thumbnail." : "Saved on YouTube.", !!r.note); pick = ""; mineLoaded = false; }
    else { await call("/api/ytpost", b); src = null; orig = null; thClear(); $("#upDl").value = ""; chosen("No video chosen yet."); fill({}); msg("The upload has started. You can follow it below."); }
    look(); load();
  } catch (x) { msg(x.message, true); look(); }
};
const STATE = {waiting: "Waiting for its turn", cancelled: "Cancelled. Nothing was uploaded."};
function row(x) {
  const on = x.state === "waiting" || x.state === "uploading", b = (a, t, c = "ghost") => `<button type="button" class="${c}" data-a="${a}">${t}</button>`;
  const see = x.publish_at ? `Public on ${when(x.publish_at)}` : PV[x.privacy];
  return `<li data-id="${esc(x.id)}" data-v="${esc(x.video)}"><div class="dltop"><div class="dlt"><b>${esc(x.title)}</b><small>${esc(`${see} · ${size(x.size)}${x.kind ? (x.kind === "short" ? " · Short" : " · Normal video") : ""}`)}</small>
    <small class="${x.state === "failed" ? "bad" : ""}">${esc(x.state === "uploading" ? `Uploading: ${Math.floor(x.pct * 100)}%` : x.state === "done" ? "On YouTube" + (x.note ? ". " + x.note : x.thumb ? ", with your thumbnail" : "") : x.error || STATE[x.state] || "")}</small></div>
    <div class="dlb">${on ? b("cancel", "Cancel") : x.state === "done" ? `<a href="https://youtu.be/${esc(x.video)}" target="_blank" rel="noopener">Open</a><a href="https://studio.youtube.com/video/${esc(x.video)}/edit" target="_blank" rel="noopener">YouTube Studio</a>` + b("edit", "Change text", "") : b("retry", "Try again", "")}${on ? "" : b("remove", "Remove from list")}</div></div>
    ${on ? `<div class="dlbar" role="progressbar" aria-label="Upload" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.floor(x.pct * 100)}"><i style="width:${x.pct * 100}%"></i></div>` : ""}</li>`;
}
async function load() {
  clearTimeout(timer); let next = 15000;
  try {
    const d = await call("/api/ytpost");
    if (!$("#upCat").options.length) { for (const [k, v] of Object.entries(d.categories)) $("#upCat").add(new Option(v, k)); $("#upCat").value = "20"; }
    const html = d.items.map(row).join("") || "<li>Nothing uploaded from here yet.</li>";
    if (html !== drawn) $("#dlList").innerHTML = drawn = html;
    if (d.items.some((x) => ["waiting", "uploading"].includes(x.state))) next = 1500;
  } catch (e) { if (!drawn) msg(e.message, true); }
  timer = setTimeout(load, next);
}
$("#dlList").onclick = async (e) => {
  const b = e.target.closest("[data-a]"); if (!b) return; const li = b.closest("li");
  if (b.dataset.a === "edit") { setMode("old"); if (mode === "old") { scrollTo({top: 0}); read(li.dataset.v); } return; }
  b.disabled = true;
  try { await call(`/api/ytpost/${li.dataset.id}/${b.dataset.a}`, {}); } catch (x) { say(x.message); }
  b.disabled = false; load();
};
(async () => {
  look(); await load();
  try {
    const d = await call("/api/downloads");
    const g = document.createElement("optgroup"); g.label = "Downloads"; $("#upDl").append(g);
    d.items.forEach((x) => x.files.forEach((f, n) => f.there && g.append(new Option(x.title + (x.files.length > 1 ? ` (video ${n + 1})` : ""), `${x.id}|${n}`))));
    if (!g.children.length) g.remove();
  } catch (e) {}
  await edits();
  const q = new URLSearchParams(location.search), from = q.get("from");
  if (from) { $("#upDl").value = `${from}|${+q.get("n") || 0}`; fromDownload(from, +q.get("n") || 0); }
})();
