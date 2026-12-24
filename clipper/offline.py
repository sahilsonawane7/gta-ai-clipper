"""Run the clipper on an old stream recording (file) or a stream link (YouTube VOD etc.).
Uses the same shout + chat rules over the whole video, then the same pipeline."""
from __future__ import annotations

import re
import collections
import math
import statistics
import threading
import time
from pathlib import Path

import numpy as np

from . import jobs, listen
from .core import CFG, OFFLINE, STATE, log, log_trigger

_running = threading.Lock()


class LinkError(Exception):
    """A link that cannot be opened - the message says why, in plain words."""


def _friendly(msg: str) -> str:
    m = msg.lower()
    if "private" in m:
        return "This video is private. Make it unlisted for a moment, or download it and use 'Upload the file'."
    if "members" in m or "join this channel" in m:
        return "This video is for channel members only - use 'Upload the file' instead."
    if "sign in" in m or "login" in m or re.search(r"\bage\b", m) or "cookies" in m:
        return "This site wants a login to give the video. Download it yourself and use 'Upload the file'."
    if "unsupported url" in m or "no suitable" in m:
        return "This website is not supported. Download the video and use 'Upload the file'."
    if "404" in m or "not found" in m or "does not exist" in m or "unavailable" in m:
        return "The video was not found (deleted, wrong link, or not processed yet - right after a stream YouTube needs a few minutes)."
    if "is live" in m or "live event" in m or "premieres" in m:
        return "This stream is still live or not finished processing. Try again a few minutes after it ends."
    if "timed out" in m or "connection" in m or "network" in m:
        return "No connection to the website. Check the internet and try again."
    return "Could not get the video: " + msg[:200]


def download(url: str) -> tuple[Path, dict]:
    import yt_dlp
    STATE.set_doing("Downloading the video (this can take a while)...")

    def hook(d):
        if d.get("status") == "downloading":
            tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            got = d.get("downloaded_bytes") or 0
            from . import highlights
            highlights.progress(stage=2, stage_pct=round(got / tot, 3) if tot else 0.0, eta=d.get("eta"),
                                size_gb=round(tot / 1e9, 2) if tot else None,
                                step=f"Downloading the video: {got/1e9:.2f} of {tot/1e9:.2f} GB" if tot else "Downloading the video")
    opts = {"quiet": True, "no_warnings": True, "outtmpl": str(OFFLINE / "%(id)s.%(ext)s"),
            "format": "bv*[height<=1080]+ba/b[height<=1080]/b", "merge_output_format": "mkv",
            "noplaylist": True, "progress_hooks": [hook], "retries": 5, "fragment_retries": 10}
    with yt_dlp.YoutubeDL(opts) as y:
        try:
            info = y.extract_info(url, download=True)
        except yt_dlp.utils.DownloadError as e:
            if "Cancelled by you" in str(e):
                from . import highlights as _h
                raise _h.Cancelled("Cancelled by you") from e
            raise LinkError(_friendly(str(e))) from e
        except Exception as e:  # noqa: BLE001
            if "Cancelled by you" in str(e):
                from . import highlights as _h
                raise _h.Cancelled("Cancelled by you") from e
            raise LinkError(_friendly(str(e))) from e
        if info.get("is_live"):
            raise LinkError("This stream is still live. Paste the link again after it ends (or let live clipping do it).")
        path = Path(y.prepare_filename(info)).with_suffix(".mkv")
        if not path.exists():
            path = next(OFFLINE.glob(f"{info['id']}.*"))
    return path, info


def chat_replay(url: str) -> list[tuple[float, str, str]]:
    out = []
    try:
        from chat_downloader import ChatDownloader
        for m in ChatDownloader().get_chat(url, message_types=["text_message"]):
            t = m.get("time_in_seconds")
            if t is not None and t >= 0:
                out.append((float(t), (m.get("author") or {}).get("id", "?"), m.get("message") or ""))
    except Exception as e:  # noqa: BLE001
        log.info("No chat replay for this video (%s)", str(e)[:120])
    return out


def mic_seconds(path: Path, info: dict, stage: int = 2, base: float = 0.0, span: float = 0.25) -> list[float]:
    """Per-second level like the live meter: voice = 60th percentile of 50 ms peaks,
    game (no mic) = average loudness (RMS) of each second."""
    rms_mode = not CFG["streamer"]["has_mic"]
    track = listen.voice_track(info)
    sr = 8000
    dur = info["duration"]
    levels = []
    step = 600.0  # read 10 minutes at a time
    t = 0.0
    while t < dur:
        a = listen.load_audio(path, t, min(step, dur - t), track, sr)
        hop = sr // 20
        n = len(a) // hop
        if n == 0:
            break
        if rms_mode:
            secs = len(a) // sr
            for s in range(secs):
                x = a[s * sr:(s + 1) * sr]
                levels.append(float(20 * np.log10(np.sqrt(np.mean(x ** 2)) + 1e-6)))
            from . import highlights as _h
            _h.progress(stage=stage, stage_pct=round(base + span * min(1.0, (t + step) / dur), 3),
                        step=f"Analysing audio: loudness {min(dur, t + step)/60:.0f} of {dur/60:.0f} min")
            t += step
            continue
        from . import highlights as _h
        _h.progress(stage=stage, stage_pct=round(base + span * min(1.0, (t + step) / dur), 3),
                    step=f"Analysing audio: loudness {min(dur, t + step)/60:.0f} of {dur/60:.0f} min")
        blocks = np.abs(a[: n * hop]).reshape(n, hop).max(axis=1)
        dbs = 20 * np.log10(np.maximum(blocks, 1e-5))
        for s in range(0, n - 19, 20):
            sec = np.sort(dbs[s:s + 20])
            levels.append(float(sec[int(len(sec) * 0.6)]))
        t += step
    return levels


def grey_screens(path: Path, info: dict) -> list[float]:
    """WASTED/BUSTED style grey screens over the whole video. Only key frames are decoded -> fast."""
    from .core import FFMPEG
    from .listen import run as _run
    W, H = 96, 54
    r = _run([FFMPEG, "-v", "error", "-skip_frame", "nokey", "-i", str(path), "-vsync", "vfr",
              "-vf", f"scale={W}:{H},showinfo", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], 3600)
    import re
    times = [float(x) for x in re.findall(rb"pts_time:([\d.]+)", r.stderr)]
    n = min(len(r.stdout) // (W * H * 3), len(times))
    if n == 0:
        return []
    f = np.frombuffer(r.stdout[: n * W * H * 3], dtype=np.uint8).reshape(n, H, W, 3).astype(np.float32)
    mx, mn = f.max(axis=3), f.min(axis=3)
    sat = ((mx - mn) / np.maximum(mx, 1)).mean(axis=(1, 2))
    bright = f.mean(axis=(1, 2, 3))
    hits, last = [], -999.0
    for t, s_, b in zip(times[:n], sat, bright):
        if s_ < 0.06 and b > 25 and t - last > 30:
            hits.append(t)
            last = t
    return hits


def find_moments(levels: list[float], chat: list, greys: list[float] | None = None) -> list[dict]:
    has_mic = CFG["streamer"]["has_mic"]
    sc, cc = (CFG["shout"] if has_mic else CFG["game_trigger"]), CFG["chat"]
    kind = "shout" if has_mic else "game_loud"
    talk_above = sc.get("talking_above_db", -50)
    cool = sc.get("cooldown_seconds", 0)
    last_fire = -1e9
    cands = []
    talk = collections.deque()
    run = 0
    for i, lv in enumerate(levels):
        while talk and talk[0][0] < i - CFG["shout"]["learn_minutes"] * 60:
            talk.popleft()
        if len(talk) < (15 if has_mic else 20):
            if lv > talk_above:
                talk.append((i, lv))
            continue                       # still learning what "normal" sounds like
        vals = [v for _, v in talk]
        normal = statistics.median(vals)
        line = max(normal + sc["over_normal_db"], sc["floor_db"])
        if sc.get("top_percent"):
            vs = sorted(vals)
            line = max(line, vs[min(len(vs) - 1, int(len(vs) * (1 - sc["top_percent"] / 100)))])
        if lv > talk_above:
            talk.append((i, lv))
        if lv >= line:
            run += 1
            if run == sc["min_loud_seconds"] and i - last_fire >= cool:
                last_fire = i
                cands.append({"type": kind, "t": i + 0.5, "strength": lv - normal,
                              "numbers": {"level_db": round(lv, 1), "normal_db": round(normal, 1)}})
        else:
            run = 0
    if chat:
        b = cc["bucket_seconds"]
        nb = int(max(t for t, _, _ in chat) // b) + 1
        counts = [collections.Counter() for _ in range(nb)]
        raw = [0] * nb
        hype = [0] * nb
        import re
        words = [w for w in cc["hype_words"] if re.match(r"^[\w ]+$", w)]
        rx = re.compile(r"\b(" + "|".join(re.escape(w) for w in words) + r")\b", re.I)
        emo = [w for w in cc["hype_words"] if w not in words]
        for t, a, m in chat:
            k = int(t // b)
            counts[k][a] += 1
            raw[k] += 1
            if rx.search(m) or any(e in m for e in emo):
                hype[k] += 1
        capped = [sum(min(v, cc["max_msgs_per_person"]) for v in c.values()) for c in counts]
        n_norm = int(cc["normal_minutes"] * 60 / b)
        warm = int(cc["warmup_minutes"] * 60 / b)
        for k in range(warm, nb):
            hist = capped[max(0, k - n_norm):k]
            normal = statistics.median(hist) if len(hist) >= 6 else None
            t = k * b + b / 2 - cc["delay_seconds"]
            if normal is not None and capped[k] >= cc["spike_min_messages"] and capped[k] >= normal * cc["spike_times_normal"]:
                cands.append({"type": "chat_spike", "t": t, "strength": 8 + capped[k] / max(normal, 0.5),
                              "numbers": {"messages": raw[k], "normal": normal}})
            if hype[k] >= cc["hype_min_messages"] and raw[k] and hype[k] / raw[k] >= cc["hype_min_share"]:
                cands.append({"type": "chat_hype", "t": t - 5, "strength": 10 + hype[k],
                              "numbers": {"hype_msgs": hype[k], "all_msgs": raw[k]}})
    for g in greys or []:
        cands.append({"type": "game_wasted", "t": g, "strength": 14, "numbers": {"grey_screen_at": round(g, 1)}})
    # merge within 40 s
    cands.sort(key=lambda c: c["t"])
    merged = []
    for c in cands:
        if merged and c["t"] - merged[-1]["t"] <= CFG["moment"]["merge_seconds"]:
            m = merged[-1]
            m["triggers"].append(c)
            m["strength"] = max(m["strength"], c["strength"]) + 3
            continue
        merged.append({"t": c["t"], "strength": c["strength"], "triggers": [c]})
    return merged


def _stage_name(n: int) -> str:
    from .remote import STAGES
    st = (STATE.analysis or {}).get("stages") or STAGES
    return st[max(1, min(len(st), int(n))) - 1]


def _finish(ids: list[str]) -> list[str]:
    from . import highlights
    highlights.progress(stage=7, stage_pct=0.0, step="Rendering clips", eta=None)
    if ids:
        STATE.event(f"Finished video: {len(ids)} moment{'s' if len(ids) != 1 else ''} found - clips are being made", "clip_ready")
    else:
        a = STATE.analysis or {}
        best, need = a.get("best_score"), a.get("min_score")
        STATE.event("Finished video: NO clips were made. " + (f"The best moment scored {best:g}, your minimum is {need:g}. Lower it in Settings and try again."
                    if best is not None and need is not None and best < need else "No good moment was found."), "ai_error")
    STATE.set_doing("Watching. Waiting for a moment...")
    highlights.progress(done=True, clips=len(ids), found=len(ids), finished=time.time())
    return ids


def cancel() -> bool:
    if not busy():
        return False
    with STATE.lock:
        STATE.analysis["cancel"] = True
    return True


def busy() -> bool:
    return _running.locked()


def run(source: str, max_clips: int | None = 12, skip_times: list[float] | None = None, source_kind: str = "offline",
        language: str | None = None, read_all: bool | None = None, prefs: dict | None = None) -> list[str]:
    """source = a file path or a link. skip_times = seconds already clipped live (no doubles).
    max_clips None = decide by the length (about 1 per 12 minutes, 3-30). language None = Settings.
    read_all = also write down + read the WHOLE video with the AI (default: Settings). Returns the new clip ids."""
    from .core import gen_stopped
    if gen_stopped():
        raise RuntimeError("Clip generation is stopped - press Resume clip generation first")
    if not _running.acquire(blocking=False):
        raise RuntimeError("Already working on a video - wait for it to finish (see the Queue page)")
    from . import highlights, quality
    pr = prefs or quality.legacy_prefs(max_clips)         # Clip Generation Settings only when the caller passes them
    STATE.analysis = {"source": source, "started": time.time(), "step": "Initialising video", "stage": 1, "stage_pct": 0.0,
                      "error": None, "done": False, "clips": 0, "ids": [], "found": None, "skipped": [],
                      "params": {"max": max_clips, "language": language, "read_all": read_all,
                                 "prefs": prefs}}
    highlights.progress()
    try:
        from . import gamemode, remote
        gamemode.wait(lambda: highlights.progress(step=f"Paused: {gamemode.WAITS}"))
        STATE.analysis["stages"] = remote.STAGES
        url, vinfo = "", {}
        if source.startswith("http") and highlights.cfg().get("smart_download", True):
            try:
                ids = remote.run(source, max_clips, skip_times, source_kind, language, read_all, prefs=pr)
                return _finish(ids)
            except (LinkError, highlights.Cancelled):
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("Selective fetching failed (%s) - falling back to the full download", e)
                remote._note(f"Fetching only the needed parts failed here ({str(e)[:100]}) - downloaded the full video instead.")
        if source.startswith("http"):                     # fallback / switched off: the whole video
            highlights.progress(stage=1, stage_pct=0.5, step="Fetching metadata")
            try:
                import yt_dlp
                with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "noplaylist": True}) as y:
                    pre = y.extract_info(source, download=False)
                highlights.progress(title=pre.get("title"), thumb=pre.get("thumbnail"))
            except Exception as e:  # noqa: BLE001
                if "Cancelled by you" in str(e):
                    raise highlights.Cancelled("Cancelled by you") from e
                raise LinkError(_friendly(str(e))) from e
            remote._note("The FULL video is downloaded (selective fetching is off or not possible for this link).")
            highlights.progress(stage=2, stage_pct=0.0, step="Downloading the full video")
            path, vinfo = download(source)
            url = vinfo.get("webpage_url") or source
        else:
            path = Path(source.strip('"'))
            if not path.exists():
                raise LinkError(f"File not found: {path}")
            highlights.progress(stage=1, stage_pct=0.5, step="Reading the file's details", title=path.stem,
                                skipped=[6])          # a file on this PC: nothing to fetch
        info = listen.probe(path)
        if not STATE.analysis.get("thumb"):
            try:
                from . import vision as _v
                jpg = _v.jpeg_frames(path, info["duration"] * 0.3, 1, n=1)
                if jpg:
                    t = OFFLINE / f"{path.stem}.thumb.jpg"
                    t.write_bytes(jpg[0])
                    highlights.progress(thumb=f"/api/offline/thumb?f={t.name}")
            except Exception:  # noqa: BLE001
                pass
        highlights.progress(stage=2, stage_pct=0.0, step=f"Analysing audio ({info['duration']/60:.0f} min)",
                            duration=info["duration"])
        auto = max_clips is None
        est = max(3, min(30, round(info["duration"] / 720)))
        highlights.progress(requested=("auto" if auto else max_clips), min_score=pr["min_score"])
        if auto:
            max_clips = 50                                 # Auto: every candidate that passes the final quality check
        from . import game as _game
        from . import vision as _vision
        name = (vinfo.get("title") if source.startswith("http") else None) or path.stem
        d = info["duration"]
        g = _game.detect_file(name, lambda: [f for k in (0.25, 0.5, 0.75)
                                             for f in _vision.jpeg_frames(path, d * k, 2, n=1)])
        STATE.event(f"Finished video: game = {g['name']} (from the {g['source']})")
        levels = mic_seconds(path, info, stage=2, base=0.0, span=0.25)
        want_ai = read_all if read_all is not None else highlights.cfg().get("read_whole_video", True)
        words = []
        from .core import secret
        if want_ai and secret("GEMINI_API_KEY"):
            try:
                words = highlights.transcript(path, info, language, listen.voice_track(info), stage=2, base=0.25, span=0.75)
            except highlights.Cancelled:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("Writing down the video failed (%s) - using loud moments only", str(e)[:150])
        highlights.progress(stage=3, stage_pct=0.0, step="Scanning video frames: WASTED / BUSTED screens")
        greys = []
        if not CFG["streamer"]["has_mic"] and CFG["game_trigger"]["wasted_screen"]:
            greys = grey_screens(path, info)
        highlights.progress(stage=4, stage_pct=0.0, step="Detecting highlights: chat replay")
        chat = chat_replay(url) if url else []
        moments = find_moments(levels, chat, greys)
        talk = []
        if words:
            try:
                loud = [m["t"] for m in sorted(moments, key=lambda m: -m["strength"])[:60]]
                talk = highlights.find(path, info, words, vinfo.get("title") or path.stem, loud, max_clips, stage=4, prefs=pr)
            except highlights.Cancelled:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("Reading the whole video failed (%s) - using loud moments only", str(e)[:150])
        elif not want_ai:
            highlights.progress(skipped=sorted(set(STATE.analysis.get("skipped") or []) | {6}))
        for h in talk:                                    # AI-picked moment: its own start / end
            mid = (h["start"] + h["end"]) / 2
            trig = {"type": "ai_highlight", "t": mid, "numbers": {"score": h["score"], "what": h["kind"], "why": h["why"][:80]}}
            near = [m for m in moments if h["start"] - 5 <= m["t"] <= h["end"] + 5]
            for m in near:                                # loud + AI at the same place = one strong moment
                moments.remove(m)
            moments.append({"t": mid, "strength": 4 + h["score"] * 2 + 3 * len(near), "triggers": [trig] + [c for m in near for c in m["triggers"]],
                            "window": (h["start"], h["end"])})
        highlights.progress(stage=5, stage_pct=0.0, step=f"Selecting clip timestamps ({len(moments)} found)")
        # resume / second run: never make the same clip twice
        skip_times = list(skip_times or []) + ([j.get("moment_ts", -1e9) for j in jobs.all_jobs()
                                                if j.get("raw") == str(path) and j.get("state") not in ("cancelled", "skipped")]
                                               if pr.get("avoid_duplicates", True) else [])
        if skip_times:
            win = CFG["moment"]["merge_seconds"] + 20
            moments = [m for m in moments if all(abs(m["t"] - s) > win for s in skip_times)]
        log.info("Old stream %s: %d moments found (%d chat messages, %d grey screens, %d AI highlights)",
                 path.name, len(moments), len(chat), len(greys), len(talk))
        moments.sort(key=lambda m: m["strength"], reverse=True)
        if auto:          # AI-read moments that reach the bar, plus the strongest loud / chat moments (each is checked again)
            ai_ok = sum(1 for m in moments if m.get("window") and m["triggers"][0]["numbers"].get("score", 0) >= pr["min_score"])
            max_clips = min(50, max(ai_ok, est))
        ids = []
        before, after = CFG["moment"]["before_seconds"], CFG["moment"]["after_seconds"]
        highlights.progress(found=min(len(moments), max_clips), stage=5, stage_pct=0.5,
                            step=f"Selected the best {min(len(moments), max_clips)} of {len(moments)} moments")
        for n, m in enumerate(moments[:max_clips]):
            t = m["t"]
            made = {**pr, "make_weak": bool(pr.get("make_weak")) and (not auto or n < 3)}     # Auto: only the 3 strongest are made in any case
            start, end = max(0, t - before), min(info["duration"], t + after)
            if m.get("window"):
                start, end = max(0.0, m["window"][0] - 2), min(info["duration"], m["window"][1] + 2)
            if end - start < 15:
                continue
            trigs = [{"type": c["type"], "ts": c["t"], "numbers": c["numbers"]} for c in m["triggers"]]
            for c in m["triggers"]:
                log_trigger("offline_" + c["type"], at=f"{int(c['t']//60)}:{int(c['t']%60):02d}", **c["numbers"])
            job = jobs.create(source_kind, t, trigs, raw=str(path), info=info, state="listening",
                              window={"start": round(start, 2), "end": round(end, 2)},
                              score_bonus=min(2.0, 0.75 * (len(trigs) - 1)), stream_url=url,
                              shout_times=[c["t"] for c in m["triggers"] if c["type"] == "shout"],
                              status=f"From the video at {int(t//3600)}:{int(t%3600//60):02d}:{int(t%60):02d}. Listening...",
                              source_name=vinfo.get("title") or path.name, at=round(t, 1), game=g, lang=language,
                              source_ref=url or str(path),
                              **({"gen_prefs": {k: made[k] for k in ("min_score", "min_seconds", "max_seconds", "make_weak")}} if pr.get("gate", True) else {}),
                              **({"ai_window": [m["window"][0], m["window"][1]]} if m.get("window") else {}))
            ids.append(job["id"])
            highlights.progress(ids=list(ids))
        return _finish(ids)
    except highlights.Cancelled:
        with STATE.lock:
            STATE.analysis.pop("cancel", None)
        for i in STATE.analysis.get("ids") or []:
            j = jobs.load(i)
            if j and j.get("state") not in ("ready", "failed", "ai_failed"):
                jobs.update(i, state="cancelled", status="Cancelled by you")
        highlights.progress(cancelled=True, done=True, finished=time.time(), step="Cancelled by you",
                            error=None)
        STATE.set_doing("Watching. Waiting for a moment...")
        log.info("Finished video cancelled by you")
        return []
    except Exception as e:
        stage = STATE.analysis.get("stage") or 1
        msg = str(e) if isinstance(e, LinkError) else f"Stage {stage} ({_stage_name(stage)}) failed: " + str(e)[:250]
        try:
            highlights.progress(step="Failed", error=msg, done=True, finished=time.time(), can_upload=source.startswith("http"))
        except highlights.Cancelled:
            pass
        raise
    finally:
        _running.release()
