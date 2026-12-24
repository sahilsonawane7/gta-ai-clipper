// Settings page. Every control here is a real setting in config.toml (or .env for keys).
const {call, say, esc} = window.Shared;
const $ = (s) => document.querySelector(s);
let SNAP = null, BY = {}, pending = {}, errors = {}, cat = (location.hash || "#general").slice(1);
const SKIP = ["info", "status", "preview", "storage", "about", "secret"];
const PREVIEW_KEYS = (id) => /^(captions\.|render\.(aspect|show_title|show_watermark|watermark_text|look)|streamer\.caption_script)/.test(id);
const fmtBytes = (b) => b > 1e9 ? (b / 1e9).toFixed(1) + " GB" : b > 1e6 ? (b / 1e6).toFixed(0) + " MB" : Math.round(b / 1e3) + " KB";

async function load(keep) {
  SNAP = await call("/api/settings");
  BY = Object.fromEntries(SNAP.fields.map((f) => [f.id + "|" + f.cat, f]));
  if (!keep) pending = {};
  drawNav(); drawCat();
}
const val = (f) => (f.id in pending ? pending[f.id] : f.value);
const fieldsOf = (c) => SNAP.fields.filter((f) => f.cat === c);

const GROUPS = [["You and the app", ["general", "account", "notify"]], ["Making clips", ["finished", "livefilter", "moments", "clips", "video", "captions"]], ["Recording", ["capture", "recording"]],
  ["YouTube", ["youtube", "schedule"]], ["AI", ["ai", "aiproviders"]], ["Space and safety", ["storage", "cleanup", "privacy", "about"]]];
const SICON = {general: "gear", account: "youtube", notify: "bell", finished: "film", livefilter: "pulse", moments: "star", clips: "trim", video: "monitor", captions: "captions", capture: "gamepad", recording: "replay",
  youtube: "upload", schedule: "calendar", ai: "spark", aiproviders: "link", storage: "disk", cleanup: "delete", privacy: "lock", about: "help"};
const sic = (c) => SICON[c.id] ? Shared.icon(SICON[c.id]) : c.icon;
function drawNav() {
  const al = SNAP.categories, known = new Set(GROUPS.flatMap((g) => g[1])), rest = al.filter((c) => !known.has(c.id)).map((c) => c.id);
  $("#setNav").innerHTML = [...GROUPS, ...(rest.length ? [["More", rest]] : [])].map(([name, ids]) => `<div class="setgrp">${name}</div>` + ids.map((id) => al.find((c) => c.id === id)).filter(Boolean).map((c) => {
    const dirty = fieldsOf(c.id).some((f) => f.id in pending);
    return `<a href="#${c.id}" class="${c.id === cat ? "on" : ""}" data-cat="${c.id}"><span class="ico">${sic(c)}</span>${esc(c.label)}${dirty ? '<i class="dirty"></i>' : ""}</a>`;
  }).join("")).join("");
}

function control(f) {
  const v = val(f), id = `f_${f.id.replace(/\W/g, "_")}`;
  const dis = `data-id="${f.id}" id="${id}"`;
  switch (f.type) {
    case "bool": return `<label class="switch"><input type="checkbox" ${dis} ${v ? "checked" : ""}><span></span></label>`;
    case "int": case "float":
      if (f.slider) return `<div class="qsrange"><input type="range" ${dis} min="${f.min}" max="${f.max}" step="1" value="${esc(v)}"><b>${esc(v)}${esc(f.unit || "")}</b></div>`;
      return `<input type="number" class="num" ${dis} value="${esc(v)}" ${f.min != null ? `min="${f.min}"` : ""} ${f.max != null ? `max="${f.max}"` : ""} step="${f.step || (f.type === "int" ? 1 : 0.5)}">`;
    case "select":
      return `<select ${dis}>${f.options.map((o) => `<option value="${esc(o.value)}" ${String(o.value) === String(v) ? "selected" : ""}>${esc(o.label)}</option>`).join("")}</select>`;
    case "text": return `<input type="text" ${dis} value="${esc(v)}">`;
    case "textarea": return `<textarea rows="6" ${dis}>${esc(v)}</textarea>`;
    case "color": return `<div class="colorrow"><input type="color" ${dis} value="${esc(v)}"><code>${esc(v)}</code></div>`;
    case "cats": {
      const on = new Set(v || []);
      return `<div class="catpick" data-catpick="${f.id}" id="${id}"><div class="row catall"><button type="button" class="ghost small" data-catall="1">Select All</button><button type="button" class="ghost small" data-catall="0">Deselect All</button><span class="muted small">${on.size} of ${f.options.length} on</span></div>
        <div class="catgrid">${f.options.map((o) => `<label class="catopt" title="${esc(o.help || "")}"><input type="checkbox" value="${esc(o.value)}" ${on.has(o.value) ? "checked" : ""}><span><b>${esc(o.label)}</b><small>${esc(o.help || "")}</small></span></label>`).join("")}</div></div>`;
    }
    case "slots": return `<input type="text" ${dis} value="${esc((v || []).join(", "))}" placeholder="12:00 PM, 6:00 PM, 9:00 PM">`;
  }
  return "";
}

function row(f) {
  const err = errors[f.id] ? `<div class="ferr">${esc(errors[f.id])}</div>` : "";
  const help = f.help ? `<div class="fhelp">${esc(f.help)}</div>` : "";
  const tag = f.restart ? `<span class="tag">restart</span>` : "";
  if (f.type === "info") return `<div class="frow info"><div class="flabel">${esc(f.label)}</div><div class="fnote">${esc(f.help)}</div></div>`;
  if (f.type === "status") return `<div class="frow"><div class="flabel">${esc(f.label)}${help}</div><div class="status" data-status="${f.source}" data-actions="${(f.actions || []).join(",")}"><span class="muted">Checking…</span></div></div>`;
  if (f.type === "secret") return `<div class="frow"><div class="flabel">${esc(f.label)}${help}</div><div class="secret" data-secret="${f.id}">
      <span class="pill ${f.saved ? "okp" : ""}">${f.saved ? "● Saved (hidden)" : "Not set"}</span>
      <button data-sec-edit="${f.id}">${f.saved ? "Change key" : "Add key"}</button>
      ${f.saved ? `<button class="bad" data-sec-del="${f.id}">Remove</button>` : ""}
      <div class="secedit hidden"><input type="password" autocomplete="off" placeholder="Paste the new key" data-sec-in="${f.id}"><button class="primary" data-sec-save="${f.id}">Save key</button></div></div></div>`;
  if (f.type === "preview") return `<div class="frow"><div class="flabel">Preview<div class="fhelp">Made by the real clip renderer, with your unsaved changes.</div></div><div class="prevbox"><img id="capPrev" alt="caption preview"><button id="prevBtn">Refresh preview</button></div></div>`;
  if (f.type === "storage") return `<div id="storageBox" class="storage"><span class="muted">Measuring…</span></div>`;
  if (f.type === "chatgpt") return `<div id="gptBox" class="card gptbox"><span class="muted">Checking ChatGPT…</span></div>`;
  if (f.type === "geminicard") return `<div id="gemBox" class="card gemcard"><span class="muted">Checking Gemini…</span></div>`;
  if (f.type === "about") return `<div id="aboutBox" class="storage"><span class="muted">Loading…</span></div>`;
  return `<div class="frow ${f.id in pending ? "changed" : ""} ${errors[f.id] ? "haserr" : ""}"><div class="flabel"><label for="f_${f.id.replace(/\W/g, "_")}">${esc(f.label)}</label>${tag}${help}${err}</div><div class="fctl">${control(f)}</div></div>`;
}

function drawCat() {
  const c = SNAP.categories.find((x) => x.id === cat) || SNAP.categories[0];
  cat = c.id;
  $("#catTitle").innerHTML = `<span class="ico">${sic(c)}</span> ${esc(c.label)}`;
  const shown = (f) => !f.show_if || Object.entries(f.show_if).every(([k, want]) => String(val(SNAP.fields.find((x) => x.id === k) || {})) === String(want));
  const fs = fieldsOf(cat).filter(shown);
  const sens = val(fs.find((f) => f.id === "ai.sensitivity") || {});
  const main = fs.filter((f) => !f.advanced), adv = fs.filter((f) => f.advanced);
  const special = (f) => ["storage", "about", "chatgpt", "geminicard"].includes(f.type);
  let html = main.filter(special).map(row).join("") + `<div class="card setcard">${main.filter((f) => !special(f)).map(row).join("")}</div>`;
  if (adv.length) html += `<details class="adv" ${sens === "custom" ? "open" : ""}><summary>Advanced numbers</summary><div class="card setcard">${adv.map(row).join("")}</div></details>`;
  if (cat === "finished" || cat === "livefilter") html += `<div class="row secsave"><button class="primary" id="secSave">Save Settings</button><span class="muted small">Also shown on the Dashboard card - both always show the saved values.</span></div>`;
  $("#catBody").innerHTML = html;
  $("#resetCat").style.display = fs.some((f) => !SKIP.includes(f.type)) ? "" : "none";
  const ov = val(SNAP.fields.find((f) => f.id === "captions.override") || {});
  if (cat === "captions") document.querySelectorAll(".frow").forEach((r) => {
    const el = r.querySelector("[data-id^='captions.']"); if (el && el.dataset.id !== "captions.override") r.classList.toggle("dim", !ov);
  });
  wire(); drawNav(); drawSave();
  if ($("#secSave")) $("#secSave").onclick = () => Object.keys(pending).length ? save() : say("Nothing changed - already saved");
  document.querySelectorAll("[data-status]").forEach(loadStatus);
  if ($("#capPrev")) refreshPreview();
  if ($("#storageBox")) loadStorage();
  if ($("#aboutBox")) loadAbout();
  if ($("#gptBox")) loadChatGPT();
  if ($("#gemBox")) loadGeminiCard();
  if (cat === "notify") notifyExtras();
  if (cat === "youtube") privacyWarn();
}

function wire() {
  document.querySelectorAll("[data-id]").forEach((el) => {
    const f = SNAP.fields.find((x) => x.id === el.dataset.id);
    const ev = el.type === "checkbox" || el.tagName === "SELECT" || el.type === "color" ? "change" : "input";
    el.addEventListener(ev, () => {
      let v;
      if (el.type === "checkbox") v = el.checked;
      else if (f.type === "int") v = el.value === "" ? "" : parseInt(el.value, 10);
      else if (f.type === "float") v = el.value === "" ? "" : parseFloat(el.value);
      else if (f.type === "select") { const o = f.options.find((o) => String(o.value) === el.value); v = o ? o.value : el.value; }
      else if (f.type === "slots") v = el.value.split(",").map((x) => x.trim()).filter(Boolean);
      else v = el.value;
      if (el.type === "color") el.nextElementSibling.textContent = el.value.toUpperCase();
      if (el.type === "range") el.nextElementSibling.textContent = el.value + (f.unit || "");
      if (JSON.stringify(v) === JSON.stringify(f.value)) delete pending[f.id]; else pending[f.id] = v;
      delete errors[f.id];
      el.closest(".frow")?.classList.toggle("changed", f.id in pending);
      if (f.id === "ai.sensitivity" || f.id === "captions.override" || SNAP.fields.some((x) => x.show_if && f.id in x.show_if)) { drawCat(); return; }
      drawNav(); drawSave();
      if (PREVIEW_KEYS(f.id)) schedulePreview();
      if (f.id === "upload.privacy") privacyWarn();
    });
  });
  document.querySelectorAll("[data-catpick]").forEach((box) => {
    const f = SNAP.fields.find((x) => x.id === box.dataset.catpick);
    const set = (vals) => {
      const v = f.options.map((o) => o.value).filter((x) => vals.includes(x));
      if (JSON.stringify(v) === JSON.stringify(f.value)) delete pending[f.id]; else pending[f.id] = v;
      drawCat();
    };
    box.querySelectorAll("input[type=checkbox]").forEach((c) => c.onchange = () =>
      set([...box.querySelectorAll("input:checked")].map((x) => x.value)));
    box.querySelectorAll("[data-catall]").forEach((b) => b.onclick = () => set(b.dataset.catall === "1" ? f.options.map((o) => o.value) : []));
  });
  document.querySelectorAll("[data-sec-edit]").forEach((b) => b.onclick = () => b.parentElement.querySelector(".secedit").classList.toggle("hidden"));
  document.querySelectorAll("[data-sec-save]").forEach((b) => b.onclick = async () => {
    const name = b.dataset.secSave, inp = document.querySelector(`[data-sec-in="${name}"]`);
    if (!inp.value.trim()) return say("Paste the key first");
    const f = SNAP.fields.find((x) => x.id === name);
    if (!confirm(f.saved ? `Replace the saved ${f.label}?\nThe old key stops being used right away.\n\nAre you sure?` : `Save this ${f.label}?`)) return;
    try { await call("/api/settings/secret", {name, value: inp.value, confirm: true}); inp.value = ""; say("Key saved (it will not be shown again)"); await load(true); }
    catch (e) { say(e.message); }
  });
  document.querySelectorAll("[data-sec-del]").forEach((b) => b.onclick = async () => {
    const name = b.dataset.secDel, f = SNAP.fields.find((x) => x.id === name);
    if (!confirm(`Remove the ${f.label} from this PC?\n${name === "GEMINI_API_KEY" ? "New clips can't get titles or scores until you add a key again." : "OBS mode can't connect without it."}\n\nAre you sure?`)) return;
    try { await call("/api/settings/secret", {name, value: null, confirm: true}); say("Key removed"); await load(true); } catch (e) { say(e.message); }
  });
  const pb = $("#prevBtn"); if (pb) pb.onclick = refreshPreview;
}

function drawSave() {
  const n = Object.keys(pending).length;
  $("#saveBar").classList.toggle("hidden", n === 0);
  $("#dirtyText").textContent = `${n} unsaved change${n === 1 ? "" : "s"}`;
}

// ---------------------------------------------------------------- save / discard / reset
async function save(extra = {}) {
  const changes = {...pending};
  for (const [k, v] of Object.entries(changes)) {
    const f = SNAP.fields.find((x) => x.id === k);
    if (v === "" && (f.type === "int" || f.type === "float")) { errors[k] = "Must be a number"; }
  }
  if (Object.keys(errors).length) { gotoFirstError(); return say("Please fix the red fields"); }
  try {
    const r = await call("/api/settings", {changes, ...extra});
    pending = {}; errors = {};
    say("Settings saved");
    if (r.restart && r.restart.length) showRestart(r.restart);
    await load(); window.Shared.reloadQS && window.Shared.reloadQS();
  } catch (e) {
    if (e.status === 409 && String(e.message).startsWith("CONFIRM:storage")) {
      if (confirm(`Change the export folder to:\n${changes["storage.export_dir"]}\n\nNew exports go there (old ones stay where they are). Are you sure?`)) return save({confirm_storage: true});
      return say("Not saved");
    }
    errors = (e.data && e.data.errors) || {};
    say(Object.keys(errors).length ? "Not saved - please fix the red fields" : e.message);
    gotoFirstError();
  }
}
function gotoFirstError() {
  const id = Object.keys(errors)[0]; if (!id) return;
  const f = SNAP.fields.find((x) => x.id === id);
  if (f && f.cat !== cat) { cat = f.cat; location.hash = cat; }
  drawCat();
  document.querySelector(".haserr")?.scrollIntoView({behavior: "smooth", block: "center"});
}
$("#saveBtn").onclick = () => save();
$("#discard").onclick = () => { if (confirm("Throw away your unsaved changes?")) { pending = {}; errors = {}; drawCat(); } };
$("#resetCat").onclick = async () => {
  const c = SNAP.categories.find((x) => x.id === cat);
  if (!confirm(`Put every "${c.label}" setting back to its default?\n(Keys and your YouTube login are not touched.)\n\nAre you sure?`)) return;
  try { const r = await call("/api/settings/reset", {category: cat}); pending = {}; errors = {}; say(`${c.label}: back to defaults`); if (r.restart && r.restart.length) showRestart(r.restart); await load(); }
  catch (e) { say(e.message); }
};
function showRestart(list) {
  const b = $("#restartBar");
  b.innerHTML = `<b>Restart needed</b> for: ${list.map(esc).join(", ")}. <button class="primary" id="rsNow">Restart clipper now</button>`;
  b.classList.remove("hidden");
  $("#rsNow").onclick = restart;
}
async function restart() {
  if (!confirm("Restart the clipper now?\nIt comes back by itself in about 20 seconds (start-clipper.bat).\nDon't do this in the middle of a stream moment.")) return;
  try { await call("/api/settings/action", {action: "restart"}); } catch (e) {}
  say("Restarting…");
  const t0 = Date.now();
  const wait = async () => { try { await call("/api/status"); if (Date.now() - t0 > 4000) { say("Clipper is back"); $("#restartBar").classList.add("hidden"); return; } } catch (e) {} setTimeout(wait, 2000); };
  setTimeout(wait, 5000);
}

// unsaved changes warning
window.addEventListener("beforeunload", (e) => { if (Object.keys(pending).length) { e.preventDefault(); e.returnValue = ""; } });
document.addEventListener("click", (e) => {
  const a = e.target.closest("a[href]"); if (!a) return;
  if (a.dataset.cat) { e.preventDefault(); cat = a.dataset.cat; history.replaceState(null, "", "#" + cat); drawCat(); window.scrollTo(0, 0); return; }
  if (Object.keys(pending).length && !a.href.includes("#") && !confirm("You have unsaved changes. Leave without saving?")) e.preventDefault();
});

// ---------------------------------------------------------------- status cards
async function loadStatus(el) {
  const which = el.dataset.status;
  try {
    const s = await call("/api/settings/status/" + which);
    let h = `<div class="srow"><i class="sdot ${s.color}"></i><b>${esc(s.text)}</b></div>`;
    if (which === "youtube" && s.channel) h += `<div class="sinfo">Channel <b>${esc(s.channel)}</b> ${esc(s.custom_url || "")} · ${Number(s.subscribers || 0).toLocaleString()} subscribers · ${Number(s.videos || 0).toLocaleString()} videos${s.can_schedule ? " · scheduling allowed" : ""}</div>`;
    if (which === "obs" && s.info) h += `<table class="otable">${Object.entries(s.info).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join("")}</table>` +
      (s.fix && s.fix.length ? `<div class="fixes"><b>Change this in OBS:</b><ul>${s.fix.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>`
        : s.later && s.later.length ? `<div class="sinfo">When you switch to OBS mode: ${s.later.map(esc).join(" · ")}</div>`
        : `<div class="sinfo">Everything the clipper needs looks right.</div>`);
    const btns = [];
    if (which === "gemini") btns.push(`<button data-act="test">Test connection</button>`);
    if (which === "obs") btns.push(`<button data-act="test">Read OBS again</button>`);
    if (which === "youtube") {
      btns.push(`<button data-act="youtube_login">${s.color === "green" ? "Reconnect / switch account" : "Connect YouTube"}</button>`);
      if (s.color !== "off") btns.push(`<button class="bad" data-act="youtube_logout">Sign out</button>`);
    }
    el.innerHTML = h + (btns.length ? `<div class="sbtns">${btns.join("")}</div>` : "");
    el.querySelectorAll("[data-act]").forEach((b) => b.onclick = async () => {
      const a = b.dataset.act;
      if (a === "test") { el.innerHTML = `<span class="muted">Checking…</span>`; return loadStatus(el); }
      if (a === "youtube_logout" && !confirm("Sign out of YouTube?\nUploads and scheduling stop until you connect again.\nVideos already on YouTube are NOT touched.\n\nAre you sure?")) return;
      try {
        const r = await call("/api/settings/action", {action: a, confirm: a === "youtube_logout" ? true : undefined});
        say(r.message || "Done");
        setTimeout(() => document.querySelectorAll("[data-status=youtube]").forEach(loadStatus), a === "youtube_login" ? 15000 : 500);
      } catch (e) { say(e.message); }
    });
  } catch (e) { el.innerHTML = `<span class="muted">Could not check: ${esc(e.message)}</span>`; }
}

// ---------------------------------------------------------------- caption preview
let prevT = null;
function schedulePreview() { if (!$("#capPrev")) return; clearTimeout(prevT); prevT = setTimeout(refreshPreview, 600); }
async function refreshPreview() {
  const img = $("#capPrev"); if (!img) return;
  const values = Object.fromEntries(Object.entries(pending).filter(([k]) => PREVIEW_KEYS(k)));
  img.classList.add("loading");
  try {
    const r = await fetch("/api/settings/preview", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({values})});
    if (!r.ok) throw new Error((await r.json()).detail);
    const url = URL.createObjectURL(await r.blob());
    if (img.src.startsWith("blob:")) URL.revokeObjectURL(img.src);
    img.src = url;
  } catch (e) { say("Preview: " + e.message); }
  img.classList.remove("loading");
}

// ---------------------------------------------------------------- storage
function footagePlan(s) {
  const day = (t) => new Date(t * 1000).toLocaleDateString(undefined, {day: "numeric", month: "short", year: "numeric"});
  const L = s.scheduled, sum = L.reduce((a, x) => a + x.bytes, 0);
  return `<div class="frow"><div class="flabel">${s.auto_clean === false ? "Can be deleted from these dates (only when you press Clear cache)" : "Scheduled for deletion"}<div class="fhelp">${L.length ? `${L.length} files, the first on ${day(L[0].delete_at)}` : "Nothing"}.
      ${s.kept.map((k) => `Kept (${esc(k.why)}): ${k.count} files, ${fmtBytes(k.bytes)}`).join(". ")}</div></div>
    <div class="fctl"><span class="size">${fmtBytes(sum)}</span></div></div>
    ${L.length ? `<details id="delPlan"><summary>Show the files</summary><div style="max-height:320px;overflow:auto"><table style="width:100%;font-size:13px">
      ${L.map((x) => `<tr><td style="white-space:nowrap;padding:4px 12px 4px 0">${day(x.delete_at)}</td><td>${esc(x.title || x.name)}<div class="muted">${esc(x.what)}${x.title ? " · " + esc(x.name) : ""}</div></td><td style="white-space:nowrap;text-align:right">${fmtBytes(x.bytes)}</td></tr>`).join("")}</table></div></details>` : ""}`;
}

async function loadStorage() {
  const box = $("#storageBox");
  try {
    const s = await call("/api/settings/storage");
    const used = s.total - s.free, pct = Math.round(used / s.total * 100);
    box.innerHTML = `<div class="card setcard">
      <div class="frow"><div class="flabel">Disk ${esc(s.drive)}<div class="fhelp">${fmtBytes(s.free)} free of ${fmtBytes(s.total)}</div></div>
        <div class="fctl"><div class="bar"><i style="width:${pct}%"></i></div></div></div>
      ${s.warn ? `<div class="frow info"><div class="fnote"><b class="bad">Storage is ${pct}% full.</b> Nothing extra is deleted because of this. Free up space, or look at the list below.</div></div>` : ""}
      ${s.places.map((p) => `<div class="frow"><div class="flabel">${esc(p.label)}<div class="fhelp mono">${esc(p.path)}</div></div>
        <div class="fctl"><span class="size">${fmtBytes(p.bytes)}</span><button data-open="${p.id}">Open folder</button></div></div>`).join("")}
      <div class="frow"><div class="flabel">Cache<div class="fhelp">Footage older than ${s.keep_days} days, old live-buffer runs, the trends cache.
        Finished clips${s.scheduled ? ", original recordings, footage of active projects" : ""} and footage from the last ${s.keep_days} days are never deleted.</div></div>
        <div class="fctl"><span class="size">${fmtBytes(s.cache_bytes)}</span><button class="bad" id="clearCache" ${s.cache_count ? "" : "disabled"}>Clear cache</button></div></div>
      ${s.scheduled ? footagePlan(s) : ""}
    </div>`;
    box.querySelectorAll("[data-open]").forEach((b) => b.onclick = () => call("/api/open-folder", {which: b.dataset.open}).catch((e) => say(e.message)));
    const cc = $("#clearCache");
    if (cc) cc.onclick = async () => {
      const d = await call("/api/settings/action", {action: "clear_cache"});      // dry run: what WOULD be deleted
      const list = d.kinds.map((k) => `• ${k.what}: ${fmtBytes(k.bytes)}`).join("\n");
      if (!confirm(`Clear cache - this deletes ${d.count} item(s), ${fmtBytes(d.bytes)}:\n${list}\n\nFinished clips and footage from the last ${s.keep_days} days are kept.\n\nAre you sure?`)) return;
      try { const r = await call("/api/settings/action", {action: "clear_cache", confirm: true}); say(r.message); loadStorage(); } catch (e) { say(e.message); }
    };
  } catch (e) { box.innerHTML = `<span class="muted">${esc(e.message)}</span>`; }
}

// ---------------------------------------------------------------- about
async function loadAbout() {
  const box = $("#aboutBox");
  try {
    const a = await call("/api/settings/about");
    box.innerHTML = `<div class="card setcard">
      ${[["Version", a.version], ["Python", a.python], ["ffmpeg", a.ffmpeg], ["Graphics card", a.gpu], ["App folder", a.folder], ["Settings file", a.config]]
        .map(([k, v]) => `<div class="frow"><div class="flabel">${k}</div><div class="fctl mono">${esc(v)}</div></div>`).join("")}
      <div class="frow"><div class="flabel">Clipper<div class="fhelp">Restart after settings marked "restart".</div></div>
        <div class="fctl"><button data-open="app">Open app folder</button><button class="primary" id="aboutRestart">Restart clipper</button></div></div>
    </div>`;
    box.querySelector("[data-open]").onclick = () => call("/api/open-folder", {which: "app"});
    $("#aboutRestart").onclick = restart;
  } catch (e) { box.innerHTML = esc(e.message); }
}

// ---------------------------------------------------------------- notifications page extras
function notifyExtras() {
  const perm = "Notification" in window ? Notification.permission : "unsupported";
  const div = document.createElement("div");
  div.className = "card setcard";
  div.innerHTML = `<div class="frow"><div class="flabel">Browser permission<div class="fhelp">Windows pop-ups need your browser's OK once. They show while the review page is open (a background tab is fine).</div></div>
    <div class="fctl"><span class="pill ${perm === "granted" ? "okp" : ""}">${perm === "granted" ? "Allowed" : perm === "denied" ? "Blocked in the browser" : perm === "unsupported" ? "Not supported" : "Not asked yet"}</span>
    ${perm === "default" ? `<button id="askPerm">Allow pop-ups</button>` : ""}<button id="testNote">Send a test</button></div></div>`;
  $("#catBody").appendChild(div);
  const ap = $("#askPerm"); if (ap) ap.onclick = async () => { await Notification.requestPermission(); drawCat(); };
  $("#testNote").onclick = () => call("/api/settings/action", {action: "test_notification"}).then(() => say("Test sent - it shows in a moment"));
}
function privacyWarn() {
  const el = document.querySelector('[data-id="upload.privacy"]'); if (!el) return;
  let w = el.parentElement.querySelector(".pwarn");
  if (!w) { w = document.createElement("div"); w.className = "pwarn"; el.parentElement.appendChild(w); }
  w.textContent = el.value === "private" ? "" : `Clips you upload go up ${el.value.toUpperCase()} (you confirm each one).`;
}

window.addEventListener("hashchange", () => { cat = (location.hash || "#general").slice(1); drawCat(); });
load().catch((e) => { $("#catBody").innerHTML = `<div class="muted">Could not load settings: ${esc(e.message)}</div>`; });

// ---------------------------------------------------------------- ChatGPT (Sign in with ChatGPT, plan usage)
let gptPoll = null;
const gptWhen = (t) => t ? new Date(t * 1000).toLocaleString([], {dateStyle: "medium", timeStyle: "short"}) : "";
async function loadChatGPT() {
  const box = $("#gptBox"); if (!box) return;
  let s;
  try { s = await call("/api/settings/status/chatgpt"); } catch (e) { box.innerHTML = `<span class="muted">Could not check: ${esc(e.message)}</span>`; return; }
  const usable = s.connected && s.plan_usage && !["limit", "not_allowed", "signin"].includes(s.state);
  const manage = `<a class="btn primary" href="${esc(s.manage_usage)}" target="_blank" rel="noopener" id="gptManage">Manage usage ↗</a>`;
  let h = `<div class="gpthead"><div><b class="gpttitle">Use your ChatGPT plan</b>
    <div class="fhelp">Sign in with ChatGPT lets DrekQuel use your ChatGPT Plus or Pro plan for the text tasks below. It is <b>not</b> an OpenAI API key: no API billing, and DrekQuel never sees your password (you type it on OpenAI's own page).</div></div></div>`;
  if (s.welcome) h += `<div class="gptwelcome" id="gptWelcome"><b>You're using your ChatGPT plan</b><span>Eligible usage in this app uses your ChatGPT plan. Manage usage in your ChatGPT settings.</span><button id="gptGotIt">Got it</button></div>`;
  if (s.state === "limit" || s.state === "limit_retry") h += `<div class="gptlimit"><b>Usage limit reached</b><span>Review your plan or this app's limit in ChatGPT settings.</span>${manage}</div>`;
  h += `<div class="gptgrid">
    <div><span>Status</span><b class="srow"><i class="sdot ${s.color}"></i>${esc(s.signing_in ? "Waiting for you to finish signing in, in your browser…" : s.text)}</b></div>
    <div><span>Account</span><b>${s.connected ? esc(s.email || s.name || "Signed in") : "–"}</b></div>
    <div><span>ChatGPT plan usage</span><b class="${s.plan_usage ? "okt" : ""}">${s.connected ? (s.plan_usage ? "Authorised" : "Not authorised") : "–"}</b></div>
    <div><span>Separate API billing</span><b>Off (not used)</b></div>
  </div>
  <div class="gptgrid g3">
    <div><span>Usage</span><b class="${["limit", "limit_retry"].includes(s.state) ? "warnt" : ""}">${!s.connected ? "–" : ["limit", "limit_retry"].includes(s.state) ? "Usage limit reached" : s.plan_usage ? "Within your plan" : "–"}</b></div>
    <div><span>In DrekQuel</span><b class="${s.enabled ? "" : "warnt"}">${s.enabled ? "On" : "Turned off"}</b></div>
    <div title="${esc(s.images ? s.images.text : "")}"><span>Image generation</span><b>${s.images && s.images.available ? "Available" : "Not available"}</b></div>
  </div>`;
  if (s.connected) h += `<div class="fhelp gptmeta">${s.connected_at ? "Connected " + esc(gptWhen(s.connected_at)) : ""}${s.last_used ? " · last used " + esc(gptWhen(s.last_used)) + (s.last_model ? " (" + esc(s.last_model) + ")" : "") : " · not used yet"}${usable ? ' · <span class="gptusing">Using ChatGPT plan</span>' : ""}</div>`;
  if (s.signin_error && !s.signing_in) h += `<div class="ferr">${esc(s.signin_error)}</div>`;
  else if (s.last_error && s.state !== "ok" && s.state !== "off") h += `<div class="fhelp">${esc(s.last_error)}</div>`;
  if (s.connected && !s.plan_usage) h += `<div class="fhelp">Plan usage needs a ChatGPT Plus or Pro plan and your OK on OpenAI's page. Press <b>Sign in again</b> to give it - until then these tasks use Gemini.</div>`;
  const usableNow = usable && s.enabled;
  const rows = SNAP.fields.filter((f) => f.cat === "aiproviders" && f.type === "select" && f.id.startsWith("ai_providers.") && f.options.some((o) => o.value === "chatgpt"));
  const on = (want) => rows.filter((f) => val(f) === want).map((f) => f.label);
  const gptT = on("chatgpt"), gemT = on("gemini");
  h += `<div class="fhelp gptroute"><b>ChatGPT</b>: ${gptT.length ? esc(gptT.join(", ")) : "nothing"}${gptT.length && !usableNow ? " <span class=\"warnt\">(not working right now - Gemini's text is kept)</span>" : ""}<br><b>Gemini</b>: ${esc(gemT.concat(["clip analysis, quality score, scene understanding, clip check, game detection"]).join(", "))}</div>`;
  if (s.images && !s.images.available) h += `<div class="fhelp">${esc(s.images.text)}</div>`;
  const b = [];
  if (s.signing_in) b.push(`<button class="ghost" disabled>Waiting for the browser…</button>`);
  else if (!s.connected) b.push(`<button class="primary" data-gpt="chatgpt_connect">Continue with ChatGPT</button>`);
  else {
    if (s.state !== "limit" && s.state !== "limit_retry") b.push(manage);
    b.push(`<button data-gpt="chatgpt_test" title="Sends one tiny question (a very small bit of your plan)">Test connection</button>`);
    b.push(`<button data-gpt="chatgpt_connect" title="Sign in again (to allow plan usage, or switch account)">Sign in again</button>`);
    b.push(`<button class="bad" data-gpt="chatgpt_disconnect">Disconnect</button>`);
  }
  h += `<div class="sbtns">${b.join("")}</div>`;
  box.innerHTML = h;
  if ($("#gptGotIt")) $("#gptGotIt").onclick = async () => { await call("/api/settings/action", {action: "chatgpt_welcome_seen"}); loadChatGPT(); };
  box.querySelectorAll("[data-gpt]").forEach((btn) => btn.onclick = async () => {
    const a = btn.dataset.gpt;
    if (a === "chatgpt_disconnect" && !confirm("Disconnect ChatGPT?\nDrekQuel revokes its sign-in at OpenAI and deletes it from Windows Credential Manager.\nThe tasks set to ChatGPT will use Gemini.\n\nAre you sure?")) return;
    btn.disabled = true;
    try {
      const r = await call("/api/settings/action", {action: a, confirm: a === "chatgpt_disconnect" ? true : undefined});
      say(r.message || "Done");
      if (a === "chatgpt_connect") gptWatch();
    } catch (e) { say(e.message); }
    loadChatGPT();
    if (a === "chatgpt_disconnect") load(true);
  });
  if (s.signing_in) gptWatch();
}
function gptWatch() {
  clearInterval(gptPoll);
  const t0 = Date.now();
  gptPoll = setInterval(async () => {
    if (!$("#gptBox") || Date.now() - t0 > 11 * 60e3) return clearInterval(gptPoll);
    try {
      const s = await call("/api/settings/status/chatgpt");
      if (!s.signing_in) { clearInterval(gptPoll); say(s.connected ? (s.plan_usage ? "ChatGPT connected - plan usage authorised" : "Signed in, but plan usage was not authorised") : (s.signin_error || "Sign-in did not finish")); await load(true); }
    } catch (e) { /* keep waiting */ }
  }, 2000);
}

// ---------------------------------------------------------------- Gemini card
async function loadGeminiCard() {
  const box = $("#gemBox"); if (!box) return;
  const on = val(SNAP.fields.find((f) => f.id === "ai_providers.gemini_enabled") || {value: true}) !== false;
  box.innerHTML = `<div><b class="gpttitle">Gemini</b><div class="fhelp">Your Gemini API key (Settings -> AI Configuration). It hears the audio and looks at the frames of every clip: score, captions, scene, moments.</div></div><div class="muted">Checking…</div>`;
  let s;
  try { s = await call("/api/settings/status/gemini"); } catch (e) { s = {color: "red", text: e.message}; }
  const model = val(SNAP.fields.find((f) => f.id === "ai.model") || {value: ""});
  box.innerHTML = `<div><b class="gpttitle">Gemini</b><div class="fhelp">Your Gemini API key (Settings -> AI Configuration). It hears the audio and looks at the frames of every clip: score, captions, scene, moments.</div></div>
    <div class="gptgrid g3">
      <div><span>Connection</span><b class="srow"><i class="sdot ${esc(s.color)}"></i>${esc(s.text)}</b></div>
      <div><span>In DrekQuel</span><b class="${on ? "" : "warnt"}">${on ? "On" : "Turned off - new clips wait"}</b></div>
      <div><span>Model</span><b>${esc(model || "Automatic - newest that works")}</b></div>
    </div>
    <div class="sbtns"><a class="btn" href="#ai" id="gemCfg">AI Configuration (key, model, detection)</a><button data-gemtest>Test connection</button></div>`;
  box.querySelector("[data-gemtest]").onclick = () => loadGeminiCard();
}
