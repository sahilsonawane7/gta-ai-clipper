// Downloads: a YouTube / Instagram link -> the whole video on this PC (clipper/grab.py).
const $ = (s) => document.querySelector(s);
const {call, say, esc} = window.Shared;
let timer = 0, drawn = "";
const msg = (t, bad) => { $("#dlMsg").textContent = t; $("#dlMsg").classList.toggle("bad", !!bad); };
const size = (b) => b >= 1e9 ? (b / 1e9).toFixed(2) + " GB" : b >= 1e6 ? Math.round(b / 1e6) + " MB" : Math.max(1, Math.round(b / 1e3)) + " KB";
const left = (s) => s == null ? "" : s < 60 ? `${s} s left` : `${Math.round(s / 60)} min left`;
const len = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
const CODEC = {h264: "H.264", hevc: "H.265", av1: "AV1", vp9: "VP9"};
const ACTIVE = ["waiting", "downloading", "joining"];
const name = (f) => { const k = Math.min(f.w, f.h); return k >= 4320 ? "8K" : k >= 2160 ? "4K" : k + "p"; };
const facts = (f) => [`${name(f)} (${f.w}×${f.h})`, f.fps + " fps", f.hdr ? "HDR" : "", CODEC[f.codec] || f.codec, len(f.seconds), size(f.size),
  f.sound ? "" : "this video has no sound on the site", f.there ? "" : "file moved or deleted"].filter(Boolean).join(" · ");

function row(x) {
  const pct = x.total ? Math.min(100, x.got / x.total * 100) : 0, on = ACTIVE.includes(x.state);
  const line = x.state === "waiting" ? x.note || "Waiting for its turn" : x.state === "joining" ? x.note
    : x.state === "downloading" ? x.note || [`${Math.floor(pct)}%`, `${size(x.got)} of ${size(x.total)}`, x.speed ? size(x.speed) + "/s" : "", left(x.eta)].filter(Boolean).join(" · ")
    : x.state === "cancelled" ? "Cancelled" : x.state === "failed" ? x.error : "";
  const there = x.files.some((f) => f.there);
  const b = (a, t, c = "ghost") => `<button type="button" class="${c}" data-a="${a}">${t}</button>`;
  return `<li data-id="${esc(x.id)}"><div class="dltop"><div class="dlt"><b>${esc(x.title || x.url)}</b>
    <small>${esc([x.site, x.by, x.quality === "easy" ? "easy to edit" : "highest quality"].filter(Boolean).join(" · "))}</small>
    ${x.files.map((f) => `<small>${esc(facts(f))}</small>`).join("")}${line ? `<small class="${x.state === "failed" ? "bad" : ""}">${esc(line)}</small>` : ""}</div>
    <div class="dlb">${on ? (x.state === "joining" ? "" : b("cancel", "Cancel")) : (there ? b("play", "Play", "") + b("folder", "Show in folder", "") + `<a href="/upload.html?from=${encodeURIComponent(x.id)}&n=${x.files.findIndex((f) => f.there)}">Upload to YouTube</a>` : b("retry", x.state === "done" ? "Download again" : "Try again", "")) + b("remove", "Remove from list")}</div></div>
    ${on && x.state !== "waiting" ? `<div class="dlbar" role="progressbar" aria-label="Download" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.floor(pct)}"><i style="width:${x.state === "joining" ? 100 : pct}%"></i></div>` : ""}</li>`;
}
async function load() {
  clearTimeout(timer); let next = 15000;
  try {
    const d = await call("/api/downloads");
    const html = d.items.map(row).join("") || "<li>Nothing downloaded yet.</li>";
    if (html !== drawn) {                                         // keep the keyboard focus while the numbers run
      const f = document.activeElement, a = f && f.dataset && f.dataset.a, id = a && f.closest("li").dataset.id;
      $("#dlList").innerHTML = drawn = html;
      if (a) { const n = [...document.querySelectorAll("#dlList li")].find((l) => l.dataset.id === id); n && n.querySelector(`[data-a="${a}"]`)?.focus(); }
    }
    $("#dlFolder").title = d.folder;
    if (d.items.some((x) => ACTIVE.includes(x.state))) next = 1000;
  } catch (e) { if (!drawn) msg(e.message, true); }
  timer = setTimeout(load, next);
}
$("#dlForm").onsubmit = async (e) => {
  e.preventDefault(); $("#dlGo").disabled = true;
  try { await call("/api/downloads", {url: $("#dlUrl").value, quality: $("#dlQ").value}); $("#dlUrl").value = ""; msg("Added. You can paste the next link."); await load(); }
  catch (x) { msg(x.message, true); }
  $("#dlGo").disabled = false; $("#dlUrl").focus();
};
$("#dlList").onclick = async (e) => {
  const b = e.target.closest("[data-a]"); if (!b) return; b.disabled = true;
  try { await call(`/api/downloads/${b.closest("li").dataset.id}/${b.dataset.a}`, {}); } catch (x) { say(x.message); }
  b.disabled = false; load();
};
$("#dlFolder").onclick = () => call("/api/downloads/all/folder", {}).catch((x) => say(x.message));
load();
