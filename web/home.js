// Dashboard: the short "Needs you" list and the two folded parts. Reads only; the buttons lead to the right place.
(() => {
  const q = (s) => document.querySelector(s), {call, esc, lampState} = window.Shared, box = q("#needs");
  let S = null, Q = null, drawn = "";
  const plural = (n, one, many) => n === 1 ? one : many;
  function draw() {
    if (!S || !box) return;
    const out = [], yt = S.lamps && S.lamps.youtube, n = (S.totals || {}).pending || 0, wait = Q ? Q.uploads.filter((u) => u.upload_state === "blocked").length : 0, bad = Q ? Q.failed.length : 0;
    if (yt && yt.color !== "green") out.push(`<a class="need bad" href="/settings.html#youtube"><b>!</b><span>YouTube is not connected<small>${esc(lampState("youtube", yt))}. Uploads and numbers wait.</small></span><em>Log in</em></a>`);
    if (n) out.push(`<button class="need main" data-go="todo"><b>${n}</b><span>${plural(n, "clip", "clips")} to review<small>Watch, then approve or reject</small></span><em>Review</em></button>`);
    if (wait) out.push(`<a class="need" href="/queue.html#up"><b>${wait}</b><span>${plural(wait, "clip waits", "clips wait")} for your upload<small>Press Upload on the ones you want</small></span><em>Open queue</em></a>`);
    if (bad) out.push(`<a class="need bad" href="/queue.html#bad"><b>${bad}</b><span>${plural(bad, "clip", "clips")} could not be made<small>See why, and which can be tried again</small></span><em>See why</em></a>`);
    const html = out.join("") || '<div class="nnone">Nothing right now. New clips show up here by themselves.</div>';
    if (html !== drawn) { drawn = html; box.innerHTML = html; }
    const live = S.lamps && S.lamps.obs && S.lamps.obs.color === "green";
    q("#foldLiveNow").textContent = S.doing || "";
    if (live && !draw.opened) { draw.opened = true; q("#foldLive").open = true; }                  // while you stream this part matters
    const f = q("#gcFinNow b"), l = q("#gcLiveNow b");
    if (f && l) q("#foldSetNow").textContent = `Finished videos: ${f.textContent}. Live: ${l.textContent}`;
  }
  window.addEventListener("dq-status", (e) => { S = e.detail; draw(); });
  const queue = async () => { try { Q = await call("/api/queue"); draw(); } catch (e) {} };
  if (!document.body.classList.contains("view-clips")) { queue(); setInterval(queue, 20000); }
  box.onclick = (e) => {
    if (!e.target.closest("[data-go=todo]")) return;
    const r = q("input[name=f][value=todo]"); r.checked = true; r.dispatchEvent(new Event("change", {bubbles: true}));
    q("section.clips").scrollIntoView({behavior: matchMedia("(prefers-reduced-motion:reduce)").matches ? "auto" : "smooth", block: "start"});
  };
  for (const id of ["foldSet", "foldLive"]) {
    const d = q("#" + id); d.open = localStorage.getItem(id) === "1";
    d.querySelector("summary").addEventListener("click", () => localStorage.setItem(id, d.open ? "0" : "1"));
  }
})();
