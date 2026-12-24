// Edit > Camera / crop: the live camera on the big video (left), aspect ratio, reframe presets, crop & frame numbers,
// smart controls, camera keyframes and saved presets. Uses the camera code in app.js (camVals, camRect, camE, camM ...).
// The live picture is drawn with the SAME maths as the renderer (smartcrop.py: manual_box / key_at / plan / graph),
// from the original footage, so what you see here is what the export shows - no Save + re-render needed to look.

// ------------------------------------------------------------------ output shape
const CAM_CANVAS = {"9:16": [1080, 1920], "16:9": [1920, 1080], "1:1": [1080, 1080], "4:5": [1080, 1350]};
function camCanvasSize(a) {                              // = cut.canvas_size
  if (CAM_CANVAS[a]) return CAM_CANVAS[a];
  if (String(a).startsWith("c:")) {
    const [, x, y] = a.split(":"), r = Math.max(0.4, Math.min(2.5, +x / +y));
    if (isFinite(r)) return r < 1 ? [1080, Math.round(1080 / r / 2) * 2] : [Math.round(1080 * r / 2) * 2, 1080];
  }
  return CAM_CANVAS["9:16"];
}
function camAspKey() {                                   // this clip's output shape (not saved yet = pend.aspect)
  if (!current) return "9:16";
  const a = pend.aspect ?? current.aspect ?? current.aspect_default;
  return a || current.aspect_default || "9:16";
}
function camOutAspect() { const [w, h] = camCanvasSize(camAspKey()); return w / h; }
function camZoomFloor() {                                // = smartcrop.zoom_floor
  if (!still) return 0.9;
  return Math.max(0.6, still.keep, still.keep * still.vh * camAspect() / still.vw);
}

// ------------------------------------------------------------------ time + keyframes
function camNow() {                                      // seconds into the clip that the camera shows now
  const v = $("#camVid");
  if (camVid.ready && current) return Math.max(0, v.currentTime - camClip().a);
  return still ? +still.t || 0 : 0;
}
const camDur = () => (current ? Math.max(0.1, curEnd() - curStart()) : 1);
const camEase = (a) => { a = Math.max(0, Math.min(1, a)); return a * a * (3 - 2 * a); };     // = smartcrop.ease
function camKeyAt(t) {                                   // = smartcrop.key_at
  const K = camE.keys;
  if (!K.length) return {mx: camM.mx, my: camM.my, zoom: +$("#camZ").value};
  if (t <= K[0].t) return {...K[0]};
  for (let i = 0; i + 1 < K.length; i++) {
    const a = K[i], b = K[i + 1];
    if (t <= b.t) { const e = camEase((t - a.t) / Math.max(1e-6, b.t - a.t)); return {mx: a.mx + (b.mx - a.mx) * e, my: a.my + (b.my - a.my) * e, zoom: a.zoom + (b.zoom - a.zoom) * e}; }
  }
  return {...K[K.length - 1]};
}
let camKeySel = -1, camKeyToast = 0;
// one change of the frame (move / zoom): with keyframes it goes into the keyframe at the playhead
function camApply(o) {
  camRefOn = null;
  if (camE.keys.length && camE.lock && !fcSplit()) {
    const t = +camNow().toFixed(3), b = camKeyAt(t);
    const k = {t, mx: +(o.mx ?? b.mx).toFixed(4), my: +(o.my ?? b.my).toFixed(4), zoom: +Math.max(camZoomFloor(), Math.min(3, o.zoom ?? b.zoom)).toFixed(3)};
    let i = camE.keys.findIndex((x) => Math.abs(x.t - t) < 0.04);
    if (i >= 0) camE.keys[i] = {...k, t: camE.keys[i].t};
    else {
      camE.keys.push(k); camE.keys.sort((a, b2) => a.t - b2.t); i = camE.keys.indexOf(k);
      if (Date.now() - camKeyToast > 4000) { toast(`Keyframe added at ${fmtT(t)} (the camera changes here)`); camKeyToast = Date.now(); }
    }
    camKeySel = i;
  } else {
    if (o.mx != null) camM.mx = +clamp01(o.mx).toFixed(4);
    if (o.my != null) camM.my = +clamp01(o.my).toFixed(4);
    if (o.zoom != null) $("#camZ").value = (+Math.max(0.6, Math.min(3, o.zoom))).toFixed(2);
  }
  camLabels();
}
// Auto -> Manual without a jump: the manual frame starts where the automatic camera is right now
function camTakeOver() {
  if (camManual()) return;
  const t = camNow(), p = camPlanUse() ? camPlan : null;
  if (p && still) {
    const sg = camSegAt(p, t), x = camXAt(sg, t), {vw, vh, keep} = still;
    camM.mx = +((x + sg.cw / 2) / vw).toFixed(4); camM.my = +((sg.y + sg.ch / 2) / vh).toFixed(4);
    if (sg.layout === "fill") { camE.lock = true; camE.bw = camE.bh = null; $("#camZ").value = Math.max(0.6, Math.min(3, keep * vh / sg.ch)).toFixed(2); }
    else { camE.lock = false; camE.bw = +(sg.cw / vw).toFixed(4); camE.bh = +(sg.ch / vh).toFixed(4); }
  }
  $("#camMode").value = "manual"; camModeSync();
}

// ------------------------------------------------------------------ the automatic camera path (from the server planner)
let camPlan = null, camPlanKey = "", camPlanT = null, camPlanBusy = false;
const camPlanUse = () => !camManual() || (camE.smart && camE.lock && !camE.keys.length && !fcSplit());
function camPlanWant() { const v = camVals(); delete v.keys; return JSON.stringify([v, camAspKey()]); }
function camPlanSoon() {
  if (!current || !$("#cam").open) return;
  clearTimeout(camPlanT);
  if (!camPlanUse()) { camMainMsg(""); return; }
  if (camPlan && camPlanKey === camPlanWant()) return;
  camPlanT = setTimeout(camPlanLoad, 250);
}
async function camPlanLoad() {
  if (!current || !camPlanUse()) return;
  const key = camPlanWant(), id = current.id;
  camPlanBusy = true;
  if (!camPlan) camMainMsg("Finding the action in the clip… (the first time takes a few seconds)");
  try {
    const r = await api(`/api/clip/${id}/crop-preview`, {crop: camVals(), aspect: camAspKey(), count: 0});
    if (!current || current.id !== id) return;
    if (camPlanWant() === key) { camPlan = r.plan; camPlanKey = key; camMainMsg(""); }
    $("#camModeNote").textContent = !camManual() ? `Camera now: ${MODE_NAME[r.plan.mode] || r.plan.mode}${$("#camMode").value === "auto" ? " (Auto chose it)" : ""} · ${[...new Set(r.layouts)].join(" + ")}` : "";
    camLiveDraw();
  } catch (e) {
    if (current && current.id === id) camMainMsg(e.message);
  }
  camPlanBusy = false; camMainDraw();
  if (camPlanUse() && camPlanWant() !== camPlanKey) camPlanSoon();
}
function camSegAt(p, t) { for (const s of p.segments) if (s.t0 <= t && t < s.t1) return s; return p.segments[p.segments.length - 1]; }
function camXAt(sg, t) {                                 // = smartcrop.x_at
  const P = sg.pts; t -= sg.t0;
  if (t <= P[0][0]) return P[0][1];
  for (let i = 0; i + 1 < P.length; i++) if (t <= P[i + 1][0]) return P[i][1] + (P[i + 1][1] - P[i][1]) * (t - P[i][0]) / Math.max(0.01, P[i + 1][0] - P[i][0]);
  return P[P.length - 1][1];
}

// ------------------------------------------------------------------ drawing the Short (same layouts as smartcrop.graph)
function camSrc() {
  const v = $("#camVid"), useVid = camVid.ready && v.readyState >= 2, img = useVid ? v : $("#camPic");
  if (!still || !(useVid || img.naturalWidth)) return null;
  return {img, iw: useVid ? v.videoWidth : img.naturalWidth, ih: useVid ? v.videoHeight : img.naturalHeight};
}
// what the export shows at clip time t. over = {r: {x, y, w, h} (0..1), layout, rot} draws that frame instead
function camDrawOut(cv, t, over) {
  const src = camSrc(); if (!src || !still) return false;
  const A = camOutAspect(), base = +(cv.dataset.base || (cv.dataset.base = Math.max(cv.width, cv.height)));
  const W = A < 1 ? Math.round(base * A) : base, H = A < 1 ? base : Math.round(base / A);
  if (cv.width !== W || cv.height !== H) { cv.width = W; cv.height = H; }
  const g = cv.getContext("2d"), {img, iw, ih} = src, {vw, vh} = still;
  g.fillStyle = "#000"; g.fillRect(0, 0, W, H);
  const split = over ? 0 : fcSplit();
  if (split) {                                           // the split Short, like the renderer: face part + gameplay part
    const r = camRect(t), fh = Math.round(H * split), top = fcState().pos === "top", f = fcRect();
    let fx = f.x * iw, fy = f.y * ih, fw = f.w * iw, fhh = f.h * ih;
    const ar = W / fh;                                   // face box centre-cropped to its part's shape (cut.face_crop)
    if (fw / fhh > ar) { const nw = fhh * ar; fx += (fw - nw) / 2; fw = nw; } else { const nh = fw / ar; fy += (fhh - nh) / 2; fhh = nh; }
    g.drawImage(img, fx, fy, fw, fhh, 0, top ? 0 : H - fh, W, fh);
    g.drawImage(img, r.x * iw, r.y * ih, r.w * iw, r.h * ih, 0, top ? fh : 0, W, H - fh);
    return true;
  }
  let R, layout, rot = 0;
  if (over) { R = {x: over.r.x * vw, y: over.r.y * vh, w: over.r.w * vw, h: over.r.h * vh}; layout = over.layout; rot = over.rot || 0; }
  else if (camPlanUse() && camPlan) {
    const sg = camSegAt(camPlan, t); R = {x: camXAt(sg, t), y: sg.y, w: sg.cw, h: sg.ch}; layout = sg.layout; rot = sg.rot || 0;
  } else {
    const r = camRect(t); R = {x: r.x * vw, y: r.y * vh, w: r.w * vw, h: r.h * vh};
    layout = !camE.lock && camE.bw ? "box" : "fill"; rot = camManual() ? camE.rot : 0;
  }
  const crop = (dx, dy, dw, dh) => {                     // the frame R of the (rotated) source into dx, dy, dw, dh
    g.save(); g.beginPath(); g.rect(dx, dy, dw, dh); g.clip();
    g.translate(dx, dy); g.scale(dw / R.w, dh / R.h); g.translate(-R.x, -R.y);
    if (rot) { g.fillStyle = "#000"; g.fillRect(R.x, R.y, R.w, R.h); g.translate(vw / 2, vh / 2); g.rotate(rot * Math.PI / 180); g.translate(-vw / 2, -vh / 2); }
    g.drawImage(img, 0, 0, iw, ih, 0, 0, vw, vh);
    g.restore();
  };
  if (layout === "fill") { crop(0, 0, W, H); return true; }
  // wide / fit / box: the whole frame over a blurred, darker copy of the picture
  const sc = Math.max(W / vw, H / vh);
  // = graph(): quarter size, boxblur=10:2 (about a 34 px blur on a 1080 wide Short), eq brightness -0.14 (a shift down)
  g.save(); g.filter = `blur(${Math.max(2, Math.round(Math.min(W, H) * 34 / 1080))}px) saturate(1.1)`;
  g.drawImage(img, (W - vw * sc) / 2, (H - vh * sc) / 2, vw * sc, vh * sc);
  g.filter = "none"; g.globalCompositeOperation = "difference"; g.fillStyle = "rgb(36,36,36)"; g.fillRect(0, 0, W, H);
  g.restore();
  let fw, fh;
  if (R.w / R.h >= W / H) { fw = W; fh = W * R.h / R.w; } else { fh = H; fw = H * R.w / R.h; }
  fw = Math.floor(fw / 2) * 2; fh = Math.floor(fh / 2) * 2;                     // = _fit (even sizes)
  const xx = Math.floor((W - fw) / 2), yy = Math.max(0, Math.floor((H - fh) / 2 - H * 0.04));
  crop(xx, yy, fw, fh);
  return true;
}

// ------------------------------------------------------------------ the big video (left) in Camera mode
let camWsOn = false, camView = "out";
function camMainMsg(t) { const m = $("#camMainMsg"); m.textContent = t; m.classList.toggle("hidden", !t); }
function camWs(on) {
  on = !!on && !!current;
  if (on === camWsOn) { if (on) camMainDraw(); return; }
  camWsOn = on;
  $("#camMainWrap").classList.toggle("hidden", !on);
  $("#camSide").classList.toggle("hidden", !on);
  $("#vwrap").classList.toggle("camon", on);
  if (on) {
    const p = $("#player"), wasT = p.currentTime || 0;
    p.pause();
    if (camVid.ready && !$("#camVid").seeking) {          // start where the video was: the preview follows the playhead
      const {a, b} = camClip(); $("#camVid").currentTime = Math.max(a, Math.min(b - 0.05, a + wasT));
    }
    camPlanSoon(); camUi();
  } else {
    $("#camVid").pause();
    camViewSet("out");
  }
  camMainDraw();
}
function camMainDraw() {
  if (!camWsOn || !still) return;
  const wrap = $("#camMainWrap"), cv = $("#camMain"), A = camOutAspect();
  const W0 = wrap.clientWidth, H0 = wrap.clientHeight;
  if (camView === "out") {
    let w = W0, h = W0 / A;
    if (h > H0) { h = H0; w = H0 * A; }
    Object.assign(cv.style, {width: w + "px", height: h + "px", left: (W0 - w) / 2 + "px", top: (H0 - h) / 2 + "px"});
    cv.dataset.base = Math.round(Math.max(w, h) * Math.min(2, devicePixelRatio || 1));
    camDrawOut(cv, camNow());
    // safe area of the Short (same numbers as the text editor / renderer)
    const [CW, CH] = camCanvasSize(camAspKey()), k = CH > CW ? CW / 1080 : CH / 1080;
    const L = 90 * k / CW, Rr = (CH > CW ? 170 : 90) * k / CW;
    Object.assign($("#camSafeBox").style, {left: (W0 - w) / 2 + L * w + "px", width: (1 - L - Rr) * w + "px", top: (H0 - h) / 2 + 0.05 * h + "px", height: 0.75 * h + "px"});
    $("#camSafeBox").querySelector("span").textContent = `Safe area (${camAspKey().replace(/^c:/, "")})`;
  }
  const manual = camManual();
  $("#camMainTag").textContent = camView === "src" ? "Original footage · drag the frame or its handles"
    : manual ? (camE.keys.length && camE.lock ? `Manual · ${camE.keys.length} keyframe${camE.keys.length > 1 ? "s" : ""}` : "Manual · drag = move, wheel = zoom")
    : `${MODE_NAME[$("#camMode").value]} · live` + (camPlanBusy && camPlan ? " · updating" : "");
  camTlDraw();
}
// Output = the Short as it will look; Source = the original footage with the frame you drag / resize (moved here)
function camViewSet(v) {
  camView = v;
  document.querySelectorAll("[data-cview]").forEach((b) => b.classList.toggle("on", b.dataset.cview === v));
  const drag = $("#camDrag");
  if (v === "src") { $("#camMainWrap").appendChild(drag); drag.classList.add("inmain"); }
  else if (drag.parentElement !== $("#camWrap")) { $("#camWrap").insertBefore(drag, $("#camWrap").firstChild); drag.classList.remove("inmain"); }
  $("#camMain").style.display = v === "out" ? "" : "none";
  $("#camSafeBox").style.display = v === "out" ? "" : "none";
  camBoxDraw(); camMainDraw();
}
document.querySelectorAll("[data-cview]").forEach((b) => b.onclick = () => camViewSet(b.dataset.cview));
$("#cam").addEventListener("toggle", () => camWs($("#cam").open));
new ResizeObserver(() => camMainDraw()).observe($("#vwrap"));
$("#camVid").addEventListener("timeupdate", () => { if ($("#camVid").paused) camMainDraw(); });

// drag on the Short = move the frame (like grabbing the picture), mouse wheel = zoom
$("#camMain").addEventListener("pointerdown", (e) => {
  if (!still) return;
  e.preventDefault();
  if (fcSplit()) return toast("Facecam split: drag the GOLD gameplay frame on the original footage (Source view or below)");
  if (!camManual()) camTakeOver();
  const cv = $("#camMain"), r0 = camRect(), x0 = e.clientX, y0 = e.clientY, k0 = camKeyAt(camNow());
  const cx = r0.x + r0.w / 2, cy = r0.y + r0.h / 2, W = cv.clientWidth, H = cv.clientHeight;
  const box = !camE.lock && camE.bw;
  cv.setPointerCapture(e.pointerId);
  const mv = (ev) => {
    const dx = (ev.clientX - x0) / W * r0.w, dy = (ev.clientY - y0) / H * r0.h;
    if (box) { camM.mx = +clamp01(cx - dx, r0.w / 2, 1 - r0.w / 2).toFixed(4); camM.my = +clamp01(cy - dy, r0.h / 2, 1 - r0.h / 2).toFixed(4); camLabels(); }
    else camApply({mx: clamp01(cx - dx, r0.w / 2, 1 - r0.w / 2), my: clamp01(cy - dy, r0.h / 2, 1 - r0.h / 2), zoom: camE.keys.length ? k0.zoom : null});
  };
  const up = () => { cv.removeEventListener("pointermove", mv); cv.removeEventListener("pointerup", up); camChanged(); };
  cv.addEventListener("pointermove", mv); cv.addEventListener("pointerup", up);
});
let camWheelT = null;
$("#camMain").addEventListener("wheel", (e) => {
  if (!still || fcSplit()) return;
  e.preventDefault();
  camZoomBy(e.deltaY < 0 ? 1.08 : 1 / 1.08);
  clearTimeout(camWheelT); camWheelT = setTimeout(camChanged, 250);
}, {passive: false});
function camZoomBy(f) {
  if (!still) return;
  if (!camManual()) camTakeOver();
  if (!camE.lock && camE.bw) {                           // free frame: the frame gets smaller = zoom in
    const w = Math.max(0.05, Math.min(1, camE.bw / f)), h = Math.max(0.05, Math.min(1, camE.bh / f));
    if (w >= 1 || h >= 1) { const s = Math.min(1 / camE.bw, 1 / camE.bh); camE.bw = +(camE.bw * Math.min(s, 1 / f)).toFixed(4); camE.bh = +(camE.bh * Math.min(s, 1 / f)).toFixed(4); }
    else { camE.bw = +w.toFixed(4); camE.bh = +h.toFixed(4); }
    camLabels(); return;
  }
  const z = camE.keys.length ? camKeyAt(camNow()).zoom : +$("#camZ").value;
  camApply({zoom: Math.max(camE.keys.length ? camZoomFloor() : 0.6, Math.min(3, z * f))});
}
$("#camZIn").onclick = () => { camZoomBy(1.15); camChanged(); };
$("#camZOut").onclick = () => { camZoomBy(1 / 1.15); camChanged(); };

// ------------------------------------------------------------------ modes, aspect, presets, quick actions
document.querySelectorAll("#camModes [data-mode]").forEach((b) => b.onclick = () => {
  const m = b.dataset.mode;
  if (m === "facecam" && camOutAspect() >= 1) return toast("The facecam split is for vertical videos (9:16, 4:5 ...)");
  if (m === "manual" && !camManual()) { camTakeOver(); camChanged(); return; }
  $("#camMode").value = m; $("#camMode").dispatchEvent(new Event("change"));
});
function camAspSet(a) {
  if (!current) return;
  if (a === (current.aspect || current.aspect_default)) delete pend.aspect; else pend.aspect = a;
  if (fcState().pos !== "off" && camOutAspect() >= 1 && $("#camMode").value === "facecam") { $("#camMode").value = "manual"; camModeSync(); }
  if (camE.keys.length) camE.keys = camE.keys.map((k) => ({...k, zoom: Math.max(camZoomFloor(), k.zoom)}));
  camChanged();
  toast(`Output: ${a.replace(/^c:/, "")}${pend.aspect != null ? " - Save + re-render makes the video in this shape" : ""}`);
}
document.querySelectorAll("[data-asp]").forEach((b) => b.onclick = () => {
  if (b.dataset.asp === "custom") { $("#camAspC").classList.toggle("hidden"); return; }
  $("#camAspC").classList.add("hidden"); camAspSet(b.dataset.asp);
});
$("#camAspApply").onclick = () => {
  const w = +$("#camAspW").value, h = +$("#camAspH").value;
  if (!(w > 0 && h > 0) || w / h < 0.4 || w / h > 2.5) return toast("Pick a ratio between 0.4 and 2.5 (width / height), e.g. 2 : 3");
  camAspSet(`c:${+w.toFixed(3)}:${+h.toFixed(3)}`);
};

// reframe presets: real framings (shown on the thumbnails = what you get)
let camRefOn = null;
function camRefFrame(name) {                             // -> {settings patch, r, layout} for this clip now
  if (!still) return null;
  const auto = !camManual(), r = camRect(), cx = r.x + r.w / 2, cy = r.y + r.h / 2, {vw, vh} = still;
  const fill = camBoxAt(cx, cy, camZoomFloor());
  const free = (bw, bh) => ({patch: {manual: true, lock: false, bw, bh, mx: 0.5, my: cy}, r: {x: (1 - bw) / 2, y: clamp01(cy - bh / 2, 0, 1 - bh), w: bw, h: bh}, layout: "box"});
  if (name === "closeup" || name === "medium") {
    const z = name === "closeup" ? 1.8 : 1.25;
    return {patch: {zoom: z, lock: true}, r: camBoxAt(cx, cy, z), layout: "fill"};
  }
  if (name === "wide") {
    if (auto) return {patch: {zoom: 0.75}, r: (() => { const w = Math.min(1, fill.w * 1.5), h = Math.min(1, fill.h); return {x: clamp01(cx - w / 2, 0, 1 - w), y: clamp01(cy - h / 2, 0, 1 - h), w, h}; })(), layout: "wide"};
    const bw = Math.min(1, fill.w * 1.7), bh = Math.min(1, fill.h);
    return {patch: {manual: true, lock: false, bw: +bw.toFixed(4), bh: +bh.toFixed(4), mx: cx, my: cy}, r: {x: clamp01(cx - bw / 2, 0, 1 - bw), y: clamp01(cy - bh / 2, 0, 1 - bh), w: bw, h: bh}, layout: "box"};
  }
  if (name === "cinematic") {
    if (auto) return {patch: {mode: "cinematic", zoom: 1}, r: {x: 0, y: 0, w: Math.min(1, vh * 0.95 / vw), h: 1}, layout: "wide"};
    return free(1, +Math.min(1, vw / 2.39 / vh).toFixed(4));
  }
  if (name === "gameplay") return free(1, 1);
  return null;
}
function camRefDraw() {
  if (!still) return;
  document.querySelectorAll("#camRef [data-ref]").forEach((b) => {
    const f = camRefFrame(b.dataset.ref), cv = b.querySelector("canvas");
    cv.dataset.base = 96;
    if (f) camDrawOut(cv, camNow(), {r: f.r, layout: f.layout === "wide" ? "wide" : f.layout});
    b.classList.toggle("on", camRefOn === b.dataset.ref);
    b.disabled = !!fcSplit() && !["closeup", "medium"].includes(b.dataset.ref);
    b.title = b.disabled ? "With the facecam split the gameplay frame keeps the Short's shape" : "";
  });
}
document.querySelectorAll("#camRef [data-ref]").forEach((b) => b.onclick = () => {
  const name = b.dataset.ref, f = camRefFrame(name); if (!f) return;
  const p = f.patch;
  if (p.manual && !camManual()) { $("#camMode").value = "manual"; camModeSync(); }
  if (p.mode) { $("#camMode").value = p.mode; camModeSync(); }
  if (p.lock === false) { camE.lock = false; camE.bw = p.bw; camE.bh = p.bh; camM.mx = +clamp01(p.mx).toFixed(4); camM.my = +clamp01(p.my).toFixed(4); }
  else if (p.lock) { camE.lock = true; camE.bw = camE.bh = null; }
  if (p.zoom != null) {
    if (camManual()) camApply({zoom: p.zoom}); else $("#camZ").value = p.zoom;
  }
  camChanged();
  camRefOn = name; camRefDraw();
  toast(`${b.textContent.trim()} framing`);
});

$("#camFit").onclick = () => $('#camRef [data-ref="gameplay"]').click();
$("#camFill").onclick = () => {
  if (!still || fcSplit()) return;
  if (!camManual()) camTakeOver();
  camE.lock = true; camE.bw = camE.bh = null;
  camApply({zoom: camZoomFloor()}); camChanged();
};
$("#camResetQ").onclick = () => $("#camReset").click();
// Centre the subject: the action camera (detection) says where the main subject is at this moment
$("#camCentre").onclick = async () => {
  if (!current || !still) return;
  const id = current.id, t = camNow();
  $("#camCentre").disabled = true;
  try {
    const r = await api(`/api/clip/${id}/crop-preview`, {crop: {...camVals(), mode: "action", keys: [], smart: false}, aspect: camAspKey(), count: 0});
    if (!current || current.id !== id) return;
    const sg = camSegAt(r.plan, t), x = camXAt(sg, t);
    if (!camManual()) camTakeOver();
    const mx = (x + sg.cw / 2) / still.vw, my = (sg.y + sg.ch / 2) / still.vh;
    if (!camE.lock && camE.bw) { camM.mx = +clamp01(mx).toFixed(4); camLabels(); }
    else camApply({mx, my: Math.abs(my - camKeyAt(t).my) > 0.02 ? my : null});
    camChanged(); toast("Centred on the main subject at " + fmtT(t));
  } catch (e) { toast(e.message); }
  $("#camCentre").disabled = false;
};

// ------------------------------------------------------------------ Crop & frame numbers (pixels of the original footage)
function cfFill() {
  if (!still) return;
  const r = camRect(), {vw, vh} = still, put = (id, v) => { const i = $(id); if (document.activeElement !== i) i.value = v; };
  put("#cfX", Math.round(r.x * vw)); put("#cfY", Math.round(r.y * vh)); put("#cfW", Math.round(r.w * vw)); put("#cfH", Math.round(r.h * vh));
  $("#cfScale").value = Math.round(r.h * 100); $("#cfScaleV").textContent = Math.round(r.h * 100) + "%";
  $("#cfRot").value = camE.rot; $("#cfRotV").textContent = camE.rot + "°";
  $("#cfLock").checked = camE.lock;
  const split = !!fcSplit();
  ["#cfLock", "#cfRot"].forEach((q) => $(q).disabled = split);
  $("#cfNote").textContent = split ? "Facecam split: the gameplay frame keeps its shape (no rotation)."
    : !camManual() ? "Changing these takes over the camera (Manual) from where it is now."
    : !camE.lock && camE.keys.length ? "Unlocked frame: the keyframes are not used until you lock the ratio again." : "";
}
function cfSet(fn) {
  if (!still) return;
  if (!camManual()) camTakeOver();
  fn(); camChanged();
}
const cfNum = (id, fn) => $(id).addEventListener("change", (e) => { const n = +e.target.value; if (e.target.value !== "" && isFinite(n)) cfSet(() => fn(n)); });
cfNum("#cfX", (n) => { const r = camRect(); camApply({mx: (n + r.w * still.vw / 2) / still.vw}); if (!camE.lock) { camM.mx = +clamp01((n / still.vw) + r.w / 2, r.w / 2, 1 - r.w / 2).toFixed(4); camLabels(); } });
cfNum("#cfY", (n) => { const r = camRect(); camApply({my: (n + r.h * still.vh / 2) / still.vh}); if (!camE.lock) { camM.my = +clamp01((n / still.vh) + r.h / 2, r.h / 2, 1 - r.h / 2).toFixed(4); camLabels(); } });
cfNum("#cfW", (n) => {
  const r = camRect(), {vw, vh, keep} = still;
  if (!camE.lock && !fcSplit()) { camE.bw = +Math.max(0.05, Math.min(1, n / vw)).toFixed(4); camLabels(); return; }
  const ch = n / camAspect(); camApply({zoom: keep * vh / Math.max(16, ch)});
});
cfNum("#cfH", (n) => {
  const {vh, keep} = still;
  if (!camE.lock && !fcSplit()) { camE.bh = +Math.max(0.05, Math.min(1, n / vh)).toFixed(4); camLabels(); return; }
  camApply({zoom: keep * vh / Math.max(16, n)});
});
$("#cfScale").addEventListener("input", (e) => cfSet(() => {
  const s = +e.target.value / 100;
  if (!camE.lock && camE.bw) { const f = s / camE.bh; camE.bw = +Math.max(0.05, Math.min(1, camE.bw * f)).toFixed(4); camE.bh = +Math.max(0.05, Math.min(1, s)).toFixed(4); camLabels(); }
  else camApply({zoom: still.keep / Math.max(0.05, s)});
}));
$("#cfRot").addEventListener("input", (e) => cfSet(() => { camE.rot = +e.target.value; camLabels(); }));
$("#cfLock").addEventListener("change", (e) => cfSet(() => {
  const r = camRect();
  if (e.target.checked) { camE.lock = true; camE.bw = camE.bh = null; $("#camZ").value = Math.max(0.6, Math.min(3, still.keep / Math.max(0.05, r.h))).toFixed(2); }
  else { camE.lock = false; camE.bw = +r.w.toFixed(4); camE.bh = +r.h.toFixed(4); camM.mx = +(r.x + r.w / 2).toFixed(4); camM.my = +(r.y + r.h / 2).toFixed(4); }
  camLabels();
}));
[["#camSmart", "smart"], ["#camSmooth", "smooth"], ["#camSafe", "safe"], ["#camStab", "stab"]].forEach(([id, k]) =>
  $(id).addEventListener("change", (e) => { camE[k] = e.target.checked; camChanged(); }));

// ------------------------------------------------------------------ camera timeline (keyframes)
function camTlDraw() {
  if (!$("#camTl").open || !current) return;
  const dur = camDur();
  $("#camTlPh").style.left = Math.min(100, camNow() / dur * 100) + "%";
  const on = camE.lock && !fcSplit();
  $("#camTlKeys").innerHTML = camE.keys.map((k, i) => `<i class="kf${i === camKeySel ? " sel" : ""}${on ? "" : " off"}" data-i="${i}" style="left:${Math.min(100, k.t / dur * 100)}%" title="${fmtT(k.t)} · zoom ${k.zoom.toFixed(2)}x"></i>`).join("");
  $("#camKeyDel").disabled = camKeySel < 0 || camKeySel >= camE.keys.length;
  $("#camTlInfo").textContent = camE.keys.length ? `· ${camE.keys.length} keyframe${camE.keys.length > 1 ? "s" : ""}` + (on ? "" : " (not used: unlocked frame / facecam split)") : "· none";
  const url = `/api/clip/${current.id}/trim-strip?a=${curStart().toFixed(1)}&b=${curEnd().toFixed(1)}&n=14`;
  if ($("#camTlStrip").dataset.u !== url) { $("#camTlStrip").dataset.u = url; $("#camTlStrip").style.backgroundImage = `url("${url}")`; }
}
$("#camTl").addEventListener("toggle", camTlDraw);
function camSeekTo(t) {
  if (!camVid.ready) return toast("The video is still loading");
  const {a, b} = camClip(); $("#camVid").currentTime = Math.max(a, Math.min(b - 0.03, a + t));
}
$("#camTlBar").addEventListener("pointerdown", (e) => {
  const R = $("#camTlBar").getBoundingClientRect(), dur = camDur(), kf = e.target.closest(".kf");
  const tAt = (x) => Math.max(0, Math.min(dur, (x - R.left) / R.width * dur));
  if (!kf) { camKeySel = -1; camSeekTo(tAt(e.clientX)); camTlDraw(); return; }
  e.preventDefault();
  const i = +kf.dataset.i, k = camE.keys[i], x0 = e.clientX;
  camKeySel = i; let moved = false;
  $("#camTlBar").setPointerCapture(e.pointerId);
  const mv = (ev) => {
    if (Math.abs(ev.clientX - x0) < 3 && !moved) return;
    moved = true; k.t = +tAt(ev.clientX).toFixed(3);
    camE.keys.sort((a, b) => a.t - b.t); camKeySel = camE.keys.indexOf(k);
    camLabels();
  };
  const up = () => {
    $("#camTlBar").removeEventListener("pointermove", mv); $("#camTlBar").removeEventListener("pointerup", up);
    if (moved) { camE.keys = camE.keys.filter((x, j) => j === 0 || Math.abs(x.t - camE.keys[j - 1].t) >= 0.05); camKeySel = camE.keys.indexOf(k); camChanged(); }
    else camSeekTo(k.t);
    camTlDraw();
  };
  $("#camTlBar").addEventListener("pointermove", mv); $("#camTlBar").addEventListener("pointerup", up);
});
$("#camKeyAdd").onclick = () => {
  if (!still) return;
  if (fcSplit()) return toast("Keyframes work without the facecam split");
  if (!camManual()) camTakeOver();
  if (!camE.lock) { const r = camRect(); camE.lock = true; camE.bw = camE.bh = null; $("#camZ").value = Math.max(0.6, Math.min(3, still.keep / Math.max(0.05, r.h))).toFixed(2); }
  const t = +camNow().toFixed(3), b = camKeyAt(t);
  const k = {t, mx: +b.mx.toFixed(4), my: +b.my.toFixed(4), zoom: +Math.max(camZoomFloor(), b.zoom).toFixed(3)};
  const i = camE.keys.findIndex((x) => Math.abs(x.t - t) < 0.04);
  if (i >= 0) { camKeySel = i; toast("There is a keyframe here already - move or zoom the frame to change it"); return camTlDraw(); }
  camE.keys.push(k); camE.keys.sort((a, c) => a.t - c.t); camKeySel = camE.keys.indexOf(k);
  $("#camTl").open = true;
  camChanged(); toast(`Keyframe at ${fmtT(t)}. Go to another moment and move / zoom the frame: the camera moves there smoothly`);
};
function camKeyDel() {
  if (camKeySel < 0 || camKeySel >= camE.keys.length) return;
  camE.keys.splice(camKeySel, 1); camKeySel = Math.min(camKeySel, camE.keys.length - 1);
  if (!camE.keys.length) { const r = camRect(); camKeySel = -1; }
  camChanged();
}
$("#camKeyDel").onclick = camKeyDel;
$("#camKeyClear").onclick = () => {
  if (!camE.keys.length) return;
  if (!confirm(`Are you sure? Remove all ${camE.keys.length} keyframes? (Undo brings them back)`)) return;
  const k = camKeyAt(camNow()); camE.keys = []; camKeySel = -1;
  camM.mx = +k.mx.toFixed(4); camM.my = +k.my.toFixed(4); $("#camZ").value = (+k.zoom).toFixed(2);
  camChanged();
};
$("#camKeyPrev").onclick = () => { const t = camNow(), k = [...camE.keys].reverse().find((x) => x.t < t - 0.04); if (k) { camKeySel = camE.keys.indexOf(k); camSeekTo(k.t); } };
$("#camKeyNext").onclick = () => { const t = camNow(), k = camE.keys.find((x) => x.t > t + 0.04); if (k) { camKeySel = camE.keys.indexOf(k); camSeekTo(k.t); } };
document.addEventListener("keydown", (e) => {
  if (!camWsOn || !["Delete", "Backspace"].includes(e.key) || ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) return;
  if (!$("#camTl").open || camKeySel < 0) return;
  e.preventDefault(); camKeyDel();
});

// ------------------------------------------------------------------ saved presets (+ recently used first)
let camPresets = [];
const camRecent = () => JSON.parse(localStorage.getItem("camRecent") || "[]");
function camPresetFill() {
  const rec = camRecent(), cur = $("#camPresetSel").value;
  const order = [...camPresets].sort((a, b) => ((rec.indexOf(a.name) + 1 || 99) - (rec.indexOf(b.name) + 1 || 99)));
  $("#camPresetSel").innerHTML = `<option value="">My presets…</option>` + order.map((p) =>
    `<option value="${esc(p.name)}">${esc(p.name)}${rec.includes(p.name) ? " (recent)" : ""}</option>`).join("");
  $("#camPresetSel").value = order.some((p) => p.name === cur) ? cur : "";
  $("#camPresetDel").disabled = !$("#camPresetSel").value;
}
api("/api/camera/presets").then((r) => { camPresets = r.presets || []; camPresetFill(); }).catch(() => {});
$("#camPresetSel").addEventListener("change", () => { $("#camPresetDel").disabled = !$("#camPresetSel").value; });
$("#camPresetLoad").onclick = () => {
  const p = camPresets.find((x) => x.name === $("#camPresetSel").value);
  if (!p) return toast("Pick one of your presets first");
  camSet({...camVals(), ...p.crop, keys: camE.keys});   // your keyframes on this clip stay
  if (p.aspect && p.aspect !== camAspKey()) { if (p.aspect === (current.aspect || current.aspect_default)) delete pend.aspect; else pend.aspect = p.aspect; }
  localStorage.setItem("camRecent", JSON.stringify([p.name, ...camRecent().filter((n) => n !== p.name)].slice(0, 5)));
  camChanged(); camPresetFill(); toast(`Preset "${p.name}" loaded - Save + re-render to keep it`);
};
$("#camPresetSave").onclick = async () => {
  const name = $("#camPresetName").value.trim(); if (!name) return toast("Type a name for the preset first");
  if (camPresets.some((p) => p.name === name) && !confirm(`Are you sure? Replace your preset "${name}"?`)) return;
  try {
    const r = await api("/api/camera/presets", {name, crop: camVals(), aspect: camAspKey()});
    camPresets = r.presets; $("#camPresetName").value = "";
    localStorage.setItem("camRecent", JSON.stringify([name, ...camRecent().filter((n) => n !== name)].slice(0, 5)));
    camPresetFill(); $("#camPresetSel").value = name; $("#camPresetDel").disabled = false;
    toast(`Saved "${name}" (mode, framing, smart controls, aspect) - Load it on any clip`);
  } catch (e) { toast(e.message); }
};
$("#camPresetDel").onclick = async () => {
  const name = $("#camPresetSel").value; if (!name) return;
  if (!confirm(`Are you sure? Delete the preset "${name}"? Clips that used it keep their camera.`)) return;
  try { const r = await api("/api/camera/presets/delete", {name}); camPresets = r.presets; camPresetFill(); } catch (e) { toast(e.message); }
};

// ------------------------------------------------------------------ the whole panel in step with the settings
function camUi() {
  if (!current) return;
  const m = $("#camMode").value;
  document.querySelectorAll("#camModes [data-mode]").forEach((b) => {
    const on = b.dataset.mode === m || (b.dataset.mode === "auto" && m === "cinematic");
    b.classList.toggle("on", on); b.setAttribute("aria-checked", on);
  });
  if (m === "face") $("#camModeNote").textContent = "Face Track follows the most important face (face detector). No face found: it follows the main action.";
  else if (m === "cinematic") $("#camModeNote").textContent = "Cinematic framing (wide, calm) - from the Cinematic preset.";
  else if (camManual()) $("#camModeNote").textContent = camE.smart ? "Manual + Smart Reframe: your frame moves only to keep the action in." : "";
  const a = camAspKey();
  document.querySelectorAll("[data-asp]").forEach((b) => b.classList.toggle("on", b.dataset.asp === a || (b.dataset.asp === "custom" && a.startsWith("c:"))));
  $("#camAspCustomL").textContent = a.startsWith("c:") ? a.slice(2) : "Your ratio";
  document.querySelectorAll("[data-cview]").forEach((b) => b.classList.toggle("on", b.dataset.cview === camView));
  $("#camSmart").checked = camE.smart; $("#camSmooth").checked = camE.smooth; $("#camSafe").checked = camE.safe; $("#camStab").checked = camE.stab;
  const z = camE.keys.length && camE.lock ? camKeyAt(camNow()).zoom : +$("#camZ").value;
  $("#camZPct").textContent = !camE.lock && camE.bw ? Math.round(100 / Math.max(camE.bw, camE.bh)) + "%" : Math.round(z * 100) + "%";
  cfFill(); camRefDraw(); camTlDraw();
}
// keep the extras in step whenever app.js redraws the box (drag, sliders, undo ...)
const _camBoxDraw0 = camBoxDraw;
camBoxDraw = function () { _camBoxDraw0(); if (camWsOn) { cfFill(); camRefDraw(); } };
// the thumbnails + live pictures need the picture itself: draw again once it (or the video) has loaded
$("#camPic").addEventListener("load", () => { if (current && still) { camUi(); camLiveDraw(); } });
$("#camVid").addEventListener("loadeddata", () => { if (current && still) { camUi(); camLiveDraw(); } });
$("#camVid").addEventListener("seeked", () => { if (current && still && camWsOn) camRefDraw(); });
