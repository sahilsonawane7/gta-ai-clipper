"""Finished videos from a LINK - without downloading the whole video.

Why the old way was slow: offline.download() asked yt-dlp for the full 1080p video (format bv*+ba, download=True)
before anything else, because every later step (loudness, WASTED scan, Whisper, cutting) read that one local file.
A 4-hour stream = ~7 GB before the first second of analysis.

New way (same Whisper, same Gemini key, same ffmpeg):
 1. metadata only (duration, resolution, fps, streams, size of the full video)
 2. AUDIO-ONLY stream (~1-3 % of the video) -> loudness + Whisper over the WHOLE video, in chunks, original times
 3. a tiny 144p picture-only stream -> frames every N seconds (WASTED screens, action / scene changes)
 4. candidates from what is said + loud + chat + pictures; the best ones are checked again up close by Gemini
 5. best moments chosen
 6. ONLY those parts are fetched in full quality (ffmpeg input seeking on the stream = HTTP byte ranges,
    stream copy, no re-encode), with extra seconds before / after, then checked against the audio so the
    times are exact
 7-8. the normal clip pipeline (titles, captions, crop, render) makes the clips

If a site does not allow seeking, it falls back step by step (yt-dlp section download, then the full video) and
says so in the panel.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import jobs, listen, moments
from . import moments as moment_rules             # run() has its own list called `moments`
from .core import CFG, OFFLINE, STATE, log, log_trigger
from .listen import FFMPEG, NO_WINDOW

WORK = OFFLINE / "work"
STAGES = ["Fetching metadata", "Analysing audio", "Scanning video frames", "Detecting highlights",
          "Selecting clip timestamps", "Fetching selected video sections", "Rendering clips", "Saving results"]
FULL_FORMAT = "bv*[height<=1080][vcodec^=avc1]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b"


def cfg() -> dict:
    return CFG.get("highlights", {})


def _p(**kw):
    from . import highlights
    highlights.progress(**kw)


# ------------------------------------------------------------------ download accounting (shown in the panel)
def _dl(part: str | None = None, done: int | None = None, total: int | None = None, finished: bool = False,
        what: str = "", eta=None):
    """parts = bytes of every finished download; now = the one running. total_bytes = everything so far."""
    a = STATE.analysis or {}
    d = a.get("dl") or {"parts": {}, "full_bytes": None, "now": None, "notes": []}
    if part:
        if finished:
            d["parts"][part] = int(done or 0)
            d["now"] = None
        else:
            d["now"] = {"part": part, "what": what, "done": int(done or 0), "total": int(total or 0) or None, "eta": eta}
    d["total_bytes"] = sum(d["parts"].values()) + ((d["now"] or {}).get("done") or 0)
    _p(dl=d)
    return d


def _note(text: str):
    d = (STATE.analysis or {}).get("dl") or {"parts": {}, "notes": []}
    if text not in d.setdefault("notes", []):
        d["notes"].append(text)
        log.info("Finished video: %s", text)
    _p(dl=d)


# ------------------------------------------------------------------ 1. metadata
def meta(url: str) -> dict:
    import yt_dlp
    from .offline import LinkError, _friendly
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True, "format": FULL_FORMAT}) as y:
        try:
            info = y.extract_info(url, download=False)
        except Exception as e:  # noqa: BLE001
            raise LinkError(_friendly(str(e))) from e
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        raise LinkError("This stream is still live (or has not started). Paste the link again after it ends - live clipping handles it meanwhile.")
    if info.get("availability") in ("needs_auth", "subscriber_only", "premium_only"):
        raise LinkError("This video needs a login or membership - download it yourself and use 'Upload the file'.")
    if not info.get("duration"):
        raise LinkError("Could not read how long this video is. Download it and use 'Upload the file'.")
    return info


def summary(info: dict) -> dict:
    fm = info.get("formats") or []
    sel = info.get("requested_formats") or [info]
    full = sum((f.get("filesize") or f.get("filesize_approx") or (f.get("tbr") or 0) * 125 * info["duration"]) for f in sel)
    v = next((f for f in sel if f.get("vcodec") not in (None, "none")), {})
    return {"duration": info["duration"], "width": v.get("width"), "height": v.get("height"), "fps": v.get("fps"),
            "vcodec": (v.get("vcodec") or "")[:12], "audio_streams": sum(1 for f in fm if f.get("vcodec") == "none"),
            "video_streams": sum(1 for f in fm if f.get("vcodec") not in (None, "none")),
            "full_bytes": int(full) if full else None, "site": info.get("extractor_key")}


# ------------------------------------------------------------------ 2/3. small streams for the analysis
def _ytdlp_get(url: str, fmt: str, out: Path, part: str, what: str) -> Path | None:
    """Download ONE small stream (audio only / tiny picture). Resumes a half-finished file."""
    import yt_dlp
    from . import highlights
    got = {"b": 0}

    def hook(d):
        if d.get("status") in ("downloading", "finished"):
            got["b"] = d.get("downloaded_bytes") or d.get("total_bytes") or got["b"]
            _dl(part, got["b"], d.get("total_bytes") or d.get("total_bytes_estimate"), what=what, eta=d.get("eta"))
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "format": fmt, "outtmpl": str(out) + ".%(ext)s",
            "progress_hooks": [hook], "retries": 10, "fragment_retries": 10, "continuedl": True, "noprogress": True}
    for old in out.parent.glob(out.name + ".*"):
        if ".part" not in old.name and not old.name.endswith((".ytdl", ".json")) and old.stat().st_size > 1000:
            _dl(part, old.stat().st_size, finished=True)
            return old                                  # already there (resume)
    with yt_dlp.YoutubeDL(opts) as y:
        try:
            info = y.extract_info(url, download=True)
        except highlights.Cancelled:
            raise
        except Exception as e:  # noqa: BLE001
            if "Cancelled by you" in str(e):
                raise highlights.Cancelled("Cancelled by you") from e
            log.warning("Could not get the %s stream: %s", what, str(e)[:200])
            return None
    f = next((p for p in out.parent.glob(out.name + ".*") if not p.name.endswith((".part", ".ytdl"))), None)
    if f:
        _dl(part, f.stat().st_size, finished=True)
        fid = info.get("format_id")
        log.info("Got the %s stream (format %s): %.1f MB", what, fid, f.stat().st_size / 1e6)
    return f


def scan_frames(path: Path, duration: float, interval: float) -> tuple[list[float], list[tuple[float, float]]]:
    """One frame every `interval` s of the tiny picture stream, streamed (never all in RAM).
    Returns (grey WASTED/BUSTED screens, action peaks (time, how much the picture changes))."""
    W, H = 96, 54
    n_bytes = W * H * 3
    proc = subprocess.Popen([FFMPEG, "-v", "error", "-i", str(path), "-an", "-vf", f"fps=1/{interval},scale={W}:{H}",
                             "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    greys, motion, prev, k, last_grey = [], [], None, 0, -999.0
    try:
        while True:
            buf = proc.stdout.read(n_bytes)
            if len(buf) < n_bytes:
                break
            t = k * interval
            k += 1
            f = np.frombuffer(buf, dtype=np.uint8).reshape(H, W, 3).astype(np.float32)
            mx, mn = f.max(axis=2), f.min(axis=2)
            sat = float(((mx - mn) / np.maximum(mx, 1)).mean())
            bright = float(f.mean())
            if sat < 0.06 and bright > 25 and t - last_grey > 30:
                greys.append(t)
                last_grey = t
            if prev is not None:
                motion.append((t, float(np.abs(f - prev).mean())))
            prev = f
            if k % 150 == 0:
                _p(stage=3, stage_pct=round(min(1.0, t / duration), 3),
                   step=f"Scanning video frames: {t/60:.0f} of {duration/60:.0f} min (1 frame every {interval:g} s)")
    finally:
        proc.stdout.close()
        proc.wait(timeout=60)
    # action peaks: the picture changes much more than usual (explosions, crashes, chases)
    peaks = []
    if len(motion) > 30:
        vals = np.array([m for _, m in motion])
        line = float(np.percentile(vals, 97))
        last = -999.0
        for t, m in motion:
            if m >= line and t - last > 45:
                peaks.append((t, m))
                last = t
    return greys, peaks


# ------------------------------------------------------------------ 4. a closer look at the best candidates
CHECK_SCHEMA = {"type": "object", "properties": {
    "score": {"type": "integer", "description": "1-10: would a stranger watch this as a Short?"},
    "start": {"type": "number", "description": "seconds inside THIS piece where the clip should start"},
    "end": {"type": "number", "description": "seconds inside THIS piece where the clip should end"},
    "kind": {"type": "string"}, "why": {"type": "string"}},
    "required": ["score", "start", "end", "kind", "why"]}
CHECK_SCHEMA["properties"].update(moments.SCHEMA_PROPS)           # Moment Detection: same request, no extra call
CHECK_SCHEMA["required"] += moments.REQUIRED


def _mp3(src: Path, a: float, d: float) -> bytes:
    r = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{a:.2f}", "-t", f"{d:.2f}", "-i", str(src), "-map", "0:a:0",
                        "-ac", "1", "-ar", "24000", "-b:a", "48k", "-f", "mp3", "-"], capture_output=True,
                       creationflags=NO_WINDOW, timeout=120)
    return r.stdout


def close_look(c: dict, audio: Path, lowres: Path | None, words: list, total: float, title: str,
               lengths: tuple[float, float] = (18, 75)) -> dict | None:
    """Gemini hears ~70 s around the candidate and sees pictures from it (from the small streams, no extra download)."""
    from . import highlights, understand, vision
    a = max(0.0, c["start"] - 12)
    b = min(total, c["end"] + 12)
    mp3 = _mp3(audio, a, b - a)
    pics = vision.jpeg_frames(lowres, a, b - a, n=5, width=256) if lowres else []
    text = highlights.lines(words, a, b).replace("\n", " | ")
    lines = "\n".join(f"[{float(m.group(1)) - a:.1f}]{m.group(2)}" for m in re.finditer(r"\[([\d.]+)\]([^|]*)", text))
    prompt = f"""This is a {b - a:.0f} second piece of a long video by {CFG['streamer']['handle']} ({title}).
You hear its sound and see {len(pics)} pictures spread over it. Speech-to-text (times = seconds inside this piece,
Hindi / English / Hinglish, may contain mistakes):
{lines or '(nobody speaks)'}

Why it was picked: {c.get('why') or c.get('reason') or 'loud / action'}.
Judge strictly as a YouTube Short ({lengths[0]:.0f}-{lengths[1]:.0f} s): is something funny, shocking, hype, a fail or a great story happening?
Give the best start / end INSIDE this piece: start before the setup, end after the payoff / reaction,
never in the middle of a sentence. Normal gameplay, menus, loading, silence = score 1-4.
7 = good, 8 = very good, 9 = standout (works alone, people would share it), 10 = exceptional. 9-10 are rare.
{moments.prompt_part()}"""
    try:
        d = understand.ask_json(prompt, CHECK_SCHEMA, temperature=0.2, audio_mp3=mp3, images=pics)
    except Exception as e:  # noqa: BLE001
        log.warning("Close look at %.0f s failed: %s", c["start"], str(e)[:120])
        return None
    s, e = a + float(d.get("start") or 0), a + float(d.get("end") or 0)
    if not (a <= s < e <= b + 1):
        s, e = c["start"], c["end"]
    lo, hi = lengths
    near = [w for w in words if a - 6 <= float(w.get("s", -1)) <= b + 6]
    s, e = moments.bounds(s, e, near, total, hi)          # setup + reaction in, never cut a sentence
    if e - s < lo:
        need = lo - (e - s)
        s, e = max(0.0, s - min(need * 0.6, 8)), min(total, e + need * 0.4)
    if e - s > hi:
        e = s + hi
    mom = moments.from_answer(d, c.get("triggers"), s, e)
    sc = mom["overall"] if mom["overall"] is not None else float(d.get("score") or 0)
    return dict(c, score=sc, start=round(s, 2), end=round(e, 2), moment=mom,
                kind=mom.get("category") or d.get("kind") or c.get("kind", ""), why=str(mom.get("why") or d.get("why") or "")[:160])


# ------------------------------------------------------------------ 6. fetch only the chosen parts
def _fmt_inputs(info: dict) -> list[dict]:
    fs = info.get("requested_formats") or [info]
    return [{"url": f["url"], "headers": f.get("http_headers") or info.get("http_headers") or {},
             "video": f.get("vcodec") not in (None, "none"), "audio": f.get("acodec") not in (None, "none"),
             "hls": "m3u8" in (f.get("protocol") or "")} for f in fs]


def _ff_in(inp: dict, a: float) -> list[str]:
    args = []
    if inp["headers"]:
        args += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in inp["headers"].items())]
    if not inp["hls"]:
        args += ["-reconnect", "1", "-reconnect_on_network_error", "1", "-reconnect_delay_max", "5"]
    return args + ["-ss", f"{a:.3f}", "-i", inp["url"]]


def fetch_section(info: dict, a: float, b: float, dst: Path, label: str) -> Path:
    """ffmpeg seeks inside the online stream (HTTP byte ranges / only the needed HLS pieces) and copies
    a..b without re-encoding. Falls back to yt-dlp's section download."""
    from . import highlights
    ins = _fmt_inputs(info)
    tmp = dst.with_suffix(".part.mkv")
    prog = dst.with_suffix(".progress.txt")
    cmd = [FFMPEG, "-y", "-v", "error", "-nostdin"]
    for inp in ins:
        cmd += _ff_in(inp, a)
    vi = next((k for k, i in enumerate(ins) if i["video"]), 0)
    ai = next((k for k, i in enumerate(ins) if i["audio"]), vi)
    cmd += ["-t", f"{b - a:.3f}", "-map", f"{vi}:v:0", "-map", f"{ai}:a:0", "-c", "copy",
            "-progress", str(prog), "-stats_period", "0.5", str(tmp)]
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    err = []
    threading.Thread(target=lambda: err.extend(p.stderr.read().decode("utf-8", "replace").splitlines()[-5:]), daemon=True).start()
    while p.poll() is None:
        try:
            txt = prog.read_text(encoding="utf-8", errors="replace")
            us = re.findall(r"out_time_us=(\d+)", txt)
            done = int(us[-1]) / 1e6 if us else 0
        except OSError:
            done = 0
        size = tmp.stat().st_size if tmp.exists() else 0
        _dl("sections_now", size, None, what=f"{label} ({min(done, b - a):.0f} of {b - a:.0f} s)")
        _p(step=f"Fetching {label}: {min(done, b - a):.0f} of {b - a:.0f} s ({size/1e6:.1f} MB)")
        if (STATE.analysis or {}).get("cancel"):
            p.kill()
            raise highlights.Cancelled("Cancelled by you")
        time.sleep(0.5)
    prog.unlink(missing_ok=True)
    if p.returncode == 0 and tmp.exists() and tmp.stat().st_size > 50_000:
        tmp.replace(dst)
        return dst
    tmp.unlink(missing_ok=True)
    log.warning("Direct seeking failed for %s (%s) - trying yt-dlp section download", label, " ".join(err)[-200:])
    _note("This site did not allow direct seeking for one part - used yt-dlp's section download instead.")
    import yt_dlp
    from yt_dlp.utils import download_range_func
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "format": FULL_FORMAT,
            "outtmpl": str(dst.with_suffix("")) + ".%(ext)s", "download_ranges": download_range_func(None, [(a, b)]),
            "force_keyframes_at_cuts": False, "merge_output_format": "mkv", "retries": 5}
    with yt_dlp.YoutubeDL(opts) as y:
        y.download([info.get("webpage_url") or info["original_url"]])
    got = next((f for f in dst.parent.glob(dst.stem + ".*") if f.suffix in (".mkv", ".mp4", ".webm")), None)
    if not got:
        raise RuntimeError("Could not fetch this part of the video")
    if got != dst:
        got.replace(dst)
    return dst


def align(section: Path, audio: Path, guess: float) -> tuple[float, float]:
    """Exact original time of the section's second 0, by matching its sound against the analysis audio.
    (Stream copy starts on the key frame before the asked time, so the real start is measured, not assumed.)
    Returns (t0, match quality 0..1)."""
    sr = 8000
    best = (guess, 0.0)
    for at in (8.0, 24.0, 40.0):
        x = listen.load_audio(section, at, 10, 0, sr)
        if x.size < sr * 5 or float(np.std(x)) < 1e-4:
            continue
        lo = max(0.0, guess + at - 20)
        y = listen.load_audio(audio, lo, 50, 0, sr)
        if y.size <= x.size:
            continue
        x = (x - x.mean()) / (np.std(x) + 1e-9)
        n = 1 << int(np.ceil(np.log2(y.size + x.size)))
        c = np.fft.irfft(np.fft.rfft(y, n) * np.conj(np.fft.rfft(x, n)), n)[: y.size - x.size + 1]
        csum = np.concatenate([[0.0], np.cumsum(y.astype(np.float64) ** 2)])
        local = np.sqrt(np.maximum(csum[x.size:] - csum[:-x.size], 1e-12))[: c.size]
        score = c / (local * np.sqrt(x.size))
        k = int(np.argmax(score))
        q = float(score[k])
        if q > best[1]:
            best = (lo + k / sr - at, q)
        if q > 0.6:
            break
    return round(best[0], 3), round(best[1], 3)


def get_section(info: dict, audio: Path, a: float, b: float, folder: Path, label: str) -> dict:
    """Fetch a..b, measure its exact start, check that it really holds a..b. Cached for resume."""
    dst = folder / f"sec-{int(a * 10)}-{int(b * 10)}.mkv"
    meta_f = dst.with_suffix(".json")
    if dst.exists() and meta_f.exists():
        m = json.loads(meta_f.read_text(encoding="utf-8"))
        _dl(f"sec:{dst.name}", dst.stat().st_size, finished=True)
        return m
    for attempt in range(2):
        fetch_section(info, a, b, dst, label)
        pr = listen.probe(dst)
        t0, q = align(dst, audio, a)
        if q < 0.35:
            t0 = a
            _note("One part could not be matched by sound (very quiet) - its start time is taken from the request.")
        ok = t0 <= a + 1.0 and t0 + pr["duration"] >= b - 1.0
        if ok:
            break
        log.warning("Section %s does not cover %.1f-%.1f (got %.1f-%.1f) - fetching again", label, a, b, t0, t0 + pr["duration"])
        dst.unlink(missing_ok=True)
        a = max(0.0, a - 5)
        b = b + 5
    else:
        raise RuntimeError(f"The fetched part does not contain {a:.0f}-{b:.0f} s")
    m = {"file": str(dst), "t0": t0, "match": q, "duration": pr["duration"], "asked": [a, b], "bytes": dst.stat().st_size}
    meta_f.write_text(json.dumps(m), encoding="utf-8")
    _dl(f"sec:{dst.name}", dst.stat().st_size, finished=True)
    log.info("Section %s: %.1f MB, starts at %.2f s (asked %.2f, sound match %.2f)", label, dst.stat().st_size / 1e6, t0, a, q)
    return m


# ------------------------------------------------------------------ the whole run
def run(url: str, max_clips: int | None, skip_times, source_kind: str, language: str | None, read_all,
        prefs: dict | None = None) -> list[str]:
    from . import highlights, offline
    from . import game as _game
    c = cfg()
    _p(stages=STAGES, stage=1, stage_pct=0.0, step="Fetching metadata (no download)")
    info = meta(url)
    sm = summary(info)
    vid = re.sub(r"[^\w-]", "_", str(info.get("id") or "video"))[:60]
    folder = WORK / f"{info.get('extractor_key', 'site').lower()}-{vid}"
    folder.mkdir(parents=True, exist_ok=True)
    total = float(info["duration"])
    title = info.get("title") or vid
    d = _dl()
    d["full_bytes"] = sm["full_bytes"]
    _p(title=title, thumb=info.get("thumbnail"), meta=sm, dl=d, duration=total,
       step=f"{total/3600:.1f} h · {sm['height']}p{(' ' + str(round(sm['fps'])) + ' fps') if sm['fps'] else ''} · "
            f"{sm['video_streams']} video / {sm['audio_streams']} audio streams · full video ~{(sm['full_bytes'] or 0)/1e9:.2f} GB (not downloaded)")
    from . import quality
    pr = prefs or quality.legacy_prefs(max_clips)
    auto = max_clips is None
    # how many candidates get Gemini's close look (hears + sees): more for a longer video / a bigger number
    n_look = min(30, max(8, round(total / 480))) if auto else min(40, max(6, max_clips * 2))
    limit = 50 if auto else max_clips                     # Auto: every moment that passes the quality bar
    min_sc = float(pr.get("min_score", 6))
    _p(requested=("auto" if auto else max_clips), min_score=min_sc)

    # 2. audio only
    _p(stage=2, stage_pct=0.0, step="Analysing audio: getting the audio-only stream")
    audio = _ytdlp_get(url, "ba[abr<=72]/wa/ba/w", folder / "audio", "audio", "audio-only stream")
    if not audio:
        _note("This site has no separate audio stream - the smallest video stream was used for the sound.")
        audio = _ytdlp_get(url, "w", folder / "audio", "audio", "smallest stream (for its sound)")
    if not audio:
        raise offline.LinkError("Could not get the sound of this video. Download it and use 'Upload the file'.")
    ainfo = listen.probe(audio)
    ainfo["duration"] = ainfo["duration"] or total
    _p(stage=2, stage_pct=0.2, step="Analysing audio: loudness over the whole video")
    levels = offline.mic_seconds(audio, ainfo, stage=2, base=0.2, span=0.15)
    moments = []
    words = []
    want_ai = read_all if read_all is not None else highlights.cfg().get("read_whole_video", True)
    from .core import secret
    if want_ai and secret("GEMINI_API_KEY"):
        words = highlights.transcript(audio, ainfo, language, 0, stage=2, base=0.35, span=0.65)
    else:
        _p(skipped=[4] if not want_ai else [])

    # 3. tiny picture stream -> frames
    greys, peaks, lowres = [], [], None
    if c.get("scan_frames", True):
        _p(stage=3, stage_pct=0.0, step="Scanning video frames: getting the tiny 144p picture stream")
        lowres = _ytdlp_get(url, "wv*[height>=144][height<=240]/wv*/worst", folder / "frames", "frames", "144p picture-only stream")
        if lowres:
            greys, peaks = scan_frames(lowres, total, float(c.get("frame_interval_seconds", 2)))
            if not CFG["game_trigger"].get("wasted_screen", True):
                greys = []
        else:
            _note("No small picture stream on this site - frame scan skipped (sound + speech still cover the whole video).")
    else:
        _p(skipped=sorted(set((STATE.analysis or {}).get("skipped") or []) | {3}))
    if not lowres:
        _p(skipped=sorted(set((STATE.analysis or {}).get("skipped") or []) | {3}))
    from . import vision
    g = _game.detect_file(title, lambda: [f for k in (0.25, 0.5, 0.75) for f in vision.jpeg_frames(lowres, total * k, 2, n=1)] if lowres else [])

    # 4. candidates over the WHOLE video, then a closer look at the best ones
    _p(stage=4, stage_pct=0.0, step="Detecting highlights: chat replay")
    chat = offline.chat_replay(info.get("webpage_url") or url)
    moments = offline.find_moments(levels, chat, greys)
    for t, m in peaks:
        moments.append({"t": t, "strength": 9, "triggers": [{"type": "game_action", "t": t, "numbers": {"picture_change": round(m, 1)}}]})
    talk = []
    if words:
        loud = [m["t"] for m in sorted(moments, key=lambda m: -m["strength"])[:60]]
        talk = highlights.find(audio, ainfo, words, title, loud, limit, stage=4, base=0.05, span=0.55, prefs=pr)
    cands = []
    for h in talk:
        cands.append({"start": h["start"], "end": h["end"], "strength": 10 + h["score"], "why": h["why"], "kind": h["kind"],
                      "triggers": [{"type": "ai_highlight", "t": (h["start"] + h["end"]) / 2,
                                    "numbers": {"score": h["score"], "what": h["kind"], "why": h["why"][:80]}}]})
    before, after = CFG["moment"]["before_seconds"], CFG["moment"]["after_seconds"]
    for m in sorted(moments, key=lambda m: -m["strength"]):
        if any(cc["start"] - 10 <= m["t"] <= cc["end"] + 10 for cc in cands):
            for cc in cands:
                if cc["start"] - 10 <= m["t"] <= cc["end"] + 10:
                    cc["strength"] += 3
                    cc["triggers"] += m["triggers"]
            continue
        cands.append({"start": max(0.0, m["t"] - before), "end": min(total, m["t"] + after), "strength": m["strength"],
                      "why": ", ".join(sorted({tr["type"].replace("_", " ") for tr in m["triggers"]})), "kind": "",
                      "triggers": m["triggers"]})
    skip = list(skip_times or []) + ([j.get("at", -1e9) for j in jobs.all_jobs()          # moments already made from this video
                                      if j.get("source_ref") == (info.get("webpage_url") or url)
                                      and j.get("state") not in ("cancelled", "skipped")] if pr.get("avoid_duplicates", True) else [])
    win = CFG["moment"]["merge_seconds"] + 20
    cands = [cc for cc in cands if all(abs((cc["start"] + cc["end"]) / 2 - s) > win for s in skip)]
    cands.sort(key=lambda cc: -cc["strength"])
    n_check = min(len(cands), n_look)
    memo_f = folder / "close_look.json"
    try:
        memo = json.loads(memo_f.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        memo = {}
    checked, weak = [], []
    if c.get("close_look", True) and secret("GEMINI_API_KEY") and n_check:
        todo = cands[:n_check]
        done_n = [0]

        def look(cc):
            k = f"{cc['start']:.1f}-{cc['end']:.1f}"
            if k in memo and (memo[k].get("moment") or {}).get("factors"):   # saved before Moment Detection: look again
                r = dict(memo[k])
                r["moment"] = dict(r["moment"], overall=moment_rules.overall(r["moment"]["factors"]))   # today's scale
                r["score"] = r["moment"]["overall"]
            else:
                r = close_look(cc, audio, lowres, words, total, title, (pr["min_seconds"], pr["max_seconds"]))
                if r:
                    memo[k] = r
            done_n[0] += 1
            _p(stage=4, stage_pct=round(0.6 + 0.4 * done_n[0] / len(todo), 3),
               step=f"Detecting highlights: close look at the best candidates ({done_n[0]} of {len(todo)})")
            return r
        with ThreadPoolExecutor(moment_rules.cfg()["max_tasks"]) as ex:
            checked = [r for r in ex.map(look, todo) if r]
        memo_f.write_text(json.dumps(memo, ensure_ascii=False), encoding="utf-8")
        fstrict = bool(CFG.get("finished", {}).get("strict", False))
        keep = []
        for r in checked:                                  # category on, minimum score, Strict (Moment Detection)
            mm = dict(r.get("moment") or {}, overall=r["score"])
            okm, whym = moment_rules.check(mm, min_sc, fstrict)
            if okm:
                keep.append(r)
            elif pr.get("make_weak") and moment_rules.check(mm, 0, False)[0]:
                weak.append(r)                             # used only when there are too few good ones; YOU decide
            else:
                log.info("Candidate %.0f-%.0f s rejected: %s", r["start"], r["end"], whym)
        _p(best_score=max((r["score"] for r in checked if r.get("score") is not None), default=None))
        checked = keep
        checked.sort(key=lambda r: (-r["score"], -r["strength"]))
    else:
        checked = [dict(cc, score=None) for cc in cands[:n_check]]

    # 5. choose
    _p(stage=5, stage_pct=0.0, step=f"Selecting clip timestamps ({len(cands)} candidates, {len(checked)} passed the close look)")
    pick = []
    for r in checked:
        ov = 5 if pr.get("avoid_duplicates", True) else 0.85 * (r["end"] - r["start"])
        if all(min(r["end"], k["end"]) - max(r["start"], k["start"]) < ov for k in pick) and not (
                pr.get("avoid_duplicates", True) and r.get("moment") and moment_rules.duplicate_of(
                    dict(r["moment"], title=None), (r["start"] + r["end"]) / 2,
                    [(str(i), k["moment"], (k["start"] + k["end"]) / 2) for i, k in enumerate(pick) if k.get("moment")], near=180)):
            pick.append(r)
        if len(pick) >= limit:
            break
    strong = len(pick)
    weak.sort(key=lambda r: (-r["score"], -r["strength"]))
    for r in weak:                                         # fill up to your number with the next best (Auto: 3, only when nothing is good)
        if len(pick) >= ((0 if strong else 3) if auto else limit):
            break
        if all(min(r["end"], k["end"]) - max(r["start"], k["start"]) < 5 for k in pick):
            pick.append(r)
    good = len(checked)
    if len(pick) > strong:
        note = (f"{strong} moment{'s' if strong != 1 else ''} reached your minimum of {min_sc:g}/10, so the next best "
                f"{len(pick) - strong} {'are' if len(pick) - strong != 1 else 'is'} made too. Reject what you don't want.")
    elif auto:
        note = f"Auto: the AI found {len(pick)} moment{'s' if len(pick) != 1 else ''} at {min_sc:g}/10 or better."
    elif len(pick) < max_clips:
        note = (f"You asked for {max_clips} clips. Only {len(pick)} moment{'s' if len(pick) != 1 else ''} reached "
                f"{min_sc:g}/10, so {len(pick)} {'are' if len(pick) != 1 else 'is'} made - no weak filler clips.")
    else:
        note = f"You asked for {max_clips} clips: the best {len(pick)} of {good} good moments are made."
    _p(result_note=note)
    log.info("Clip quantity: %s", note)
    pick.sort(key=lambda r: r["start"])
    _p(found=len(pick), stage=5, stage_pct=1.0,
       picks=[{"start": r["start"], "end": r["end"], "score": r.get("score"), "why": r.get("why", "")[:90]} for r in pick],
       step=f"Selected {len(pick)} clips: " + ", ".join(f"{int(r['start']//3600)}:{int(r['start']%3600//60):02d}:{int(r['start']%60):02d}" for r in pick))

    # 6. fetch only those parts, full quality, with extra seconds around them
    handle = float(c.get("handle_seconds", 15))
    full = None
    if pick:
        import yt_dlp
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True, "format": FULL_FORMAT}) as y:
            full = y.extract_info(info.get("webpage_url") or url, download=False)     # fresh links (they expire)
    secs, n_ok = [], [0]
    _p(stage=6, stage_pct=0.0, step=f"Fetching {len(pick)} selected parts in full quality (3 at a time)")

    def one(i_r):
        i, r = i_r
        a, b = max(0.0, r["start"] - handle), min(total, r["end"] + handle)
        try:
            m = get_section(full, audio, a, b, folder, f"part {i + 1} of {len(pick)}")
        except highlights.Cancelled:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("Part %d (%.0f-%.0f s) could not be fetched: %s", i + 1, a, b, str(e)[:200])
            _note(f"Part {i + 1} could not be fetched ({str(e)[:80]}) - skipped.")
            return None
        n_ok[0] += 1
        _p(stage=6, stage_pct=round(n_ok[0] / len(pick), 3))
        return (r, m)
    with ThreadPoolExecutor(3) as ex:
        secs = [x for x in ex.map(one, list(enumerate(pick))) if x]
    if pick and not secs:
        raise RuntimeError("None of the chosen parts could be fetched from the site")
    d = _dl()
    d["now"] = None
    _p(stage=6, stage_pct=1.0, dl=d)

    # 7. normal clip pipeline on each part (window = local times inside the part)
    ids = []
    page = info.get("webpage_url") or url
    for r, m in secs:
        t0 = m["t0"]
        s_loc, e_loc = max(0.0, r["start"] - t0), min(m["duration"], r["end"] - t0)
        mid = (r["start"] + r["end"]) / 2
        for tr in r["triggers"]:
            log_trigger("offline_" + tr["type"], at=f"{int(tr['t']//60)}:{int(tr['t']%60):02d}", **tr.get("numbers", {}))
        trigs = [{"type": tr["type"], "ts": round(tr["t"] - t0, 2), "numbers": tr.get("numbers", {})} for tr in r["triggers"]]
        pinfo = listen.probe(m["file"])
        job = jobs.create(source_kind, round(mid - t0, 2), trigs, raw=m["file"], info=pinfo, state="listening",
                          window={"start": round(s_loc, 2), "end": round(e_loc, 2)},
                          score_bonus=min(2.0, 0.5 * (len(trigs) - 1)) + (1.0 if (r.get("score") or 0) >= 8 else 0),
                          stream_url=f"{page}{'&' if '?' in page else '?'}t={int(r['start'])}" if "youtu" in page else page,
                          shout_times=[], at=round(mid, 1), source_ref=page, source_name=title, game=g, lang=language,
                          ai_window=[round(s_loc, 2), round(e_loc, 2)], section={"t0": t0, "file": m["file"]},
                          **({"gen_prefs": {k: pr[k] for k in ("min_score", "min_seconds", "max_seconds", "make_weak") if k in pr}} if pr.get("gate", True) else {}),
                          status=f"From the video at {int(mid//3600)}:{int(mid%3600//60):02d}:{int(mid%60):02d}. Listening...")
        ids.append(job["id"])
        _p(ids=list(ids))
    # temporary analysis streams are no longer needed (transcript + AI answers stay, so a re-run is quick)
    if c.get("delete_analysis_streams", True):
        for f in (audio, lowres):
            try:
                if f and f.exists():
                    f.unlink()
            except OSError:
                pass
    d = (STATE.analysis or {}).get("dl") or {}
    tb = d.get("total_bytes") or 0
    fb = d.get("full_bytes") or 0
    log.info("Finished video %s: downloaded %.1f MB instead of %.2f GB (%.1f %%)", title, tb / 1e6, fb / 1e9, 100 * tb / fb if fb else 0)
    _p(stage=7, stage_pct=0.0, step="Rendering clips")
    return ids
