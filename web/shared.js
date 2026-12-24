// Shared by every page: sidebar, top status bar, Quick Settings, notifications bell, theme.
(() => {
  const $q = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
  const call = async (url, body) => {
    const r = await fetch(url, body === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
    let d = null; try { d = await r.json(); } catch (e) {}
    if (!r.ok) { const err = new Error((d && (d.detail || (d.errors && Object.values(d.errors).join(" · ")))) || r.statusText); err.data = d; err.status = r.status; throw err; }
    return d;
  };
  const say = (t) => { const e = $q("#toast"); if (!e) return; e.textContent = t; e.style.display = "block"; clearTimeout(e._t); e._t = setTimeout(() => e.style.display = "none", 3200); };

  // ---------------------------------------------------------------- icons (simple line drawings, made for this app)
  const P = {
    home: '<path d="M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
    clips: '<rect x="3" y="4" width="18" height="13" rx="2"/><path d="M8 21h8M12 17v4"/>',
    queue: '<path d="M12 3l9 5-9 5-9-5z"/><path d="M3 13l9 5 9-5"/><path d="M3 17.5l9 5 9-5" opacity=".5"/>',
    calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
    trend: '<path d="M3 17l6-6 4 4 8-8M15 7h6v6"/>',
    chart: '<path d="M3 21h18M6 17v-5M11 17V7M16 17v-8"/>',
    gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1"/><circle cx="12" cy="12" r="7"/>',
    bell: '<path d="M6 16v-5a6 6 0 0 1 12 0v5l2 2H4z"/><path d="M10 21a2 2 0 0 0 4 0"/>',
    bolt: '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',
    star: '<path d="M12 3l2.8 6 6.2.6-4.7 4.1 1.4 6.3L12 16.7 6.3 20l1.4-6.3L3 9.6 9.2 9z"/>',
    play: '<path d="M8 5l11 7-11 7z" fill="currentColor"/>',
    lock: '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3.5 3 14.5 0 18M12 3c-3 3.5-3 14.5 0 18"/>',
    check: '<circle cx="12" cy="12" r="9"/><path d="M8 12.5l3 3 5-6"/>',
    x: '<circle cx="12" cy="12" r="9"/><path d="M9 9l6 6M15 9l-6 6"/>',
    ranking: '<path d="M4 20v-6h5v6M9.5 20V5h5v15M15 20v-9h5v9M3 20h18"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/>',
    grid: '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>',
    big: '<rect x="4" y="4" width="16" height="16" rx="2"/><path d="M12 4v16"/>',
    disk: '<rect x="3" y="13" width="18" height="7" rx="2"/><path d="M5 13l3-8h8l3 8M7 16.5h.01"/>',
    live: '<circle cx="12" cy="12" r="2"/><path d="M8.5 8.5a5 5 0 0 0 0 7M15.5 8.5a5 5 0 0 1 0 7M5.6 5.6a9 9 0 0 0 0 12.8M18.4 5.6a9 9 0 0 1 0 12.8"/>',
    monitor: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>',
    replay: '<path d="M4 12a8 8 0 1 0 2.3-5.7M4 4v4h4"/>',
    pulse: '<path d="M3 12h4l2-6 4 12 2-6h6"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    upload: '<path d="M12 16V4M7 9l5-5 5 5M4 20h16"/>',
    folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    film: '<rect x="3" y="8" width="18" height="13" rx="2"/><path d="M3 8l2.5-4h13L21 8M8.5 4L7 8M13.5 4L12 8M18 4l-1.5 4"/>',
    spark: '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5L18 18M6 18l2.5-2.5M15.5 8.5L18 6"/>',
    link: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
    minus: '<path d="M6 12h12"/>',
    gamepad: '<rect x="2" y="7" width="20" height="11" rx="5"/><path d="M7 11v3M5.5 12.5h3M15 12h.01M17.5 13.5h.01"/>',
    mic: '<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4M8 22h8"/>',
    chat: '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/>',
    youtube: '<rect x="2" y="5" width="20" height="14" rx="4"/><path d="m10 9 5 3-5 3z"/>',
    pencil: '<path d="M4 20h4L19.5 8.5a2.1 2.1 0 0 0-4-4L4 16z"/><path d="m13.5 6.5 4 4"/>',
    hourglass: '<path d="M6 2h12M6 22h12M7 2c0 5 10 5 10 10S7 17 7 22M17 2c0 5-10 5-10 10s10 5 10 10"/>',
  };
  // DrekQuel UI Icon Pack (web/icons/*.svg): 24x24, currentColor, 1.8 stroke. Same markup as the files (made from them).
  const PACK = {
    "align": "<path d=\"M4 6h16M4 10h11M4 14h16M4 18h11\"/>",
    "animation": "<path d=\"m12 2 2 6 6 2-6 2-2 6-2-6-6-2 6-2zM19 16v6m-3-3h6\"/>",
    "apply": "<circle cx=\"12\" cy=\"12\" r=\"9\"/><path d=\"m7 12 3 3 7-7\"/>",
    "aspect-ratio": "<rect x=\"3\" y=\"5\" width=\"18\" height=\"14\" rx=\"2\"/><path d=\"M8 9h8M8 12h5\"/>",
    "background": "<rect x=\"3\" y=\"4\" width=\"18\" height=\"16\" rx=\"2\"/><path d=\"M7 8h10M7 12h6\"/>",
    "bold": "<path d=\"M6 4h7a4 4 0 0 1 0 8H6zM6 12h8a4 4 0 0 1 0 8H6z\"/>",
    "camera-crop": "<path d=\"M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5\"/>",
    "cancel": "<circle cx=\"12\" cy=\"12\" r=\"9\"/><path d=\"m9 9 6 6m0-6-6 6\"/>",
    "captions": "<rect x=\"3\" y=\"5\" width=\"18\" height=\"14\" rx=\"2\"/><path d=\"M7 10h4m-4 4h3m4-4h3m-3 4h3\"/>",
    "centre": "<circle cx=\"12\" cy=\"12\" r=\"6\"/><path d=\"M12 2v4m0 12v4M2 12h4m12 0h4\"/>",
    "delete": "<path d=\"M4 7h16M9 7V4h6v3M7 7l1 14h8l1-14M10 11v6m4-6v6\"/>",
    "download": "<path d=\"M12 3v12m-5-5 5 5 5-5M4 17v4h16v-4\"/>",
    "duplicate": "<rect x=\"8\" y=\"8\" width=\"12\" height=\"12\" rx=\"2\"/><path d=\"M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h3\"/>",
    "export": "<path d=\"M12 15V3m-5 5 5-5 5 5M4 14v6h16v-6\"/>",
    "facecam": "<rect x=\"3\" y=\"5\" width=\"18\" height=\"14\" rx=\"3\"/><circle cx=\"12\" cy=\"11\" r=\"3\"/><path d=\"M8 16c2-2 6-2 8 0\"/>",
    "fit": "<path d=\"M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5\"/>",
    "font": "<path d=\"M4 19 10 5h4l6 14M7 13h10\"/>",
    "guides": "<path d=\"M12 2v20M2 12h20M5 5l14 14M19 5 5 19\"/>",
    "help": "<circle cx=\"12\" cy=\"12\" r=\"9\"/><path d=\"M9.5 9a2.5 2.5 0 1 1 4.2 1.8c-1.2 1-1.7 1.3-1.7 3M12 17h.01\"/>",
    "highlight": "<path d=\"M12 3v18M3 12h18M5 5l14 14M19 5 5 19\"/>",
    "home": "<path d=\"M3 11 12 3l9 8M5 10v11h14V10M9 21v-7h6v7\"/>",
    "italic": "<path d=\"M14 4h6M4 20h6M15 4 9 20\"/>",
    "layers": "<path d=\"m12 3 9 5-9 5-9-5zM3 12l9 5 9-5M3 16l9 5 9-5\"/>",
    "line-spacing": "<path d=\"M12 3v18m-4-14 4-4 4 4m-8 10 4 4 4-4M4 8h3m-3 8h3\"/>",
    "loop": "<path d=\"m17 2 4 4-4 4M3 11V9a3 3 0 0 1 3-3h15M7 22l-4-4 4-4m14-1v2a3 3 0 0 1-3 3H3\"/>",
    "meme": "<circle cx=\"12\" cy=\"12\" r=\"9\"/><path d=\"M8 10h.01M16 10h.01M8 15c2.5 2.5 5.5 2.5 8 0\"/>",
    "more": "<circle cx=\"5\" cy=\"12\" r=\"1\" fill=\"currentColor\" stroke=\"none\"/><circle cx=\"12\" cy=\"12\" r=\"1\" fill=\"currentColor\" stroke=\"none\"/><circle cx=\"19\" cy=\"12\" r=\"1\" fill=\"currentColor\" stroke=\"none\"/>",
    "move": "<path d=\"M12 2v20M2 12h20M8 6l4-4 4 4M8 18l4 4 4-4M6 8l-4 4 4 4M18 8l4 4-4 4\"/>",
    "music": "<path d=\"M9 18V5l12-2v13\"/><circle cx=\"6\" cy=\"18\" r=\"3\"/><circle cx=\"18\" cy=\"16\" r=\"3\"/>",
    "new-clip": "<rect x=\"3\" y=\"4\" width=\"18\" height=\"16\" rx=\"2\"/><path d=\"M3 9h18m-9 3 5 3-5 3z\"/>",
    "next-frame": "<path d=\"M19 4v16M5 6l8 6-8 6z\"/>",
    "outline": "<rect x=\"4\" y=\"4\" width=\"16\" height=\"16\" rx=\"1\"/><rect x=\"8\" y=\"8\" width=\"8\" height=\"8\"/>",
    "pause": "<path d=\"M8 5v14M16 5v14\"/>",
    "play": "<path d=\"m7 4 13 8-13 8z\" fill=\"currentColor\" stroke=\"none\"/>",
    "presets": "<rect x=\"3\" y=\"3\" width=\"7\" height=\"7\" rx=\"1\"/><rect x=\"14\" y=\"3\" width=\"7\" height=\"7\" rx=\"1\"/><rect x=\"3\" y=\"14\" width=\"7\" height=\"7\" rx=\"1\"/><rect x=\"14\" y=\"14\" width=\"7\" height=\"7\" rx=\"1\"/>",
    "prev-frame": "<path d=\"M5 4v16m14-14-8 6 8 6z\"/>",
    "preview": "<path d=\"M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z\"/><circle cx=\"12\" cy=\"12\" r=\"3\"/>",
    "redo": "<path d=\"m15 7 5 5-5 5M19 12h-9a6 6 0 0 0-6 6\"/>",
    "reset": "<path d=\"M4 7V3m0 4h4M4 7a9 9 0 1 1-1 8\"/>",
    "resize": "<path d=\"M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5\"/>",
    "rotate": "<path d=\"M20 11a8 8 0 0 0-14-5L4 8M4 4v4h4M4 13a8 8 0 0 0 14 5l2-2m0 4v-4h-4\"/>",
    "safe-area": "<rect x=\"3\" y=\"3\" width=\"18\" height=\"18\" rx=\"2\"/><rect x=\"7\" y=\"7\" width=\"10\" height=\"10\" rx=\"1\" stroke-dasharray=\"2 2\"/>",
    "save": "<path d=\"M4 3h13l4 4v14H4zM8 3v6h8V3M8 21v-8h8v8\"/>",
    "set-end": "<path d=\"M17 4v16M7 6l6 6-6 6\"/>",
    "set-start": "<path d=\"M7 4v16m10-14-6 6 6 6\"/>",
    "settings": "<path d=\"M4 6h16M4 12h16M4 18h16\"/><circle cx=\"9\" cy=\"6\" r=\"2\"/><circle cx=\"15\" cy=\"12\" r=\"2\"/><circle cx=\"8\" cy=\"18\" r=\"2\"/>",
    "shadow": "<rect x=\"4\" y=\"4\" width=\"13\" height=\"13\" rx=\"2\"/><path d=\"M8 20h10a2 2 0 0 0 2-2V9\"/>",
    "spacing": "<path d=\"M4 12h16M8 8l-4 4 4 4m8-8 4 4-4 4\"/>",
    "speed": "<path d=\"M4 18a9 9 0 1 1 16 0M12 13l4-4M7 18h10\"/>",
    "split": "<path d=\"M12 3v18M5 7l5 5-5 5M19 7l-5 5 5 5\"/>",
    "star": "<path d=\"m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-3-5.6 3 1.1-6.2L3 9.6l6.2-.9z\"/>",
    "stop": "<rect x=\"5\" y=\"5\" width=\"14\" height=\"14\" rx=\"2\" fill=\"currentColor\" stroke=\"none\"/>",
    "text": "<path d=\"M4 5h16M12 5v15M8 20h8\"/>",
    "timing": "<circle cx=\"12\" cy=\"13\" r=\"8\"/><path d=\"M12 9v5l3 2M9 2h6\"/>",
    "trim": "<circle cx=\"6\" cy=\"6\" r=\"2.5\"/><circle cx=\"6\" cy=\"18\" r=\"2.5\"/><path d=\"m8 7 13 13M8 17 21 4\"/>",
    "undo": "<path d=\"M9 7 4 12l5 5M5 12h9a6 6 0 0 1 6 6\"/>",
    "upload": "<path d=\"M12 16V4m-5 5 5-5 5 5M4 16v4h16v-4\"/>",
    "waveform": "<path d=\"M3 10v4m4-8v12m4-15v18m4-14v10m4-13v16m4-10v4\"/>",
    "zoom-in": "<circle cx=\"10.5\" cy=\"10.5\" r=\"6.5\"/><path d=\"m16 16 5 5m-10.5-14v7m-3.5-3.5h7\"/>",
    "zoom-out": "<circle cx=\"10.5\" cy=\"10.5\" r=\"6.5\"/><path d=\"m16 16 5 5M7 10.5h7\"/>",
  };
  // DrekQuel Camera / Crop Icon Pack (web/icons/camera/*.svg), used as data-ic="cam-<name>". Same markup as the files.
  const CAM = {
    "action-focus": "<circle cx=\"12\" cy=\"12\" r=\"7\"/><path d=\"M12 2v4m0 12v4M2 12h4m12 0h4M9 12l2 2 4-5\"/>",
    "add-keyframe": "<path d=\"m12 2 9 10-9 10L3 12z\"/><path d=\"M12 8v8m-4-4h8\"/>",
    "auto-ai": "<path d=\"M12 3 14 9l6 3-6 3-2 6-3-6-6-3 6-3z\"/><path d=\"M19 2v4M17 4h4\"/>",
    "camera-crop": "<path d=\"M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5\"/><path d=\"M8 8h8v8H8z\"/>",
    "camera-timeline": "<path d=\"M3 5h18M3 12h18M3 19h18\"/><path d=\"m7 2 3 3-3 3m7 1 3 3-3 3m-7 1 3 3-3 3\"/>",
    "center": "<circle cx=\"12\" cy=\"12\" r=\"6\"/><path d=\"M12 2v4m0 12v4M2 12h4m12 0h4\"/>",
    "cinematic": "<rect x=\"3\" y=\"5\" width=\"18\" height=\"14\" rx=\"2\"/><path d=\"M3 9h18M3 15h18\"/>",
    "close-up": "<circle cx=\"12\" cy=\"12\" r=\"7\"/><path d=\"M12 8v8m-4-4h8\"/>",
    "delete-keyframe": "<path d=\"m12 2 9 10-9 10L3 12z\"/><path d=\"M8 12h8\"/>",
    "face-track": "<circle cx=\"12\" cy=\"10\" r=\"4\"/><path d=\"M5 21c1.5-4 12.5-4 14 0M4 5V3h3M20 5V3h-3M4 19v2h3M20 19v2h-3\"/>",
    "fill": "<rect x=\"3\" y=\"4\" width=\"18\" height=\"16\" rx=\"2\"/><path d=\"M3 8h18M3 16h18\"/>",
    "fit": "<path d=\"M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5\"/><path d=\"M8 8h8v8H8z\"/>",
    "gameplay-frame": "<rect x=\"3\" y=\"4\" width=\"18\" height=\"16\" rx=\"2\"/><path d=\"M7 8h3v3H7zM14 8h3M14 11h3M7 15h4\"/>",
    "help": "<circle cx=\"12\" cy=\"12\" r=\"9\"/><path d=\"M9.5 9a2.5 2.5 0 1 1 4.2 1.8c-1.2 1-1.7 1.3-1.7 3M12 17h.01\"/>",
    "keyframe": "<path d=\"m12 2 9 10-9 10L3 12z\"/><circle cx=\"12\" cy=\"12\" r=\"2\"/>",
    "lock-ratio": "<rect x=\"3\" y=\"7\" width=\"18\" height=\"12\" rx=\"2\"/><path d=\"M8 7V5a4 4 0 0 1 8 0v2\"/>",
    "manual-crop": "<path d=\"M4 8V4h4M16 4h4v4M20 16v4h-4M8 20H4v-4\"/><path d=\"M8 8h8v8H8z\"/>",
    "medium-shot": "<circle cx=\"12\" cy=\"8\" r=\"3\"/><path d=\"M5 21c.8-6 13.2-6 14 0\"/>",
    "move-horizontal": "<path d=\"M3 12h18m-5-5 5 5-5 5M8 7l-5 5 5 5\"/>",
    "move-vertical": "<path d=\"M12 3v18m-5-5 5 5 5-5M7 8l5-5 5 5\"/>",
    "multi-subject": "<circle cx=\"9\" cy=\"8\" r=\"3\"/><circle cx=\"17\" cy=\"9\" r=\"2.5\"/><path d=\"M3 20c.8-4 10.2-4 11 0M14 16c3-1 6 0 7 3\"/>",
    "next-frame": "<path d=\"M19 4v16M5 6l8 6-8 6z\"/>",
    "pause-preview": "<path d=\"M8 5v14M16 5v14\"/>",
    "play-preview": "<path d=\"m7 4 13 8-13 8z\"/>",
    "position": "<path d=\"M12 2v20M2 12h20\"/><circle cx=\"12\" cy=\"12\" r=\"5\"/>",
    "preset": "<rect x=\"3\" y=\"3\" width=\"7\" height=\"7\" rx=\"1\"/><rect x=\"14\" y=\"3\" width=\"7\" height=\"7\" rx=\"1\"/><rect x=\"3\" y=\"14\" width=\"7\" height=\"7\" rx=\"1\"/><rect x=\"14\" y=\"14\" width=\"7\" height=\"7\" rx=\"1\"/>",
    "previous-frame": "<path d=\"M5 4v16m14-14-8 6 8 6z\"/>",
    "ratio-1-1": "<rect x=\"4\" y=\"4\" width=\"16\" height=\"16\" rx=\"2\"/>",
    "ratio-16-9": "<rect x=\"2\" y=\"7\" width=\"20\" height=\"10\" rx=\"2\"/><path d=\"M10 14h4\"/>",
    "ratio-4-5": "<rect x=\"6\" y=\"3\" width=\"12\" height=\"18\" rx=\"2\"/>",
    "ratio-9-16": "<rect x=\"7\" y=\"2\" width=\"10\" height=\"20\" rx=\"2\"/><path d=\"M10 18h4\"/>",
    "ratio-custom": "<rect x=\"3\" y=\"5\" width=\"18\" height=\"14\" rx=\"2\"/><path d=\"M8 12h8M12 8v8\"/>",
    "redo": "<path d=\"m15 7 5 5-5 5M19 12h-9a6 6 0 0 0-6 6\"/>",
    "reset-camera": "<path d=\"M4 7V3m0 4h4M4 7a9 9 0 1 1-1 8\"/>",
    "reset": "<path d=\"M4 7V3m0 4h4M4 7a9 9 0 1 1-1 8\"/>",
    "resize": "<path d=\"M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5\"/>",
    "rotate": "<path d=\"M20 11a8 8 0 0 0-14-5L4 8M4 4v4h4M4 13a8 8 0 0 0 14 5l2-2m0 4v-4h-4\"/>",
    "safe-area": "<rect x=\"3\" y=\"3\" width=\"18\" height=\"18\" rx=\"2\"/><rect x=\"7\" y=\"7\" width=\"10\" height=\"10\" rx=\"1\" stroke-dasharray=\"2 2\"/>",
    "save-preset": "<path d=\"M4 3h13l4 4v14H4z\"/><path d=\"M8 3v6h8V3M8 21v-8h8v8\"/>",
    "smart-reframe": "<rect x=\"3\" y=\"4\" width=\"18\" height=\"16\" rx=\"2\"/><rect x=\"8\" y=\"6\" width=\"8\" height=\"12\" rx=\"1\"/><path d=\"m6 12 2-2m10 2-2-2\"/>",
    "smooth-movement": "<path d=\"M3 17c4-10 6 10 10 0s5-4 8-10\"/><path d=\"M17 7h4v4\"/>",
    "stabilize": "<path d=\"M12 2 19 5v6c0 5-3 8-7 11-4-3-7-6-7-11V5z\"/><path d=\"m8 12 3 3 5-6\"/>",
    "tracking-strength": "<circle cx=\"12\" cy=\"12\" r=\"8\"/><circle cx=\"12\" cy=\"12\" r=\"3\"/><path d=\"M12 1v3m0 16v3M1 12h3m16 0h3\"/>",
    "undo": "<path d=\"M9 7 4 12l5 5M5 12h9a6 6 0 0 1 6 6\"/>",
    "wide-shot": "<path d=\"M3 6h18v12H3z\"/><path d=\"M7 10h10M7 14h10\"/>",
    "zoom-in": "<circle cx=\"10\" cy=\"10\" r=\"6\"/><path d=\"m15 15 6 6M10 7v6M7 10h6\"/>",
    "zoom-out": "<circle cx=\"10\" cy=\"10\" r=\"6\"/><path d=\"m15 15 6 6M7 10h6\"/>",
  };
  const ALIAS = {gear: "settings", x: "cancel", check: "apply", new_clip: "new-clip"};      // the app's old names -> the pack's icon
  const icon = (n, cls = "") => `<svg class="ic ${cls}" viewBox="0 0 24 24" aria-hidden="true">${(n.startsWith("cam-") && CAM[n.slice(4)]) || PACK[ALIAS[n] || n] || P[n] || ""}</svg>`;
  // buttons / labels with data-ic="name": the icon goes in front of the label (icon-only buttons keep their title + aria-label)
  const decorate = (root = document) => root.querySelectorAll("[data-ic]:not([data-icd])").forEach((el) => {
    el.dataset.icd = "1";
    el.insertAdjacentHTML("afterbegin", icon(el.dataset.ic, "bi" + (el.textContent.trim() ? "" : " only")));
    if (!el.getAttribute("aria-label") && !el.textContent.trim() && el.title) el.setAttribute("aria-label", el.title);
  });
  // a button whose label changes (Play / Pause ...): icon + text
  const label = (el, n, text) => {
    if (!el || el.dataset.lb === n + "|" + text) return;        // unchanged: keep the element as it is
    el.innerHTML = icon(n, "bi") + `<span>${esc(text)}</span>`; el.dataset.icd = "1"; el.dataset.lb = n + "|" + text;
  };
  const ago = (t) => {
    if (!t) return "–";
    const s = Math.max(0, Date.now() / 1000 - t);
    return s < 60 ? "just now" : s < 3600 ? `${Math.floor(s / 60)} min ago` : s < 86400 ? `${Math.floor(s / 3600)} h ago` : `${Math.floor(s / 86400)} d ago`;
  };
  window.Shared = {call, say, esc, icon, ago, decorate, label};

  // ---------------------------------------------------------------- layout: sidebar + main column
  const page = document.body.dataset.page || "clips";
  const view = new URLSearchParams(location.search).get("view");
  const here = page === "clips" ? (view === "clips" ? "clips" : "dashboard") : page === "analytics" && location.hash === "#calendar" ? "calendar" : page;
  if (page === "clips" && view === "clips") document.body.classList.add("view-clips");
  const NAV = [["dashboard", "/", "home", "Dashboard"], ["clips", "/?view=clips", "clips", "Clips"],
    ["moments", "/moments.html", "star", "Moments"], ["ranking", "/ranking.html", "ranking", "Ranking"], ["downloads", "/downloads.html", "download", "Downloads"], ["upload", "/upload.html", "upload", "Upload"], ["queue", "/queue.html", "queue", "Queue"], ["calendar", "/analytics.html#calendar", "calendar", "Calendar"],
    ["analytics", "/analytics.html", "chart", "Analytics"], ["trends", "/trends.html", "trend", "Trends"], ["settings", "/settings.html", "gear", "Settings"]];
  const side = document.createElement("aside");
  side.className = "sidebar";
  side.innerHTML = `
    <a class="logo" href="/"><span class="mark"><img src="/icons/drekquel-app-icon.svg" alt="" width="44" height="44"></span>
      <span class="lt"><b>DrekQuel AI Clipper</b><small>by <span id="sideHandle">you</span></small></span></a>
    <nav class="sidenav">${NAV.map(([k, href, ic, label]) => `<a href="${href}" data-k="${k}" class="${k === here ? "on" : ""} ${k === "calendar" || k === "settings" ? "navgap" : ""}" ${k === here ? 'aria-current="page"' : ""} title="${label}">${icon(ic)}<span>${label}</span>${k === "queue" ? '<b id="qBadge" class="qbadge hidden"></b>' : ""}</a>`).join("")}</nav>
    <div class="sidegap"></div>
    <div class="storagebox" title="Space on the drive that keeps your clips and recordings">
      <div class="row nowrap">${icon("disk")}<div class="sgrow"><b>Storage</b><div class="small muted" id="diskText">…</div></div><b class="spct" id="diskPct"></b></div>
      <div class="sbar"><i id="diskBar"></i></div>
    </div>
    <a class="profile" href="/settings.html" title="Your channel (YouTube login is in Settings)">
      <span class="avatar" id="avatar">D</span><span class="pname" id="profName">@YourChannel</span></a>`;
  const shell = document.createElement("div");
  shell.className = "appshell";
  const main = document.createElement("div");
  main.className = "appmain";
  [...document.body.children].forEach((el) => { if (el.tagName !== "SCRIPT") main.appendChild(el); });
  shell.append(side, main);
  document.body.prepend(shell);
  window.addEventListener("hashchange", () => {     // Calendar + Analytics are one page
    if (page !== "analytics") return;
    const k = location.hash === "#calendar" ? "calendar" : "analytics";
    side.querySelectorAll(".sidenav a").forEach((a) => a.classList.toggle("on", a.dataset.k === k));
  });

  // ---------------------------------------------------------------- top bar: page name / game, lamps, bell, settings, quick settings
  const header = document.querySelector("header");
  if (header) {
    header.classList.add("topbar");
    const brand = header.querySelector(".brand");
    if (brand) {
      [...brand.childNodes].forEach((n) => { if (n.nodeType === 3 && n.textContent.includes("AI Clipper")) n.remove(); });
      if (page === "clips") brand.insertAdjacentHTML("afterbegin", '<span class="glabel">Game</span>');
    }
    if (!$q("#lamps")) header.insertAdjacentHTML("beforeend", '<div id="lamps"></div>');
    $q("#lamps").innerHTML = `<button id="stBtn" class="stbtn" aria-expanded="false" aria-controls="stPanel"><i></i><span id="stTxt">Checking…</span><span class="caret" aria-hidden="true">▾</span></button>
      <div id="stPanel" class="dropdown stpanel hidden"><div class="qshead">Connections</div><div id="stList"></div></div>`;
    const right = document.createElement("div");
    right.className = "hright";
    right.innerHTML = `
      <div class="bellwrap">
        <button id="bellBtn" class="iconbtn" title="Notifications">${icon("bell")}<i id="bellDot" class="belldot hidden"></i></button>
        <div id="bellPanel" class="dropdown hidden"><div class="qshead">Notifications <span class="muted small">recent activity</span></div><div id="bellList" class="belllist muted small">Nothing yet.</div></div>
      </div>
      <div class="qs">
        <button id="qsBtn" class="qsbtn" title="Quick Settings" aria-label="Quick Settings">${icon("bolt")}<span class="qtxt">Quick Settings ▾</span></button>
        <div id="qsPanel" class="qspanel dropdown hidden">
          <div class="qshead">Quick Settings <span class="muted small">saved right away</span></div>
          <div id="qsBody" class="muted small">Loading…</div>
          <a class="qsmore" href="/settings.html">All settings →</a>
        </div>
      </div>`;
    header.appendChild(right);
  }

  const QS = ["ai.sensitivity", "moment.tight_max_seconds", "render.aspect", "upload.privacy"];
  const QS_LABEL = {"ai.sensitivity": "AI highlight sensitivity", "moment.tight_max_seconds": "Clip duration (max, seconds)",
    "render.aspect": "Default aspect ratio", "upload.privacy": "Upload privacy (clips you upload)"};
  async function loadQS() {
    try {
      const snap = await call("/api/settings");
      const by = Object.fromEntries(snap.fields.map((f) => [f.id, f]));
      $q("#qsBody").innerHTML = QS.map((id) => {
        const f = by[id]; if (!f) return "";
        let ctl;
        if (f.type === "bool") ctl = `<label class="switch"><input type="checkbox" data-qs="${id}" ${f.value ? "checked" : ""}><span></span></label>`;
        else if (f.type === "select") ctl = `<select data-qs="${id}">${f.options.map((o) => `<option value="${esc(o.value)}" ${String(o.value) === String(f.value) ? "selected" : ""}>${esc(o.label)}</option>`).join("")}</select>`;
        else ctl = `<div class="qsrange"><input type="range" data-qs="${id}" min="${f.min}" max="${f.max}" step="1" value="${f.value}"><b>${f.value}s</b></div>`;
        return `<div class="qsrow"><span>${QS_LABEL[id]}</span>${ctl}</div>`;
      }).join("");
      document.querySelectorAll("[data-qs]").forEach((el) => {
        if (el.type === "range") el.oninput = () => el.nextElementSibling.textContent = el.value + "s";
        el.onchange = async () => {
          const id = el.dataset.qs, f = by[id];
          let v = el.type === "checkbox" ? el.checked : el.type === "range" ? +el.value : el.value;
          if (f.type === "select" && typeof f.options[0].value === "number") v = +v;
          if (id === "upload.privacy" && v !== "private" &&
              !confirm(`Clips you upload will go up as ${v.toUpperCase()}.\nYou are asked again before each one.\n\nAre you sure?`)) { loadQS(); return; }
          try {
            const r = await call("/api/settings", {changes: {[id]: v}});
            say("Saved: " + QS_LABEL[id] + (r.restart && r.restart.length ? " (restart needed)" : ""));
            window.dispatchEvent(new CustomEvent("settings-changed", {detail: {id, value: v}}));
          } catch (e) { say(e.message); loadQS(); }
        };
      });
    } catch (e) { $q("#qsBody").textContent = "Could not load: " + e.message; }
  }
  window.Shared.reloadQS = loadQS;
  let lastEvent = null, seenEvent = null;
  const closeAll = () => { document.querySelectorAll(".dropdown").forEach((d) => d.classList.add("hidden")); $q("#stBtn")?.setAttribute("aria-expanded", "false"); };
  const toggle = (id) => { const p = $q(id), was = p.classList.contains("hidden"); closeAll(); if (was) p.classList.remove("hidden"); return was; };
  if ($q("#qsBtn")) $q("#qsBtn").onclick = (ev) => { ev.stopPropagation(); if (toggle("#qsPanel")) loadQS(); };
  if ($q("#stBtn")) $q("#stBtn").onclick = (ev) => { ev.stopPropagation(); $q("#stBtn").setAttribute("aria-expanded", toggle("#stPanel")); };
  if ($q("#bellBtn")) $q("#bellBtn").onclick = (ev) => { ev.stopPropagation(); toggle("#bellPanel"); $q("#bellDot").classList.add("hidden"); seenEvent = lastEvent; };
  document.addEventListener("click", (ev) => { if (!ev.target.closest(".qs, .bellwrap, #lamps")) closeAll(); });
  document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") closeAll(); });
  if (/[?&]quick(&|=|$)/.test(location.search)) { $q("#qsPanel").classList.remove("hidden"); loadQS(); }   // link: /?quick opens it

  // ---------------------------------------------------------------- lamps, sidebar numbers, theme, notifications (from /api/status)
  const LAMP_NAMES = {obs: "Capture", mic: "Mic", replay: "Replay Buffer", chat: "Chat", ai: "Gemini", chatgpt: "ChatGPT", youtube: "YouTube"};
  const LAMP_ICON = {obs: "gamepad", mic: "mic", replay: "replay", chat: "chat", ai: "spark", chatgpt: "spark", youtube: "youtube"};
  // a short, honest state word for the top bar, made only from the lamp's real colour + text (the full text is the tooltip)
  const lampState = (k, v) => {
    const t = String(v.text || ""), c = v.color;
    if (v.state) return v.state;                                    // AI providers: the server's own state word
    if (c === "red") return k === "youtube" && /expired/i.test(t) ? "Login expired" : k === "replay" && /OFF/.test(t) ? "Off - error" : "Error";
    if (c === "yellow") return /reconnect|retry/i.test(t) ? "Reconnecting" : k === "ai" ? "Busy / limit" : "Waiting";
    if (c === "green") {
      if (k === "replay") { const m = t.match(/last (\d+) s/); return m ? `Active (${m[1]} s)` : "Active"; }
      return {obs: /Recording/i.test(t) ? "Recording" : "Connected", mic: "Ready", chat: "Live chat", ai: "Ready", youtube: "Logged in"}[k] || "Connected";
    }
    if (k === "youtube") return "Disconnected";                    // grey / off = not logged in
    if (k === "chat") return /off in config/i.test(t) ? "Off" : "Not live";
    if (k === "mic") return /stream sound/i.test(t) ? "Stream sound" : /no mic/i.test(t) ? "No mic" : "Off";
    if (/waiting|starts when/i.test(t)) return "Waiting";
    return "Off";
  };
  const lampKind = (c) => ({green: "ok", yellow: "warn", red: "bad"}[c] || "idle");
  window.Shared.lampState = lampState;
  const gb = (b) => (b / 1e9).toFixed(b >= 1e11 ? 0 : 1) + " GB";
  const KIND_ON = (n, k) => k === "test" || (n && n[k] !== false);
  window.Shared.onStatus = (s) => {
    try { window.dispatchEvent(new CustomEvent("dq-status", {detail: s})); } catch (e) {}   // dashboard status monitor
    if (s.ui && s.ui.theme) document.documentElement.dataset.theme = s.ui.theme;
    const lamps = $q("#stList");
    if (lamps && s.lamps) {
      const html = Object.entries(s.lamps).map(([k, v]) => {
        const st = lampState(k, v), nm = LAMP_NAMES[k] || k;
        return `<div class="lamp ${lampKind(v.color)}" data-lamp="${k}" title="${esc(nm)}: ${esc(v.text)}" aria-label="${esc(nm)}: ${esc(st)} - ${esc(v.text)}" role="status">` +
          `${icon(LAMP_ICON[k] || "pulse", "lic")}<span class="lt2"><b>${esc(nm)}</b><span><i class="${v.color}"></i><em>${esc(st)}</em></span></span></div>`;
      }).join("");
      if (lamps.dataset.h !== html) { lamps.dataset.h = html; lamps.innerHTML = html; }   // no flicker when nothing changed
      // one sentence instead of seven boxes: the worst thing first, the full list behind the button
      const al = Object.entries(s.lamps), bad = al.filter(([k, v]) => v.color === "red" || (k === "youtube" && v.color !== "green")), warn = al.filter(([, v]) => v.color === "yellow");
      const first = bad[0] || warn[0], more = bad.length + warn.length - 1, live = s.lamps.obs && s.lamps.obs.color === "green";
      const txt = first ? `${LAMP_NAMES[first[0]] || first[0]}: ${lampState(first[0], first[1]).toLowerCase()}${more > 0 ? ` + ${more} more` : ""}` : s.gen_stopped ? "Clip making is stopped" : live ? "Live, all connected" : "Ready for your stream";
      const b = $q("#stBtn"); b.className = "stbtn " + (bad.length ? "st-bad" : first || s.gen_stopped ? "st-warn" : "st-ok"); if ($q("#stTxt").textContent !== txt) $q("#stTxt").textContent = txt;
    }
    const handle = (s.config && s.config.handle) || "";
    if (handle) { $q("#sideHandle").textContent = handle.replace(/^@/, ""); $q("#profName").textContent = handle; }
    const pr = s.profile || {}, av = $q("#avatar");
    if (pr.thumb) { if (av.dataset.src !== pr.thumb) { av.dataset.src = pr.thumb; av.innerHTML = `<img src="${esc(pr.thumb)}" alt="" referrerpolicy="no-referrer">`; } }
    else av.textContent = ((handle.replace("@", "") || "?")[0]).toUpperCase();
    if (s.disk) {
      $q("#diskText").textContent = `${gb(s.disk.used)} / ${gb(s.disk.total)}`;
      $q("#diskText").title = `${gb(s.disk.free)} free` + (s.disk.used / s.disk.total >= 0.8 ? " - storage is over 80% full, see Settings > Storage" : "");
      const p = s.disk.used / s.disk.total, bar = $q("#diskBar");
      bar.style.width = Math.round(p * 100) + "%"; bar.className = p > 0.95 ? "bad" : p >= 0.8 ? "warn" : "";
      const pc = $q("#diskPct"); if (pc) { pc.textContent = Math.round(p * 100) + "%"; pc.className = "spct " + bar.className; }
    }
    const qb = document.getElementById("qBadge"), q = s.queue || {};
    if (qb) {
      const n = (q.active || 0) + (q.uploading || 0);
      qb.textContent = q.failed ? `${n ? n + " · " : ""}${q.failed}` : n || "";
      qb.title = q.failed ? `${q.failed} failed${n ? `, ${n} in progress` : ""} - open the Queue to retry` : `${n} in progress`;
      qb.setAttribute("aria-label", qb.title);
      qb.className = "qbadge" + (q.failed ? " bad" : "") + (n || q.failed ? "" : " hidden");
    }
    const ev = s.events || [];
    const bl = $q("#bellList");
    if (bl) bl.innerHTML = ev.length ? ev.slice(0, 25).map((e) => `<div class="bitem"><span>${esc(e.t)}</span>${esc(e.text)}</div>`).join("") : "Nothing yet.";
    const newest = ev.length ? ev[0].id || 0 : 0;
    if (lastEvent === null) { lastEvent = seenEvent = newest; return; }         // don't replay old events after a reload
    const fresh = ev.filter((e) => (e.id || 0) > lastEvent && e.kind && e.kind !== "info").reverse();
    lastEvent = Math.max(lastEvent, newest);
    if (lastEvent > (seenEvent || 0) && $q("#bellPanel") && $q("#bellPanel").classList.contains("hidden")) $q("#bellDot").classList.remove("hidden");
    const n = s.notifications || {};
    for (const e of fresh) {
      if (!KIND_ON(n, e.kind)) continue;
      say(e.text);
      if (n.desktop !== false && "Notification" in window && Notification.permission === "granted") {
        try { new Notification("AI Clipper", {body: e.text, tag: "clipper-" + e.id}); } catch (x) {}
      }
    }
  };
  if (page !== "clips") {   // the clips page already polls /api/status itself
    const tick = async () => { try { window.Shared.onStatus(await call("/api/status")); } catch (e) {} };
    tick(); setInterval(tick, 3000);
  }
  decorate();
})();
