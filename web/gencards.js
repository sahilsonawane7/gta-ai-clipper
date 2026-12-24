// Dashboard cards: "Clip Generation Settings" (finished videos) and "Live Clip Quality Filter" (live).
// Both save through /api/settings - the same saved values the Settings page shows. Never mixed.
(() => {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
  const QN = {auto: "Auto (AI decides)", custom: "Custom"};
  let saved = null, dirtyF = false, dirtyL = false;

  const qtyText = (f) => f.quantity === "auto" ? "Auto (AI decides)" : `up to ${f.count} clip${f.count === 1 ? "" : "s"}${f.quantity === "custom" ? " (custom)" : ""}`;

  function draw(p) {
    const f = p.finished, l = p.live, st = p.live_stats;
    if (!dirtyF) {
      $("#gcQty").value = f.quantity; $("#gcCustom").value = f.custom_count;
      $("#gcCustomRow").classList.toggle("hidden", f.quantity !== "custom");
    }
    $("#gcFinNow").innerHTML = `${IC("settings")}<span>Saved: <b>${esc(qtyText(f))}</b> · Duration: ${f.min_seconds}–${f.max_seconds} s · Score: ≥ ${f.min_score}/10${f.make_weak ? ", weaker ones too if needed" : ""}` +
      ` · Duplicates ${f.avoid_duplicates ? "avoided" : "allowed"}</span><a class="gmore" href="/settings.html#finished">More Settings ›</a>`;
    const oq = $("#offQty"); if (oq) oq.textContent = qtyText(f) + " (saved setting)";
    if (!dirtyL) {
      $("#gcScore").value = String(l.min_score); $("#gcStrict").checked = l.strict;
    }
    $("#gcStrictTxt").textContent = $("#gcStrict").checked ? "ON" : "OFF";
    $("#gcLiveNow").innerHTML = `${IC("settings")}<span>Saved: <b>${l.strict ? `only ${l.min_score}/10${l.min_score < 10 ? " or 10/10" : ""}` : "Strict OFF - every candidate"}</b>` +
      ` · Cooldown: ${l.cooldown_seconds ? l.cooldown_seconds + " s" : "off"} · Duplicate filter: ${l.avoid_duplicates ? "ON" : "OFF"}` +
      ` · ${l.min_seconds}–${l.max_seconds} s</span><a class="gmore" href="/settings.html#livefilter">More Settings ›</a>`;
    const nums = st.live ? `<span>${st.scored} scored</span><span class="ok">${st.passed} passed</span><span>${st.skipped} skipped</span>` +
      (st.waiting ? `<span>${st.waiting} being checked</span>` : "") + (st.best != null ? `<span>best ${st.best}/10</span>` : "") : "";
    $("#gcLiveStat").innerHTML = `<div class="gcmsg ${st.live ? "on" : ""}">${esc(st.message)}</div>${nums ? `<div class="gcnums">${nums}</div>` : ""}` +
      (st.live && st.recent_skips.length ? `<div class="muted small">Last skipped: ${st.recent_skips.map((s) => `${s.score ?? "?"}/10 (${esc(s.why)})`).map(esc).join(" · ")}</div>` : "");
    $("#gcFinSave").disabled = !dirtyF; $("#gcLiveSave").disabled = !dirtyL;
    chips();
  }
  // the chips = the choices of #gcQty (which keeps the value the save code reads)
  function chips() {
    const v = $("#gcQty").value;
    document.querySelectorAll("#gcChips [data-q]").forEach((b) => { const on = b.dataset.q === v; b.classList.toggle("on", on); b.setAttribute("aria-checked", on); });
  }
  document.querySelectorAll("#gcChips [data-q]").forEach((b) => b.onclick = () => {
    $("#gcQty").value = b.dataset.q; $("#gcQty").onchange();
    if (b.dataset.q === "custom") $("#gcCustom").focus();
  });

  async function load() {
    try { saved = await api("/api/prefs"); draw(saved); } catch (e) { /* app restarting */ }
  }

  async function save(changes, which) {
    try {
      const r = await fetch("/api/settings", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({changes})});
      const d = await r.json();
      if (!r.ok) {
        const errs = d.errors ? Object.values(d.errors).join(" · ") : (d.detail || r.statusText);
        return toast("Not saved: " + errs);
      }
      if (which === "f") dirtyF = false; else dirtyL = false;
      await load();
      toast(which === "f" ? `Saved: ${qtyText(saved.finished)} for finished videos` :
        `Saved: live filter ${saved.live.strict ? saved.live.min_score + "/10, Strict ON" : "Strict OFF"}`);
    } catch (e) { toast("Not saved: " + e.message); }
  }

  $("#gcQty").onchange = () => { dirtyF = true; $("#gcCustomRow").classList.toggle("hidden", $("#gcQty").value !== "custom"); draw(saved); };
  $("#gcCustom").oninput = () => { dirtyF = true; draw(saved); };
  $("#gcFinSave").onclick = () => {
    const q = $("#gcQty").value, ch = {"finished.quantity": q};
    if (q === "custom") {
      const n = Number($("#gcCustom").value);
      if (!Number.isInteger(n) || n < 1 || n > 50) return toast("Custom: write a whole number from 1 to 50");
      ch["finished.custom_count"] = n;
    }
    save(ch, "f");
  };
  $("#gcScore").onchange = () => { dirtyL = true; draw(saved); };
  $("#gcStrict").onchange = () => { dirtyL = true; draw(saved); };
  $("#gcLiveSave").onclick = () => save({"live_filter.min_score": Number($("#gcScore").value), "live_filter.strict": $("#gcStrict").checked}, "l");

  load();
  setInterval(() => { if (!document.hidden) load(); }, 5000);   // Settings page changes show up here by themselves
})();
