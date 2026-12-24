"""The review page at http://127.0.0.1:8770 (only this PC can open it)."""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, HTMLResponse
from fastapi.staticfiles import StaticFiles

from . import cut, jobs, offline, post
from . import deletion as _deletion
from .core import CFG, FFPROBE, ROOT, STATE, log

app = FastAPI(title="GTA 6 AI Clipper", docs_url=None, redoc_url=None)


@app.middleware("http")
async def _fresh_pages(request: Request, call_next):
    """Pages, scripts and styles are always checked again (cheap on this PC), so an update never mixes old and new files."""
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
        return JSONResponse({"detail": "Only the app's own pages may do this"}, status_code=403)      # another website open in your browser
    resp = await call_next(request)
    path = request.url.path
    if path == "/" or path.endswith((".html", ".js", ".css")):
        resp.headers["Cache-Control"] = "no-cache"
    return resp
ENGINE = None   # set by __main__

PUBLIC_FIELDS = ("id", "created", "source", "state", "status", "score", "look", "layout", "approved",
                 "youtube_id", "upload_state", "upload_msg", "window", "edits", "triggers", "picture",
                 "source_name", "at", "next_try", "render_seconds", "listen_seconds", "voice_track", "rendered_at", "game",
                 "publish_at", "crop_info", "sfx_used", "music_used")


def public(j: dict, full=False) -> dict:
    d = {k: j.get(k) for k in PUBLIC_FIELDS}
    ai = j.get("ai") or {}
    from . import deletion as _del
    dl = _del.reject_deadline(j)
    d["rejected_at"] = j.get("rejected_at")
    d["delete_at"] = dl if dl and _del.retention_cfg()["enabled"] else None      # rejected: deleted at this time
    d["delete_error"] = j.get("delete_error")
    d["ai_provider"] = "chatgpt" if str(ai.get("_model", "")).startswith("chatgpt") else ("gemini" if ai else None)
    d["rank_key"] = [-(j.get("score") or 0), -((j.get("moment") or {}).get("confidence") or 0), j.get("created") or 0, j["id"]]
    d["title"] = j["edits"].get("title", ai.get("title"))
    d["hashtags"] = j["edits"].get("hashtags", ai.get("hashtags", []))
    d["hook"] = j["edits"].get("hook", ai.get("hook", ""))
    try:
        from . import smartcrop
        d["crop"] = smartcrop.settings_for(j)
    except Exception:  # noqa: BLE001
        d["crop"] = None
    d["mood"] = ai.get("mood")
    try:
        from . import cut as _cutA
        d["aspect"] = _cutA.job_aspect(j)
        d["aspect_default"] = CFG["render"].get("aspect", "9:16")
    except Exception:  # noqa: BLE001
        d["aspect"] = d["aspect_default"] = "9:16"
    rc = CFG["render"]
    from . import cut as _cut
    d["show_title"] = j["edits"].get("show_title", _cut.flag_default(j, "show_title"))
    d["show_captions"] = j["edits"].get("show_captions", _cut.flag_default(j, "show_captions"))
    d["show_hook"] = j["edits"].get("show_hook", _cut.flag_default(j, "show_hook"))
    d["show_music"] = j["edits"].get("show_music", bool(j.get("music_used")))
    d["show_sfx"] = j["edits"].get("show_sfx", bool(j.get("sfx_used")))
    d["music_decision"] = j.get("music_decision")
    d["sfx_decision"] = j.get("sfx_decision")
    d["reason"] = ai.get("score_reason")
    cp = j.get("copy") or {}
    d["writing"] = bool(j.get("writing"))
    d["description"] = j["edits"].get("description", cp.get("description", ""))
    d["instagram"] = j["edits"].get("instagram", cp.get("instagram", ""))
    d["tiktok"] = j["edits"].get("tiktok", cp.get("tiktok", ""))
    d["copy"] = {"by": cp.get("by") or {}, "pending": cp.get("pending") or [], "error": cp.get("error"),
                 "captions": cp.get("captions") if full else None,
                 "thumb_ideas": cp.get("thumb_ideas") or [], "caption_fixes": cp.get("caption_fixes"),
                 "gemini": {k: (ai.get("gemini_text") or {}).get(k) for k in ("title", "hook", "hashtags")} if ai.get("gemini_text") else None}
    d["space_freed"] = bool(j.get("space_freed_at"))
    d["below_min"] = j.get("below_min")
    d["has_video"] = (jobs.folder(j["id"]) / "clip.mp4").exists()
    d["duration"] = round(d["window"]["end"] - d["window"]["start"], 1) if d.get("window") else None
    if full:
        d["captions"] = j["edits"].get("captions", j.get("captions", []))
        d["captions_ai"] = j["edits"].get("captions_ai", j.get("captions_ai"))      # None = Gemini has not written any yet
        d["show_cap_built"], d["show_cap_ai"] = _cut.track_flags(j)
        d["raw_duration"] = (j.get("info") or {}).get("duration")
        d["model"] = ai.get("_model")
        d["game_event"] = ai.get("game_event")
        from . import textstyle
        d["text"] = textstyle.clean(j["edits"].get("text") or {})
        d["text_default"] = textstyle.default()
        try:
            look = _cut.looks()[j.get("look") or _cut.pick_look("classic" if CFG["render"]["look"] == "random" else None)]
            with _cut.canvas_for(j):
                d["text_base"] = _cut.text_defaults(look, j.get("layout") or "fill", (j.get("cap_place") or {}).get("y"))
        except Exception as e:  # noqa: BLE001
            log.warning("text defaults for %s failed: %s", j["id"], e)
            d["text_base"] = None
        d["has_clean"] = (jobs.folder(j["id"]) / "clean.mp4").exists()
        d["has_raw"] = bool(j.get("raw") and os.path.exists(j["raw"]))     # the footage is still there (re-render possible)
        d["text_saved_at"] = j.get("text_saved_at")
        d["text_needs_render"] = bool(j.get("text_saved_at") and j["text_saved_at"] > (j.get("rendered_at") or 0))
        d["words_per_caption"] = max(1, min(3, CFG["render"]["words_per_caption"]))
    return d


@app.get("/api/status")
def status():
    s = STATE.snapshot()
    from . import game as _game
    s["game"] = _game.state()
    s["config"] = {"game": s["game"]["using"]["name"], "handle": CFG["streamer"]["handle"],
                   "auto_score": CFG["upload"]["auto_upload_min_score"],
                   "hotkey": CFG.get("youtube_capture", {}).get("pc_hotkey", "")}
    s["auto_uploads_24h"] = post.auto_count_24h()
    s["marking"] = bool(ENGINE and ENGINE.mark_start_ts)
    s["ui"] = {"theme": CFG.get("ui", {}).get("theme", "gold"), "default_tab": CFG.get("ui", {}).get("default_tab", "best"),
               "hide_below_score": CFG.get("ui", {}).get("hide_below_score", 5), "max_auto": CFG["upload"]["max_auto_per_24h"],
               "privacy": post.privacy(), "auto_upload": False,
               "schedule": CFG["schedule"].get("enabled", True)}
    s["notifications"] = {"processing": False, "recording": True, **CFG.get("notifications", {})}
    js = [j for j in jobs.all_jobs() if j.get("source") != "upload"]      # (videos edited on the Upload page are not clips)
    import shutil as _sh
    from .core import RAW as _RAW
    from . import analytics as _an
    du = _sh.disk_usage(_RAW)
    s["disk"] = {"used": du.used, "total": du.total, "free": du.free}
    s["profile"] = _an.profile()
    t0 = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))          # today 00:00
    today = [j for j in js if (j.get("created") or 0) >= t0]
    s["today"] = {"clips": len(today),
                  "uploaded": sum(1 for j in js if j.get("youtube_id") and (j.get("upload_started") or j.get("updated") or 0) >= t0
                                  and j.get("upload_state") == "done"),
                  "scheduled": sum(1 for j in js if j.get("publish_at") and j["publish_at"] > time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())),
                  "seconds": round(sum((j.get("listen_seconds") or 0) + ((j.get("ai") or {}).get("_seconds") or 0) + (j.get("render_seconds") or 0)
                                       for j in today))}
    proc = lambda j: (j.get("listen_seconds") or 0) + ((j.get("ai") or {}).get("_seconds") or 0) + (j.get("render_seconds") or 0)
    s["totals"] = {"clips": len(js),                                   # dashboard statistics (all time, from the clips on disk)
                   "approved": sum(1 for j in js if j.get("approved") is True),
                   "pending": sum(1 for j in js if j.get("state") == "ready" and j.get("approved") is None),
                   "published": sum(1 for j in js if j.get("youtube_id") and j.get("upload_state") == "done"),
                   "seconds": round(sum(proc(j) for j in js))}
    ch = getattr(ENGINE, "chat", None) if ENGINE else None              # live stream start (YouTube chat watcher)
    s["live_since"] = ch.stream_start if ch is not None and getattr(ch, "video_id", None) and getattr(ch, "stream_start", None) else None
    s["last_clip"] = max((j.get("created") or 0 for j in js), default=0) or None
    s["capture_mode"] = CFG["capture"].get("mode", "youtube")
    s["queue"] = {"active": sum(1 for j in js if j.get("state") in ("saving", "copying", "listening", "thinking", "waiting_ai", "rendering")),
                  "uploading": sum(1 for j in js if j.get("upload_state") in ("uploading", "queued", "queued_auto")),
                  "failed": sum(1 for j in js if j.get("state") in ("failed", "ai_failed") or j.get("upload_state") == "failed")}
    _monitor(s, js)
    return s


AI_LAMP = {"ready": "green", "active": "green", "fallback": "green", "standby": "grey", "unavailable": "yellow",
           "recovering": "yellow", "error": "red"}
AI_WORD = {"ready": "Ready", "active": "Active", "fallback": "Active - Fallback", "standby": "Standby",
           "unavailable": "Unavailable", "recovering": "Recovering", "error": "Error"}


def _monitor(s: dict, js: list[dict]):
    """Real backend state for the dashboard: AI providers (Gemini + ChatGPT cards), recorder health,
    the pipeline (moment detection / clip generation / FFmpeg) and this stream's live clip counter."""
    from . import providers, quality
    from .core import gen_stopped
    pv = providers.status()
    lamps = {}
    for k, v in s["lamps"].items():                    # keep the existing cards + their order; ChatGPT right after Gemini
        if k == "ai":
            g = pv["gemini"]
            lamps["ai"] = {"color": AI_LAMP[g["state"]], "text": g["text"] + (" · " + v["text"] if g["state"] in ("ready", "active") else ""),
                           "state": AI_WORD[g["state"]]}
            c = pv["chatgpt"]
            lamps["chatgpt"] = {"color": AI_LAMP[c["state"]], "text": c["text"], "state": AI_WORD[c["state"]]}
        else:
            lamps[k] = v
    s["lamps"] = lamps
    s["providers"] = pv
    # ---- recorder
    cap = getattr(ENGINE, "cap", None) if ENGINE else None
    now = time.time()
    if cap is not None:
        rec = cap.health()
    else:                                                    # OBS mode: the OBS replay buffer is the recorder
        o = s["lamps"].get("obs", {})
        rec = {"state": "active" if o.get("color") == "green" else "disconnected", "text": o.get("text", ""),
               "lag_seconds": None, "speed": None, "height": None, "target_height": None, "max_height": None,
               "auto_quality": None, "last_data": None, "recording": o.get("color") == "green", "recoveries": []}
    if rec.get("state") == "active" and rec.get("last_data") and now - rec["last_data"] > 10:
        rec["state"], rec["text"] = "delayed", f"no new video for {now - rec['last_data']:.0f} s"   # never 'Active' without data
    s["recorder"] = rec
    # ---- pipeline
    busy = lambda *st: [j for j in js if j.get("state") in st]
    rendering = busy("rendering")
    ai_wait = busy("thinking", "waiting_ai", "listening", "saving", "copying")
    recent = [j for j in js if (j.get("created") or 0) > now - 3600]
    stopped = gen_stopped()
    live = bool(s.get("live_since")) and rec.get("recording")
    if stopped:
        md = ("paused", "Clip generation is stopped")
    elif not rec.get("recording"):
        md = ("paused", "Not recording" if cap is not None else "Waiting for OBS")
    elif rec["state"] in ("disconnected", "recovering"):
        md = ("failed", "No video arriving - recorder " + rec["state"])
    else:
        md = ("active", "Listening and watching your stream" + (" (delayed)" if rec["state"] == "delayed" else ""))
    ai_down = pv["active"] == "none"
    last_fail = max((j.get("updated") or j.get("created") or 0 for j in recent if j.get("state") in ("failed", "ai_failed")), default=0)
    last_ok = max((j.get("rendered_at") or 0 for j in js), default=0) or None
    if stopped:
        cg = ("paused", "Stopped by you")
    elif ai_down and ai_wait:
        cg = ("waiting", f"{len(ai_wait)} clip(s) waiting for AI (Gemini unavailable, no back-up)")
    elif rendering or ai_wait:
        cg = ("active", f"{len(ai_wait)} being analysed, {len(rendering)} rendering")
    elif last_fail and last_fail > (last_ok or 0):
        cg = ("failed", "The last clip failed - see Queue")
    else:
        cg = ("waiting", "Waiting for the next moment")
    last_render_fail = max((j.get("updated") or 0 for j in recent if j.get("state") == "failed"
                            and "ffmpeg" in str(j.get("status") or j.get("error") or "").lower()), default=0)
    ff = ("running", f"Rendering {len(rendering)} clip(s)") if rendering else          ("failed", "Last render failed - see Queue") if last_render_fail and last_render_fail > (last_ok or 0) else ("ready", "Idle")
    url = STATE.stream_url or ""
    sess = [j for j in js if j.get("source") == "live" and (j.get("stream_url") or "") == url] if url else []
    lc = quality.live_session_counts(js)
    s["pipeline"] = {
        "moment_detection": {"state": md[0], "text": md[1]},
        "clip_generation": {"state": cg[0], "text": cg[1]},
        "ffmpeg": {"state": ff[0], "text": ff[1]},
        "last_clip_at": last_ok, "queue": len(rendering) + len(ai_wait),
        "this_stream": {"generated": sum(1 for j in sess if j.get("state") == "ready"),
                        "rejected": sum(1 for j in sess if j.get("state") == "skipped"),
                        "failed": sum(1 for j in sess if j.get("state") in ("failed", "ai_failed"))} if url else None,
        "live": bool(live)}
    s["live_clips"] = lc


@app.post("/api/game")
def set_game(body: dict = Body(...)):
    """One click on the page: pick / confirm the game for this stream."""
    from . import game as _game
    try:
        return _game.confirm(body.get("key", ""))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/clips")
def clips(only: str = ""):
    """The gallery. Videos you edit on the Upload page are not clips: only = that one video, for its editor."""
    return [public(j) for j in jobs.all_jobs() if (j["id"] == only if only else j.get("source") != "upload")
            and j.get("state") not in ("cancelled", "skipped", "candidate")]


@app.get("/api/clip/{jid}")
def clip(jid: str):
    j = jobs.load(jid)
    if not j:
        raise HTTPException(404)
    out = public(j, full=True)
    out["facecam_obs"] = bool(j.get("facecam"))              # OBS gave a facecam box for this clip
    out["facecam_default"] = cut.facecam_default()
    out["raw_ok"] = os.path.exists(j.get("raw") or "")
    out["raw_duration"] = (j.get("info") or {}).get("duration")    # Trim: never past the end of the recording
    out["raw_fps"] = _raw_fps(j.get("raw") or "") if out["raw_ok"] else None   # Trim: frame-by-frame steps
    return out


_fps_cache: dict = {}


def _raw_fps(path: str) -> float | None:
    """The original footage's frame rate (Edit > Trim: one frame back / forward)."""
    if path in _fps_cache:
        return _fps_cache[path]
    fps = None
    try:
        r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=avg_frame_rate,r_frame_rate", "-of", "json", path],
                           capture_output=True, timeout=20, creationflags=0x08000000)
        st = (json.loads(r.stdout or b"{}").get("streams") or [{}])[0]
        for k in ("avg_frame_rate", "r_frame_rate"):
            n, _, d = str(st.get(k) or "0/0").partition("/")
            if float(d or 0) > 0 and 1 <= float(n) / float(d) <= 240:
                fps = round(float(n) / float(d), 3)
                break
    except Exception:  # noqa: BLE001
        pass
    _fps_cache[path] = fps
    return fps


@app.get("/api/clip/{jid}/waveform")
def waveform(jid: str, a: float, b: float, n: int = 600):
    """Edit > Trim: the sound of the original footage from a..b as n peaks (0..1), to see speech / silence / loud parts."""
    import numpy as np
    j = jobs.load(jid)
    if not j:
        raise HTTPException(404)
    src = j.get("raw") or ""
    if not os.path.exists(src) or b <= a:
        raise HTTPException(400, "No sound for the timeline")
    if b - a > 900:
        raise HTTPException(400, "Zoom in to see the sound (15 minutes at most)")
    n = max(50, min(2000, int(n)))
    sr = 2000 if b - a > 120 else 8000
    r = subprocess.run([cut.FFMPEG, "-v", "error", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", src, "-map", "0:a:0",
                        "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"], capture_output=True, timeout=120,
                       creationflags=0x08000000)
    x = np.abs(np.frombuffer(r.stdout, dtype=np.float32))
    if not x.size:
        raise HTTPException(400, "This footage has no sound")
    want = int((b - a) * sr)
    if x.size < want:                                   # footage ends early: silence after it
        x = np.concatenate([x, np.zeros(want - x.size, np.float32)])
    peaks = [float(c.max()) if c.size else 0.0 for c in np.array_split(x[:want], n)]
    top = max(max(peaks), 1e-4)
    return {"a": a, "b": b, "peaks": [round(min(1.0, p / top), 3) for p in peaks]}


@app.get("/api/clip/{jid}/trim-strip")
def trim_strip(jid: str, a: float, b: float, n: int = 12):
    """Edit > Trim: n small pictures from a..b (seconds in the recording) side by side, for the timeline background."""
    from PIL import Image
    import io as _io
    j = jobs.load(jid)
    if not j:
        raise HTTPException(404)
    folder = jobs.folder(jid)
    n = max(4, min(20, int(n)))
    src, off = j.get("raw") or "", 0.0
    if not os.path.exists(src):                          # footage gone: pictures from the finished clip
        src, off = str(folder / "clip.mp4"), -float(j["edits"].get("start", j["window"]["start"]))
    if not os.path.exists(src) or b <= a:
        raise HTTPException(400, "No pictures for the timeline")
    cache = folder / f"trimstrip-{a:.1f}-{b:.1f}-{n}.jpg"
    if not cache.exists():
        for old in folder.glob("trimstrip-*.jpg"):
            old.unlink(missing_ok=True)
        tw, th = 96, 54
        sheet = Image.new("RGB", (tw * n, th), (20, 20, 20))
        for k in range(n):
            t = max(0.0, a + (b - a) * (k + 0.5) / n + off)
            r = subprocess.run([cut.FFMPEG, "-v", "error", "-ss", f"{t:.2f}", "-i", src, "-frames:v", "1",
                                "-vf", f"scale={tw}:{th}", "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
                               capture_output=True, timeout=30)
            if r.stdout:
                try:
                    sheet.paste(Image.open(_io.BytesIO(r.stdout)).convert("RGB").resize((tw, th)), (k * tw, 0))
                except Exception:  # noqa: BLE001
                    pass
        sheet.save(cache, "JPEG", quality=70)
    return FileResponse(cache, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/clip/{jid}/source-still")
def source_still(jid: str, t: float | None = None):
    """One clean frame of the ORIGINAL footage (16:9) for Edit > Camera / Facecam: you drag boxes on it."""
    import base64
    from . import smartcrop, vision
    j = jobs.load(jid)
    if not j:
        raise HTTPException(404)
    if not os.path.exists(j.get("raw") or ""):
        raise HTTPException(400, "The original footage of this clip is gone (kept 7 days), so the framing can't change any more.")
    e = j.get("edits") or {}
    a, b = e.get("start", j["window"]["start"]), e.get("end", j["window"]["end"])
    t = (a + b) / 2 if t is None else max(a, min(b, a + float(t)))
    pics = vision.jpeg_frames(Path(j["raw"]).resolve(), t, 0.5, n=1, width=640)
    if not pics:
        raise HTTPException(500, "Could not read a frame from the footage")
    info = j.get("info") or {}
    with cut.canvas_for(j):
        aspect = cut.W / cut.H
        split = {p: cut.split_parts(p)[1] / cut.H for p in ("top", "bottom")}
    return {"img": "data:image/jpeg;base64," + base64.b64encode(pics[0]).decode(), "t": round(t - a, 1),
            "vw": info.get("width"), "vh": info.get("height"), "aspect": aspect,
            "keep": float(smartcrop.cfg().get("keep_height", 0.9)),
            # facecam split: share of the Short's height the face takes (gameplay gets the rest)
            "split": split}


_src_locks: dict = {}


@app.post("/api/clip/{jid}/source-video")
def source_video(jid: str):
    """Edit > Camera > Play: a light 720p copy of the ORIGINAL footage (the clip + 30 s each side, like the Trim
    timeline). The page plays it and draws your frame over it live. Made once per clip (a few seconds on the GPU)."""
    import json as _json
    j = jobs.load(jid)
    if not j:
        raise HTTPException(404)
    if not os.path.exists(j.get("raw") or ""):
        raise HTTPException(400, "The original footage of this clip is gone (kept 7 days), so it can't be played here.")
    w, ed = j["window"], j["edits"]
    dur = float((j.get("info") or {}).get("duration") or (w["end"] + 30))
    a = round(max(0.0, min(w["start"], ed.get("start", w["start"])) - 30), 2)
    b = round(min(dur, max(w["end"], ed.get("end", w["end"])) + 30), 2)
    folder = jobs.folder(jid)
    out, meta = folder / "source.mp4", folder / "source.json"
    key = f"{Path(j['raw']).name}|{a}|{b}|v1"
    with _src_locks.setdefault(jid, threading.Lock()):
        try:
            m = _json.loads(meta.read_text(encoding="utf-8")) if meta.exists() else {}
        except Exception:  # noqa: BLE001
            m = {}
        if m.get("key") != key or not out.exists():
            t0 = time.time()
            enc = (["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "27", "-b:v", "0"] if cut._gpu_ok("h264")
                   else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "26"])
            r = subprocess.run([cut.FFMPEG, "-v", "error", "-y", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", str(Path(j["raw"]).resolve()),
                                "-map", "0:v:0", "-map", "0:a:0?", "-vf", "fps=30,scale=-2:720", *enc,
                                "-g", "15", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-ac", "2",
                                "-movflags", "+faststart", "source.tmp.mp4"], cwd=folder, capture_output=True, timeout=600,
                               creationflags=0x08000000)
            if r.returncode != 0:
                raise HTTPException(500, "Could not prepare the video: " + r.stderr.decode("utf-8", "replace")[-200:])
            (folder / "source.tmp.mp4").replace(out)
            meta.write_text(_json.dumps({"key": key, "from": a, "to": b}), encoding="utf-8")
            log.info("Camera preview video for %s (%.0f s) made in %.1f s", jid, b - a, time.time() - t0)
    return {"url": f"/media/{jid}/source.mp4?{int(out.stat().st_mtime)}", "from": a, "to": b}


@app.post("/api/clip/{jid}/trim-video")
def trim_video(jid: str, body: dict = Body(default={})):
    """Edit > Trim > preview: a light 720p copy of the ORIGINAL footage from a..b (recording seconds), at the export's
    frame rate, so the page can play exactly the selected part (start / end / deleted parts) without a re-render.
    Made once per range (a few seconds on the GPU); the page asks for a new one only when the trim leaves it."""
    j = jobs.load(jid)
    if not j:
        raise HTTPException(404)
    if not os.path.exists(j.get("raw") or ""):
        raise HTTPException(400, "The original footage of this clip is gone (kept 7 days), so it can't be played here.")
    dur = float((j.get("info") or {}).get("duration") or 1e9)
    try:
        a, b = round(max(0.0, float(body.get("a"))), 2), round(min(dur, float(body.get("b"))), 2)
    except (TypeError, ValueError):
        raise HTTPException(400, "a and b (seconds) are needed")
    if b - a < 1:
        raise HTTPException(400, "Nothing to play")
    if b - a > 900:
        raise HTTPException(400, "The preview plays 15 minutes at most - make the selection shorter")
    fps = int(CFG["render"]["fps"])
    folder = jobs.folder(jid)
    out, meta = folder / "trimsrc.mp4", folder / "trimsrc.json"
    key = f"{Path(j['raw']).name}|{a}|{b}|{fps}|v1"
    with _src_locks.setdefault("trim:" + jid, threading.Lock()):
        try:
            m = json.loads(meta.read_text(encoding="utf-8")) if meta.exists() else {}
        except Exception:  # noqa: BLE001
            m = {}
        if m.get("key") != key or not out.exists():
            t0 = time.time()
            enc = (["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "26", "-b:v", "0"] if cut._gpu_ok("h264")
                   else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "25"])
            # same seek as the export (-ss before -i, exact): frame k of this copy = recording time a + k / fps
            r = subprocess.run([cut.FFMPEG, "-v", "error", "-y", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", str(Path(j["raw"]).resolve()),
                                "-map", "0:v:0", "-map", "0:a:0?", "-vf", f"fps={fps},scale=-2:720", *enc,
                                "-g", str(fps // 4), "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-ac", "2",
                                "-movflags", "+faststart", "trimsrc.tmp.mp4"], cwd=folder, capture_output=True, timeout=600,
                               creationflags=0x08000000)
            if r.returncode != 0:
                raise HTTPException(500, "Could not prepare the preview: " + r.stderr.decode("utf-8", "replace")[-200:])
            (folder / "trimsrc.tmp.mp4").replace(out)
            meta.write_text(json.dumps({"key": key, "from": a, "to": b}), encoding="utf-8")
            log.info("Trim preview video for %s (%.0f s) made in %.1f s", jid, b - a, time.time() - t0)
    return {"url": f"/media/{jid}/trimsrc.mp4?{int(out.stat().st_mtime)}", "from": a, "to": b, "fps": fps}


def _clean_facecam(v):
    """Edit > Facecam: {pos: off} = no split for this clip, else {pos: top|bottom, x, y, w, h} (0..1 of the picture)."""
    if v is None or (isinstance(v, dict) and v.get("pos") == "off"):
        return {"pos": "off"}                              # stored (not None): a re-render skips None values
    if not isinstance(v, dict) or v.get("pos") not in ("top", "bottom"):
        raise HTTPException(400, "facecam must be {pos: off} or {pos: top|bottom, x, y, w, h}")
    try:
        x, y, w, h = (float(v[k]) for k in ("x", "y", "w", "h"))
    except (KeyError, TypeError, ValueError):
        raise HTTPException(400, "facecam needs x, y, w, h numbers (0..1)")
    w, h = max(0.03, min(1.0, w)), max(0.03, min(1.0, h))
    x, y = max(0.0, min(1.0 - w, x)), max(0.0, min(1.0 - h, y))
    return {"pos": v["pos"], "x": round(x, 4), "y": round(y, 4), "w": round(w, 4), "h": round(h, 4)}


@app.get("/api/looks")
def looks():
    return [{"id": k, "name": v.get("name", k)} for k, v in cut.looks().items()]


class ShortReads(FileResponse):
    """A video for the player that never keeps the file open: every piece is read with its own short open / close.
    An open file can't be replaced on Windows, so a clip that was playing made its own re-render fail ("Access is denied")."""
    chunk_size = 256 * 1024

    def _piece(self, pos: int, n: int) -> bytes:
        with open(self.path, "rb") as f:
            f.seek(pos)
            return f.read(n)

    async def _send(self, send, start: int, end: int) -> None:
        from starlette.concurrency import run_in_threadpool
        pos = start
        while pos < end:
            b = await run_in_threadpool(self._piece, pos, min(self.chunk_size, end - pos))
            if not b:
                raise RuntimeError("the video was replaced while it was playing")
            pos += len(b)
            await send({"type": "http.response.body", "body": b, "more_body": pos < end})
        if start >= end:
            await send({"type": "http.response.body", "body": b"", "more_body": False})

    async def _handle_simple(self, send, send_header_only, *_):
        await send({"type": "http.response.start", "status": self.status_code, "headers": self.raw_headers})
        if send_header_only:
            await send({"type": "http.response.body", "body": b"", "more_body": False})
        else:
            await self._send(send, 0, int(self.headers["content-length"]))

    async def _handle_single_range(self, send, start, end, file_size, send_header_only):
        self.headers["content-range"] = f"bytes {start}-{end - 1}/{file_size}"
        self.headers["content-length"] = str(end - start)
        await send({"type": "http.response.start", "status": 206, "headers": self.raw_headers})
        if send_header_only:
            await send({"type": "http.response.body", "body": b"", "more_body": False})
        else:
            await self._send(send, start, end)


@app.get("/media/{jid}/{name}")
def media(jid: str, name: str):
    if name not in ("clip.mp4", "thumb.jpg", "clean.mp4", "source.mp4", "trimsrc.mp4", "cand.jpg"):
        raise HTTPException(404)
    p = jobs.folder(jid) / name
    if not p.exists():
        raise HTTPException(404)
    return ShortReads(p, headers={"Cache-Control": "no-store"})


@app.get("/raw/{jid}")
def raw(jid: str):
    j = jobs.load(jid)
    if not j or not os.path.exists(j.get("raw", "")):
        raise HTTPException(404, "Raw file is gone (kept 7 days)")
    return ShortReads(j["raw"])


@app.post("/api/clip/{jid}/crop-preview")
def crop_preview(jid: str, body: dict = Body(default={})):
    """Live preview of the Smart Crop with the given camera settings (nothing is saved)."""
    from . import cut, smartcrop
    j = jobs.load(jid)
    if not j:
        raise HTTPException(404)
    if not Path(j.get("raw") or "").exists():
        raise HTTPException(400, "The raw footage of this clip is gone, so the camera can't be changed any more.")
    asp = cut.clean_aspect(body.get("aspect")) or cut.job_aspect(j)
    with cut.canvas_for(asp):
        aspect = cut.W / cut.H
        vertical = cut.H > cut.W
    if j.get("facecam") and vertical:
        raise HTTPException(400, "This clip uses the facecam split layout.")
    info = j.get("info") or {}
    cs = smartcrop.clean({**smartcrop.settings_for(j), **(body.get("crop") or {})})
    if info.get("width", 16) / max(1, info.get("height", 9)) <= aspect + 0.01 and cs["mode"] != "manual":
        raise HTTPException(400, "Nothing to track: the video already has this shape (Manual still lets you frame it).")
    try:
        return smartcrop.preview(j, jobs.folder(jid), cs, aspect, count=int(body.get("count", 5)))
    except Exception as e:  # noqa: BLE001
        log.warning("Crop preview failed for %s: %s", jid, e)
        raise HTTPException(500, f"Preview failed: {str(e)[:150]}")


# ------------------------------------------------------------------ Moment Detection (review + numbers)
def _moment_out(j: dict) -> dict:
    from . import moments as M
    m = j.get("moment") or {}
    ai = j.get("ai") or {}
    w = j.get("window") or {}
    at = j.get("vod_at") if j.get("source") == "live" else j.get("at")
    if at is None and j.get("source") == "live" and j.get("moment_ts") is not None and j.get("live_start") is not None:
        at = j["moment_ts"] - j["live_start"]
    return {"id": j["id"], "state": j.get("state"), "gate": j.get("gate"), "reason": j.get("gate_reason") or "",
            "source": j.get("source"), "source_name": j.get("source_name") or (j.get("game") or {}).get("name"),
            "category": m.get("category"), "category_label": M.CATEGORIES.get(m.get("category"), ("",))[0],
            "also": [M.CATEGORIES[x][0] for x in m.get("also") or [] if x in M.CATEGORIES],
            "factors": m.get("factors"), "overall": m.get("overall"), "score": j.get("score"), "confidence": m.get("confidence"),
            "why": m.get("why") or ai.get("score_reason") or "", "detected_by": m.get("source") or M.source_of(j.get("triggers")),
            "title": (j.get("edits") or {}).get("title", ai.get("title")), "start": w.get("start"), "end": w.get("end"),
            "duration": round(w["end"] - w["start"], 1) if w.get("end") is not None else None,
            "at": at, "created": j.get("created"), "has_video": (jobs.folder(j["id"]) / "clip.mp4").exists(),
            "has_raw": bool(j.get("raw") and os.path.exists(j["raw"])), "rejected_by_you": _rejected_by_you(j),
            "rejected_at": j.get("rejected_at") if _rejected_by_you(j) else None, "delete_at": _deletion.reject_deadline(j),
            "can_reject": _can_reject(j)[0]}


def _learn(jid: str, j: dict, what: str):
    """New clips learn from what you reject (learning.py)."""
    from . import learning
    learning.note(jid, j, what)


def _rejected_by_you(j: dict) -> bool:
    """Rejected with the Reject button (a moment or a made clip) - not filtered out by the detection rules."""
    return j.get("approved") is False and bool(j.get("rejected_at"))


_REJECT_BUSY = ("rendering", "thinking", "waiting_ai", "listening", "saving", "copying")


def _can_reject(j: dict) -> tuple[bool, str]:
    if _rejected_by_you(j):
        return False, "Already rejected"
    st = j.get("state")
    if st in _REJECT_BUSY:
        return False, "This moment is being made into a clip right now - wait until it is ready"
    if j.get("upload_state") in ("queued", "uploading") or j.get("youtube_id"):
        return False, "This clip is (being) uploaded to YouTube - it can't be rejected here"
    if st not in ("candidate", "skipped", "ready"):
        return False, "This moment can't be rejected"
    return True, ""


@app.get("/api/moments")
def moments_list(show: str = "all"):
    js = [j for j in jobs.all_jobs() if j.get("moment")]
    if show == "rejected":                       # rejected by you: waits here (Restore / Delete) until its deletion time
        js = [j for j in js if _rejected_by_you(j)]
        js.sort(key=lambda j: -(j.get("rejected_at") or 0))
        return [_moment_out(j) for j in js[:500]]
    js = [j for j in js if not _rejected_by_you(j)]      # never in All / Waiting / Clips / Filtered
    if show == "waiting":
        js = [j for j in js if j.get("state") == "candidate"]
    elif show == "filtered":
        js = [j for j in js if j.get("state") == "skipped"]
    elif show == "clips":
        js = [j for j in js if j.get("gate") == "passed"]
    js.sort(key=lambda j: -j.get("created", 0))
    return [_moment_out(j) for j in js[:200]]


@app.get("/api/moments/stats")
def moments_stats():
    from . import moments as M, quality as Q
    from .core import gen_stopped
    day = time.time() - 24 * 3600
    js = [j for j in jobs.all_jobs() if j.get("moment") and j.get("created", 0) > day]
    lamp = STATE.lamps.get("chat") or ("off", "")
    live = lamp[0] in ("green", "yellow")
    an = STATE.analysis or {}
    if gen_stopped():
        st = "Stopped - clip generation is stopped"
    elif an and not an.get("done") and not an.get("error"):
        st = "Analysing a finished video"
    elif live:
        st = "Monitoring your live stream"
    else:
        st = "Ready - starts when you go live or clip a finished video"
    c = M.cfg()
    return {"status": st, "live": live, "detected": len(js), "approved": sum(1 for j in js if j.get("gate") == "passed"),
            "generated": sum(1 for j in js if j.get("gate") == "passed" and j.get("state") == "ready"),
            "waiting": sum(1 for j in jobs.all_jobs() if j.get("state") == "candidate"),
            "rejected": sum(1 for j in js if j.get("state") == "skipped"),
            "rejected_by_you": sum(1 for j in jobs.all_jobs() if j.get("moment") and _rejected_by_you(j)),
            "retention": _deletion.retention_cfg(),
            "recent": [_moment_out(j) for j in sorted(js, key=lambda j: -j.get("created", 0))[:5]],
            "categories": [{"id": k, "label": v[0], "on": k in c["categories"]} for k, v in M.CATEGORIES.items()],
            "live_mode": c["live_mode"], "finished_mode": c["finished_mode"],
            "live_min": Q.live_prefs()["min_score"], "live_strict": Q.live_prefs()["strict"],
            "finished_min": Q.finished_prefs()["min_score"], "finished_strict": Q.finished_prefs()["strict"]}


@app.get("/api/moments/{jid}/thumb")
def moment_thumb(jid: str):
    """A picture from the middle of the moment (from its own footage, made once)."""
    j = jobs.load(jid)
    if not j:
        raise HTTPException(404)
    f = jobs.folder(jid)
    if (f / "thumb.jpg").exists():
        return FileResponse(f / "thumb.jpg", headers={"Cache-Control": "no-store"})
    out = f / "cand.jpg"
    if not out.exists():
        if not (j.get("raw") and os.path.exists(j["raw"])):
            raise HTTPException(404, "The footage is gone")
        w = j.get("window") or {"start": 0, "end": 2}
        t = (float(w["start"]) + float(w["end"])) / 2
        r = subprocess.run([cut.FFMPEG, "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(j["raw"]), "-frames:v", "1",
                            "-vf", "scale=480:-2", "-q:v", "4", str(out)], capture_output=True, timeout=60, creationflags=0x08000000)
        if r.returncode != 0 or not out.exists():
            raise HTTPException(500, "Could not make the picture")
    return FileResponse(out, headers={"Cache-Control": "max-age=3600"})


@app.post("/api/moments/{jid}/{action}")
def moment_action(jid: str, action: str):
    """approve (a waiting candidate -> made into a clip), reject (-> Rejected moments, deleted after the retention time),
    restore (back to how it was before the reject), generate (a rejected / skipped one, made anyway)."""
    from . import copywriter, jobqueue
    from .core import gen_stopped
    j = jobs.load(jid)
    if not j or not j.get("moment"):
        raise HTTPException(404)
    st = j.get("state")
    if action == "approve":
        if st != "candidate":
            raise HTTPException(400, "This moment is not waiting for approval")
        if gen_stopped():
            raise HTTPException(400, "Clip generation is stopped - press Resume clip generation first")
        if not (j.get("raw") and os.path.exists(j["raw"])):
            raise HTTPException(400, "The footage of this moment is gone - it cannot be made any more")
        wr = copywriter.needed()
        jobs.update(jid, state="rendering", gate="passed", gate_reason="approved by you", writing=wr,
                    writing_until=time.time() + copywriter.WAIT_S, status="Approved by you. " + ("Writing the text..." if wr else "Rendering..."))
        if ENGINE:
            ENGINE.wake.set()
        log.info("Moment %s approved by you", jid)
        return {"ok": True, "message": "Approved - making the clip"}
    if action == "reject":
        ok, why = _can_reject(j)
        if not ok:
            raise HTTPException(409, why)
        now = time.time()
        prev = {k: j.get(k) for k in ("state", "gate", "gate_reason", "status", "approved")}
        ch = {"approved": False, "rejected_at": now, "reject_prev": prev}
        if st != "ready":                         # a made clip keeps its state (it also shows in the gallery's Rejected tab)
            ch.update(state="skipped", gate="rejected", gate_reason="rejected by you", status="Rejected by you")
        jobs.update(jid, **ch)
        r = _deletion.retention_cfg()
        _learn(jid, j, "reject")
        log.info("Moment %s rejected by you (was %s)", jid, st)
        return {"ok": True, "message": f"Rejected - moved to Rejected moments" + (f", deleted in {r['hours']:g} h unless you restore it" if r["enabled"] else "")}
    if action == "restore":
        if not _rejected_by_you(j):
            raise HTTPException(400, "This moment is not rejected")
        prev = j.get("reject_prev") or {}
        ch = {"approved": prev.get("approved"), "rejected_at": None, "reject_prev": None, "delete_error": None}
        if st != "ready" and prev.get("state") in ("candidate", "skipped"):
            ch.update({k: prev.get(k) for k in ("state", "gate", "gate_reason", "status")})
        jobs.update(jid, **ch)
        _learn(jid, j, "restore")
        log.info("Moment %s restored by you (back to %s)", jid, ch.get("state") or st)
        return {"ok": True, "message": "Restored - back in All moments"}
    if action == "generate":
        if st == "candidate":
            return moment_action(jid, "approve")
        if st != "skipped":
            raise HTTPException(400, "This moment is already a clip (or being made)")
        try:
            return {"ok": True, "message": jobqueue.retry(ENGINE, jid, "job")}
        except ValueError as e:
            raise HTTPException(400, str(e))
    raise HTTPException(400, "Unknown action")


@app.post("/api/clip/{jid}/copy")
def clip_copy(jid: str, body: dict = Body(default={})):
    """Write the clip's text again (title, hashtags, description, Instagram caption, thumbnail ideas) with
    the providers you picked. Hook + caption fixes are only written before a render. One at a time per clip."""
    from . import copywriter
    j = jobs.load(jid)
    if not j:
        raise HTTPException(404)
    if j.get("writing") or jid in copywriter._busy:
        raise HTTPException(409, "Already writing the text of this clip")
    tasks = [t for t in (body.get("tasks") or copywriter.TASKS) if t in copywriter.TASKS and not copywriter.TASKS[t][2]]
    if not tasks:
        raise HTTPException(400, "Nothing to write")
    cp = j.get("copy") or {}
    jobs.update(jid, copy=dict(cp, tries=0))
    r = copywriter.write(jid, burned=False, only=tasks)
    return {"ok": not r.get("pending"), "pending": r.get("pending") or [], "error": r.get("error"), "by": r.get("by") or {}}


@app.post("/api/clip/{jid}/edit")
def edit(jid: str, body: dict = Body(...)):
    """trim (start/end), caption words, title, hashtags, hook, look -> re-render"""
    j = jobs.load(jid)
    if not j:
        raise HTTPException(404)
    allowed = {k: body[k] for k in ("start", "end", "captions", "captions_ai", "show_cap_built", "show_cap_ai", "title", "hashtags", "hook", "look",
                                    "show_captions", "show_title", "show_hook", "show_music", "show_sfx", "crop", "text", "facecam",
                                    "splits", "cuts", "fade", "aspect", "description", "instagram", "tiktok") if k in body}
    for k in ("captions", "captions_ai"):
        if k in allowed:
            allowed[k] = cut.clean_captions(allowed[k])
    for k in ("show_cap_built", "show_cap_ai"):
        if k in allowed:
            allowed[k] = bool(allowed[k])
    for k in ("description", "instagram", "tiktok"):       # written text (not in the video): plain strings
        if k in allowed:
            allowed[k] = str(allowed[k] or "")[:4000]
    if "aspect" in allowed:                                # Camera / crop > Aspect ratio of this clip ("" = Settings)
        from . import cut as _cut0
        allowed["aspect"] = _cut0.clean_aspect(allowed["aspect"]) or ""
    if "facecam" in allowed:                               # facecam on top / bottom (or off) for this clip
        allowed["facecam"] = _clean_facecam(allowed["facecam"])
        if body.get("facecam_default"):                    # ... and for new clips
            import json as _json
            if allowed["facecam"]["pos"] != "off":
                cut.FACECAM_DEFAULT.write_text(_json.dumps(allowed["facecam"]), encoding="utf-8")
            else:
                cut.FACECAM_DEFAULT.unlink(missing_ok=True)
    if "text" in allowed:                                  # manual text position / style (captions, title, hook)
        from . import textstyle
        allowed["text"] = textstyle.clean(allowed["text"])
    if body.get("music_new"):                              # "Another song": forget this clip's song, pick a new one
        jobs.update(jid, music_used=None)
        j = jobs.load(jid)
        allowed["show_music"] = True
    if "crop" in allowed:                                  # manual camera: mode, position, zoom, tracking, priority
        from . import smartcrop
        if not isinstance(allowed["crop"], dict):
            raise HTTPException(400, "crop must be an object")
        allowed["crop"] = smartcrop.clean({**smartcrop.settings_for(j), **allowed["crop"]})
    if "start" in allowed or "end" in allowed:
        dur = (j.get("info") or {}).get("duration", 1e9)
        s = float(allowed.get("start", j["edits"].get("start", j["window"]["start"])))
        e = float(allowed.get("end", j["edits"].get("end", j["window"]["end"])))
        s, e = max(0, s), min(dur, e)
        if e - s < 3:
            raise HTTPException(400, "Clip would be shorter than 3 seconds")
        allowed["start"], allowed["end"] = round(s, 3), round(e, 3)
    if any(k in allowed for k in ("splits", "cuts", "start", "end")):   # Trim: split points + deleted parts
        s = float(allowed.get("start", j["edits"].get("start", j["window"]["start"])))
        e = float(allowed.get("end", j["edits"].get("end", j["window"]["end"])))
        if "splits" in allowed:
            allowed["splits"] = sorted({round(float(t), 3) for t in (allowed["splits"] or []) if isinstance(t, (int, float))})
        cuts = allowed.get("cuts", j["edits"].get("cuts", [])) or []
        clean = []
        for c in cuts:
            try:
                a_, b_ = max(s, float(c[0])), min(e, float(c[1]))
            except Exception:  # noqa: BLE001
                raise HTTPException(400, "cuts must be [start, end] pairs")
            if b_ - a_ >= 0.03:
                clean.append([round(a_, 3), round(b_, 3)])
        clean.sort()
        merged = []
        for c in clean:
            if merged and c[0] <= merged[-1][1] + 0.001:
                merged[-1][1] = max(merged[-1][1], c[1])
            else:
                merged.append(c)
        if (e - s) - sum(b_ - a_ for a_, b_ in merged) < 3:
            raise HTTPException(400, "Clip would be shorter than 3 seconds after the deleted parts")
        if "cuts" in allowed:
            allowed["cuts"] = merged
    if "fade" in allowed:                                  # Trim > Fade: seconds of fade in / out (video + sound)
        f = allowed["fade"] if isinstance(allowed["fade"], dict) else {}
        allowed["fade"] = {k: round(max(0.0, min(5.0, float(f.get(k) or 0))), 2) for k in ("vin", "vout", "ain", "aout")}
    from . import cut as _cut
    title_burned = j["edits"].get("show_title", _cut.flag_default(j, "show_title"))
    if isinstance(allowed.get("title"), str) and allowed["title"].strip() and allowed["title"].strip() != ((j.get("ai") or {}).get("title") or "").strip():
        try:                                               # your own title goes into the caption history (repeat check)
            from . import captionai
            captionai.remember_yours(jid, j, allowed["title"])
        except Exception as e:  # noqa: BLE001
            log.warning("Caption history: %s", e)
    only_text = set(allowed) <= ({"hashtags", "description", "instagram", "tiktok"} if title_burned else {"title", "hashtags", "description", "instagram", "tiktok"})
    if only_text:
        j["edits"].update(allowed)
        jobs.save(j)
    else:
        ENGINE.rerender(jid, **allowed)
    return {"ok": True}


@app.post("/api/generation/stop")
def generation_stop():
    """STOP button: stop the finished-video run, cancel every clip still being made, make no new ones.
    Finished clips, editing and re-rendering your edits keep working. Cancelled clips: Queue > Retry."""
    from .core import DATA
    (DATA / "generation_stopped").write_text(str(time.time()), encoding="utf-8")
    offline.cancel()
    n = 0
    for j in jobs.all_jobs():
        if j.get("state") in ("saving", "copying", "listening", "thinking", "waiting_ai") or                 (j.get("state") == "rendering" and not j.get("rendered_at") and j.get("source") != "upload"):
            jobs.update(j["id"], state="cancelled", status="Stopped by you (Queue > Retry makes it after all)")
            STATE.prog(j["id"])
            n += 1
    STATE.event(f"Clip generation STOPPED by you ({n} clips cancelled)")
    STATE.set_doing("Clip generation is stopped - press Resume to make clips again")
    log.info("Clip generation stopped by you: %d clips cancelled", n)
    return {"ok": True, "cancelled": n}


@app.post("/api/generation/resume")
def generation_resume():
    from .core import DATA
    (DATA / "generation_stopped").unlink(missing_ok=True)
    STATE.event("Clip generation resumed")
    STATE.set_doing("Watching. Waiting for a moment...")
    return {"ok": True}


@app.post("/api/clip/{jid}/recaption")
def recaption(jid: str):
    """Listen to this clip again: captions = the words that are really said, at the right time. The old ones are kept."""
    from . import listen, understand
    j = jobs.load(jid)
    if not j:
        raise HTTPException(404, "This clip does not exist any more")
    if not Path(j.get("raw") or "x").exists():
        raise HTTPException(400, "The original recording of this clip is gone, so its captions can't be made again")
    from . import trends as _research
    busy = _research.why_busy()
    if busy:
        raise HTTPException(409, f"Not now: {busy}. Try again when that is done")
    w = j["window"]
    a, b = (j["edits"].get("start", w["start"]), j["edits"].get("end", w["end"]))
    a, b = min(a, w["start"]), max(b, w["end"])
    words, lang = listen.exact_words(j["raw"], a, b - a, listen.voice_track(j.get("info") or {}), language=j.get("lang"))
    if not words:
        raise HTTPException(400, "Nobody speaks clearly in this clip, so there are no words to show")
    caps = understand.spoken_captions(words, b - a)
    if not caps:
        raise HTTPException(503, "The words could not be written in Roman letters right now. Try again in a minute")
    caps = [dict(c, s=round(c["s"] + a - w["start"], 2), e=round(c["e"] + a - w["start"], 2)) for c in caps]
    with jobs._lock:
        j = jobs.load(jid)
        j.setdefault("captions_before", j["edits"].get("captions") or j.get("captions") or [])
        mine = [c for c in j["edits"].get("captions") or [] if c.get("own")]       # the captions you added stay
        j["edits"].pop("captions", None)
        if mine:
            j["edits"]["captions"] = cut.clean_captions(caps + mine)
        j["captions"], j["heard_lang"], j["text_saved_at"] = caps, lang, time.time()
        jobs.save(j)
    return {"ok": True, "words": len(caps), "needs_render": True}


@app.post("/api/clip/{jid}/gemini-captions")
def gemini_captions(jid: str):
    """Gemini writes its caption version of this clip (older clips have none, or again). The built-in captions are not touched."""
    from . import aicaps, understand
    j = jobs.load(jid)
    if not j:
        raise HTTPException(404, "This clip does not exist any more")
    if not Path(j.get("raw") or "x").exists():
        raise HTTPException(400, "The original recording of this clip is gone, so Gemini can't listen to it")
    try:
        caps = aicaps.make(j)
    except (understand.AIBusy, understand.AIKeyProblem) as e:
        raise HTTPException(503, f"Gemini can't answer right now ({str(e)[:120]}). Try again in a few minutes")
    except Exception as e:  # noqa: BLE001
        log.warning("Gemini captions for %s failed: %s", jid, e)
        raise HTTPException(500, f"Gemini's captions could not be made: {str(e)[:160]}")
    with jobs._lock:
        j = jobs.load(jid)
        mine = [c for c in j["edits"].get("captions_ai") or [] if c.get("own")]    # the captions you added stay
        j["edits"].pop("captions_ai", None)
        if mine:
            j["edits"]["captions_ai"] = cut.clean_captions(caps + mine)
        j["captions_ai"] = caps
        jobs.save(j)
    return {"ok": True, "captions_ai": j["edits"].get("captions_ai", caps)}


@app.post("/api/clip/{jid}/text-save")
def text_save(jid: str, body: dict = Body(...)):
    """AUTOSAVE of the caption / title / hook editor (no re-render): every setting is kept for this clip at once,
    also after a restart. The video shows it after the next render ('needs render' until then)."""
    from . import textstyle
    j = jobs.load(jid)
    if not j:
        raise HTTPException(404, "This clip does not exist any more")
    ch = {}
    if "text" in body:
        ch["text"] = textstyle.clean(body.get("text") or {})
    for k in ("show_captions", "show_title", "show_hook", "show_cap_built", "show_cap_ai"):
        if k in body:
            ch[k] = bool(body[k])
    for k in ("captions", "captions_ai"):
        if isinstance(body.get(k), list):                  # lines you added, changed or removed
            ch[k] = cut.clean_captions(body[k])
    if not ch:
        raise HTTPException(400, "Nothing to save")
    with jobs._lock:
        j = jobs.load(jid)
        j["edits"].update(ch)
        j["text_saved_at"] = time.time()
        jobs.save(j)
    return {"ok": True, "saved_at": j["text_saved_at"], "needs_render": True}


@app.post("/api/clip/{jid}/make-clean")
def make_clean(jid: str):
    """The text editor's picture WITHOUT burned-in text (clips made before the editor have none): one quick pass
    of the same render graph, the text layer left out. Nothing else of the clip changes."""
    from . import cut as _cut
    j = jobs.load(jid)
    if not j:
        raise HTTPException(404)
    if (jobs.folder(jid) / "clean.mp4").exists():
        return {"ok": True, "made": False}
    if not (j.get("raw") and os.path.exists(j["raw"])):
        raise HTTPException(400, "The footage of this clip is gone - the clean picture can't be made")
    if j.get("state") != "ready":
        raise HTTPException(409, "The clip is being made - try again when it is ready")
    try:
        secs = _cut.make_clean(j, jobs.folder(jid))
    except Exception as e:  # noqa: BLE001
        log.warning("Clean picture for %s failed: %s", jid, e)
        raise HTTPException(500, f"Could not make the clean picture: {str(e)[:200]}")
    return {"ok": True, "made": True, "seconds": secs}


@app.post("/api/clip/{jid}/text-preview")
def text_preview(jid: str, body: dict = Body(default={})):
    """A real still from the renderer (same caption file + libass) with the text settings you have not saved yet."""
    import subprocess, tempfile
    from . import cut as _cut, textstyle
    j = jobs.load(jid)
    if not j:
        raise HTTPException(404)
    clean = jobs.folder(jid) / "clean.mp4"
    if not clean.exists():
        raise HTTPException(400, "Save + re-render once - then the text preview works for this clip")
    t = max(0.0, float(body.get("t") or 0))
    job = dict(j, edits=dict(j["edits"], text=textstyle.clean(body.get("text") or {})))
    with _cut.canvas_for(j):
        look = _cut.looks()[j.get("look") or _cut.pick_look()]
        start = j["edits"].get("start", j["window"]["start"])
        base = j["window"]["start"]
        job["edits"].update({k: bool(body[k]) for k in ("show_cap_built", "show_cap_ai") if k in body})
        words, second = _cut.caption_tracks(job, start)
        ed, ai, rc = j["edits"], j.get("ai") or {}, CFG["render"]
        show = lambda k: bool(body[k]) if k in body else ed.get(k, _cut.flag_default(j, k))   # noqa: E731  (unsaved switches too)
        d = Path(tempfile.mkdtemp(prefix="txtprev-"))
        try:
            dur = max(t + 1, 2.0)
            if not show("show_captions"):
                words, second = [], []
            _cut.make_ass2(d / "captions.ass", words, second, dur + 60, look, j.get("layout") or "fill",
                          ed.get("hook", ai.get("hook", "")) if show("show_hook") and t < rc["hook_seconds"] else "", "",
                          (rc.get("watermark_text") or CFG["streamer"]["handle"]) if rc.get("show_watermark", True) else "",
                          ed.get("title", ai.get("title", "")) if show("show_title") else "", [], text=textstyle.for_job(job),
                          toff=start - base, auto_y=(j.get("cap_place") or {}).get("y"))
            vf = f"scale={_cut.W}:{_cut.H}:flags=bicubic,setsar=1,setpts=PTS+{t:.3f}/TB,ass=captions.ass:{_cut.FONTS_DIR},scale=540:-2"
            r = subprocess.run([_cut.FFMPEG, "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(clean), "-vf", vf, "-frames:v", "1",
                                "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "3", "-"], capture_output=True, timeout=60, cwd=d,
                               creationflags=0x08000000)
        finally:
            import shutil as _sh
            _sh.rmtree(d, ignore_errors=True)
    if r.returncode != 0 or not r.stdout:
        raise HTTPException(500, "Preview failed: " + r.stderr.decode("utf-8", "replace")[-200:])
    return Response(r.stdout, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.post("/api/text/apply")
def text_apply(body: dict = Body(...)):
    """Use the same text position + style on several clips (re-renders them). Single-line positions are not copied."""
    from . import textstyle
    t = textstyle.clean(body.get("text") or {})
    for el in t.values():
        el.pop("lines", None)
    scope = body.get("scope")
    src = jobs.load(body.get("from") or "") or {}
    out = []
    for j in jobs.all_jobs():
        if j.get("state") != "ready" or j["id"] == src.get("id"):
            continue
        if scope == "source" and not (src and (j.get("source_ref") or j.get("source_name")) == (src.get("source_ref") or src.get("source_name"))):
            continue
        if scope != "ids" and j.get("source") == "upload":
            continue                                       # "all clips" never touches a video from the Upload page
        if scope == "ids" and j["id"] not in (body.get("ids") or []):
            continue
        if scope not in ("all", "source", "ids"):
            raise HTTPException(400, "scope must be all, source or ids")
        own = textstyle.clean(j["edits"].get("text") or {})
        merged = {k: dict(t.get(k) or {}, **({"lines": own[k]["lines"]} if own.get(k, {}).get("lines") and k in t else {}))
                  for k in textstyle.ELEMENTS if t.get(k)}
        ENGINE.rerender(j["id"], text=merged)
        out.append(j["id"])
    if body.get("as_default"):
        textstyle.save_default(t)
    log.info("Text style applied to %d clips (scope %s)%s", len(out), scope, " + saved as default" if body.get("as_default") else "")
    return {"ok": True, "count": len(out)}


@app.get("/api/text/default")
def text_default_get():
    from . import textstyle
    return {"text": textstyle.default(), "fonts": textstyle.FONTS, "presets": textstyle.PRESETS, "safe": textstyle.SAFE,
            "styles": textstyle.BUILTIN_STYLES, "my_styles": textstyle.my_styles(), "style_keys": textstyle.STYLE_KEYS,
            "anims": textstyle.ANIMS, "hook_seconds": CFG["render"]["hook_seconds"], "font_k": _font_k(textstyle.FONTS)}


def _font_k(fonts) -> dict:
    """How big libass draws each font (it sizes by the font's Windows ascent + descent): the preview uses the same."""
    from . import textfx
    out = {}
    for f in fonts:
        try:
            out[f] = {"bold": textfx.font_k(f, True), "normal": textfx.font_k(f, False)}
        except Exception:  # noqa: BLE001
            pass
    return out


# ------------------------------------------------------------------ Camera / crop: your saved framing presets
CAM_PRESETS = Path(ROOT) / "data" / "camera_presets.json"
CAM_PRESET_KEYS = ("mode", "priority", "sensitivity", "x", "y", "zoom", "mx", "my", "lock", "bw", "bh", "rot",
                   "smooth", "safe", "smart", "stab")


def _cam_presets() -> list:
    try:
        return [p for p in json.loads(CAM_PRESETS.read_text(encoding="utf-8")) if p.get("name")][:50]
    except Exception:  # noqa: BLE001
        return []


@app.get("/api/camera/presets")
def camera_presets():
    return {"presets": _cam_presets()}


@app.post("/api/camera/presets")
def camera_preset_save(body: dict = Body(...)):
    """Save the camera of this clip (mode, framing, smart controls - not keyframes) under a name, for any clip."""
    from . import smartcrop
    name = " ".join(str(body.get("name") or "").split())[:40]
    if not name:
        raise HTTPException(400, "Give the preset a name")
    cs = smartcrop.clean(body.get("crop") or {})
    p = {"name": name, "crop": {k: cs[k] for k in CAM_PRESET_KEYS}}
    a = body.get("aspect")
    if a:
        from . import cut as _c
        if _c.clean_aspect(a):
            p["aspect"] = _c.clean_aspect(a)
    lst = [x for x in _cam_presets() if x["name"] != name] + [p]
    CAM_PRESETS.write_text(json.dumps(lst[-50:], indent=1), encoding="utf-8")
    return {"ok": True, "presets": lst}


@app.post("/api/camera/presets/delete")
def camera_preset_delete(body: dict = Body(...)):
    lst = [x for x in _cam_presets() if x["name"] != str(body.get("name") or "")]
    CAM_PRESETS.write_text(json.dumps(lst, indent=1), encoding="utf-8")
    return {"ok": True, "presets": lst}


@app.post("/api/text/styles")
def text_style_save(body: dict = Body(...)):
    """Text > Style > Save as my style: the look of captions / title / hook under a name, for any clip."""
    from . import textstyle
    try:
        return {"ok": True, "my_styles": textstyle.save_style(body.get("name"), body.get("text") or {}, bool(body.get("replace")))}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/text/styles/delete")
def text_style_delete(body: dict = Body(...)):
    from . import textstyle
    return {"ok": True, "my_styles": textstyle.delete_style(str(body.get("name") or ""))}


@app.post("/api/text/default")
def text_default_set(body: dict = Body(...)):
    from . import textstyle
    return {"ok": True, "text": textstyle.save_default(body.get("text") or {})}


@app.get("/api/font/{name}")
def font_file(name: str):
    p = ROOT / "assets" / "fonts" / Path(name).name
    if p.suffix.lower() not in (".ttf", ".otf") or not p.exists():
        raise HTTPException(404)
    return FileResponse(p, headers={"Cache-Control": "max-age=86400"})


def _manual_privacy(body: dict) -> str:
    """Public / unlisted only when YOU clicked and confirmed it on the page. Otherwise private."""
    p = post.privacy()
    if p != "private" and (body or {}).get("confirm_privacy") != p:
        raise HTTPException(409, f"CONFIRM:{p}")
    return p


@app.post("/api/clip/{jid}/approve")
def approve(jid: str, body: dict = Body(default={})):
    """Your yes / no to a clip. It never uploads: that is the Upload or Schedule button."""
    ok = bool(body.get("approved", True))
    j = jobs.load(jid)
    if not j:
        raise HTTPException(404)
    changes = {"approved": ok, "rejected_at": None if ok else (j.get("rejected_at") or time.time())}
    _learn(jid, j, "restore" if ok else "reject")
    if not ok and j.get("upload_state") in ("queued", "queued_auto", "blocked"):
        changes["upload_state"] = None
    jobs.update(jid, **changes)
    return {"ok": True}


@app.post("/api/clip/{jid}/upload")
def upload_now(jid: str, body: dict = Body(default={})):
    pv = _manual_privacy(body)
    jobs.update(jid, upload_state="queued", upload_reason="upload button", approved=True, upload_privacy=pv,
                upload_msg=f"Waiting to upload ({pv})...")
    log.info("Upload queued for %s: Upload button pressed", jid)
    return {"ok": True}


# ------------------------------------------------------------------ schedule public (YouTube publishAt)
def _tz():
    from zoneinfo import ZoneInfo
    return ZoneInfo(CFG["schedule"]["timezone"])


def do_schedule(jid: str, pa: str | None) -> str:
    """pa = ISO time (any timezone) or None to cancel. Uploaded -> update publishAt on YouTube.
    Not uploaded -> it uploads as PRIVATE with publishAt. YouTube publishes by itself (PC can be off)."""
    from datetime import datetime, timedelta, timezone
    j = jobs.load(jid)
    if not j:
        raise HTTPException(404)
    if pa and not CFG["schedule"].get("enabled", True):
        raise HTTPException(400, "Scheduling is switched off in Settings > Upload Scheduling")
    if pa:
        try:
            t = datetime.fromisoformat(pa.replace("Z", "+00:00")).astimezone(timezone.utc)
        except ValueError:
            raise HTTPException(400, "Pick a date and time")
        if t < datetime.now(timezone.utc) + timedelta(minutes=CFG["schedule"]["min_minutes_ahead"]):
            raise HTTPException(400, f"Pick a time at least {CFG['schedule']['min_minutes_ahead']} minutes from now")
        pa = t.strftime("%Y-%m-%dT%H:%M:%SZ")
        if j.get("approved") is False:
            raise HTTPException(400, "This clip is rejected - approve it first")
        if j["state"] != "ready":
            raise HTTPException(400, "This clip is not finished yet")
    try:
        if j.get("youtube_id"):
            post.schedule(j["youtube_id"], pa)
            msg = "Scheduled" if pa else "Schedule cancelled - stays private"
        else:
            msg = "Uploading now as private - goes public at that time" if pa else "Schedule cancelled"
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"YouTube said: {str(e)[:200]}")
    changes = {"publish_at": pa, "upload_msg": msg}
    if pa:
        changes["approved"] = True
        if not j.get("youtube_id") and j.get("upload_state") not in ("uploading", "queued", "queued_auto"):
            changes["upload_state"] = "queued"
            changes["upload_reason"] = "scheduled"
    jobs.update(jid, **changes)
    log.info("Clip %s: %s %s", jid, msg, pa or "")
    return msg


@app.post("/api/clip/{jid}/schedule")
def schedule(jid: str, body: dict = Body(...)):
    """body = {"publish_at": "2026-12-05T18:30:00+05:30"} or {"publish_at": null} to cancel."""
    return {"ok": True, "message": do_schedule(jid, body.get("publish_at"))}


@app.get("/api/schedule/config")
def schedule_config():
    from datetime import datetime
    now = datetime.now(_tz())
    return {"timezone": CFG["schedule"]["timezone"], "tz_name": now.strftime("%Z"),
            "offset_minutes": int(now.utcoffset().total_seconds() // 60), "slots": CFG["schedule"]["slots"],
            "days_ahead": CFG["schedule"]["days_ahead"], "min_minutes_ahead": CFG["schedule"]["min_minutes_ahead"],
            "can_schedule": post.can_schedule()}


def _parse_slot(txt: str) -> tuple[int, int]:
    import re
    m = re.match(r"^\s*(\d{1,2})(?::(\d{2}))?\s*([AaPp][Mm])?\s*$", txt)
    if not m:
        raise HTTPException(400, f"Can't read the time '{txt}'. Write it like 6:00 PM")
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").upper()
    if ap == "PM" and h != 12:
        h += 12
    if ap == "AM" and h == 12:
        h = 0
    if not (0 <= h < 24 and 0 <= mi < 60):
        raise HTTPException(400, f"'{txt}' is not a real time")
    return h, mi


@app.post("/api/schedule/autofill")
def autofill(body: dict = Body(default={})):
    """Puts APPROVED, not-yet-scheduled clips into the next free slots (one clip per slot), best score first.
    Only runs when you press the button - never by itself."""
    from datetime import datetime, timedelta, timezone
    tz = _tz()
    slots = sorted(_parse_slot(x) for x in (body.get("slots") or CFG["schedule"]["slots"]))
    now = datetime.now(timezone.utc)
    soon = now + timedelta(minutes=CFG["schedule"]["min_minutes_ahead"] + 1)
    alljobs = jobs.all_jobs()
    taken = {j["publish_at"] for j in alljobs if j.get("publish_at")}
    todo = [j for j in alljobs if j.get("approved") is True and j["state"] == "ready"
            and not j.get("publish_at")]
    todo.sort(key=lambda j: -(j.get("score") or 0))
    done, errors = [], []
    today = datetime.now(tz).date()
    for day in range(CFG["schedule"]["days_ahead"]):
        if not todo:
            break
        for h, mi in slots:
            if not todo:
                break
            local = datetime(today.year, today.month, today.day, h, mi, tzinfo=tz) + timedelta(days=day)
            utc = local.astimezone(timezone.utc)
            iso = utc.strftime("%Y-%m-%dT%H:%M:%SZ")
            if utc < soon or iso in taken:
                continue
            j = todo.pop(0)
            try:
                do_schedule(j["id"], iso)
                taken.add(iso)
                done.append({"id": j["id"], "title": public(j)["title"], "when": local.strftime("%a %d %b, %I:%M %p")})
            except HTTPException as e:
                errors.append(f"{public(j)['title']}: {e.detail}")
                if e.status_code == 403:      # needs re-login: no point trying the rest
                    break
    if not done and not errors:
        return {"ok": True, "message": "Nothing to schedule - approve some clips first (only approved clips are used)", "done": []}
    return {"ok": not errors, "done": done, "errors": errors,
            "message": f"Scheduled {len(done)} clip(s)" + (f", {len(errors)} problem(s)" if errors else "")}


@app.get("/api/rank")
def rank_list(kind: str = "clips", group: str = ""):
    """kind=clips: finished clips (gallery download). kind=candidates: moments waiting for approval (rank selector,
    before rendering). Ranked per video; group = which video (empty = the biggest / newest group)."""
    from . import ranking
    alls = jobs.all_jobs()
    if kind == "candidates":
        js = [j for j in alls if j.get("state") == "candidate"]
    else:
        js = [j for j in alls if j.get("state") == "ready" and j.get("source") != "upload" and (jobs.folder(j["id"]) / "clip.mp4").exists()]
    groups: dict[str, list] = {}
    for j in js:
        groups.setdefault(ranking.group_of(j) if kind == "candidates" else "all", []).append(j)
    names = sorted(groups, key=lambda g: -max(x.get("created", 0) for x in groups[g]))
    g = group if group in groups else (names[0] if names else "")
    out = []
    for j in ranking.rank(groups.get(g, [])):
        m = j.get("moment") or {}
        out.append({"rank": j["rank"], "id": j["id"], "score": j.get("score"), "confidence": m.get("confidence"),
                    "title": (j.get("edits") or {}).get("title") or (j.get("ai") or {}).get("title") or "",
                    "category": m.get("category"), "duration": (lambda w: round(w["end"] - w["start"], 1) if w.get("end") is not None else None)(j.get("window") or {}),
                    "at": j.get("at"), "source": j.get("source"), "uploaded": bool(j.get("youtube_id")),
                    "has_raw": bool(j.get("raw") and os.path.exists(j["raw"]))})
    return {"kind": kind, "group": g, "groups": [{"id": n, "name": (groups[n][0].get("source_name") or n)[:80], "count": len(groups[n])} for n in names],
            "items": out}


@app.post("/api/rank/parse")
def rank_parse(body: dict = Body(...)):
    from . import ranking
    try:
        return {"ok": True, "ranks": ranking.parse(str(body.get("text", "")), int(body.get("total", 0)))}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/rank/generate")
def rank_generate(body: dict = Body(...)):
    """Make clips from the selected candidates only (the rest stay waiting - nothing else is rendered)."""
    ids = [str(i) for i in body.get("ids") or []]
    if not ids:
        raise HTTPException(400, "No moments selected")
    done, failed = [], []
    for jid in ids:
        try:
            moment_action(jid, "approve")
            done.append(jid)
        except HTTPException as e:
            failed.append({"id": jid, "error": e.detail})
    return {"ok": not failed, "started": done, "failed": failed}


@app.post("/api/clips/download")
def clips_download(body: dict = Body(...)):
    """The MP4s of the selected clips in one ZIP, named by rank ('01 - title.mp4'). Videos are stored, not re-compressed."""
    import zipfile
    from . import ranking
    ids = [str(i) for i in body.get("ids") or []]
    ranks = {str(k): int(v) for k, v in (body.get("ranks") or {}).items()}
    if not ids:
        raise HTTPException(400, "No clips selected")
    files = []
    for jid in ids:
        j = jobs.load(jid)
        f = jobs.folder(jid) / "clip.mp4"
        if not j or not f.exists():
            raise HTTPException(404, f"Clip {jid} has no video any more")
        files.append((ranks.get(jid, len(files) + 1), (j.get("edits") or {}).get("title") or (j.get("ai") or {}).get("title") or jid, f))
    files.sort(key=lambda x: x[0])
    total = sum(f.stat().st_size for _, _, f in files)
    if total > 4e9:
        raise HTTPException(400, f"Too big for one download ({total / 1e9:.1f} GB) - select fewer clips")
    from starlette.background import BackgroundTask
    from .core import DATA
    tmpd = DATA / "downloads"
    tmpd.mkdir(exist_ok=True)
    for old in tmpd.glob("*.zip"):                      # leftovers of an interrupted download
        if time.time() - old.stat().st_mtime > 3600:
            old.unlink(missing_ok=True)
    out = tmpd / f"dl-{int(time.time() * 1000)}.zip"
    width = max(2, len(str(max(r for r, _, _ in files))))
    used = set()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
        for r, t, f in files:
            n = ranking.safe_name(r, t, width)
            while n in used:
                n = n[:-4] + "_.mp4"
            used.add(n)
            z.write(f, n)
    name = f"DrekQuel clips {time.strftime('%Y-%m-%d %H%M')}.zip"
    return FileResponse(out, media_type="application/zip", filename=name, headers={"Cache-Control": "no-store"},
                        background=BackgroundTask(lambda: out.unlink(missing_ok=True)))


@app.get("/api/tracker")
def tracker():
    """Live Clip Processing: active tasks (real stages / measured progress), the provider per task, candidate feed."""
    from . import jobqueue
    return jobqueue.tracker()


@app.get("/api/queue")
def queue_view():
    from . import jobqueue
    return jobqueue.snapshot()


@app.post("/api/queue/retry")
def queue_retry(body: dict = Body(...)):
    from . import jobqueue
    try:
        return {"ok": True, "msg": jobqueue.retry(ENGINE, str(body.get("id", "")), str(body.get("what", "job")))}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/analytics")
def analytics_view():
    from . import analytics
    return analytics.report()


@app.post("/api/analytics/refresh")
def analytics_refresh():
    from . import analytics
    last = analytics._load().get("updated", 0)
    if time.time() - last < 60:                    # asked a moment ago: don't spend YouTube quota again
        return {"ok": True, "cached": True, "updated": last}
    d = analytics.refresh()
    if d.get("error"):
        raise HTTPException(502, d["error"])
    return {"ok": True}


# ------------------------------------------------------------------ Trends (research only: nothing here uploads, renders or changes a clip)
@app.get("/api/downloads")
def downloads_list():
    from . import grab
    return grab.listing()


@app.post("/api/downloads")
def downloads_add(body: dict = Body(...)):
    from . import grab
    try:
        return {"ok": True, "id": grab.add(str(body.get("url") or ""), str(body.get("quality") or "best"))["id"]}
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))


@app.post("/api/downloads/{i}/{what}")
def downloads_do(i: str, what: str):
    from . import grab
    do = {"cancel": grab.cancel, "retry": grab.retry, "remove": grab.remove, "play": lambda k: grab.show(k, True),
          "folder": lambda k: grab.show("" if k == "all" else k)}.get(what)
    if not do:
        raise HTTPException(404)
    try:
        do(i)
    except KeyError:
        raise HTTPException(404, "This download is not in the list any more")
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


def _yt(fn, *a):
    """Upload page: what goes wrong comes back in plain words."""
    from . import ytpost
    try:
        return fn(*a)
    except KeyError:
        raise HTTPException(404, "This is not in the list any more")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    except Exception as e:  # noqa: BLE001
        log.warning("Upload page: %s", str(e)[:300])
        raise HTTPException(502, ytpost.plain(e))


@app.get("/api/ytpost")
def ytpost_list():
    from . import ytpost
    return ytpost.listing()


@app.post("/api/ytpost")
def ytpost_add(body: dict = Body(...)):
    from . import ytpost
    return {"ok": True, "id": _yt(ytpost.add, body)["id"]}


@app.get("/api/ytpost/download/{i}")
def ytpost_from_download(i: str, n: int = 0):
    from . import ytpost
    return _yt(ytpost.from_download, i, n)


@app.get("/api/ytpost/channel")
def ytpost_channel():
    from . import ytpost
    return {"videos": _yt(ytpost.latest)}


@app.post("/api/ytpost/read")
def ytpost_read(body: dict = Body(...)):
    from . import ytpost
    return _yt(ytpost.read, str(body.get("video") or ""))


@app.post("/api/ytpost/change")
def ytpost_change(body: dict = Body(...)):
    from . import ytpost
    return {"ok": True, "note": _yt(ytpost.change, str(body.get("video") or ""), body)}


@app.post("/api/ytpost/edit")
def ytpost_edit(body: dict = Body(...)):
    """Upload page > Edit video: the clip editor for the chosen video."""
    from . import upedit
    return _yt(upedit.edit, body)


@app.get("/api/ytpost/edits")
def ytpost_edits():
    from . import upedit
    return {"items": upedit.listing()}


@app.get("/api/ytpost/edit/{i}")
def ytpost_edit_state(i: str):
    from . import upedit
    return _yt(upedit.state, i)


@app.get("/api/ytpost/video")
def ytpost_video(clip: str = "", download: str = "", n: int = 0, file: str = ""):
    """The chosen video for the player of the Thumbnail section."""
    from . import upedit
    return ShortReads(_yt(upedit.locate, {"clip": clip, "download": download, "n": n, "file": file}), headers={"Cache-Control": "no-store"})


@app.post("/api/ytpost/shot")
def ytpost_shot(body: dict = Body(...)):
    from . import upedit
    return _yt(upedit.shot, body)


@app.get("/api/ytpost/shot/{token}")
def ytpost_shot_file(token: str, save: int = 0):
    from . import upedit
    p = _yt(upedit.shot_file, token)
    return FileResponse(p, media_type="image/jpeg", filename=f"thumbnail-{token}.jpg" if save else None)


@app.post("/api/ytpost/file")
async def ytpost_file(request: Request, name: str = "video.mp4"):
    """The browser sends the chosen file in pieces; the copy is removed after the upload."""
    import shutil

    from . import upedit, ytpost
    safe = re.sub(r"[^\w.\- ]", "_", Path(name).name)[-100:] or "video.mp4"
    if Path(safe).suffix.lower() not in ytpost.VIDEO:
        raise HTTPException(400, "Use a video file (mp4, mkv, mov, webm, flv, ts, avi)")
    ytpost.FILES.mkdir(parents=True, exist_ok=True)
    for old in ytpost.FILES.iterdir():                  # chosen but never uploaded
        if time.time() - old.stat().st_mtime > 86400 and not any(x["file"] == str(old) for x in ytpost._load()) and not upedit.in_use(old):
            old.unlink(missing_ok=True)
    size = int(request.headers.get("content-length") or 0)
    if size + 2e9 > shutil.disk_usage(ytpost.FILES).free:
        raise HTTPException(400, "Not enough free space on this PC")
    dst, n = ytpost.FILES / f"{time.strftime('%Y%m%d-%H%M%S')}-{safe}", 0
    try:
        with open(dst, "wb") as f:
            async for chunk in request.stream():
                f.write(chunk)
                n += len(chunk)
    except Exception:
        dst.unlink(missing_ok=True)                     # the page was closed
        raise
    if not n or size and n != size:
        dst.unlink(missing_ok=True)
        raise HTTPException(400, "The file did not arrive completely. Choose it again.")
    return {"ok": True, "file": dst.name, "size": n, "kind": await asyncio.to_thread(ytpost.kind, dst)}


@app.post("/api/ytpost/{i}/{what}")
def ytpost_do(i: str, what: str):
    from . import ytpost
    do = {"cancel": ytpost.cancel, "retry": ytpost.retry, "remove": ytpost.remove}.get(what)
    if not do:
        raise HTTPException(404)
    _yt(do, i)
    return {"ok": True}


@app.get("/api/ranking")
def ranking_state():
    from . import countdown
    js = countdown.usable()
    return {"usable": len(js), "games": sorted({(j.get("game") or {}).get("name") for j in js if (j.get("game") or {}).get("name")}),
            "clips": [{"id": j["id"], "title": countdown.title_of(j), "score": j.get("score"), "length": round(j["window"]["end"] - j["window"]["start"], 1)} for j in js],
            "made": [{"id": j["id"], "state": j["state"], "status": j.get("status"), "headline": (j.get("ranking") or {}).get("headline")}
                     for j in jobs.all_jobs() if j.get("source") == "ranking"][:10]}


@app.post("/api/ranking/{what}")
def ranking_do(what: str, body: dict = Body(...)):
    from . import countdown
    try:
        if what == "find":
            return countdown.find(body.get("topic"), int(body.get("count") or 5), str(body.get("game") or ""))
        if what == "make":
            return {"ok": True, "id": countdown.make(body.get("items"), body.get("headline"), str(body.get("topic") or ""))}
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    raise HTTPException(404)


@app.get("/api/trends")
def trends_get():
    from . import trends
    return trends.overview()


@app.get("/api/trends/finding/{i}")
def trends_finding(i: int):
    from . import memory
    f = memory.finding(i)
    if not f:
        raise HTTPException(404, "Not found")
    return f


@app.get("/api/trends/match/{i}")
def trends_match(i: int):
    from . import memory, trends
    f = memory.finding(i)
    if not f or f["kind"] != "idea":
        raise HTTPException(404, "Not found")
    return {"clips": trends.match(f["body"])}


@app.get("/api/study")
def study_status(choices: bool = False):
    from . import study
    return study.choices() if choices else study.now


@app.get("/api/ytanalytics")
def ytanalytics_get(start: str = "", end: str = "", sync: bool = False):
    """Your channel's YouTube Analytics for a period (dates like 2026-12-01). Read only."""
    import datetime
    from . import ytanalytics as Y
    a, b = Y.default_range()
    try:
        a, b = (datetime.date.fromisoformat(x or y).isoformat() for x, y in ((start, a), (end, b)))
    except ValueError:
        raise HTTPException(400, "Use dates like 2026-12-01")
    if a > b:
        a, b = b, a
    return Y.report(a, b, force=sync)


@app.get("/api/ytanalytics/status")
def ytanalytics_status():
    from . import ytanalytics as Y
    return Y.status()


@app.post("/api/ytanalytics/{what}")
def ytanalytics_do(what: str):
    from . import ytanalytics as Y
    if what not in ("connect", "disconnect"):
        raise HTTPException(404)
    try:
        return Y.login() if what == "connect" else Y.disconnect()
    except Y.Problem as e:
        raise HTTPException(400, str(e))


@app.get("/api/trends/audit")
def trends_audit():
    from . import memory
    return {"audit": memory.history(300), "records": memory.records()}


@app.post("/api/trends/{what}")
def trends_do(what: str, request: Request, body: dict = Body(default={})):
    from . import memory, study, trends
    try:
        if what == "refresh":
            w = trends.why_busy()
            if w or trends.now_doing:
                raise HTTPException(409, f"Research waits: {w or 'it is already running'}")
            threading.Thread(target=trends.run, daemon=True, name="trends-refresh").start()
        elif what == "decide":
            if body.get("action") not in ("save", "unsave", "dismiss", "restore", "trust", "untrust"):
                raise HTTPException(400, "Unknown action")
            if body["action"] == "trust":
                if request.headers.get("sec-fetch-site") != "same-origin":        # browsers add this; other websites and scripts don't have it
                    raise HTTPException(403, "Trust only works with the Trust button on the Trends page")
                memory.approve(int(body["id"]), str(body.get("note") or ""))
            else:
                memory.decide(int(body["id"]), body["action"], str(body.get("note") or ""))
        elif what == "use":
            trends.use_clip(int(body["id"]), str(body["clip"]))
        elif what == "channel":
            trends.add_channel(str(body.get("url") or ""), str(body.get("name") or ""), str(body.get("note") or ""))
        elif what == "study":
            study.start(str(body.get("source") or ""), str(body.get("value") or ""), str(body.get("name") or ""), str(body.get("transcript") or ""))
        else:
            raise HTTPException(404)
    except trends.Busy as e:
        raise HTTPException(409, f"Research waits: {e}")
    except KeyError:
        raise HTTPException(404, "Not found")
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.get("/api/logs")
def logs_view(n: int = 200, q: str = "", level: str = ""):
    from . import jobqueue
    return {"lines": jobqueue.logs(n, q, level)}


@app.post("/api/clip/{jid}/retry_ai")
def retry_ai(jid: str):
    if (jobs.load(jid) or {}).get("source") == "upload":
        raise HTTPException(400, "This video is edited for the Upload page")
    if (jobs.load(jid) or {}).get("source") == "ranking":
        raise HTTPException(400, "This is a ranking video. Change its list on the Ranking page, and its title and text under Edit")
    ENGINE.retry_ai(jid)
    return {"ok": True}


@app.post("/api/clip/{jid}/export")
def export(jid: str):
    j = jobs.load(jid)
    p = cut.export(j, jobs.folder(jid))
    subprocess.Popen(["explorer", "/select,", str(p)])
    return {"ok": True, "path": str(p)}


@app.post("/api/clip/{jid}/delete")
def delete(jid: str):
    """Permanently delete one clip (central deletion service: reports real errors, never source footage)."""
    from . import deletion
    r = deletion.delete_clip(jid, "deleted by you")
    if not r["ok"]:
        raise HTTPException(409, r["error"])
    return {"ok": True, "title": r["title"], "note": r.get("note")}


@app.post("/api/clips/delete")
def delete_many(body: dict = Body(...)):
    """Permanently delete several clips. {ids: [...]} -> which were deleted, which not (and why)."""
    from . import deletion
    ids = [str(i) for i in body.get("ids") or []]
    if not ids:
        raise HTTPException(400, "No clips selected")
    r = deletion.delete_many(ids, "deleted by you (selection)")
    return {"ok": not r["failed"], "deleted": [{"id": x["id"], "title": x["title"]} for x in r["deleted"]],
            "failed": [{"id": x["id"], "title": x["title"], "error": x["error"]} for x in r["failed"]]}


@app.post("/api/clip/{jid}/restore")
def restore(jid: str):
    """Undo a rejection: the scheduled deletion is cancelled, the clip goes back to the gallery (no re-render)."""
    j = jobs.load(jid)
    if not j:
        raise HTTPException(404, "This clip was already deleted")
    if j.get("approved") is not False:
        raise HTTPException(400, "This clip is not rejected")
    jobs.update(jid, approved=None, rejected_at=None)
    _learn(jid, j, "restore")
    log.info("Clip %s restored by you (deletion cancelled)", jid)
    return {"ok": True}


@app.post("/api/clip-now")
def clip_now():
    if not ENGINE or not ENGINE.live:
        raise HTTPException(400, "Live watcher is not running")
    try:
        return {"ok": True, "id": ENGINE.clip_now()}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/mark/{which}")
def mark(which: str):
    try:
        return {"ok": True, "id": ENGINE.mark(which)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/offline")
def run_offline(body: dict = Body(...)):
    """Finished video: a link (YouTube, Kick, Twitch, ...) or a file path. Clips go to the normal gallery."""
    src = (body.get("source") or "").strip().strip('"')
    if not src:
        raise HTTPException(400, "Paste a video link or a file path")
    from .core import gen_stopped
    if gen_stopped():
        raise HTTPException(409, "Clip generation is stopped - press Resume clip generation first")
    if offline.busy():
        raise HTTPException(409, "Already working on a video - see the Queue page")
    if src.startswith("http") and ENGINE and ENGINE.live:
        try:
            if ENGINE.live_link(src):
                return {"ok": True, "live": True}
        except Exception as e:  # noqa: BLE001
            log.info("live check of pasted link failed: %s", e)
    if src.startswith("http"):
        try:
            import yt_dlp
            ok = [ie.IE_NAME for ie in yt_dlp.extractor.gen_extractors() if ie.suitable(src) and ie.IE_NAME != "generic"]
            if not ok and not src.lower().split("?")[0].endswith((".mp4", ".mkv", ".mov", ".webm", ".m3u8")):
                raise HTTPException(400, "This website is not supported. Download the video and use 'Upload the file'.")
        except HTTPException:
            raise
        except Exception:  # noqa: BLE001
            pass
    elif not Path(src).exists():
        raise HTTPException(400, f"File not found: {src}")
    from . import quality
    prefs = quality.finished_prefs()                     # Clip Generation Settings (saved on the Dashboard / Settings)
    mx = prefs["count"]
    lang = body.get("language") or None
    if lang not in (None, "auto", "hi", "en", "hinglish"):
        raise HTTPException(400, "Language must be auto, hi, en or hinglish")

    def go():
        try:
            offline.run(src, mx, language=lang, read_all=body.get("read_all"), prefs=prefs)
        except Exception as e:  # noqa: BLE001
            log.error("Finished video failed: %s", e)
            STATE.event(f"Finished video failed: {str(e)[:150]}", "ai_error")
            STATE.set_doing("Watching. Waiting for a moment...")
    threading.Thread(target=go, daemon=True, name="offline").start()
    return {"ok": True}


@app.post("/api/offline/upload")
async def upload_video(request: Request, name: str = "video.mp4"):
    """'Upload the file': the browser sends the video here (any size, saved in pieces), then it is clipped like a link."""
    import re as _re
    if offline.busy():
        raise HTTPException(409, "Already working on a video - see the Queue page")
    safe = _re.sub(r"[^\w.\- ]", "_", Path(name).name)[:120] or "video.mp4"
    if Path(safe).suffix.lower() not in (".mp4", ".mkv", ".mov", ".webm", ".flv", ".ts", ".m4v", ".avi"):
        raise HTTPException(400, "Use a video file (mp4, mkv, mov, webm, flv, ts, avi)")
    dst_dir = ROOT / "data" / "offline" / "uploads"
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{safe}"
    n = 0
    with open(dst, "wb") as f:
        async for chunk in request.stream():
            f.write(chunk)
            n += len(chunk)
    if n < 100_000:
        dst.unlink(missing_ok=True)
        raise HTTPException(400, "The file did not arrive (too small)")
    log.info("Uploaded video %s (%.2f GB)", dst.name, n / 1e9)
    return {"ok": True, "path": str(dst), "gb": round(n / 1e9, 2)}


@app.get("/api/prefs")
def prefs_get():
    """The two dashboard cards: saved values (the same ones the Settings page shows) + live filter numbers."""
    from . import quality
    return {"finished": quality.finished_prefs(), "live": quality.live_prefs(),
            "live_stats": quality.live_stats(jobs.all_jobs())}


@app.get("/api/process")
def process_view(id: str = ""):
    """The processing panel: one 'Clip It' clip (id=...) or the finished video being worked on."""
    from . import process
    v = process.job_view(id) if id else process.video_view()
    return {"view": v, "live": process.live_view(ENGINE)}


@app.post("/api/offline/cancel")
def offline_cancel():
    if not offline.cancel():
        raise HTTPException(400, "Nothing is being processed")
    return {"ok": True}


@app.post("/api/offline/resume")
def offline_resume():
    """Retry / resume the last finished video: download, transcript and AI parts already done are kept."""
    from . import process
    import json as _j
    a = dict(STATE.analysis or {})
    if not a.get("source"):
        try:
            a = _j.loads(process.LAST.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            raise HTTPException(400, "There is nothing to resume")
    if offline.busy():
        raise HTTPException(409, "Already working on a video")
    p = a.get("params") or {}
    src = a["source"]

    def go():
        try:
            from . import quality
            pr = p.get("prefs") or quality.finished_prefs()
            offline.run(src, pr.get("count"), language=p.get("language"), read_all=p.get("read_all"), prefs=pr)
        except Exception as e:  # noqa: BLE001
            log.error("Finished video failed: %s", e)
            STATE.set_doing("Watching. Waiting for a moment...")
    threading.Thread(target=go, daemon=True, name="offline").start()
    return {"ok": True}


@app.get("/api/offline/thumb")
def offline_thumb(f: str):
    p = ROOT / "data" / "offline" / Path(f).name
    if not p.name.endswith(".thumb.jpg") or not p.exists():
        raise HTTPException(404)
    return FileResponse(p)


@app.post("/api/clip/{jid}/cancel")
def clip_cancel(jid: str):
    j = jobs.load(jid)
    if not j:
        raise HTTPException(404)
    if j.get("state") in ("ready", "failed", "ai_failed", "cancelled", "skipped"):
        raise HTTPException(400, "This clip is already finished")
    if j.get("state") == "rendering":
        raise HTTPException(400, "Rendering has started - it finishes in a few seconds. Delete the clip afterwards if you do not want it.")
    jobs.update(jid, state="cancelled", status="Cancelled by you")
    STATE.prog(jid)
    return {"ok": True}


@app.get("/api/offline/status")
def offline_status():
    a = dict(STATE.analysis or {})
    a["busy"] = offline.busy()
    return a


@app.post("/api/open-folder")
def open_folder(body: dict = Body(default={})):
    from . import settings as S
    where = {"exports": S.export_dir(), "clips": ROOT / "data" / "clips", "raw": ROOT / "data" / "raw",
             "live": ROOT / "data" / "live", "offline": ROOT / "data" / "offline", "logs": ROOT / "data" / "logs",
             "app": ROOT}.get((body or {}).get("which", "exports"))
    if where is None:
        raise HTTPException(400, "Unknown folder")
    where.mkdir(parents=True, exist_ok=True)
    subprocess.Popen(["explorer", str(where)])
    return {"ok": True}


# ------------------------------------------------------------------ settings page
@app.get("/api/settings")
def settings_get():
    from . import settings as S
    return S.snapshot()


@app.post("/api/settings")
def settings_save(body: dict = Body(...)):
    from . import settings as S
    ch = body.get("changes") or {}
    if "storage.export_dir" in ch and ch["storage.export_dir"] != S.get("storage.export_dir") and body.get("confirm_storage") is not True:
        raise HTTPException(409, "CONFIRM:storage")            # changing a storage folder: "Are you sure?" first
    r = S.save(ch)
    if not r["ok"]:
        return JSONResponse(r, status_code=400)
    return r


@app.post("/api/settings/reset")
def settings_reset(body: dict = Body(default={})):
    from . import settings as S
    r = S.reset((body or {}).get("category"))
    if not r["ok"]:
        return JSONResponse(r, status_code=400)
    return r


@app.get("/api/settings/status/{which}")
def settings_status(which: str):
    from . import settings as S
    try:
        return S.status(which)
    except S.Invalid:
        raise HTTPException(404)


@app.get("/api/settings/storage")
def settings_storage():
    from . import settings as S
    return S.storage()


@app.get("/api/settings/about")
def settings_about():
    from . import settings as S
    return S.about()


@app.post("/api/settings/preview")
def settings_preview(body: dict = Body(default={})):
    from . import settings as S
    vals = {}
    for k, v in (body.get("values") or {}).items():          # only caption / video looks, all checked
        if k.split(".")[0] in ("captions", "render", "streamer") and k in S.BY_ID:
            try:
                vals[k] = S.validate(k, v)
            except S.Invalid:
                pass
    try:
        return Response(cut.preview(vals), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"Preview failed: {str(e)[:200]}")


SECRET_NAMES = {"GEMINI_API_KEY", "OBS_PASSWORD"}


@app.post("/api/settings/secret")
def settings_secret(body: dict = Body(...)):
    """Saves or removes a key. The value is never sent back or logged."""
    from .core import set_secret
    name, value = body.get("name"), body.get("value")
    if name not in SECRET_NAMES:
        raise HTTPException(400, "Unknown key")
    if body.get("confirm") is not True:                         # change / remove a key: "Are you sure?" on the page
        raise HTTPException(400, "Not confirmed")
    if value is not None:
        value = str(value).strip()
        if not value or len(value) > 300 or any(c.isspace() for c in value):
            raise HTTPException(400, "That key doesn't look right (no spaces, not empty)")
        if name == "GEMINI_API_KEY" and not value.startswith("AIza"):
            raise HTTPException(400, "Gemini keys start with AIza - copy it again from aistudio.google.com/apikey")
    set_secret(name, value)
    if name == "GEMINI_API_KEY":
        from . import understand
        understand._client, understand._models_cache = None, None
    log.info("Key %s %s from Settings", name, "saved" if value else "removed")
    return {"ok": True, "saved": bool(value)}


@app.post("/api/settings/action")
def settings_action(body: dict = Body(...)):
    from . import settings as S
    a = body.get("action")
    if a and a.startswith("chatgpt_"):
        from . import chatgpt as G
        try:
            if a == "chatgpt_connect":
                return G.sign_in()
            if a == "chatgpt_disconnect":
                if body.get("confirm") is not True:
                    raise HTTPException(400, "Not confirmed")
                return G.disconnect()
            if a == "chatgpt_test":
                r = G.test()
                return {"ok": r["ok"], "message": f"ChatGPT works - answered with {r['model']} on your plan"}
            if a == "chatgpt_welcome_seen":
                G.welcome_seen()
                return {"ok": True}
            if a == "chatgpt_models":
                return {"ok": True, "models": G.models(refresh=True)}
        except G.ChatGPTError as e:
            return JSONResponse({"ok": False, "kind": e.kind, "detail": str(e)}, status_code=409)
        raise HTTPException(400, "Unknown action")
    if a == "youtube_login":
        return S.youtube_login()
    if a == "youtube_logout":
        if body.get("confirm") is not True:
            raise HTTPException(400, "Not confirmed")
        return S.youtube_logout()
    if a == "clear_cache":
        if body.get("confirm") is not True:                     # the page asks "Are you sure?" first
            return S.clear_cache(dry_run=True)
        r = S.clear_cache(dry_run=False)
        return {"ok": True, "message": f"Cache cleared - {r['bytes'] / 1e6:.0f} MB freed ({r['count']} items)"}
    if a == "test_notification":
        STATE.event("This is a test notification from the clipper", "test")
        return {"ok": True, "message": "Sent"}
    if a == "restart":
        log.info("Restart requested from Settings")
        threading.Timer(0.8, lambda: os._exit(3)).start()       # start-clipper.bat starts it again
        return {"ok": True, "message": "Restarting - the page comes back in about 20 seconds"}
    raise HTTPException(400, "Unknown action")


_STAMP = re.compile(r'(<script src="|<link rel="stylesheet" href=")([\w.-]+\.(?:js|css))"')


def _page(name: str) -> HTMLResponse:
    """An HTML page whose script / style links carry the file's change time (?v=...): after an update the browser
    has to fetch the new files - an old cached script can never run with a new page."""
    web = ROOT / "web"
    html = (web / name).read_text(encoding="utf-8")

    def stamp(mm):
        f = web / mm.group(2)
        return f'{mm.group(1)}{mm.group(2)}?v={int(f.stat().st_mtime) if f.exists() else 0}"'
    return HTMLResponse(_STAMP.sub(stamp, html), headers={"Cache-Control": "no-cache"})


@app.get("/", include_in_schema=False)
def page_index():
    return _page("index.html")


@app.get("/{name}.html", include_in_schema=False)
def page_html(name: str):
    if name not in ("index", "queue", "settings", "analytics", "moments", "trends", "ranking", "downloads", "upload"):
        raise HTTPException(404, "Not found")
    return _page(name + ".html")


app.mount("/", StaticFiles(directory=str(ROOT / "web"), html=True), name="web")
