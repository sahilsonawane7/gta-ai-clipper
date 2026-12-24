// Moments page: rank selector for moments waiting for approval (Manual approval mode). Ranked per video by the
// server: rank 1 = best score; ties -> higher AI confidence -> earlier in the video. Nothing is rendered until you press Generate.
(() => {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => window.Shared.esc(s), say = window.Shared.say;
  const hms = (t) => { if (t == null) return "–"; t = Math.round(t); return Math.floor(t / 60) + ":" + String(t % 60).padStart(2, "0"); };
  let data = null, group = "", sel = new Set();
  async function load() {
    if (document.querySelector("input[name=mf]:checked").value !== "waiting") { $("#rkPanel").classList.add("hidden"); return; }
    try { data = await (await fetch("/api/rank?kind=candidates&group=" + encodeURIComponent(group))).json(); } catch (e) { return; }
    $("#rkPanel").classList.toggle("hidden", !data.items.length);
    if (!data.items.length) return;
    group = data.group;
    const gh = data.groups.map((g) => `<option value="${esc(g.id)}" ${g.id === group ? "selected" : ""}>${esc(g.name)} (${g.count})</option>`).join("");
    if ($("#rkGroup").dataset.h !== gh) { $("#rkGroup").dataset.h = gh; $("#rkGroup").innerHTML = gh; }
    const ids = new Set(data.items.map((x) => x.id));
    for (const i of [...sel]) if (!ids.has(i)) sel.delete(i);
    $("#rkNote").textContent = `${data.items.length} waiting · rank ≠ score`;
    $("#rkBody").innerHTML = data.items.map((x) => `<tr class="${sel.has(x.id) ? "on" : ""}" data-id="${x.id}">
      <td><input type="checkbox" ${sel.has(x.id) ? "checked" : ""} ${x.has_raw ? "" : "disabled title=\"The footage is gone\""} aria-label="Select rank ${x.rank}"></td>
      <td><b>#${x.rank}</b></td><td>${x.score ?? "–"}/10</td><td>${x.confidence != null ? Math.round(x.confidence * 100) + "%" : "–"}</td>
      <td>${hms(x.at)}</td><td>${x.duration != null ? x.duration + " s" : "–"}</td><td>${esc(x.category || "")}</td><td>${esc(x.title || "")}</td></tr>`).join("");
    draw();
  }
  function draw() {
    const ranks = data ? data.items.filter((x) => sel.has(x.id)).map((x) => x.rank) : [];
    $("#rkCount").textContent = `${ranks.length} selected` + (ranks.length ? ` (#${ranks.join(", #")})`.slice(0, 80) : "");
    $("#rkGo").disabled = !ranks.length;
  }
  $("#rkGroup").onchange = () => { group = $("#rkGroup").value; sel.clear(); load(); };
  $("#rkBody").onchange = (e) => { const tr = e.target.closest("tr"); if (!tr) return; e.target.checked ? sel.add(tr.dataset.id) : sel.delete(tr.dataset.id); tr.classList.toggle("on", e.target.checked); draw(); };
  $("#rkAll").onclick = () => { data.items.filter((x) => x.has_raw).forEach((x) => sel.add(x.id)); load(); };
  $("#rkNone").onclick = () => { sel.clear(); load(); };
  $("#rkAdd").onclick = async () => {
    const r = await fetch("/api/rank/parse", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({text: $("#rkRanks").value, total: data.items.length})});
    const d = await r.json().catch(() => ({}));
    if (!r.ok) return ($("#rkMsg").textContent = d.detail || "Could not read the ranks");
    const want = new Set(d.ranks); data.items.forEach((x) => { if (want.has(x.rank) && x.has_raw) sel.add(x.id); });
    $("#rkMsg").textContent = ""; load();
  };
  $("#rkRanks").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#rkAdd").click(); });
  $("#rkGo").onclick = async () => {
    const list = data.items.filter((x) => sel.has(x.id));
    if (!confirm(`Make ${list.length} clip${list.length > 1 ? "s" : ""} from these ranks?\n\n` + list.slice(0, 10).map((x) => `#${x.rank}  ${x.score ?? "–"}/10  ${(x.title || "").slice(0, 50)}`).join("\n") +
      (list.length > 10 ? `\n… and ${list.length - 10} more` : "") + `\n\nThe other ${data.items.length - list.length} stay waiting (not rendered).`)) return;
    $("#rkGo").disabled = true;
    try {
      const r = await window.Shared.call("/api/rank/generate", {ids: list.map((x) => x.id)});
      say(`${r.started.length} clip${r.started.length !== 1 ? "s" : ""} started` + (r.failed.length ? `, ${r.failed.length} not: ${r.failed[0].error}` : ""));
      sel.clear();
    } catch (e) { say(e.message); }
    load();
  };
  document.querySelectorAll("input[name=mf]").forEach((r) => r.addEventListener("change", load));
  load(); setInterval(() => { if (!document.hidden && !document.activeElement.closest("#rkPanel")) load(); }, 5000);
})();
