// Text position & style editor: drag captions / title / hook on the video, change their style, see it live.
// The values go to the server as edits.text and the renderer (cut.make_ass + textfx.py) burns exactly these into
// the clip. Animations, timing and the measured layout below use the SAME rules as textfx.py.
(() => {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
  const EL_NAME = {cap: "Captions", title: "Title", hook: "Hook"};
  const STYLE_KEYS = ["size", "font", "weight", "align", "color", "hl", "bg", "bg_op", "outline", "outline_color", "shadow",
    "spacing", "line_h", "rot", "max_w", "max_lines", "bg_style", "pad", "radius", "anim", "anim_ms", "anim_delay"];
  const EMOJI = /[\u{1F000}-\u{1FFFF}☀-➿️]/gu;
  // libass makes a font's whole line (ascent + descent) as tall as the size; the browser uses the em box.
  // Measure every font once so the preview has the same size as the render.
  const fontK = {};
  let srvK = {};                                       // from the server: the exact factor libass uses (OS/2 win metrics)
  const cv = document.createElement("canvas").getContext("2d");
  function assToCss(font, w) {
    if (srvK[font]) return srvK[font][w === "normal" ? "normal" : "bold"];
    if (fontK[font]) return fontK[font];
    cv.font = `700 100px '${font}'`;
    const m = cv.measureText("Hg");
    const h = (m.fontBoundingBoxAscent || 0) + (m.fontBoundingBoxDescent || 0);
    const k = h > 40 ? 100 / h : 0.86;
    if (document.fonts.check(`700 100px '${font}'`)) fontK[font] = k;    // keep only once the font is really loaded
    return k;
  }
  document.fonts.ready.then(() => { for (const f in fontK) delete fontK[f]; place(); });
  let clip = null, base = null, dflt = {}, own = {}, sel = "cap", changed = false, on = false, presets = {}, safe = null;
  let styles = {}, myStyles = [], styleKeys = STYLE_KEYS.filter((k) => !["size", "align"].includes(k)), hookSec = 1.6;
  let drag = null, raf = 0, prevStop = 0;
  // ONE caption line = one entry in own.cap.lines[<id>] (id = "c" + its first word's start in ms, the same id the
  // renderer uses). "Selected caption only" edits that entry; "All captions" edits the captions' shared settings.
  let lineSel = null, lineScope = false;
  const lastBg = {};                                     // the box size now (1080-wide design px), for Width / Height
  const LINE_SKIP = ["x", "y", "hidden", "s", "e"];
  const captionId = (s0) => "c" + Math.floor(s0 * 1000 + 0.5);            // same as cut.caption_id()
  const linesOwn = () => (own.cap && own.cap.lines) || {};
  const lineOf = (id, gi) => (id && linesOwn()[id]) || linesOwn()[String(gi)] || null;
  function lineObj(id) { const m = mine("cap"); m.lines = m.lines || {}; return (m.lines[id] = m.lines[id] || {}); }
  const lineLook = (lo) => { const o = {}; if (lo) for (const k in lo) if (!LINE_SKIP.includes(k)) o[k] = lo[k]; return o; };
  const effLine = (lo) => { const o = lineLook(lo); return Object.keys(o).length ? {...eff("cap"), ...o, _line: true} : eff("cap"); };
  const lineMode1 = () => sel === "cap" && lineScope && !!lineSel;
  const tgt = () => (lineMode1() ? lineObj(lineSel) : mine(sel));          // where a change is written
  function effSel() {                                                       // what the controls show
    if (!lineMode1()) return eff(sel);
    const lo = linesOwn()[lineSel] || {}, v = effLine(lo);
    return {...v, x: lo.x != null ? lo.x : v.x, y: lo.y != null ? lo.y : v.y};
  }
  const player = $("#player"), ov = $("#tOverlay"), real = $("#tReal");

  // a font that is not installed in Windows (Anton) comes from the app
  const ff = document.createElement("style");
  ff.textContent = "@font-face{font-family:'Anton';src:url('/api/font/Anton-Regular.ttf')}";
  document.head.appendChild(ff);

  api("/api/text/default").then((d) => {
    presets = d.presets; safe = d.safe;
    styles = d.styles || {}; myStyles = d.my_styles || []; if (d.style_keys) styleKeys = d.style_keys;
    hookSec = d.hook_seconds || 1.6; srvK = d.font_k || {};
    $("#tFont").innerHTML = d.fonts.map((f) => `<option>${esc(f)}</option>`).join("");
    fillStyles(); if (on) fill();
  }).catch(() => {});

  const eff = (el) => ({...(base ? base[el] : {}), ...(dflt[el] || {}), ...(own[el] || {})});
  const mine = (el) => (own[el] = own[el] || {});

  // ------------------------------------------------------------------ where the picture is inside the <video>
  function contentRect() {
    const r = player.getBoundingClientRect(), wr = $("#vwrap").getBoundingClientRect();
    const asp = base ? base.aspect : 9 / 16;
    let w = r.width, h = r.height;
    if (w / h > asp) w = h * asp; else h = w / asp;
    return {left: r.left - wr.left + (r.width - w) / 2, top: r.top - wr.top + (r.height - h) / 2, w, h};
  }
  function place() {
    if (!on || !base) return;
    const c = contentRect();
    Object.assign(ov.style, {left: c.left + "px", top: c.top + "px", width: c.w + "px", height: c.h + "px"});
    const s = base.safe;
    Object.assign($("#tSafe").style, {left: s.left * 100 + "%", right: (1 - s.right) * 100 + "%", top: s.top * 100 + "%", bottom: (1 - s.bottom) * 100 + "%"});
    const k = Math.min(c.w / 1080, c.h / 1920);
    for (const el of ["cap2", "cap", "title", "hook"]) draw(el, k, c);
  }

  // ------------------------------------------------------------------ built-in + Gemini captions (same rule as cut.caption_tracks)
  const shown = {built: true, ai: false};
  function tracks() {                                  // main = the normal place; second = Gemini's lines when both are shown
    const b = capList("built"), a = capList("ai"), said = (l) => l.filter((w) => !w.own);
    const main = [...b, ...a].filter((w) => w.own).concat(shown.built ? said(b) : shown.ai ? said(a) : []).sort((x, y) => x.s - y.s);
    return {main, second: shown.built && shown.ai ? said(a) : []};
  }
  function secondY(y, size) {                          // same numbers as cut.second_y
    const d = Math.max(0.09, Math.min(0.25, size * 1.2 / 1000));
    return y - d >= 0.2 ? y - d : y + d;
  }

  // ------------------------------------------------------------------ timing (same as cut.make_ass)
  const clean = (s) => String(s || "").replace(EMOJI, "").replace(/[\\{}]/g, "").split(/\s+/).filter(Boolean).join(" ");
  function capGroups(list = capList()) {
    const n = Math.max(1, Math.min(3, clip.words_per_caption || 2)), out = [];
    const st = clip.edits?.start ?? clip.window.start, b = clip.window.start;
    let cur = [];
    const all = list, mine1 = all.filter((w) => w.own);       // your own captions: the spoken words wait meanwhile
    for (const w0 of all) {
      if (!w0.own && mine1.some((o) => w0.s >= o.s - 0.01 && w0.s < o.e - 0.01)) continue;
      const w = {...w0, s: w0.s + b - st, e: w0.e + b - st};
      if (cur.length && (cur.length >= n || w.own || cur[cur.length - 1].own || w.s - cur[cur.length - 1].e > 0.6 || w.spk !== cur[cur.length - 1].spk)) { out.push(cur); cur = []; }
      cur.push({...w, s0: w0.s});
    }
    if (cur.length) out.push(cur);
    out.forEach((g) => { g.id = g[0].id || captionId(g[0].s0); });
    return {n, gs: out, toff: st - b};
  }
  // every caption event: when it shows, its words, the highlighted word, its colour (one-word mode)
  function capEvents(list = tracks().main) {
    const {n, gs, toff} = capGroups(list), v = eff("cap"), ev = [];
    const up = (s) => (base.cap.uppercase ? s.toUpperCase() : s);
    const sh = +(v.t_shift || 0), ext = +(v.t_extend || 0);
    const cycle = [v.hl || "#FFFF00", v.color, base.cap.accent || "#39FF88"];
    let kk = 0;
    const push = (o) => {
      let {s, e} = o;
      if (ext && o.nxt != null) e = Math.max(e, Math.min(e + ext, o.nxt));
      s = Math.max(0, s + sh); e = Math.max(0.05, e + sh);
      const lo = o.lo;                                  // this line's own start / end (same rule as cut.cap_line)
      if (lo && lo.s != null) { const S = lo.s - toff; s = o.off ? Math.max(s, S) : S; }
      if (lo && lo.e != null) { const E = lo.e - toff; e = o.last ? E : Math.min(e, E); }
      if (e > s) ev.push({...o, s, e});
    };
    gs.forEach((g, gi) => {
      const nxt = gs[gi + 1] ? gs[gi + 1][0].s : null;
      const lo = lineOf(g.id, gi), id = g.id;
      if (lo && lo.hidden) return;                      // switched off: not shown, not rendered (text + timing kept)
      if (n === 1) {
        const w = g[0], t = clean(up(w.w));
        if (!t) return;
        let e = nxt ?? w.e + 0.3;
        e = Math.min(Math.max(e, w.s + 0.15), w.e + 0.6);
        if (w.own) e = Math.min(e, w.e);                // your own caption: exactly the time you chose
        const col = base.cap.keyed ? (w.key ? cycle[0] : v.color) : cycle[kk % 3];
        kk++;
        push({gi, id, lo, s: w.s, e, nxt, words: [t], active: null, off: 0, last: true, col});
        return;
      }
      let gEnd = g[g.length - 1].e + (g[g.length - 1].own ? 0 : 0.25);
      if (nxt != null) gEnd = Math.min(gEnd, nxt);
      const words = g.map((x) => clean(up(x.w)));
      g.forEach((w, i) => {
        let e = i + 1 < g.length ? g[i + 1].s : gEnd;
        if (e <= w.s) e = w.s + 0.05;
        const last = i + 1 === g.length;
        push({gi, id, lo, s: w.s, e, nxt: last ? nxt : null, words, active: i, off: Math.round((w.s - g[0].s) * 1000), last});
      });
    });
    return ev;
  }
  function lineNow(t, list) {
    const ev = capEvents(list);
    let x = ev.find((e) => t >= e.s && t < e.e);
    if (x) return {ev: x, live: true};
    x = ev.find((e) => e.s > t) || ev[ev.length - 1];
    return {ev: x || null, live: false};
  }
  function elWin(el) {
    const dur = player.duration && isFinite(player.duration) ? player.duration : 1e9, v = eff(el);
    const s = Math.max(0, Math.min(dur, +(v.t_in || 0)));
    const e = v.t_out != null ? Math.min(dur, +v.t_out) : el === "title" ? dur : Math.min(dur, hookSec);
    return {s, e};
  }

  // ------------------------------------------------------------------ animations (same maths as textfx.anim)
  const REST = {op: 1, sx: 1, sy: 1, dy: 0, tw: null};
  const lin = (t, t1, t2, a, b) => (t <= t1 ? a : t >= t2 ? b : a + (b - a) * (t - t1) / (t2 - t1));
  function animAt(v, t, L, H, box) {
    const a = v.anim || "none", D = Math.trunc(+v.anim_ms || 300), d0 = Math.trunc(+v.anim_delay || 0);
    const r = {...REST};
    if (a === "pop") {
      const m = d0 + Math.trunc(0.55 * D);
      if (box) r.op = lin(t, d0, m, 0, 1);
      else r.sx = r.sy = t < m ? lin(t, d0, m, 0.6, 1.15) : lin(t, m, d0 + D, 1.15, 1);
    } else if (a === "fade_in") r.op = lin(t, d0, d0 + D, 0, 1);
    else if (a === "fade_out") { const e2 = Math.max(0, L - d0); r.op = lin(t, Math.max(0, e2 - D), e2, 1, 0); }
    else if (a === "slide_up" || a === "slide_down") {
      r.dy = lin(t, d0, d0 + D, Math.trunc(0.05 * H) * (a === "slide_up" ? 1 : -1), 0);
      r.op = lin(t, d0, d0 + Math.min(D, 200), 0, 1);
    } else if (a === "bounce") {
      const m = d0 + Math.trunc(0.6 * D), m2 = d0 + Math.trunc(0.8 * D);
      r.dy = lin(t, d0, m, -Math.trunc(0.06 * H), 0);
      r.op = lin(t, d0, d0 + Math.trunc(0.25 * D), 0, 1);
      if (!box && t >= m) {
        if (t < m2) { r.sx = lin(t, m, m2, 1, 1.1); r.sy = lin(t, m, m2, 1, 0.88); }
        else { r.sx = lin(t, m2, d0 + D, 1.1, 1); r.sy = lin(t, m2, d0 + D, 0.88, 1); }
      }
    } else if (a === "typewriter") {
      if (box) r.op = lin(t, d0, d0 + 1, 0, 1); else r.tw = {d0, D, t};
    }
    return r;
  }
  // segments [{text, color}] -> html; typewriter: letters not typed yet are invisible (they keep their space)
  function segHtml(segs, tw) {
    const n = segs.reduce((a, s) => a + s.text.replace(/ /g, "").length, 0) || 1;
    let j = 0;
    return segs.map((s) => {
      let h;
      if (!tw) h = esc(s.text);
      else h = [...s.text].map((ch) => {
        if (ch === " ") return " ";
        const tt = tw.d0 + Math.trunc(tw.D * j / n); j++;
        return tw.t >= tt + 1 ? esc(ch) : `<span style="opacity:0">${esc(ch)}</span>`;
      }).join("");
      return s.color ? `<span style="color:${s.color}">${h}</span>` : h;
    }).join("");
  }

  // ------------------------------------------------------------------ measured layout (same as textfx.layout)
  const bgVisible = (v) => v.bg_show !== false && v.bg_style !== "none" && +(v.bg_op || 0) > 0;
  const layoutMode = (v) => !!(bgVisible(v) || (v.bg_style && v.bg_style !== "none") || (+(v.line_h || 1)) !== 1 || +v.max_lines
    || ["pad", "pad_x", "pad_y", "radius", "border_w"].some((k) => v[k] != null) || v.bg_fit === false || v._line);
  function measurer(v, size, sp) {
    cv.font = `${v.weight === "normal" ? 400 : 700} ${size * assToCss(v.font, v.weight)}px '${v.font}'`;
    return (t) => cv.measureText(t).width + sp * t.length;
  }
  function greedy(ws, space, maxW) {
    const lines = []; let cur = [], cw = 0;
    ws.forEach((w, i) => {
      if (cur.length && cw + space + w > maxW) { lines.push(cur); cur = []; cw = 0; }
      cw = cur.length ? cw + space + w : w; cur.push(i);
    });
    if (cur.length) lines.push(cur);
    return lines;
  }
  function layoutOf(words, v, size, k, maxW) {
    const sp = (+v.spacing || 0) * k, ml = +v.max_lines || 0;
    let scale = 1, s, lines, M;
    for (;;) {
      s = size * scale; M = measurer(v, s, sp);
      const ws = words.map(M), space = M(" ");
      lines = greedy(ws, space, maxW);
      if (lines.length > 1) {
        let lo = Math.max(...ws), hi = maxW;
        for (let i = 0; i < 24; i++) { const mid = (lo + hi) / 2; if (greedy(ws, space, mid).length <= lines.length) hi = mid; else lo = mid; }
        lines = greedy(ws, space, hi);
      }
      if (!ml || lines.length <= ml || scale < 0.4) break;
      scale *= 0.9;
    }
    const space = M(" ");
    const out = lines.map((ln) => {
      const offs = []; let x = 0;
      for (const i of ln) { offs.push(x); x += M(words[i]) + space; }
      return {idx: ln, offs, w: x - space};
    });
    return {size: s, lines: out, lh: s, w: out.length ? Math.max(...out.map((l) => l.w)) : 0, M};
  }

  function visible(el) {
    if (el === "title") return $("#tTitle").checked && ($("#mTitle").value || clip.title);
    if (el === "hook") return $("#tHook").checked && ($("#mHook").value || clip.hook);
    const tr = tracks();
    if (el === "cap2") return $("#tCaps").checked && tr.second.length > 0;
    return $("#tCaps").checked && (shown.built || shown.ai || tr.main.length > 0);
  }
  const hex = (h, a) => { const n = parseInt((h || "#000000").slice(1), 16); return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`; };
  const playing = () => !player.paused && !player.ended;

  function draw(el, k, c) {
    const d = $(`.tel[data-el=${el}]`), el2 = el === "cap2";
    if (!visible(el)) { d.style.display = "none"; return; }
    if (el2) el = "cap";                               // Gemini's captions above the built-in ones: the same look, their own height
    let v = eff(el);
    if (!visible(el)) { d.style.display = "none"; return; }
    const t = player.currentTime || 0;
    let x = v.x, y = v.y, words, win, active = null, off = 0, last = true, col = null;
    if (el === "cap") {
      const tr = tracks(), ln = lineNow(t, el2 ? tr.second : tr.main), e = ln.ev;
      if (el2) y = secondY(v.y, v.size);
      words = e ? e.words : ["CAPTION", "TEXT"];
      win = e ? {s: e.s, e: e.e} : null;
      if (e) { active = e.active; off = e.off; last = e.last; col = e.col || null; }
      const gi = e ? e.gi : 0, lid = e ? e.id : "";
      const lo = e ? lineOf(lid, gi) : null;
      v = effLine(lo);                                  // this line's own look over the captions' look
      if (lo && lo.x != null) { x = lo.x; y = lo.y; }
      if (lo && lo.color) col = null;
      d.dataset.gi = gi; d.dataset.lid = lid;
      d.classList.toggle("perline", !!(lo && Object.keys(lo).length));
      d.classList.toggle("lsel", lineScope && !!lid && lid === lineSel);
    } else {
      words = clean(el === "title" ? ($("#mTitle").value || clip.title) : ($("#mHook").value || clip.hook || "").toUpperCase()).split(" ").filter(Boolean);
      win = elWin(el);
    }
    const live = !!win && t >= win.s && t < win.e;
    if (playing() && !live) { d.style.display = "none"; return; }
    d.style.display = "";
    d.classList.toggle("toff", !live);                  // paused outside its time: shown faint so you can still move it
    const L = win ? Math.max(1, Math.round((win.e - win.s) * 1000)) : 1000;
    let av = v;
    if (v.anim && (off || !last)) { av = {...v, anim_delay: Math.trunc(+v.anim_delay || 0) - off}; if (v.anim === "fade_out" && !last) av.anim = "none"; }
    const animOn = playing() && live && v.anim && v.anim !== "none";
    const A = (box) => (animOn ? animAt(av, (t - win.s) * 1000, L, c.h, box) : REST);

    let mult = 1;
    if (el === "cap" && base.cap.one_word) {             // same rule as the renderer: big single word, long ones smaller
      const n = words.join(" ").length;
      mult = 1.35 * (n <= 10 ? 1 : n <= 18 ? 0.75 : 0.6);
    }
    const size = v.size * k * mult;                     // ASS size in screen px
    const al = v.align || "center", rot = +v.rot || 0, sp = (+v.spacing || 0) * k;
    const common = {
      fontFamily: `'${v.font}', 'Arial Black', sans-serif`, fontSize: size * assToCss(v.font, v.weight) + "px",
      fontWeight: v.weight === "normal" ? 400 : 700, color: col || v.color, letterSpacing: sp ? sp + "px" : "normal",
      WebkitTextStroke: v.outline ? `${v.outline * k * 2}px ${v.outline_color || "#000000"}` : "0", paintOrder: "stroke fill",
      textShadow: v.shadow ? `${v.shadow * k}px ${v.shadow * k}px 0 rgba(0,0,0,.55)` : "none",
    };
    const tl = ["nw", "n", "ne", "e", "se", "s", "sw", "w"].map((h) => `<i class="th${h === "se" ? " tres" : ""}" data-h="${h}" title="${h.length === 2 ? "Drag to resize" : h === "e" || h === "w" ? "Drag to change the width" : "Drag to change the height"}"></i>`).join("")
      + `<i class="trot" title="Drag to rotate (Shift = 15° steps)"></i><b class="tlab">${EL_NAME[el]}</b>`, frame = el2 ? "" : tl;
    const tA = A(false), bA = A(true);

    if (!layoutMode(v)) {
      const tx = al === "left" ? "0" : al === "right" ? "-100%" : "-50%";
      const ty = el === "title" ? "0" : "-50%";
      const segs = words.map((w, i) => ({text: (i ? " " : "") + w, color: active != null && i === active ? (v.hl || "#FFFF00") : null}));
      Object.assign(d.style, common, {
        left: x * 100 + "%", top: y * 100 + "%", width: "", height: "", textAlign: al, whiteSpace: "",
        transformOrigin: `${al === "left" ? "0" : al === "right" ? "100%" : "50%"} ${el === "title" ? "0" : "50%"}`,
        transform: `translate(0,${tA.dy}px) translate(${tx},${ty}) rotate(${rot}deg) scale(${tA.sx},${tA.sy})`,
        opacity: tA.op,
        background: "transparent", padding: "0", borderRadius: "",     // a visible background always uses the measured box
        maxWidth: ((v.max_w || (base.safe.right - base.safe.left)) * 100) + "%",
      });
      d.innerHTML = segHtml(segs.length ? segs : [{text: " "}], tA.tw) + frame;
    } else {
      // every line placed by itself + the box drawn behind (textfx / cut.layout_events)
      const maxW = (+v.max_w || (base.safe.right - base.safe.left)) * c.w;
      const lay = layoutOf(words.length ? words : [" "], v, size, k, maxW);
      const lh = lay.lh, lsp = +(v.line_h || 1), n = lay.lines.length;
      const op = bgVisible(v) ? +(v.bg_op || 0) : 0, wordBox = v.bg_style === "word";
      if (wordBox && active == null && el === "cap" && words.length === 1) active = 0;
      const pad0 = v.pad != null ? +v.pad : 14, P = pad0 * k, boxed = op > 0 && !wordBox;
      const Px = boxed ? (v.pad_x != null ? +v.pad_x : pad0) * k : 0, Py = boxed ? (v.pad_y != null ? +v.pad_y : pad0) * k : 0;
      const th_ = lh * (1 + (n - 1) * lsp);
      let bw, bh;                                       // Auto Fit = around the text + padding; else YOUR size (font never changes it)
      if (boxed && v.bg_fit === false && v.bg_w && v.bg_h) { bw = v.bg_w * k; bh = v.bg_h * k; }
      else { bw = lay.w + 2 * Px; bh = th_ + 2 * Py; }
      if (boxed && k) lastBg[el] = {w: bw / k, h: bh / k};
      const X = x * c.w, Y = y * c.h;
      const left = al === "center" ? X - bw / 2 : al === "left" ? X : X - bw;
      const top = el === "title" ? Y : Y - bh / 2;
      const rad = (+v.radius || 0) * k;
      const parts = [];
      if (boxed) {
        const bx = (+v.bg_dx || 0) * k, by = (+v.bg_dy || 0) * k, bd = (+v.border_w || 0) * k;
        if (bd > 0) { const r2 = rad ? rad + bd : 0;
          parts.push(`<div class="tbox" style="left:${bx - bd}px;top:${by - bd}px;width:${bw + 2 * bd}px;height:${bh + 2 * bd}px;border-radius:${Math.min(r2, bw / 2 + bd, bh / 2 + bd)}px;background:${hex(v.border_color || "#FFFFFF", op / 100)};opacity:${bA.op}"></div>`); }
        parts.push(`<div class="tbox" style="left:${bx}px;top:${by}px;width:${bw}px;height:${bh}px;border-radius:${Math.min(rad, bw / 2, bh / 2)}px;background:${hex(v.bg, op / 100)};opacity:${bA.op}"></div>`);
      }
      const nChars = words.reduce((a, w) => a + w.length, 0) || 1;
      let j = 0;
      const hl = v.hl || "#FFFF00", tc = v.color;
      lay.lines.forEach((ln, i) => {
        const yc = (bh - th_) / 2 + lh / 2 + i * lh * lsp;
        const xa = al === "center" ? bw / 2 : al === "left" ? Px : bw - Px;
        const lineLeft = al === "center" ? xa - ln.w / 2 : al === "left" ? xa : xa - ln.w;
        const segs = ln.idx.map((wi, q) => {
          const text = (q ? " " : "") + words[wi];
          if (active != null && wi === active) {
            if (wordBox) {
              const ww = lay.M(words[wi]);
              parts.push(`<div class="tbox" style="left:${lineLeft + ln.offs[q] - P}px;top:${yc - lh / 2 - P / 2}px;width:${ww + 2 * P}px;height:${lh + P}px;border-radius:${Math.min(rad, (ww + 2 * P) / 2, (lh + P) / 2)}px;background:${hex(hl, op > 0 ? op / 100 : 1)};opacity:${bA.op}"></div>`);
              return {text, color: tc};
            }
            return {text, color: hl};
          }
          return {text, color: null};
        });
        // typewriter counts letters across all lines (spaces skipped)
        let tw = null;
        if (tA.tw) {
          const before = j; j += segs.reduce((a, s) => a + s.text.replace(/ /g, "").length, 0);
          tw = {...tA.tw, D: tA.tw.D, d0: tA.tw.d0, t: tA.tw.t, j0: before, n: nChars};
        }
        const html = tw ? twLine(segs, tw) : segHtml(segs, null);
        const tx = al === "center" ? "-50%" : al === "left" ? "0" : "-100%";
        parts.push(`<span class="tline" style="left:${xa}px;top:${yc}px;transform:translate(${tx},-50%) scale(${tA.sx},${tA.sy});transform-origin:${al === "center" ? "50%" : al === "left" ? "0" : "100%"} 50%;opacity:${tA.op}">${html}</span>`);
      });
      Object.assign(d.style, common, {
        left: left + "px", top: top + "px", width: bw + "px", height: bh + "px", maxWidth: "none", whiteSpace: "nowrap",
        transformOrigin: `${X - left}px ${Y - top}px`, transform: `translate(0,${tA.dy || bA.dy}px) rotate(${rot}deg)`,
        opacity: 1, background: "transparent", padding: "0", textAlign: "left", color: col || v.color,
      });
      d.innerHTML = parts.join("") + frame;
    }
    d.classList.toggle("lay", layoutMode(v));
    d.classList.toggle("sel", el === sel && !el2);
  }
  function twLine(segs, tw) {        // typewriter inside the measured layout: the letter count runs on from the line before
    let j = tw.j0;
    return segs.map((s) => {
      const h = [...s.text].map((ch) => {
        if (ch === " ") return " ";
        const tt = tw.d0 + Math.trunc(tw.D * j / tw.n); j++;
        return tw.t >= tt + 1 ? esc(ch) : `<span style="opacity:0">${esc(ch)}</span>`;
      }).join("");
      return s.color ? `<span style="color:${s.color}">${h}</span>` : h;
    }).join("");
  }

  // while the video plays, redraw every frame so the animations and timing run live
  function loop() { raf = 0; if (!on) return; place(); if (playing()) raf = requestAnimationFrame(loop); }
  player.addEventListener("play", () => { if (on && !raf) raf = requestAnimationFrame(loop); });
  ["pause", "seeked", "ended"].forEach((e) => player.addEventListener(e, place));

  // ------------------------------------------------------------------ the form <-> the selected element
  const num = (v, d) => (v == null || v === "" ? d : +v);
  function fill() {
    if (!base) return;
    const v = effSel();
    $("#tSize").value = v.size; $("#tSizeV").textContent = Math.round(v.size);
    if (document.activeElement !== $("#tSizeN")) $("#tSizeN").value = Math.round(v.size);
    // background: its own values, never derived from the font
    const bgOn = bgVisible(v);
    $("#tBgShow").checked = v.bg_show !== false && v.bg_style !== "none";
    $("#tBgFit").checked = v.bg_fit !== false;
    const pad0 = num(v.pad, 14);
    $("#tPadX").value = num(v.pad_x, pad0); $("#tPadXV").textContent = num(v.pad_x, pad0);
    $("#tPadY").value = num(v.pad_y, pad0); $("#tPadYV").textContent = num(v.pad_y, pad0);
    const box = lastBg[sel] || {w: 600, h: 120};
    if (document.activeElement !== $("#tBgW")) $("#tBgW").value = Math.round(v.bg_fit === false && v.bg_w ? v.bg_w : box.w);
    if (document.activeElement !== $("#tBgH")) $("#tBgH").value = Math.round(v.bg_fit === false && v.bg_h ? v.bg_h : box.h);
    ["#tBgW", "#tBgH"].forEach((q) => { $(q).disabled = !bgOn; });
    $("#tBgDx").value = num(v.bg_dx, 0); $("#tBgDxV").textContent = num(v.bg_dx, 0);
    $("#tBgDy").value = num(v.bg_dy, 0); $("#tBgDyV").textContent = num(v.bg_dy, 0);
    $("#tBordW").value = num(v.border_w, 0); $("#tBordWV").textContent = num(v.border_w, 0);
    $("#tBordC").value = v.border_color || "#FFFFFF";
    document.querySelectorAll("#tsBg .tbgdep").forEach((x) => x.classList.toggle("dim", !bgOn));
    $("#tBgState").textContent = bgOn ? "" : (v.bg_show === false ? "Background is off - its settings are kept" : +(v.bg_op || 0) === 0 ? "Opacity 0 % - nothing is drawn" : "Style: None");
    fillLines();
    $("#tFont").value = v.font; $("#tWeight").value = v.weight || "bold";
    $("#tColor").value = v.color; $("#tHl").value = v.hl || "#FFFF00";
    $("#tBg").value = v.bg || "#000000"; $("#tBgOp").value = v.bg_op || 0; $("#tBgOpV").textContent = (v.bg_op || 0) + "%";
    $("#tOut").value = v.outline || 0; $("#tOutV").textContent = v.outline || 0; $("#tOutC").value = v.outline_color || "#000000";
    $("#tSh").value = v.shadow || 0; $("#tShV").textContent = v.shadow || 0;
    // typography + appearance
    $("#tRot").value = num(v.rot, 0); $("#tRotV").textContent = num(v.rot, 0) + "°";
    $("#tSpacing").value = num(v.spacing, 0); $("#tSpacingV").textContent = num(v.spacing, 0);
    $("#tLineH").value = num(v.line_h, 1); $("#tLineHV").textContent = num(v.line_h, 1).toFixed(2) + "×";
    const mw = Math.round(num(v.max_w, base.safe.right - base.safe.left) * 100);
    $("#tMaxW").value = mw; $("#tMaxWV").textContent = v.max_w ? mw + "%" : "Auto";
    $("#tMaxLines").value = String(num(v.max_lines, 0));
    $("#tBgStyle").value = v.bg_style || (v.bg_op ? "solid" : "none");
    $("#tRadius").value = num(v.radius, 0); $("#tRadiusV").textContent = num(v.radius, 0);
    // animation + timing
    $("#tAnim").value = v.anim || "";
    $("#tAnimMs").value = num(v.anim_ms, 300); $("#tAnimMsV").textContent = num(v.anim_ms, 300) + " ms";
    $("#tAnimDelay").value = num(v.anim_delay, 0); $("#tAnimDelayV").textContent = num(v.anim_delay, 0) + " ms";
    const animOn = !!v.anim && v.anim !== "none";
    ["#tAnimMs", "#tAnimDelay"].forEach((s) => $(s).disabled = !animOn);
    document.querySelectorAll(".tspeed button").forEach((b) => { b.disabled = !animOn; b.classList.toggle("on", animOn && +b.dataset.ms === num(v.anim_ms, 300)); });
    $("#tTimeEl").style.display = sel === "cap" ? "none" : "";
    $("#tTimeCap").style.display = sel === "cap" ? "" : "none";
    const w = clip && sel !== "cap" ? elWin(sel) : null;
    $("#tIn").value = v.t_in ?? ""; $("#tOut2").value = v.t_out ?? "";
    if (w) { $("#tIn").placeholder = "0.0"; $("#tOut2").placeholder = w.e < 1e8 ? w.e.toFixed(1) : "end"; }
    $("#tShift").value = num(v.t_shift, 0); $("#tShiftV").textContent = (num(v.t_shift, 0) > 0 ? "+" : "") + num(v.t_shift, 0).toFixed(2) + " s";
    $("#tExtend").value = num(v.t_extend, 0); $("#tExtendV").textContent = "+" + num(v.t_extend, 0).toFixed(2) + " s";
    $("#tAnimInfo").textContent = sel === "cap" ? "Captions animate when each caption line appears."
      : w ? `${EL_NAME[sel]} shows ${w.s.toFixed(1)}–${w.e < 1e8 ? w.e.toFixed(1) : "end"} s` : "";
    document.querySelectorAll(".tal button").forEach((b) => b.classList.toggle("on", b.dataset.a === (v.align || "center")));
    document.querySelectorAll(".tsel button").forEach((b) => b.classList.toggle("on", b.dataset.el === sel));
    $("#tHlRow").style.display = sel === "cap" ? "" : "none";
    const preset = Object.entries(presets).find(([, y]) => Math.abs(y - v.y) < 0.006 && Math.abs(v.x - base[sel].x) < 0.006);
    document.querySelectorAll(".tpresets button").forEach((b) => b.classList.toggle("on", preset && b.dataset.p === preset[0]));
    $("#tCustom").classList.toggle("on", !preset && (own[sel]?.x != null || own[sel]?.y != null));
    $("#txtInfo").textContent = Object.keys(own).length ? "· your own" : "· the look's default";
    $("#pzSel2").textContent = lineMode1() ? "Editing: the selected caption only" : sel === "cap" ? "Editing: all captions" : "";
    $("#tStyleDel").disabled = !myStyles.some((s) => "my:" + s.name === $("#tStyle").value);
    fillPz();
  }
  function set(key, val) {
    const m = tgt(), was = effSel();
    if (val === null || val === undefined) delete m[key]; else m[key] = val;
    if (lineMode1() && (key === "x" || key === "y")) {   // a line position is always x AND y
      if (m.x == null) m.x = +was.x.toFixed(4); if (m.y == null) m.y = +was.y.toFixed(4);
    }
    touch();
  }
  // ---------------------------------------------------------------- AUTOSAVE (every change, 0.6 s after the last one)
  let saveT = 0, savePend = null, saveTry = 0;
  function saveState(t, cls) { const e = $("#tSaveSt"); if (e) { e.textContent = t; e.className = "tsave " + (cls || ""); } }
  const flags = () => ({show_cap_built: shown.built, show_cap_ai: shown.ai});
  function snapshot() {
    return {...(pend.captions ? {captions: pend.captions} : {}), ...(pend.captions_ai ? {captions_ai: pend.captions_ai} : {}),
      ...(clip.show_cap_built !== undefined ? flags() : {}), text: JSON.parse(JSON.stringify(own)), show_captions: $("#tCaps").checked, show_title: $("#tTitle").checked, show_hook: $("#tHook").checked};
  }
  function queueSave() {
    if (!clip) return;
    savePend = {id: clip.id, body: snapshot()}; saveTry = 0;
    saveState("Saving…", "busy");
    clearTimeout(saveT); saveT = setTimeout(flushSave, 600);
  }
  async function flushSave() {
    clearTimeout(saveT);
    const p = savePend; if (!p) return;
    savePend = null;
    try {
      const r = await fetch(`/api/clip/${p.id}/text-save`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(p.body)});
      if (!r.ok) throw new Error(((await r.json().catch(() => ({}))).detail) || r.statusText);
      if (clip && clip.id === p.id) {
        changed = false; clip.text = p.body.text; clip.text_needs_render = true;
        saveState("Saved", "ok"); note();
      }
    } catch (e) {
      if (!savePend) savePend = p;                     // keep it: tried again, never reported as saved
      saveState("Save failed - " + e.message + (saveTry < 3 ? " · retrying" : ""), "bad");
      if (saveTry++ < 3) saveT = setTimeout(flushSave, 3000);
    }
  }
  function touch() { changed = true; place(); fill(); queueSave(); }
  ["#tTitle", "#tCaps", "#tHook"].forEach((q) => $(q).addEventListener("change", () => { if (on) queueSave(); syncMaster(); }));

  const bind = (id, key, isNum, lab, suf = "") => $(id).addEventListener("input", (e) => {
    const v = isNum ? +e.target.value : e.target.value; if (lab) $(lab).textContent = v + suf; set(key, v);
  });
  bind("#tSize", "size", true, "#tSizeV"); bind("#tFont", "font"); bind("#tWeight", "weight");
  $("#tSizeN").addEventListener("change", (e) => { const n = +e.target.value; if (isFinite(n) && n > 0) set("size", Math.round(clampN(n, 16, 320))); });
  $("#tSizeDn").onclick = () => set("size", Math.round(clampN(+effSel().size - 2, 16, 320)));
  $("#tSizeUp").onclick = () => set("size", Math.round(clampN(+effSel().size + 2, 16, 320)));
  bind("#tColor", "color"); bind("#tHl", "hl"); bind("#tBg", "bg"); bind("#tBgOp", "bg_op", true, "#tBgOpV", "%");
  bind("#tOut", "outline", true, "#tOutV"); bind("#tOutC", "outline_color"); bind("#tSh", "shadow", true, "#tShV");
  bind("#tRot", "rot", true); bind("#tSpacing", "spacing", true); bind("#tLineH", "line_h", true);
  bind("#tRadius", "radius", true);
  bind("#tPadX", "pad_x", true); bind("#tPadY", "pad_y", true); bind("#tBordW", "border_w", true); bind("#tBordC", "border_color");
  bind("#tBgDx", "bg_dx", true); bind("#tBgDy", "bg_dy", true);
  $("#tBgShow").addEventListener("change", (e) => {
    const m = tgt();
    if (e.target.checked) { delete m.bg_show; if (effSel().bg_style === "none") m.bg_style = "solid"; if (!+(effSel().bg_op || 0)) m.bg_op = 70; }
    else m.bg_show = false;                             // off: every background value is kept
    touch();
  });
  $("#tBgFit").addEventListener("change", (e) => {
    const m = tgt();
    if (e.target.checked) m.bg_fit = true;
    else { const b = lastBg[sel] || {w: 600, h: 120}; m.bg_fit = false; if (!m.bg_w) m.bg_w = Math.round(b.w); if (!m.bg_h) m.bg_h = Math.round(b.h); }
    touch();
  });
  const bgDim = (key) => (e) => { const n = Math.round(+e.target.value); if (!isFinite(n) || n <= 0) return;
    const m = tgt(), b = lastBg[sel] || {w: 600, h: 120};
    m.bg_fit = false; if (!m.bg_w) m.bg_w = Math.round(b.w); if (!m.bg_h) m.bg_h = Math.round(b.h); m[key] = n; touch(); };
  $("#tBgW").addEventListener("change", bgDim("bg_w")); $("#tBgH").addEventListener("change", bgDim("bg_h"));
  bind("#tAnimMs", "anim_ms", true); bind("#tAnimDelay", "anim_delay", true);
  bind("#tShift", "t_shift", true); bind("#tExtend", "t_extend", true);
  $("#tMaxW").addEventListener("input", (e) => set("max_w", +e.target.value / 100));
  $("#tMaxLines").addEventListener("change", (e) => set("max_lines", +e.target.value || null));
  $("#tAnim").addEventListener("change", (e) => set("anim", e.target.value || null));
  document.querySelectorAll(".tspeed button").forEach((b) => b.onclick = () => set("anim_ms", +b.dataset.ms));
  // background style: a starting point for the box (opacity, corners, padding) - every value stays adjustable
  $("#tBgStyle").addEventListener("change", (e) => {
    // a style is a starting point for the box; None just hides it - padding, colour, corners, size stay as you set them
    const m = tgt(), s = e.target.value, v = effSel();
    m.bg_style = s;
    if (s !== "none") delete m.bg_show;
    if (s === "solid") { m.bg_op = 100; }
    else if (s === "transparent") { m.bg_op = 55; }
    else if (s === "rounded") { m.bg_op = Math.max(70, +v.bg_op || 0); if (v.radius == null || +v.radius === 0) m.radius = 18; }
    else if (s === "highlight") { m.bg_op = 100; if (!m.bg) m.bg = v.hl || "#FFD400"; if (v.radius == null) m.radius = 8; }
    else if (s === "word") { m.bg_op = 100; if (v.radius == null) m.radius = 10; }
    touch();
  });
  const timeIn = (id, key) => $(id).addEventListener("change", (e) => {
    const t = e.target.value === "" ? null : Math.max(0, +e.target.value);
    set(key, t == null ? null : Math.round(t * 100) / 100);
  });
  timeIn("#tIn", "t_in"); timeIn("#tOut2", "t_out");
  document.querySelectorAll("[data-now]").forEach((b) => b.onclick = () => {
    const inp = $("#" + b.dataset.now); inp.value = (player.currentTime || 0).toFixed(2); inp.dispatchEvent(new Event("change"));
  });
  // play this element's animation once on the real video (exactly the timing the render uses)
  $("#tAnimPrev").onclick = () => {
    if (!clip || !clip.has_video) return;
    let s, e;
    const v = eff(sel), D = (+v.anim_ms || 300) + (+v.anim_delay || 0);
    if (sel === "cap") { const ln = lineNow(player.currentTime || 0); if (!ln.ev) return; const g = capEvents().filter((x) => x.gi === ln.ev.gi); s = g[0].s; e = g[g.length - 1].e; }
    else ({s, e} = elWin(sel));
    if (!(e > s)) return toast("This text is not shown at any time - check Appears / Disappears");
    let from = s, to = Math.min(e, s + D / 1000 + 0.6);
    if (v.anim === "fade_out") { from = Math.max(s, e - D / 1000 - 0.6); to = e; }
    clearTimeout(prevStop);
    player.currentTime = Math.max(0, from - 0.05);
    player.play().catch(() => {});
    prevStop = setTimeout(() => player.pause(), (to - from + 0.1) * 1000);
  };
  document.querySelectorAll(".tal button").forEach((b) => b.onclick = () => set("align", b.dataset.a));
  document.querySelectorAll(".tsel button").forEach((b) => b.onclick = () => { sel = b.dataset.el; place(); fill(); });
  // ---------------------------------------------------------------- captions list: every caption line, eye, timing
  document.querySelectorAll("[data-ls]").forEach((b) => b.onclick = () => {
    lineScope = b.dataset.ls === "one"; sel = "cap";
    if (lineScope && !lineSel) { const ln = lineNow(player.currentTime || 0); lineSel = ln.ev ? ln.ev.id : (capGroups().gs[0] || {}).id || null; }
    place(); fill();
  });
  function groupTimes(g, toff) {                       // a line's shown time (clip seconds), with its own start / end
    const lo = lineOf(g.id, 0);
    return {s: lo && lo.s != null ? lo.s - toff : g[0].s, e: lo && lo.e != null ? lo.e - toff : g[g.length - 1].e};
  }
  function fillLines() {
    const box = $("#tLines"); if (!box || !clip) return;
    if (lineSel && !capGroups().gs.some((g) => g.id === lineSel)) {      // a caption of the other version was clicked on the video
      const other = capTrack === "built" ? "ai" : "built";
      if (capGroups(capList(other)).gs.some((g) => g.id === lineSel)) capTrack = other;
    }
    syncVersions();
    const {gs, toff} = capGroups();
    $("#tLinesN").textContent = `${gs.length} caption${gs.length === 1 ? "" : "s"}`;
    document.querySelectorAll("[data-ls]").forEach((b) => b.classList.toggle("on", (b.dataset.ls === "one") === lineScope));
    const html = gs.map((g, gi) => {
      const lo = lineOf(g.id, gi) || {}, t = groupTimes(g, toff), mineN = Object.keys(lo).filter((k) => k !== "hidden").length;
      return `<div class="tln ${g.id === lineSel ? "on" : ""} ${lo.hidden ? "hid" : ""}" data-lid="${g.id}" data-gi="${gi}" role="option" aria-selected="${g.id === lineSel}">
        <button class="teye" data-eye="${g.id}" title="${lo.hidden ? "Hidden - click to show this caption" : "Shown - click to hide this caption (text + timing are kept)"}" aria-label="${lo.hidden ? "Show" : "Hide"} caption">${lo.hidden ? "◌" : "●"}</button>
        <span class="tlt">${t.s.toFixed(1)}–${t.e.toFixed(1)} s</span><span class="tlx">${esc(g.map((w) => clean(w.w)).join(" "))}</span>${mineN ? `<i class="pill" title="This caption has its own settings">own</i>` : ""}<button class="tbin" data-bin="${g.id}" data-ic="delete" title="Remove this caption" aria-label="Remove the caption ${esc(g.map((w) => clean(w.w)).join(" "))}"></button></div>`;
    }).join("") || `<div class="muted small">${capTrack === "ai" ? (clip.captions_ai == null ? "Gemini has not written captions for this clip yet." : "Gemini found nothing to write for this clip.") : "The app heard no words in this clip."}</div>`;
    if (box.dataset.h !== html) { box.dataset.h = html; box.innerHTML = html; Shared.decorate(box); const on1 = box.querySelector(".tln.on"); if (on1 && lineScope) on1.scrollIntoView({block: "nearest"}); }
    const g = gs.find((x) => x.id === lineSel);
    $("#tLnTime").style.display = lineMode1() && g ? "" : "none";
    if (g) {
      const t = groupTimes(g, toff);
      const put = (q, val) => { if (document.activeElement !== $(q)) $(q).value = val; };
      put("#tLnW", g.map((w) => w.w).join(" ")); put("#tLnS", t.s.toFixed(2)); put("#tLnE", t.e.toFixed(2)); put("#tLnD", (t.e - t.s).toFixed(2));
    }
  }
  // ---------------------------------------------------------------- built-in / Gemini: hide or show each one, at once
  let gemBusy = null;                                  // the clip Gemini is writing for now
  function syncVersions() {
    $("#tBuilt").checked = shown.built; $("#tGem").checked = shown.ai;
    const has = clip.captions_ai != null || !!pend.captions_ai, busy = gemBusy === clip.id;
    const old = clip.show_cap_built === undefined;       // the running app is older than this page
    $("#tGem").disabled = $("#tGemNew").disabled = busy || old; $("#tBuilt").disabled = old;
    if (old) { $("#tGemMsg").textContent = "Works after the app has been restarted"; return; }
    $("#tGemNew").textContent = has ? "Write again" : "Write them now";
    document.querySelectorAll("[data-track]").forEach((b) => b.classList.toggle("on", b.dataset.track === capTrack));
    if (busy) $("#tGemMsg").textContent = "Gemini is listening to the clip…";
    else if (!$("#tGemMsg").dataset.err) $("#tGemMsg").textContent = !has ? "Not written yet for this clip" : shown.built && shown.ai ? "Both are shown: Gemini's lines have their own height" : !shown.built && !shown.ai ? "Both are hidden" : "";
  }
  function setShown(k, v) {
    shown[k] = v; $("#tGemMsg").dataset.err = "";
    if (v && !$("#tCaps").checked) { $("#tCaps").checked = true; syncMaster(); }
    if (v) capTrack = k; else if (shown.built !== shown.ai) capTrack = shown.built ? "built" : "ai";
    if (lineSel && !capGroups().gs.some((g) => g.id === lineSel)) lineSel = null;
    touch();
  }
  async function writeGemini() {
    const c = clip; if (!c || gemBusy) return;
    gemBusy = c.id; $("#tGemMsg").dataset.err = ""; syncVersions();
    let err = "";
    try {
      const r = await fetch(`/api/clip/${c.id}/gemini-captions`, {method: "POST"}), d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(r.status === 404 || r.status === 405 ? "Works after the app has been restarted" : d.detail || r.statusText);
      c.captions_ai = d.captions_ai;
      if (clip && clip.id === c.id) { delete pend.captions_ai; gemBusy = null; setShown("ai", true); if (!d.captions_ai.length) err = "Gemini found nothing to write for this clip"; }
    } catch (e) { err = e.message; if (clip && clip.id === c.id && c.captions_ai == null) shown.ai = false; }
    gemBusy = null;
    if (clip && clip.id === c.id) { place(); fill(); if (err) { $("#tGemMsg").textContent = err; $("#tGemMsg").dataset.err = "1"; } }
  }
  $("#tBuilt").addEventListener("change", (e) => setShown("built", e.target.checked));
  $("#tGem").addEventListener("change", (e) => {
    if (e.target.checked && clip.captions_ai == null && !pend.captions_ai) writeGemini(); else setShown("ai", e.target.checked);
  });
  $("#tGemNew").onclick = () => {
    if (capList("ai").length && !confirm("Are you sure? Gemini's captions of this clip are replaced by new ones. Captions you added and the built-in captions stay.")) return;
    writeGemini();
  };
  document.querySelectorAll("[data-track]").forEach((b) => b.onclick = () => { capTrack = b.dataset.track; lineSel = null; place(); fill(); });
  $("#tLines").addEventListener("click", (e) => {
    const row = e.target.closest(".tln"); if (!row) return;
    const bin = e.target.closest("[data-bin]");
    if (bin) {
      const g = capGroups().gs.find((x) => x.id === bin.dataset.bin); if (!g) return;
      capSet(capList().filter((w) => !inLine(w, g)));
      if (own.cap && own.cap.lines) delete own.cap.lines[g.id];
      if (lineSel === g.id) lineSel = null;
      touch(); toast("Caption removed. Undo brings it back."); return;
    }
    const eye = e.target.closest("[data-eye]");
    if (eye) {
      const lo = lineObj(eye.dataset.eye);
      if (lo.hidden) delete lo.hidden; else lo.hidden = true;
      if (!Object.keys(lo).length) delete own.cap.lines[eye.dataset.eye];
      touch(); return;
    }
    lineSel = row.dataset.lid; sel = "cap";
    const {gs, toff} = capGroups(), g = gs.find((x) => x.id === lineSel);
    if (g) { player.pause(); player.currentTime = Math.max(0, groupTimes(g, toff).s + 0.02); }
    place(); fill();
  });
  const inLine = (w, g) => g.some((x) => x.s0 === w.s && x.w === w.w && !!x.own === !!w.own);
  // Add caption: your own words at the time you choose
  $("#tAdd").onclick = () => {
    const show = $("#tAddBox").hidden; $("#tAddBox").hidden = !show; $("#tAdd").setAttribute("aria-expanded", show); if (!show) return;
    player.pause(); addTime(); $("#tAddW").focus();
  };
  function addTime() { const s = Math.max(0, player.currentTime || 0), end = player.duration || s + 2; $("#tAddS").value = s.toFixed(2); $("#tAddE").value = Math.max(s + 0.5, Math.min(end, s + 2)).toFixed(2); }
  $("#tAddNow").onclick = addTime;
  $("#tAddOk").onclick = () => {
    const w = $("#tAddW").value.trim(), s = +$("#tAddS").value, e = +$("#tAddE").value, {toff} = capGroups();
    if (!clean(w)) { toast("Write the caption first"); $("#tAddW").focus(); return; }
    if (!(s >= 0 && e > s + 0.09)) { toast("The end must be after the start"); $("#tAddE").focus(); return; }
    if (player.duration && s >= player.duration) { toast("The start is after the end of the clip"); $("#tAddS").focus(); return; }
    if (capList().some((x) => x.own && s + toff < x.e - 0.01 && e + toff > x.s + 0.01)) { toast("Another caption you added is on the screen at that time"); return; }
    const id = "own" + Date.now().toString(36);
    capSet([...capList(), {id, own: true, w, s: +(s + toff).toFixed(2), e: +(e + toff).toFixed(2)}]);
    if (!$("#tCaps").checked) { $("#tCaps").checked = true; syncMaster(); }
    $("#tAddW").value = ""; $("#tAddBox").hidden = true; $("#tAdd").setAttribute("aria-expanded", false);
    lineSel = id; lineScope = true; sel = "cap"; player.currentTime = s + 0.05; touch();
  };
  $("#tAddW").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#tAddOk").click(); });
  $("#tLnW").addEventListener("change", () => {          // other words for the selected caption, same time
    const g = capGroups().gs.find((x) => x.id === lineSel), w = $("#tLnW").value.trim(); if (!g || !clean(w)) { fill(); return; }
    const one = {...capList().find((x) => inLine(x, g)), w, e: +(g[g.length - 1].e - g[0].s + g[0].s0).toFixed(3), id: g.id, ...(g.length > 1 ? {own: true} : {})};
    capSet([...capList().filter((x) => !inLine(x, g)), one]); touch();
  });
  function lineTime(which) {
    const {gs, toff} = capGroups(), g = gs.find((x) => x.id === lineSel); if (!g) return;
    const t = groupTimes(g, toff), lo = lineObj(lineSel);
    let S = t.s, E = t.e;
    if (which === "s") S = Math.max(0, +$("#tLnS").value);
    if (which === "e") E = +$("#tLnE").value;
    if (which === "d") E = S + Math.max(0.1, +$("#tLnD").value);
    if (!(E > S + 0.09)) { toast("The end must be after the start"); fill(); return; }
    if (g[0].own) {                                      // a caption you added: its time itself moves
      delete lo.s; delete lo.e; if (!Object.keys(lo).length) delete own.cap.lines[lineSel];
      if (capList().some((x) => x.own && !inLine(x, g) && S + toff < x.e - 0.01 && E + toff > x.s + 0.01)) { toast("Another caption you added is on the screen at that time"); fill(); return; }
      capSet(capList().map((x) => inLine(x, g) ? {...x, id: g.id, s: +(S + toff).toFixed(2), e: +(E + toff).toFixed(2)} : x)); touch(); return;
    }
    lo.s = +(S + toff).toFixed(2); lo.e = +(E + toff).toFixed(2); touch();
  }
  $("#tLnS").addEventListener("change", () => lineTime("s")); $("#tLnE").addEventListener("change", () => lineTime("e"));
  $("#tLnD").addEventListener("change", () => lineTime("d"));
  $("#tLnReset").onclick = () => { if (!lineSel || !own.cap || !own.cap.lines) return; delete own.cap.lines[lineSel]; touch(); };
  // the master switch = "Captions" under "In the video" (one value)
  function syncMaster() { const m = $("#tCapsMaster"); if (m) { m.checked = $("#tCaps").checked; $("#tCapsMasterV").textContent = m.checked ? "ON" : "OFF"; } }
  $("#tCapsMaster").addEventListener("change", (e) => { $("#tCaps").checked = e.target.checked; $("#tCaps").dispatchEvent(new Event("change")); $("#tCaps").dispatchEvent(new Event("input")); });
  document.querySelectorAll(".tpresets button").forEach((b) => b.onclick = () => {
    const y = presets[b.dataset.p] - (sel === "title" ? 0.03 : 0);
    const m = tgt(); m.y = +y.toFixed(4); m.x = +base[sel].x.toFixed(4); touch();
  });
  $("#tResetPos").onclick = () => {
    const m = tgt(); delete m.x; delete m.y;
    if (!lineMode1() && sel === "cap" && m.lines) for (const id in m.lines) { delete m.lines[id].x; delete m.lines[id].y; }
    touch();
  };
  $("#tResetStyle").onclick = () => { const m = tgt(); STYLE_KEYS.concat(["pad_x", "pad_y", "bg_show", "bg_fit", "bg_w", "bg_h", "bg_dx", "bg_dy", "border_w", "border_color", "size"]).forEach((k) => delete m[k]); touch(); };

  // ------------------------------------------------------------------ reusable styles (built-in + your own)
  function fillStyles() {
    const cur = $("#tStyle").value;
    $("#tStyle").innerHTML = `<option value="">Custom (as it is now)</option>` +
      `<optgroup label="Built-in">${Object.keys(styles).map((n) => `<option value="b:${esc(n)}">${esc(n)}</option>`).join("")}</optgroup>` +
      (myStyles.length ? `<optgroup label="My styles">${myStyles.map((s) => `<option value="my:${esc(s.name)}">${esc(s.name)}</option>`).join("")}</optgroup>` : "");
    $("#tStyle").value = [...$("#tStyle").options].some((o) => o.value === cur) ? cur : "";
  }
  const chosenStyle = () => {
    const v = $("#tStyle").value;
    if (v.startsWith("b:")) return styles[v.slice(2)];
    if (v.startsWith("my:")) return (myStyles.find((s) => s.name === v.slice(3)) || {}).text;
    return null;
  };
  $("#tStyle").addEventListener("change", () => fill());
  $("#tStyleApply").onclick = () => {
    const st = chosenStyle(); if (!st) return toast("Pick a preset first");
    for (const el of ["cap", "title", "hook"]) {
      if (!st[el]) continue;
      const m = mine(el);
      styleKeys.forEach((k) => delete m[k]);          // the look is replaced; what the preset has (position, size, timing) too
      Object.assign(m, st[el]);
    }
    if (st.show) {                                    // a saved preset also remembers which texts are shown
      if ("cap" in st.show) $("#tCaps").checked = st.show.cap;
      if ("title" in st.show) $("#tTitle").checked = st.show.title;
      if ("hook" in st.show) $("#tHook").checked = st.show.hook;
      syncMaster();
    }
    touch();
    toast("Preset applied and saved for this clip - Save + re-render to burn it into the video");
  };
  $("#tStyleSave").onclick = async () => {
    const name = $("#tStyleName").value.trim(); if (!name) return toast("Type a name for your style first");
    const exists = myStyles.some((s) => s.name === name);
    if (exists && !confirm(`Are you sure? Replace your preset "${name}"?`)) return;
    try {
      const r = await api("/api/text/styles", {name, replace: exists, text: {cap: eff("cap"), title: eff("title"), hook: eff("hook"),
        show: {cap: $("#tCaps").checked, title: $("#tTitle").checked, hook: $("#tHook").checked}}});
      myStyles = r.my_styles; fillStyles(); $("#tStyle").value = "my:" + name; $("#tStyleName").value = ""; fill();
      toast(`Saved "${name}" - pick it in Style on any clip`);
    } catch (e) { toast(e.message); }
  };
  $("#tStyleDel").onclick = async () => {
    const v = $("#tStyle").value; if (!v.startsWith("my:")) return;
    if (!confirm(`Are you sure? Delete your style "${v.slice(3)}"? Clips already saved keep their look.`)) return;
    try { const r = await api("/api/text/styles/delete", {name: v.slice(3)}); myStyles = r.my_styles; fillStyles(); fill(); }
    catch (e) { toast(e.message); }
  };

  // ---------------------------------------------------------------- defaults (new clips) + other clips
  const ownNoLines = () => { const o = JSON.parse(JSON.stringify(own)); if (o.cap) delete o.cap.lines; return o; };
  $("#tSaveDef").onclick = async () => {
    if (!confirm("Are you sure? NEW clips (live + finished videos) will get this clip's caption / title / hook settings.\nExisting clips are not changed. Settings of single caption lines are not included.")) return;
    try { await api("/api/text/default", {text: ownNoLines()}); dflt = ownNoLines(); toast("Saved as the default for new clips"); }
    catch (e) { toast("Not saved: " + e.message); }
  };
  $("#tResetDef").onclick = () => {
    if (!Object.keys(own).length) return toast("This clip already uses the default");
    if (!confirm("Are you sure? This clip's own caption / title / hook settings (incl. single captions) go back to the default.")) return;
    own = {}; lineSel = null; touch();
  };
  $("#tApplySel").onclick = () => {
    const list = (typeof clips !== "undefined" ? clips : []).filter((c) => c.state === "ready" && clip && c.id !== clip.id);
    $("#tPickList").innerHTML = list.length ? list.map((c) => `<label class="tpick"><input type="checkbox" value="${c.id}"><span>${esc((c.title || c.id).slice(0, 70))}</span><small class="muted">${c.score != null ? c.score + "/10" : ""}</small></label>`).join("")
      : `<div class="muted small">No other finished clips.</div>`;
    $("#tPick").classList.remove("hidden"); $("#tPickN").textContent = "0 selected";
  };
  $("#tPickList").addEventListener("change", () => { $("#tPickN").textContent = `${$("#tPickList").querySelectorAll("input:checked").length} selected`; });
  $("#tPickAll").onclick = () => { $("#tPickList").querySelectorAll("input").forEach((i) => { i.checked = true; }); $("#tPickList").dispatchEvent(new Event("change")); };
  $("#tPickNone").onclick = () => { $("#tPickList").querySelectorAll("input").forEach((i) => { i.checked = false; }); $("#tPickList").dispatchEvent(new Event("change")); };
  $("#tPickClose").onclick = () => $("#tPick").classList.add("hidden");
  $("#tPickGo").onclick = async () => {
    const ids = [...$("#tPickList").querySelectorAll("input:checked")].map((i) => i.value);
    if (!ids.length) return toast("Select clips first");
    if (!confirm(`Are you sure? ${ids.length} clip${ids.length > 1 ? "s" : ""} get these caption / title / hook settings and are re-rendered.\nTheir own single-caption settings are kept.`)) return;
    try { const r = await api("/api/text/apply", {text: ownNoLines(), scope: "ids", ids, from: clip.id}); toast(`Applied to ${r.count} clip${r.count === 1 ? "" : "s"} - re-rendering`); $("#tPick").classList.add("hidden"); }
    catch (e) { toast(e.message); }
  };
  function note() {
    const n = $("#tNote"); if (!n || !clip) return;
    if (!clip.has_raw) n.innerHTML = "<b>The footage of this clip is gone</b> (deleted after the keep time), so its burned-in text can't be re-rendered. Changes here are saved but can't be burned into this video.";
    else if (!clip.has_clean) n.innerHTML = "Preparing the picture without text… until it is ready, the old burned-in text shows under your preview.";
    else n.innerHTML = clip.text_needs_render ? "Saved. Press <b>Save + re-render</b> to burn it into the video." : "The video shows these settings.";
  }

  $("#tCheck").onclick = async () => {
    if (!clip.has_clean) return toast("Save + re-render once - then the real-render check works for this clip");
    $("#tCheck").disabled = true;
    try {
      const r = await fetch(`/api/clip/${clip.id}/text-preview`, {method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({t: player.currentTime || 0, text: own, ...(clip.show_cap_built !== undefined ? flags() : {}), show_captions: $("#tCaps").checked, show_title: $("#tTitle").checked, show_hook: $("#tHook").checked})});
      if (!r.ok) throw new Error((await r.json()).detail || r.statusText);
      real.src = URL.createObjectURL(await r.blob()); real.classList.remove("hidden");
      toast("Real render shown - click it to close");
    } catch (e) { toast(e.message); }
    $("#tCheck").disabled = false;
  };
  real.onclick = () => real.classList.add("hidden");

  // ------------------------------------------------------------------ dragging, resizing, rotating on the video
  // Positions are fractions of the video (x, y = the text's anchor), the same numbers the renderer uses.
  const SIZE = [16, 320], clampN = (v, a, b) => Math.max(a, Math.min(b, v));
  const scaleSize = (s0, f) => Math.round(clampN(s0 * f, SIZE[0], SIZE[1]));
  ov.addEventListener("pointerdown", (e) => {
    const hit = e.target.closest(".tel"); if (!hit) return;
    e.preventDefault();
    const handle = e.target.closest(".th, .trot");
    let el = hit.dataset.el;
    // the selected layer wins where texts overlap: dragging never grabs another text by accident
    const cur = $(`.tel[data-el=${sel}]`);
    if (!handle && el !== sel && cur.style.display !== "none") {
      const r = cur.getBoundingClientRect();
      if (e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom) el = sel;
    }
    sel = el;
    const d = $(`.tel[data-el=${sel}]`), c = contentRect(), R = ov.getBoundingClientRect();
    const gi = +d.dataset.gi, lid = d.dataset.lid || "";
    if (sel === "cap" && lid) lineSel = lid;            // clicking a caption selects THAT caption line
    place(); fill();
    const lo0 = sel === "cap" ? lineOf(lid, gi) : null;
    // a line with its own place (or "Selected caption only") moves by itself, else all captions move together
    const lineMode = sel === "cap" && !!lid && (lineScope || (lo0 && lo0.x != null));
    const v = effSel(), ve = eff(sel);
    const lp = lineMode ? {x: lo0 && lo0.x != null ? lo0.x : ve.x, y: lo0 && lo0.y != null ? lo0.y : ve.y} : ve;
    const ax = R.left + lp.x * R.width, ay = R.top + lp.y * R.height;
    drag = {mode: handle ? (handle.classList.contains("trot") ? "rot" : handle.dataset.h) : "move", x0: e.clientX, y0: e.clientY,
      px: lp.x, py: lp.y, size: v.size, maxw: v.max_w ? +v.max_w : null, rot: +v.rot || 0, w0: d.clientWidth, h0: d.clientHeight,
      ax, ay, a0: Math.atan2(e.clientY - ay, e.clientX - ax), r0: Math.hypot(e.clientX - ax, e.clientY - ay) || 1,
      w: c.w, h: c.h, lineMode, gi, lid, others: ["cap", "title", "hook"].filter((x) => x !== sel && visible(x)).map((x) => eff(x))};
    ov.setPointerCapture(e.pointerId);
  });
  function guide(id, at) {
    const g = $(id);
    g.classList.toggle("hidden", at == null);
    if (at != null) g.style[id === "#tGuideV" ? "left" : "top"] = at * 100 + "%";
  }
  ov.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.x0, dy = e.clientY - drag.y0, m = tgt(), v = effSel();
    const snapOn = $("#pzSnap").checked && !e.altKey;
    if (drag.mode === "move") {
      const s = base.safe;
      let nx = clampN(drag.px + dx / drag.w, s.left, s.right);
      let ny = clampN(drag.py + dy / drag.h, s.top, s.bottom - (sel === "title" ? 0.04 : 0));
      let gx = null, gy = null;
      if (snapOn) {                                     // centre lines, safe-area centre + edges, the other texts
        const hw = drag.w0 / 2 / drag.w, al = v.align || "center";
        const xs = [0.5, (s.left + s.right) / 2, ...drag.others.map((o) => o.x)];
        if (al === "center") xs.push(s.left + hw, s.right - hw);
        const ys = [0.5, ...drag.others.map((o) => o.y)];
        const tx = 7 / drag.w, ty = 7 / drag.h;
        const bx = xs.map((x) => [Math.abs(x - nx), x]).sort((a, b) => a[0] - b[0])[0];
        if (bx && bx[0] < tx) { nx = bx[1]; gx = nx; }
        const by = ys.map((y) => [Math.abs(y - ny), y]).sort((a, b) => a[0] - b[0])[0];
        if (by && by[0] < ty) { ny = by[1]; gy = ny; }
      }
      guide("#tGuideV", gx); guide("#tGuideH", gy);
      const to = drag.lineMode ? lineObj(drag.lid) : mine(sel);     // the real caption (line or all captions)
      if (drag.lineMode && linesOwn()[String(drag.gi)] && drag.lid !== String(drag.gi)) delete own.cap.lines[String(drag.gi)];
      to.x = +nx.toFixed(4); to.y = +ny.toFixed(4);
      touch();
      return;
    }
    if (drag.mode === "rot") {
      let r = drag.rot + (Math.atan2(e.clientY - drag.ay, e.clientX - drag.ax) - drag.a0) * 180 / Math.PI;
      r = ((r + 540) % 360) - 180;
      if (e.shiftKey) r = Math.round(r / 15) * 15;
      else if (snapOn && Math.abs(r) < 3) r = 0;
      set("rot", Math.round(clampN(r, -45, 45)));
      return;
    }
    const lock = $("#pzLock").checked, corner = drag.mode.length === 2;
    if (corner || lock) {                               // scale: the distance from the anchor
      let f;
      if (corner) f = Math.hypot(e.clientX - drag.ax, e.clientY - drag.ay) / drag.r0;
      else {
        const t = -drag.rot * Math.PI / 180, lx = dx * Math.cos(t) - dy * Math.sin(t), ly = dx * Math.sin(t) + dy * Math.cos(t);
        f = "ew".includes(drag.mode) ? (drag.w0 + (drag.mode === "e" ? 2 : -2) * lx) / drag.w0 : (drag.h0 + (drag.mode === "s" ? 2 : -2) * ly) / drag.h0;
      }
      f = Math.max(0.05, f);
      m.size = scaleSize(drag.size, f);
      if (drag.maxw) m.max_w = +clampN(drag.maxw * f, 0.2, 1).toFixed(3);
      touch();
      return;
    }
    // an edge with the ratio unlocked: sides = text width (it wraps), top / bottom = text size
    const t = -drag.rot * Math.PI / 180, lx = dx * Math.cos(t) - dy * Math.sin(t), ly = dx * Math.sin(t) + dy * Math.cos(t);
    const two = (v.align || "center") === "center" ? 2 : 1;
    if ("ew".includes(drag.mode)) set("max_w", +clampN((drag.w0 + (drag.mode === "e" ? two : -two) * lx) / drag.w, 0.2, 1).toFixed(3));
    else set("size", scaleSize(drag.size, Math.max(0.05, (drag.h0 + (drag.mode === "s" ? 1 : -1) * (sel === "title" ? 1 : 2) * ly) / drag.h0)));
  });
  const end = () => { if (drag) { drag = null; guide("#tGuideV", null); guide("#tGuideH", null); fill(); } };
  ov.addEventListener("pointerup", end); ov.addEventListener("pointercancel", end);

  // ------------------------------------------------------------------ Position & Size panel + layers (under the video)
  const OW = 1080, OH = () => Math.round(1080 / (base?.aspect || 9 / 16));
  function boxNow() {                                   // the selected text's box in video pixels (before rotation)
    const d = $(`.tel[data-el=${sel}]`), c = contentRect();
    if (!d || d.style.display === "none" || !c.w) return null;
    return {w: d.clientWidth / c.w * OW, h: d.clientHeight / c.h * OH()};
  }
  const lastBox = {};
  function fillPz() {
    if (!base) return;
    const v = effSel(), b = boxNow() || lastBox[sel]; if (b) lastBox[sel] = b;
    const put = (id, val) => { const i = $(id); if (document.activeElement !== i) i.value = val; };
    put("#pzX", Math.round(v.x * OW)); put("#pzY", Math.round(v.y * OH()));
    if (b) put("#pzW", Math.round(v.max_w ? v.max_w * OW : b.w));
    const bgb = lastBg[sel];
    $("#pzH").disabled = !bgVisible(v);
    put("#pzH", bgVisible(v) ? Math.round(v.bg_fit === false && v.bg_h ? v.bg_h : (bgb ? bgb.h : 0)) : "");
    $("#pzH").title = bgVisible(v) ? "Height of the background box (pixels) - the font size is not changed" : "Height = font size + lines (switch on a background to set a box height)";
    $("#pzRot").value = +v.rot || 0; $("#pzRotV").textContent = (+v.rot || 0) + "°";
    $("#pzSel").textContent = "Selected: " + EL_NAME[sel] + (visible(sel) ? "" : " (not shown in the video)");
    document.querySelectorAll(".tlayers button").forEach((x) => {
      x.classList.toggle("on", x.dataset.layer === sel); x.setAttribute("aria-checked", x.dataset.layer === sel);
      x.classList.toggle("off", !visible(x.dataset.layer));
    });
  }
  document.querySelectorAll(".tlayers button").forEach((b) => b.onclick = () => {
    sel = b.dataset.layer; place(); fill();
    if (!visible(sel)) toast(`${EL_NAME[sel]} is switched off - tick it under "In the video" to show it`);
  });
  const pzNum = (id, fn) => $(id).addEventListener("change", (e) => { const n = +e.target.value; if (isFinite(n) && e.target.value !== "") fn(n); });
  pzNum("#pzX", (n) => { const s = base.safe; set("x", +clampN(n / OW, s.left, s.right).toFixed(4)); });
  pzNum("#pzY", (n) => { const s = base.safe; set("y", +clampN(n / OH(), s.top, s.bottom).toFixed(4)); });
  pzNum("#pzW", (n) => { if (n > 0) set("max_w", +clampN(n / OW, 0.2, 1).toFixed(3)); });      // text width (it wraps) - not the font
  pzNum("#pzH", (n) => {                                  // the background box height - not the font
    const v = effSel(); if (n <= 0 || !bgVisible(v)) return;
    const m = tgt(), b = lastBg[sel] || {w: 600, h: 120};
    m.bg_fit = false; if (!m.bg_w) m.bg_w = Math.round(b.w); m.bg_h = Math.round(n); touch();
  });
  $("#pzRot").addEventListener("input", (e) => set("rot", +e.target.value));
  $("#pzCentre").onclick = () => { const s = base.safe; set("x", +((s.left + s.right) / 2).toFixed(4)); set("align", "center"); };
  $("#pzCentreV").onclick = () => set("y", 0.5);
  $("#pzReset").onclick = () => {
    const m = tgt(); ["x", "y", "size", "rot", "max_w"].forEach((k) => delete m[k]);
    if (!lineMode1() && sel === "cap" && m.lines) for (const id in m.lines) { delete m.lines[id].x; delete m.lines[id].y; }
    touch();
  };
  $("#pzFit").onclick = () => {                         // inside the safe area: no max width, smaller if too wide, moved in
    const m = mine(sel); delete m.max_w; place();
    const b = boxNow(); if (!b) return toast("Show this text first (it is hidden at this moment)");
    const s = base.safe, sw = (s.right - s.left) * OW, v = eff(sel);
    let w = b.w;
    if (w > sw) { m.size = scaleSize(v.size, sw / w * 0.98); w = w * (m.size / v.size); }
    const al = v.align || "center", hw = w / 2 / OW, x = eff(sel).x;
    if (al === "center") m.x = +clampN(x, s.left + hw, s.right - hw).toFixed(4);
    else if (al === "left") m.x = +clampN(x, s.left, s.right - w / OW).toFixed(4);
    else m.x = +clampN(x, s.left + w / OW, s.right).toFixed(4);
    touch();
  };
  $("#pzSnap").checked = localStorage.getItem("tSnap") !== "0";
  $("#pzSnap").addEventListener("change", (e) => localStorage.setItem("tSnap", e.target.checked ? "1" : "0"));
  $("#pzLock").checked = localStorage.getItem("tLock") !== "0";
  $("#pzLock").addEventListener("change", (e) => localStorage.setItem("tLock", e.target.checked ? "1" : "0"));
  ov.addEventListener("keydown", (e) => {
    const st = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]}[e.key];
    if (!st) return;
    e.preventDefault(); e.stopPropagation();
    const v = effSel(), k = e.shiftKey ? 0.02 : 0.004, s = base.safe;
    const m = tgt();
    m.x = +Math.max(s.left, Math.min(s.right, v.x + st[0] * k)).toFixed(4);
    m.y = +Math.max(s.top, Math.min(s.bottom, v.y + st[1] * k)).toFixed(4);
    touch();
  });
  ["#mTitle", "#mHook", "#tTitle", "#tCaps", "#tHook"].forEach((s) => $(s).addEventListener("input", place));
  player.addEventListener("timeupdate", () => { if (!raf) place(); });
  player.addEventListener("loadedmetadata", () => { place(); fill(); });
  new ResizeObserver(place).observe($("#vwrap"));

  // ------------------------------------------------------------------ text mode = the details box is open
  function setMode(open) {
    on = open && !!clip && !!base;
    ov.classList.toggle("hidden", !on);
    $("#tSide").classList.toggle("hidden", !on);
    real.classList.add("hidden");
    if (!clip) return;
    const t = player.currentTime || 0, want = on && clip.has_clean ? `/media/${clip.id}/clean.mp4?${clip.rendered_at}` : `/media/${clip.id}/clip.mp4?${clip.rendered_at}`;
    if (clip.has_video && !player.src.endsWith(want)) { player.src = want; player.currentTime = t; }
    note();
    if (on && !clip.has_clean && clip.has_raw && !cleaning) makeClean(clip);
    place(); fill();
    if (on && playing() && !raf) raf = requestAnimationFrame(loop);
  }
  $("#txt").addEventListener("toggle", () => setMode($("#txt").open));
  // clips made before the text editor have no picture without text: make it once (same render graph, ~10-30 s)
  let cleaning = null;
  async function makeClean(c) {
    cleaning = c.id; note();
    try {
      const r = await fetch(`/api/clip/${c.id}/make-clean`, {method: "POST"});
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || r.statusText);
      c.has_clean = true;
      if (clip && clip.id === c.id) setMode($("#txt").open);
    } catch (e) { if (clip && clip.id === c.id) $("#tNote").textContent = "The picture without text could not be made: " + e.message; }
    cleaning = null;
  }

  window.TextEd = {
    load(c) {
      if (savePend) flushSave();                      // the last clip's change is saved first (never lost on switching)
      clip = c; base = c.text_base; dflt = c.text_default || {}; own = JSON.parse(JSON.stringify(c.text || {})); changed = false;
      lineSel = null; lineScope = false; capTrack = "built"; $("#tGemMsg").dataset.err = "";
      shown.built = c.show_cap_built !== false; shown.ai = !!c.show_cap_ai;
      $("#txt").style.display = base ? "" : "none";
      $("#tStyle").value = "";
      if (base && own.cap && own.cap.lines) {         // old clips: single-line places stored by number -> by caption id
        const {gs} = capGroups();
        for (const k of Object.keys(own.cap.lines)) if (/^\d+$/.test(k) && gs[+k]) { own.cap.lines[gs[+k].id] = {...own.cap.lines[k], ...(own.cap.lines[gs[+k].id] || {})}; delete own.cap.lines[k]; }
      }
      if (!shown.built && shown.ai) capTrack = "ai";
      saveState(c.text_needs_render ? "Saved · not rendered yet" : "Saved", "ok");
      syncMaster();
      setMode($("#txt").open);
    },
    pending() { if (savePend) flushSave(); return {changed, text: own, scope: "", asDefault: false}; },
    saved() { changed = false; fill(); },
    // Undo / Redo (app.js): a copy of your text settings, and putting one back
    redraw() { if (clip) touch(); },
    shown: () => flags(),
    show(f) { if (f) { shown.built = f.show_cap_built; shown.ai = f.show_cap_ai; } },
    state() { return own ? JSON.parse(JSON.stringify(own)) : {}; },
    restore(o) { if (!clip) return; own = JSON.parse(JSON.stringify(o || {})); touch(); },
    close() { if (savePend) flushSave(); on = false; ov.classList.add("hidden"); $("#tSide").classList.add("hidden"); real.classList.add("hidden"); clip = null; },
  };
})();
