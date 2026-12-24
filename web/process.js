// Processing display for "Clip It Now" (one live clip) and finished videos (link / file / upload).
// Every number comes from /api/process (real finished work) - nothing is faked here.
(() => {
  const $ = (s) => document.querySelector(s);
  const IC = (n) => Shared.icon(n);
  ["#linkPop", "#proc", "#linkBtn"].forEach((s) => { const e = $(s); if (e) e.innerHTML = e.innerHTML.replace(/ICON_(\w+)/g, (m, n) => IC(n)); });
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
  const clock = (s) => { s = Math.max(0, Math.round(s || 0)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
    return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(x).padStart(2, "0"); };

  let watch = null;          // {id} = one Clip It clip, {video:true} = finished video
  let open = false, timer = null, last = null, doneShown = "";
  const T0 = {};             // job id -> when Clip It was pressed (shows elapsed before the server knows)

  function show(w) { watch = w; open = true; $("#proc").classList.remove("hidden"); $("#procMini").classList.add("hidden"); tick(); }
  function minimise() { open = false; $("#proc").classList.add("hidden"); if (last && last.status === "running") $("#procMini").classList.remove("hidden"); }
  function hideAll() { open = false; $("#proc").classList.add("hidden"); $("#procMini").classList.add("hidden");
    if (last) localStorage.setItem("procHidden", key(last)); }
  const key = (v) => v ? (v.kind + ":" + (v.id || v.source) + ":" + v.status) : "";

  async function tick() {
    clearTimeout(timer);
    if (!watch) return;
    let r;
    try { r = await api("/api/process" + (watch.id ? "?id=" + encodeURIComponent(watch.id) : "")); }
    catch (e) { timer = setTimeout(tick, 3000); return; }
    const v = r.view;
    last = v;
    if (!v) { if (!watch.id) { $("#proc").classList.add("hidden"); $("#procMini").classList.add("hidden"); } timer = setTimeout(tick, 4000); return; }
    draw(v, r.live);
    if (v.status === "running") timer = setTimeout(tick, open ? 1000 : 2500);
    else { $("#procMini").classList.add("hidden"); finished(v); }
  }

  function draw(v, live) {
    const pct = Math.round(v.pct * 1000) / 10;
    $("#pKind").textContent = v.kind === "job" ? "Clip It · from the live stream" : "Finished video";
    $("#pTitle").textContent = v.title || "";
    $("#pThumb").style.backgroundImage = v.thumb ? `url("${v.thumb}")` : "";
    $("#pThumb").innerHTML = v.thumb ? "" : IC(v.kind === "job" ? "live" : "film");
    const st = {running: ["Processing", "run"], done: ["Finished", "ok"], failed: ["Failed", "bad"], cancelled: ["Cancelled", "off"]}[v.status];
    $("#pStatus").textContent = st[0]; $("#pStatus").className = "pchip " + st[1];
    $("#pPct").textContent = (v.status === "done" ? 100 : pct.toFixed(pct < 10 ? 1 : 0)) + "%";
    $("#pStage").textContent = v.status === "running" ? `Stage ${v.stage} of ${v.stages.length} · ${v.stages[v.stage - 1]}` : "";
    const bar = $("#pBar");
    bar.className = "xbar big " + (v.status === "running" ? "live" : st[1]) + (bar.dataset.drawn ? "" : " noanim");
    bar.dataset.drawn = "1";
    bar.querySelector("i").style.width = (v.status === "done" ? 100 : pct) + "%";
    $("#pStep").textContent = v.status === "running" ? (v.step || "") : "";
    $("#pFound").textContent = v.found == null ? "-" : v.found;
    $("#pMade").textContent = v.generated + (v.failed ? ` (${v.failed} failed)` : "");
    $("#pTime").textContent = clock(v.elapsed);
    $("#pLeft").textContent = v.status !== "running" ? "-" : v.eta ? "~" + clock(v.eta) : "working…";
    const skip = new Set(v.skipped || []);
    $("#pStages").innerHTML = v.stages.map((n, i) => {
      const k = i + 1;
      let c = k < v.stage ? "done" : k === v.stage ? (v.status === "running" ? "now" : v.status === "done" ? "done" : "bad") : "";
      if (v.status === "done") c = "done";
      if (skip.has(k)) c = "skip";
      return `<li class="${c}"><span class="dot"></span>${esc(n)}${skip.has(k) ? ' <span class="muted small">(not needed)</span>' : ""}</li>`;
    }).join("");
    $("#pErr").textContent = v.status === "failed" ? (v.error || "Something went wrong") : "";
    drawDl(v);
    const pl = $("#pLive");
    if (live && v.kind === "job") {
      pl.classList.remove("hidden");
      pl.innerHTML = `${IC("live")} <b>Live clipping is on</b> - ${esc(live.doing)} · ${live.made} clips made this stream` +
        (live.working ? ` · ${live.working} being made` : "") + `<div class="small muted">The stream is never slowed down - clipping runs next to it.</div>`;
    } else pl.classList.add("hidden");
    const show = (id, on) => $(id).classList.toggle("hidden", !on);
    show("#pCancel", v.can_cancel);
    show("#pRetry", v.status === "failed" && v.kind === "job");
    show("#pResume", v.can_resume && v.kind === "video");
    $("#pResume").innerHTML = IC("replay") + (v.interrupted || v.status === "cancelled" ? " Resume" : " Retry (keeps the finished parts)");
    show("#pView", (v.ready_ids || []).length > 0);
    $("#pView").innerHTML = IC("clips") + (v.kind === "job" ? " Open the clip" : ` View ${v.ready_ids.length} clip${v.ready_ids.length === 1 ? "" : "s"}`);
    $("#mPct").textContent = pct.toFixed(0) + "%";
    $("#mStage").textContent = v.stages[v.stage - 1];
  }

  const mb = (b) => b >= 1e9 ? (b / 1e9).toFixed(2) + " GB" : (b / 1e6).toFixed(b < 1e7 ? 1 : 0) + " MB";
  function drawDl(v) {                       // download progress, separate from the analysis progress
    const box = $("#pDl"), d = v.dl;
    if (!d || v.kind !== "video") { box.classList.add("hidden"); return; }
    box.classList.remove("hidden");
    const now = d.now, full = d.full_bytes, tot = d.total_bytes || 0;
    const share = full ? (tot / full * 100) : null;
    box.innerHTML = `<div class="dlhead"><span>${IC("upload")} <b>Downloaded</b> ${mb(tot)}${full ? ` of the full video's ~${mb(full)} <span class="dlpct">(${share < 10 ? share.toFixed(1) : share.toFixed(0)} %)</span>` : ""}</span>
        <span class="muted small">${Object.entries(d.parts || {}).map(([k, b]) => k === "audio" ? "audio " + mb(b) : k === "frames" ? "144p frames " + mb(b) : null).filter(Boolean).join(" · ")}${
          Object.keys(d.parts || {}).some((k) => k.startsWith("sec:")) ? " · clip parts " + mb(Object.entries(d.parts).filter(([k]) => k.startsWith("sec:")).reduce((s, [, b]) => s + b, 0)) : ""}</span></div>` +
      (now ? `<div class="small">Downloading now: <b>${esc(now.what)}</b> · ${mb(now.done)}${now.total ? " of " + mb(now.total) : ""}${now.eta ? " · ~" + clock(now.eta) + " left" : ""}</div>
        <div class="xbar dl"><i style="width:${now.total ? Math.min(100, now.done / now.total * 100) : 30}%"></i></div>` : "") +
      (d.notes || []).map((n) => `<div class="small dlnote">${esc(n)}</div>`).join("");
  }

  // "requested vs made" - in plain words
  function quantityNote(v) {
    if (v.requested == null) return "";
    const ms = v.min_score != null ? `${v.min_score}/10` : "the quality bar", n = v.generated, w = (v.weak || []).length;
    let t;
    if (v.below) t = `<b>${n}</b> clip${n === 1 ? "" : "s"} made. <b>${v.below}</b> of them ${v.below === 1 ? "is" : "are"} under your minimum of ${ms}, so look at ${v.below === 1 ? "it" : "them"} and Reject what you don't want.`;
    else if (v.requested === "auto") t = `Auto: the AI decided this video has <b>${n}</b> clip${n === 1 ? "" : "s"} worth making (score ${ms} or better).`;
    else if (n < v.requested) t = `You asked for <b>${v.requested}</b> clips. Only <b>${n}</b> moment${n === 1 ? " was" : "s were"} good enough (score ${ms} or better), so ${n} ${n === 1 ? "was" : "were"} made - no weak filler clips.`;
    else t = `You asked for <b>${v.requested}</b> clips: <b>${n}</b> made.`;
    if (w) t += ` ${w} candidate${w === 1 ? " was" : "s were"} checked and skipped as too weak (Queue > Skipped - you can still make ${w === 1 ? "it" : "them"}).`;
    return `<div class="small qnote">${t}</div>`;
  }

  function finished(v) {
    const d = $("#pDone");
    if (v.status === "done") {
      d.classList.remove("hidden");
      const none = v.kind !== "job" && !v.generated && !v.failed;
      d.innerHTML = none ? `${IC("x")} <b>No clips were made.</b> ${v.best_score != null && v.min_score != null && v.best_score < v.min_score ? `The best moment scored ${v.best_score}/10 and your minimum is ${v.min_score}/10. To get clips from this video, lower the minimum score in Clip Generation Settings and paste the link again.` : "The app found no good moment in this video."}` + quantityNote(v) : `${IC("check")} <b>Done!</b> ${v.kind === "job" ? "Your clip is ready." : `${v.generated} clip${v.generated === 1 ? "" : "s"} ready in your gallery.`}` +
        (v.kind === "video" ? quantityNote(v) : "");
      const k = key(v);
      if (doneShown !== k && localStorage.getItem("procHidden") !== k) {
        doneShown = k;
        toast(v.kind === "job" ? "Clip ready!" : none ? "No clips were made" : `${v.generated} clip${v.generated === 1 ? "" : "s"} ready!`);
        if (!open) show(watch);              // bring the result up
        pollClips && pollClips();
      }
    } else d.classList.add("hidden");
  }

  async function viewClips() {
    const v = last; if (!v) return;
    hideAll();
    if (v.kind === "job") { openClip(v.ids[0]); return; }
    const r = document.querySelector("input[name=f][value=new]"); if (r) { r.checked = true; }
    await pollClips();
    const grid = document.querySelector("#grid");
    if (grid) grid.scrollIntoView({behavior: "smooth", block: "start"});
  }

  // ---------------------------------------------------------------- buttons
  $("#pMin").onclick = minimise;
  $("#procMini").onclick = () => show(watch || {video: true});
  $("#pClose").onclick = () => (last && last.status === "running") ? minimise() : hideAll();
  $("#pView").onclick = viewClips;
  $("#pCancel").onclick = async () => {
    if (!confirm("Cancel processing?\n\nClips that are already finished stay in your gallery.\nAre you sure?")) return;
    try {
      if (last.kind === "job") await api(`/api/clip/${last.id}/cancel`, {});
      else await api("/api/offline/cancel", {});
      toast("Cancelling…"); tick();
    } catch (e) { toast(e.message); }
  };
  $("#pRetry").onclick = async () => { try { await api("/api/queue/retry", {id: last.id, what: "job"}); toast("Trying again"); doneShown = ""; tick(); } catch (e) { toast(e.message); } };
  $("#pResume").onclick = async () => { try { await api("/api/offline/resume", {}); toast("Continuing where it stopped"); doneShown = ""; show({video: true}); } catch (e) { toast(e.message); } };

  // Clip It Now -> show the processing display for that clip
  $("#clipNow").onclick = async () => {
    const b = $("#clipNow"); b.disabled = true;
    try {
      const r = await api("/api/clip-now", {});
      doneShown = "";
      show({id: r.id});
    } catch (e) { toast(e.message); }
    finally { setTimeout(() => b.disabled = false, 1500); }
  };

  // Finished video: link / path / upload
  const linkPop = $("#linkPop");
  $("#linkBtn").onclick = () => { linkPop.classList.remove("hidden"); $("#linkErr").textContent = ""; $("#offSrc").focus(); };
  $("#linkClose").onclick = () => linkPop.classList.add("hidden");
  async function start(src) {
    $("#linkErr").textContent = "";
    const body = {source: src, language: $("#offLang").value || null, read_all: $("#offAll").checked};   // the number of clips = saved Clip Generation Settings
    const r = await api("/api/offline", body);
    linkPop.classList.add("hidden");
    if (r.live) { toast("That stream is LIVE - live clipping is now watching it"); return; }
    doneShown = ""; localStorage.removeItem("procHidden");
    show({video: true});
  }
  $("#offGo").onclick = async () => {
    const src = $("#offSrc").value.trim();
    if (!src) { $("#linkErr").textContent = "Paste a video link or a file path first"; return; }
    try { await start(src); } catch (e) {
      $("#linkErr").innerHTML = esc(e.message) + (/^https?:/.test(src) ? "<br><b>You can still clip it:</b> download the video and press <b>Upload the file</b>." : "");
    }
  };
  $("#offSrc").onkeydown = (e) => { if (e.key === "Enter") $("#offGo").click(); };
  $("#offFile").onchange = () => {
    const f = $("#offFile").files[0]; if (!f) return;
    const bar = $("#upBar"); bar.classList.remove("hidden");
    const x = new XMLHttpRequest();
    x.open("POST", "/api/offline/upload?name=" + encodeURIComponent(f.name));
    x.upload.onprogress = (e) => { if (e.lengthComputable) { const p = e.loaded / e.total * 100;
      bar.querySelector("i").style.width = p + "%"; bar.querySelector("span").textContent = `Uploading ${p.toFixed(0)}% (${(e.loaded / 1e9).toFixed(2)} of ${(e.total / 1e9).toFixed(2)} GB)`; } };
    x.onload = async () => {
      bar.classList.add("hidden"); $("#offFile").value = "";
      let d = {}; try { d = JSON.parse(x.responseText); } catch (e) {}
      if (x.status !== 200) { $("#linkErr").textContent = d.detail || "Upload failed"; return; }
      try { await start(d.path); } catch (e) { $("#linkErr").textContent = e.message; }
    };
    x.onerror = () => { bar.classList.add("hidden"); $("#linkErr").textContent = "Upload failed - is the app still running?"; };
    x.send(f);
  };

  // STOP clip generation (everything) / Resume
  let stopped = false;
  function drawStop() {
    const b = $("#genStop");
    b.classList.toggle("on", stopped);
    const lb = stopped ? "play|Resume clip generation|New clips are paused" : "stop|Stop clip generation|Finished clips keep working";
    if (b.dataset.lb !== lb) { const [ic, t, sub] = lb.split("|"); b.innerHTML = `<span class="sbi">${Shared.icon(ic, "bi")}</span><span class="sbt">${t}<small>${sub}</small></span>`; b.dataset.lb = lb; b.dataset.icd = "1"; }
    $("#clipNow").disabled = stopped; $("#linkBtn").disabled = stopped;
    $("#clipNow").title = stopped ? "Clip generation is stopped - press Resume first" : "Clips the best moment still in the live stream buffer";
  }
  async function pollStop() { try { stopped = !!(await api("/api/status")).gen_stopped; drawStop(); } catch (e) {} setTimeout(pollStop, 5000); }
  $("#genStop").onclick = async () => {
    if (!stopped) {
      if (!confirm(`Stop clip generation?

- the finished-video run stops
- clips that are still being made are cancelled (Queue > Retry brings one back)
- no new clips (live or video) until you press Resume

Finished clips, editing and re-rendering keep working.
Are you sure?`)) return;
      try { const r = await api("/api/generation/stop", {}); stopped = true; drawStop(); toast(`Stopped - ${r.cancelled} clips cancelled`); tick(); } catch (e) { toast(e.message); }
    } else {
      try { await api("/api/generation/resume", {}); stopped = false; drawStop(); toast("Clip generation is on again"); } catch (e) { toast(e.message); }
    }
  };
  pollStop();

  // on page load: a finished video still working (or stopped half-way) -> show the small pill
  (async () => {
    try {
      const r = await api("/api/process");
      const v = r.view;
      if (!v) return;
      last = v; watch = {video: true};
      if (new URLSearchParams(location.search).get("proc")) { show(watch); return; }
      if (v.status === "running") { $("#procMini").classList.remove("hidden"); draw(v, r.live); tick(); }
      else if (localStorage.getItem("procHidden") !== key(v) && (v.status === "failed" || (v.status === "done" && v.kind === "video" && !v.generated && !v.failed))) { draw(v, r.live); show(watch); }
    } catch (e) {}
  })();
})();
