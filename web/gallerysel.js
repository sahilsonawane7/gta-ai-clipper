// Gallery: select clips by rank (or by clicking), then Download selected (one ZIP, files named by rank) or Delete selected.
// Ranks come from the server (/api/rank) so they are the same everywhere; rank is the place by score, not the score.
(() => {
  const $ = (s) => document.querySelector(s);
  let on = false, ranked = [], byId = new Map(), sel = new Set();
  const grid = $("#grid");

  async function loadRanks() {
    try { const r = await (await fetch("/api/rank?kind=clips")).json(); ranked = r.items; byId = new Map(ranked.map((x) => [x.id, x])); }
    catch (e) { ranked = []; byId = new Map(); }
    $("#gsTotal").textContent = ranked.length;
    for (const id of [...sel]) if (!byId.has(id)) sel.delete(id);      // deleted meanwhile
    paint();
  }
  function paint() {
    if (!on) return;
    grid.querySelectorAll(".tile").forEach((t) => {
      const r = byId.get(t.dataset.id);
      t.classList.toggle("gsel", sel.has(t.dataset.id));
      t.classList.toggle("gsoff", !r);                                  // not finished yet: can't be selected
      let b = t.querySelector(".gsrankb");
      if (r && !b) { b = document.createElement("div"); b.className = "gsrankb"; t.querySelector(".th").appendChild(b); }
      if (b && !r) { b.remove(); b = null; }
      if (b) { b.textContent = "#" + r.rank; b.title = `Rank ${r.rank} of ${ranked.length} (score ${r.score ?? "–"}/10)`; }
      t.setAttribute("aria-selected", sel.has(t.dataset.id) ? "true" : "false");
    });
    const n = sel.size, list = [...sel].map((id) => byId.get(id)).filter(Boolean).sort((a, b) => a.rank - b.rank);
    $("#gsCount").textContent = `${n} selected` + (n ? ` (ranks ${shortRanks(list.map((x) => x.rank))})` : "");
    $("#gsDl").disabled = $("#gsDel").disabled = !n;
  }
  const shortRanks = (rs) => {
    const out = []; let a = null, b = null;
    for (const r of rs) { if (a == null) { a = b = r; } else if (r === b + 1) b = r; else { out.push(a === b ? a : `${a}-${b}`); a = b = r; } }
    if (a != null) out.push(a === b ? a : `${a}-${b}`);
    return out.join(", ");
  };
  function setOn(v) {
    on = v; document.body.classList.toggle("gselecting", on);
    $("#gsBar").classList.toggle("hidden", !on);
    if (!on) { sel.clear(); grid.querySelectorAll(".gsrankb").forEach((b) => b.remove()); grid.querySelectorAll(".gsel").forEach((t) => t.classList.remove("gsel")); }
    else loadRanks();
  }
  $("#gsOn").onclick = () => setOn(!on);
  $("#gsOff").onclick = () => setOn(false);
  // in select mode a click on a card selects it (instead of opening the editor)
  grid.addEventListener("click", (ev) => {
    if (!on) return;
    const t = ev.target.closest(".tile"); if (!t) return;
    ev.stopPropagation(); ev.preventDefault();
    if (!byId.has(t.dataset.id)) return msg("Only finished clips can be selected.");
    sel.has(t.dataset.id) ? sel.delete(t.dataset.id) : sel.add(t.dataset.id); paint();
  }, true);
  new MutationObserver(() => paint()).observe(grid, {childList: true});
  const msg = (t) => { $("#gsMsg").textContent = t; };
  $("#gsAdd").onclick = async () => {
    const r = await fetch("/api/rank/parse", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({text: $("#gsRanks").value, total: ranked.length})});
    const d = await r.json().catch(() => ({}));
    if (!r.ok) return msg(d.detail || "Could not read the ranks");
    const want = new Set(d.ranks);
    ranked.forEach((x) => { if (want.has(x.rank)) sel.add(x.id); });
    msg(`Selected ranks ${shortRanks(d.ranks)} (${d.ranks.length} clip${d.ranks.length > 1 ? "s" : ""}).`); paint();
  };
  $("#gsRanks").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#gsAdd").click(); });
  $("#gsAll").onclick = () => { ranked.forEach((x) => sel.add(x.id)); paint(); };
  $("#gsNone").onclick = () => { sel.clear(); msg(""); paint(); };
  $("#gsDl").onclick = async () => {
    const list = [...sel].map((id) => byId.get(id)).filter(Boolean).sort((a, b) => a.rank - b.rank);
    if (!confirm(`Download ${list.length} clip${list.length > 1 ? "s" : ""} as one ZIP?\n\n` +
      list.slice(0, 8).map((x) => `#${x.rank}  ${x.score ?? "–"}/10  ${(x.title || "").slice(0, 50)}`).join("\n") +
      (list.length > 8 ? `\n… and ${list.length - 8} more` : "") + "\n\nFiles are named by rank (01 - title.mp4). The videos are not changed.")) return;
    $("#gsDl").disabled = true; msg("Packing the videos…");
    try {
      const r = await fetch("/api/clips/download", {method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({ids: list.map((x) => x.id), ranks: Object.fromEntries(list.map((x) => [x.id, x.rank]))})});
      if (!r.ok) { const d = await r.json().catch(() => ({})); throw new Error(d.detail || r.statusText); }
      const blob = await r.blob(), a = document.createElement("a");
      const name = (r.headers.get("content-disposition") || "").match(/filename="?([^"]+)"?/);
      a.href = URL.createObjectURL(blob); a.download = name ? name[1] : "DrekQuel clips.zip"; document.body.appendChild(a); a.click();
      setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 4000);
      msg(`Downloaded ${list.length} clip${list.length > 1 ? "s" : ""} (${(blob.size / 1e6).toFixed(0)} MB).`);
    } catch (e) { msg("Download failed: " + e.message); }
    paint();
  };
  $("#gsDel").onclick = () => {
    const list = [...sel].map((id) => (typeof clips !== "undefined" ? clips : []).find((c) => c.id === id) || {id, title: (byId.get(id) || {}).title, score: (byId.get(id) || {}).score});
    deleteClips(list);
  };
  window.GSel = {after: (r) => { r.deleted.forEach((x) => sel.delete(x.id)); if (on) loadRanks(); }};
})();
