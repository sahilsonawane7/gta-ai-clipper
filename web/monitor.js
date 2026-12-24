// Dashboard: System Status, Live Clips Generated (+ limit) and Live Clip Processing.
// Everything shown comes from the server's real state (/api/status, /api/tracker). A percentage is shown ONLY while
// FFmpeg encodes (measured from its own progress file); every other stage shows its elapsed time + an activity bar.
(() => {
  const $ = (s) => document.querySelector(s);
  if (!$("#smGrid")) return;
  const esc = (s) => window.Shared.esc(s);
  const ago = (t) => { if (!t) return "–"; const s = Date.now() / 1000 - t; return s < 60 ? `${Math.max(0, Math.round(s))} s ago` : s < 3600 ? `${Math.round(s / 60)} min ago` : new Date(t * 1000).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}); };
  const secs = (s) => s < 60 ? `${Math.round(s)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`;
  const KIND = {active: "ok", ready: "ok", running: "ok", delayed: "warn", waiting: "idle", paused: "idle", recovering: "warn", disconnected: "bad", failed: "bad", error: "bad"};
  const WORD = {active: "Active", ready: "Ready", running: "Running", delayed: "Delayed", waiting: "Waiting", paused: "Paused", recovering: "Recovering", disconnected: "Disconnected", failed: "Failed", error: "Error"};
  const item = (label, state, text, title) =>
    `<div class="smi ${KIND[state] || "idle"}" role="listitem" title="${esc(title || text || "")}"><span>${esc(label)}</span><b><i></i>${esc(WORD[state] || state)}</b><small>${esc(text || "")}</small></div>`;
  const val = (label, v, title) => `<div class="smi val" role="listitem" title="${esc(title || "")}"><span>${esc(label)}</span><b>${esc(v)}</b></div>`;

  // ---------------------------------------------------------------- status monitor + live counter (every status poll)
  let lim = null, limDirty = false;
  window.addEventListener("dq-status", (e) => {
    const s = e.detail || {}, r = s.recorder, p = s.pipeline, lc = s.live_clips;
    if (!r || !p) return;
    const lag = r.lag_seconds, res = r.height ? `${r.height}p` + (r.target_height && r.target_height !== r.height ? ` (going to ${r.target_height}p)` : "") : "–";
    const t = p.this_stream;
    $("#smGrid").innerHTML = [
      item("Recording", r.state, r.text),
      item("Moment Detection", p.moment_detection.state, p.moment_detection.text),
      item("Clip Generation", p.clip_generation.state, p.clip_generation.text),
      item("FFmpeg", p.ffmpeg.state, p.ffmpeg.text),
      val("Recording delay", lag == null ? "–" : `${lag.toFixed(0)} s behind live`, r.speed != null ? `Download speed ${(r.speed * 100).toFixed(0)}% of real time` : ""),
      val("Resolution", res, r.auto_quality ? "Automatic quality adaptation is on" : r.auto_quality === false ? "Automatic quality adaptation is off" : ""),
      val("Last recording data", ago(r.last_data)),
      val("Last clip made", ago(p.last_clip_at)),
      val("Clips in progress", String(p.queue)),
      val("This stream", t ? `${t.generated} made · ${t.rejected} rejected · ${t.failed} failed` : "not live", "Generated / rejected (skipped by your filter or the limit) / failed"),
    ].join("");
    $("#smWhen").textContent = "updated " + new Date().toLocaleTimeString([], {hour: "2-digit", minute: "2-digit", second: "2-digit"});
    const rec = (r.recoveries || []).slice(-3).reverse();
    $("#smRec").innerHTML = rec.length ? `<div class="gclabel">Recorder recovery</div>` + rec.map((x) => `<div class="smr"><span>${esc(new Date(x.t * 1000).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}))}</span>${esc(x.text)}</div>`).join("") : "";
    if (lc) {
      $("#lcBig").innerHTML = lc.limit == null ? `<b>${lc.made}</b> <span>/ Unlimited</span>` : `<b>${lc.made}</b> <span>/ ${lc.limit}</span>`;
      $("#lcBarI").style.width = lc.limit ? Math.min(100, Math.round(lc.made / lc.limit * 100)) + "%" : "0%";
      $("#lcCard").classList.toggle("full", !!lc.reached);
      $("#lcInfo").textContent = (lc.limit == null ? "Mode: Unlimited" : `Remaining: ${lc.remaining} · Mode: Limited`) +
        (lc.in_progress ? ` · ${lc.in_progress} being made` : "") + (lc.reached ? " · LIMIT REACHED - still recording, new moments are not rendered" : "");
      const v = lc.limit == null ? "unlimited" : (["5", "10", "15", "20", "30", "50"].includes(String(lc.limit)) ? String(lc.limit) : "custom");
      if (!limDirty) { $("#lcSel").value = v; $("#lcCustom").value = lc.limit || 25; $("#lcCustomRow").classList.toggle("hidden", v !== "custom"); }
      lim = v;
    }
  });
  const limChanged = () => { limDirty = true; $("#lcCustomRow").classList.toggle("hidden", $("#lcSel").value !== "custom"); $("#lcSave").disabled = false; };
  $("#lcSel").onchange = limChanged; $("#lcCustom").oninput = limChanged;
  $("#lcSave").onclick = async () => {
    const v = $("#lcSel").value, changes = {"live_filter.max_clips": v};
    if (v === "custom") changes["live_filter.custom_max_clips"] = Number($("#lcCustom").value);
    const r = await fetch("/api/settings", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({changes})});
    const d = await r.json().catch(() => ({}));
    if (!r.ok || d.ok === false) return window.Shared.say("Not saved: " + (d.errors ? Object.values(d.errors).join(" · ") : d.detail || r.statusText));
    limDirty = false; $("#lcSave").disabled = true;
    window.Shared.say("Live clip limit saved - applies now");
  };

  // ---------------------------------------------------------------- Live Clip Processing (own poll, 2 s while visible)
  const PROV = {gemini: "Gemini", chatgpt: "ChatGPT (fallback)"};
  const FEED = {Detected: "", Processing: "busy", Rendering: "busy", "Waiting for approval": "warn", Completed: "ok", Failed: "bad", Rejected: "dim", Duplicate: "dim", "Limit reached": "warn", Cancelled: "dim"};
  function task(t) {
    const measured = t.pct_measured && t.pct != null;
    const pct = measured ? Math.min(99, Math.floor(t.pct * 100)) : null;           // 100% only when it is really Ready
    const steps = t.steps.map((n, i) => `<span class="${i < t.step ? "done" : i === t.step ? "now" : ""}">${esc(n)}</span>`).join("");
    return `<div class="lpt">
      <div class="lph"><b>${esc(t.title)}</b><span class="muted small">${t.source === "live" ? "Live" : "Finished video"}${t.score != null ? ` · ${t.score}/10` : ""}${t.provider ? ` · ${esc(PROV[t.provider] || t.provider)}` : ""}</span></div>
      <div class="lpsteps">${steps}</div>
      <div class="lpbar ${measured ? "" : "indet"}" role="progressbar" aria-label="${esc(t.stage)}" ${measured ? `aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100"` : ""}><i style="${measured ? `width:${pct}%` : ""}"></i></div>
      <div class="lpf muted small"><span>${esc(t.stage)}${t.detail ? " - " + esc(t.detail) : ""}</span><span>${measured ? `${pct}% encoded · ` : ""}${secs(t.elapsed)}${t.eta != null ? ` · about ${secs(t.eta)} left` : ""}</span></div>
    </div>`;
  }
  async function track() {
    if (document.hidden) return;
    let d; try { d = await (await fetch("/api/tracker")).json(); } catch (e) { return; }
    $("#lpCount").textContent = d.tasks.length ? `${d.tasks.length} in progress` : "Nothing in progress";
    const failed = (d.failed || []).slice(0, 2).map((f) => `<div class="lpt bad"><div class="lph"><b>${esc(f.title || f.id)}</b><span class="muted small">Failed</span></div><div class="muted small">${esc(f.error || "")} <a href="/queue.html">Retry in Queue ›</a></div></div>`).join("");
    const html = (d.tasks.map(task).join("") || `<div class="muted small">No clip is being processed right now.</div>`) + failed;
    if ($("#lpTasks").dataset.h !== html) { $("#lpTasks").dataset.h = html; $("#lpTasks").innerHTML = html; }
    const feed = d.feed.map((f) => `<div class="lpc" title="${esc(f.why)}"><span class="muted">${esc(new Date(f.at * 1000).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}))}</span>` +
      `<b>${f.score != null ? f.score + "/10" : "–"}</b><span class="lpcat">${esc(f.category || f.trigger || "")}</span><span class="lpt2">${esc(f.title || f.why || "")}</span>` +
      `<i class="${FEED[f.status] || ""}">${esc(f.status)}</i></div>`).join("") || `<div class="muted small">No candidates in the last 6 hours.</div>`;
    if ($("#lpFeed").dataset.h !== feed) { $("#lpFeed").dataset.h = feed; $("#lpFeed").innerHTML = feed; }
  }
  track(); setInterval(track, 2000);
})();
