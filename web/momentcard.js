// Dashboard "Moment Detection" card. Same saved values as Settings > Moment Detection Settings
// (the minimum score / Strict ARE the live filter's and the finished videos' own - no third threshold).
(() => {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => window.Shared.esc(s);
  let st = null, dirty = {}, cats = null;
  const who = () => document.querySelector("input[name=mdWho]:checked").value;
  const key = {live: ["live_filter.min_score", "live_filter.strict", "moments.live_mode"],
               finished: ["finished.min_score", "finished.strict", "moments.finished_mode"]};
  const cur = (w) => ({min: dirty[key[w][0]] ?? st[w + "_min"], strict: dirty[key[w][1]] ?? st[w + "_strict"], mode: dirty[key[w][2]] ?? st[w + "_mode"]});

  function draw() {
    if (!st) return;
    $("#mdState").textContent = st.status;
    $("#mdState").classList.toggle("on", st.live);
    $("#mdNums").innerHTML = [["Detected", st.detected], ["Approved", st.approved], ["Clips made", st.generated], ["Waiting", st.waiting]]
      .map(([l, n]) => `<div><b>${n}</b><span>${l}</span></div>`).join("") + `<small class="muted">last 24 h</small>`;
    const on = new Set(cats || st.categories.filter((c) => c.on).map((c) => c.id));
    $("#mdCats").innerHTML = st.categories.map((c) => `<label class="mdcat ${on.has(c.id) ? "on" : ""}"><input type="checkbox" value="${c.id}" ${on.has(c.id) ? "checked" : ""}>${esc(c.label)}</label>`).join("");
    const c = cur(who());
    $("#mdMin").value = Math.max(5, Math.min(10, Math.round(c.min))); $("#mdMinTxt").textContent = c.min + "/10";
    $("#mdStrict").checked = !!c.strict; $("#mdMode").value = c.mode;
    $("#mdSave").disabled = !Object.keys(dirty).length && !cats;
    $("#mdWait").textContent = st.waiting ? `(${st.waiting} waiting)` : "";
    $("#mdRecent").innerHTML = st.recent.length ? `<div class="gclabel">Recent moments</div>` + st.recent.map((m) =>
      `<a class="mdm" href="/moments.html?show=all"><span class="msc">${m.score ?? "–"}</span><b>${esc(m.category_label || "Moment")}</b><span class="mt">${esc(m.title || m.why)}</span><i class="${m.state === "ready" ? "ok" : m.state === "skipped" ? "bad" : ""}">${m.state === "candidate" ? "waiting" : m.state === "skipped" ? "rejected" : m.state === "ready" ? "clip" : "making"}</i></a>`).join("")
      : `<div class="muted small">No moments in the last 24 hours yet.</div>`;
  }
  async function load() {
    try { st = await (await fetch("/api/moments/stats")).json(); draw(); } catch (e) { /* app restarting */ }
  }
  const mark = (k, v, saved) => { if (v === saved) delete dirty[k]; else dirty[k] = v; draw(); };
  $("#mdCats").onchange = () => { cats = [...document.querySelectorAll("#mdCats input:checked")].map((x) => x.value); draw(); };
  $("#mdAll").onclick = () => { cats = st.categories.map((c) => c.id); draw(); };
  $("#mdNone").onclick = () => { cats = []; draw(); };
  document.querySelectorAll("input[name=mdWho]").forEach((r) => r.onchange = draw);
  $("#mdMin").oninput = () => { const w = who(); mark(key[w][0], Number($("#mdMin").value), st[w + "_min"]); };
  $("#mdStrict").onchange = () => { const w = who(); mark(key[w][1], $("#mdStrict").checked, st[w + "_strict"]); };
  $("#mdMode").onchange = () => { const w = who(); mark(key[w][2], $("#mdMode").value, st[w + "_mode"]); };
  $("#mdSave").onclick = async () => {
    const changes = {...dirty};
    if (cats) changes["moments.categories"] = cats;
    if (cats && !cats.length && !confirm("Are you sure? With every category off, the app makes NO clips by itself (F9 / Clip It Now still work).")) return;
    const r = await fetch("/api/settings", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({changes})});
    const d = await r.json().catch(() => ({}));
    if (!r.ok) return window.Shared.say("Not saved: " + (d.errors ? Object.values(d.errors).join(" · ") : d.detail || r.statusText));
    dirty = {}; cats = null; await load(); window.Shared.say("Moment Detection saved");
  };
  load();
  setInterval(() => { if (!document.hidden && !Object.keys(dirty).length && !cats) load(); }, 5000);
})();
