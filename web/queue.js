// Queue page: what is being processed, progress, uploads, failed jobs (retry), skipped candidates (make anyway) and the log.
const $ = (s) => document.querySelector(s);
const esc = (s) => window.Shared.esc(s);
const call = window.Shared.call, say = window.Shared.say;

const dur = (s) => {
  if (s == null) return "";
  s = Math.max(0, Math.round(s));
  return s < 60 ? `${s} s` : s < 3600 ? `${Math.floor(s / 60)} min ${s % 60 ? (s % 60) + " s" : ""}`.trim() : `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
};
const ago = (t) => t ? dur(Date.now() / 1000 - t) + " ago" : "";
const UP = {uploading: "Uploading", queued: "Waiting (you pressed Upload)", queued_auto: "Waiting (automatic)", blocked: "Blocked"};

function bar(pct) {
  return pct == null ? `<div class="pbar busy"><span></span></div>`
    : `<div class="pbar"><span style="width:${Math.round(pct * 100)}%"></span></div>`;
}

function steps(a) {
  return `<div class="steps">${a.steps.map((s, i) => `<span class="${i < a.step ? "done" : i === a.step ? "on" : ""}">${esc(s)}</span>`).join("")}</div>`;
}

async function drawVideo() {         // finished video (link / file) being analysed - same numbers as the dashboard panel
  let box = $("#video");
  if (!box) { box = document.createElement("div"); box.id = "video"; $("#active").before(box); }
  let v = null; try { v = (await (await fetch("/api/process")).json()).view; } catch (e) {}
  if (!v || v.status === "done") { box.innerHTML = ""; return; }
  box.innerHTML = `<div class="qcard">
    <div class="qtop"><a href="/?proc=1" class="qtitle">Finished video: ${esc(v.title || v.source)}</a>
      <span class="muted small">${esc({running: "processing", failed: "failed", cancelled: "cancelled"}[v.status] || "")}</span></div>
    <div class="qline"><b>Stage ${v.stage} of ${v.stages.length} · ${esc(v.stages[v.stage - 1])}</b>${v.step ? " · " + esc(v.step) : ""}</div>
    ${bar(v.pct)}
    <div class="qmeta"><span>${Math.round(v.pct * 100)}% · running ${dur(v.elapsed)} · ${v.found ?? "-"} found · ${v.generated} made</span>
      <span>${v.eta ? "about " + dur(v.eta) + " left (this stage)" : ""}</span></div>
    ${v.error ? `<div class="err">${esc(v.error)}</div>` : ""}</div>`;
}

function drawActive(list) {
  $("#nActive").textContent = list.length || "";
  $("#active").innerHTML = list.length ? list.map((a) => `
    <div class="qcard">
      <div class="qtop"><a href="/?clip=${a.id}" class="qtitle">${esc(a.title)}</a>
        <span class="muted small">${esc(a.source || "")}${a.score != null ? " · score " + a.score : ""}</span></div>
      ${steps(a)}
      <div class="qline"><b>${esc(a.stage)}</b>${a.detail ? " · " + esc(a.detail) : ""}${a.attempt ? ` · try ${a.attempt + 1}` : ""}</div>
      ${bar(a.pct)}
      <div class="qmeta"><span>${a.pct != null ? Math.round(a.pct * 100) + "% · " : ""}running ${dur(a.elapsed)}</span>
        <span>${a.eta != null ? "about " + dur(a.eta) + " left" : ""}</span></div>
      ${a.status && a.state === "waiting_ai" ? `<div class="muted small">${esc(a.status)}</div>` : ""}
    </div>`).join("") : `<div class="empty">Nothing is being processed. New moments appear here as soon as they are clipped.</div>`;
}

function drawUploads(list) {
  $("#nUp").textContent = list.length || "";
  const same = list.length > 1 && list.every((u) => u.upload_state === "blocked" && u.msg && u.msg === list[0].msg && u.privacy === list[0].privacy);      // say it once, not on every clip
  $("#upAll").innerHTML = same ? `<div class="qall"><span><b>${esc(list[0].msg.replace(/\s*Press Upload\.?$/, ""))}</b> Open a clip and press Upload there. They go up as ${esc(String(list[0].privacy).toLowerCase())}.</span></div>` : "";
  if (same) {
    $("#uploads").innerHTML = list.map((u) => `<div class="qcard row2 slim"><span class="qtitle">${esc(u.title)}</span><a class="btn ghost" href="/?clip=${u.id}">Open clip</a></div>`).join("");
    return;
  }
  $("#uploads").innerHTML = list.length ? list.map((u) => `
    <div class="qcard row2">
      <div><a href="/?clip=${u.id}" class="qtitle">${esc(u.title)}</a>
        <div class="muted small">${esc(UP[u.upload_state] || u.upload_state)} · goes up as <b>${esc(u.privacy)}</b>${u.publish_at ? " (scheduled)" : ""}${u.msg ? " · " + esc(u.msg) : ""}</div></div>
      <div class="qright">${u.upload_state === "uploading" ? bar(u.pct) : ""}
        <span class="muted small">${u.pct != null ? Math.round(u.pct * 100) + "% · " : ""}${u.eta ? "about " + dur(u.eta) + (u.upload_state === "uploading" ? " left" : " to upload") : ""}</span></div>
    </div>`).join("") : `<div class="empty">No uploads waiting.</div>`;
}

const PLAIN = [[/malloc|out of memory|cannot allocate/i, "Your PC ran out of memory while making the video."], [/no such file/i, "The source video was moved or deleted."],
  [/error reinitializing filters|failed to configure/i, "Making the video stopped at the sound or picture step."]];
let failKey = "";
function drawFailed(list) {
  $("#nFail").textContent = list.length || "";
  const key = JSON.stringify(list.map((f) => ({...f, when: 0})));
  if (key === failKey) return;          // keeps an opened "Technical text" open
  failKey = key;
  $("#failed").innerHTML = list.length ? list.map((f) => `
    <div class="qcard row2 failed">
      <div><a href="/?clip=${f.id}" class="qtitle">${esc(f.title)}</a>
        ${(() => { const p = PLAIN.find(([re]) => re.test(f.error)); return p ? `<div class="err">${p[1]}</div><details class="raw"><summary>Technical text</summary><pre>${esc(f.error)}</pre></details>` : `<div class="err">${esc(f.what === "upload" ? "Upload: " : "")}${esc(f.error)}</div>`; })()}
        <div class="muted small">${ago(f.when)}</div></div>
      <div class="qright">${f.can_retry
        ? `<button class="primary" data-retry="${f.id}" data-what="${f.what}" title="${esc(f.retry)}">Retry</button><span class="muted small">${esc(f.retry)}</span>`
        : `<span class="muted small">${esc(f.retry)}</span>`}</div>
    </div>`).join("") : `<div class="empty">Every clip was made.</div>`;
  document.querySelectorAll("[data-retry]").forEach((b) => b.onclick = async () => {
    b.disabled = true;
    try { const r = await call("/api/queue/retry", {id: b.dataset.retry, what: b.dataset.what}); say(r.msg); tick(); }
    catch (e) { say(e.message); b.disabled = false; }
  });
}

let skipKey = "";
function drawSkipped(list) {
  $("#nSkip").textContent = list.length || "";
  const key = JSON.stringify(list);
  if (key === skipKey) return;          // don't redraw every 1.5 s (keeps a pressed button pressed)
  skipKey = key;
  $("#skipped").innerHTML = list.length ? list.map((k) => `
    <div class="qcard row2">
      <div><span class="qtitle">${esc(k.title)}</span>
        <div class="muted small">${k.score != null ? "score " + k.score + "/10 · " : ""}${esc(k.why || "below the quality filter")}</div>
        <div class="muted small">${esc(k.source || "")}${k.source ? " · " : ""}${ago(k.when)}</div></div>
      <div class="qright">${k.can_make
        ? `<button class="primary" data-make="${k.id}">Make it anyway</button>`
        : `<button disabled>Make it anyway</button><span class="muted small">The footage is gone</span>`}</div>
    </div>`).join("") : `<div class="empty">Nothing skipped. Every candidate so far passed the quality filter.</div>`;
  document.querySelectorAll("[data-make]").forEach((b) => b.onclick = async () => {
    b.disabled = true;
    try { const r = await call("/api/queue/retry", {id: b.dataset.make, what: "job"}); say(r.msg); skipKey = ""; tick(); }
    catch (e) { say(e.message); b.disabled = false; }
  });
}

function drawRecent(list) {
  $("#recent").innerHTML = list.length ? list.map((r) => `
    <div class="qcard row2 slim"><a href="/?clip=${r.id}" class="qtitle">${esc(r.title)}</a>
      <span class="muted small">rendered in ${dur(r.render_seconds)} · ${ago(r.at)}</span></div>`).join("")
    : `<div class="empty">Nothing finished yet.</div>`;
}

async function tick() {
  try {
    const s = await call("/api/queue");
    $("#nowText").textContent = s.doing || "";
    $("#nowDot").className = "dot " + (s.active.length || s.uploads.some((u) => u.upload_state === "uploading") ? "busy" : "idle");
    const a = s.averages;
    $("#typical").textContent = a.samples ? ` · typical: listening ${dur(a.listening)}, AI ${dur(a.thinking)}, rendering ${dur(a.rendering)} (last ${a.samples} clips)` : "";
    drawActive(s.active); drawUploads(s.uploads); drawFailed(s.failed); drawSkipped(s.skipped || []); drawRecent(s.recent);
    drawVideo();
  } catch (e) { $("#nowText").textContent = "The clipper is not answering: " + e.message; }
}

let logTimer = null, logFirst = true;
async function logTick() {
  if ($("#logPause").checked) return;
  try {
    const q = encodeURIComponent($("#logQ").value.trim()), lv = $("#logLevel").value;
    const r = await call(`/api/logs?n=250&level=${lv}&q=${q}`);
    const box = $("#log"), atEnd = box.scrollTop + box.clientHeight >= box.scrollHeight - 30;
    box.innerHTML = r.lines.map((l) => `<span class="lv ${l.level}">${esc(l.t.slice(11))} ${esc(l.level.padEnd(7))}</span> ${esc(l.msg)}`).join("\n") || "(nothing matches)";
    $("#logInfo").textContent = `${r.lines.length} lines · secrets are hidden`;
    if (atEnd || logFirst) box.scrollTop = box.scrollHeight;
    logFirst = false;
  } catch (e) { $("#logInfo").textContent = e.message; }
}
$("#logLevel").onchange = logTick;
$("#logQ").oninput = () => { clearTimeout(logTimer); logTimer = setTimeout(logTick, 300); };

tick(); logTick();
setInterval(tick, 1500);
setInterval(logTick, 3000);
