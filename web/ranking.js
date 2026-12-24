// Ranking video: topic -> proposed clips -> your changes -> a new clip. Nothing is uploaded here.
const $ = (s) => document.querySelector(s);
const {call, say, esc} = window.Shared;
const IDEAS = ["funniest moments", "biggest fails", "craziest police chases", "best escapes", "most shocking moments", "funniest NPCs"];
let S = null, L = [], topic = "", poll = 0;
const msg = (t, bad) => { $("#rkMsg").textContent = t; $("#rkMsg").classList.toggle("bad", !!bad); };
const old = (e) => /not found|^404/i.test(e.message || "") ? "The ranking maker starts after the app has been restarted." : e.message;

function draw() {
  $("#rkPlan").hidden = !L.length;
  $("#rkList").innerHTML = L.map((x, i) => `<li data-i="${i}"><span class="n">${i + 1}</span><img src="/media/${encodeURIComponent(x.id)}/thumb.jpg" alt="" loading="lazy">
    <div><input data-k="label" maxlength="28" value="${esc(x.label)}" aria-label="Short name for place ${i + 1}">
      <div class="rkt">From <input type="number" data-k="start" min="0" step="0.5" value="${x.start}" aria-label="Start second"> to <input type="number" data-k="end" min="0" step="0.5" value="${x.end}" aria-label="End second"> of ${x.length} s</div>
      <small>${esc(x.title)}${x.why ? ". " + esc(x.why) : ""}</small></div>
    <div class="rkb"><button class="ghost" data-b="up" ${i ? "" : "disabled"} aria-label="Move up">↑</button><button class="ghost" data-b="down" ${i < L.length - 1 ? "" : "disabled"} aria-label="Move down">↓</button><button class="ghost" data-b="del" aria-label="Take out">✕</button></div></li>`).join("");
  const t = L.reduce((a, x) => a + Math.max(0, x.end - x.start), 0);
  $("#rkTotal").textContent = `About ${Math.round(t)} seconds. Number ${L.length} plays first, number 1 last.`;
  $("#rkMake").disabled = L.length < 3 || L.length > 10;
  const used = new Set(L.map((x) => x.id));
  $("#rkAdd").innerHTML = (S.clips || []).filter((c) => !used.has(c.id)).map((c) => `<option value="${esc(c.id)}">${esc(c.title.slice(0, 60))}</option>`).join("");
  $("#rkAddB").disabled = !$("#rkAdd").options.length;
}
const WORD = {copying: "Being made", rendering: "Being made", ready: "Ready", failed: "Failed"};
async function load() {
  try {
    S = await call("/api/ranking");
    if ($("#rkGame").options.length < 2) S.games.forEach((g) => $("#rkGame").add(new Option(g, g)));
    if (!L.length && !topic) msg(S.usable < 3 ? `You have ${S.usable} clips whose recording is still on this PC. A ranking needs 3.` : `${S.usable} of your clips can be used.`);
    $("#rkMade").innerHTML = S.made.length ? "<h2>Your ranking videos</h2>" + S.made.map((m) => `<a href="/?clip=${esc(m.id)}"><b>${esc(m.headline || "Ranking")}</b><span>${esc(m.state === "failed" ? m.status : WORD[m.state] || m.state)}</span></a>`).join("") : "";
    clearTimeout(poll); if (S.made.some((m) => ["copying", "rendering"].includes(m.state))) poll = setTimeout(load, 3000);
  } catch (e) { msg(old(e), true); $("#rkFind").disabled = true; }
}
$("#rkHints").innerHTML = IDEAS.map((t) => `<button type="button" class="ghost">${t}</button>`).join("");
$("#rkHints").onclick = (e) => { if (e.target.tagName === "BUTTON") { $("#rkTopic").value = e.target.textContent; $("#rkTopic").focus(); } };
$("#rkForm").onsubmit = async (e) => {
  e.preventDefault(); topic = $("#rkTopic").value.trim(); $("#rkFind").disabled = true; msg("Looking through your clips…");
  try {
    const r = await call("/api/ranking/find", {topic, count: +$("#rkCount").value, game: $("#rkGame").value});
    L = r.items; $("#rkHead").value = r.headline; draw();
    msg(`${L.length} clips found.` + (r.by === "app" ? " The AI could not answer, so these are your highest scores. Please check them." : "") + (L.length < +$("#rkCount").value ? " Not enough clips fit for more places." : ""));
  } catch (x) { msg(old(x), true); }
  $("#rkFind").disabled = false;
};
$("#rkList").oninput = (e) => { const k = e.target.dataset.k; if (!k) return; const x = L[+e.target.closest("li").dataset.i]; x[k] = k === "label" ? e.target.value : +e.target.value; };
$("#rkList").onchange = (e) => { if (e.target.dataset.k !== "label") draw(); };
$("#rkList").onclick = (e) => {
  const b = e.target.dataset.b; if (!b) return; const i = +e.target.closest("li").dataset.i;
  if (b === "del") L.splice(i, 1); else { const j = b === "up" ? i - 1 : i + 1; [L[i], L[j]] = [L[j], L[i]]; }
  draw();
};
$("#rkAddB").onclick = () => { const c = S.clips.find((x) => x.id === $("#rkAdd").value); if (c) { L.push({id: c.id, label: c.title.split(" ").slice(0, 4).join(" ").slice(0, 28), start: 0, end: Math.min(10, c.length), title: c.title, length: c.length, why: ""}); draw(); } };
$("#rkMake").onclick = async () => {
  $("#rkMake").disabled = true;
  try { await call("/api/ranking/make", {items: L, headline: $("#rkHead").value, topic}); say("The ranking video is being made"); msg("Being made. It appears below and with your clips. It is not uploaded."); load(); }
  catch (e) { msg(old(e), true); }
  $("#rkMake").disabled = false;
};
load();
