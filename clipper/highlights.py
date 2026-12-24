"""Find the best moments by WHAT IS SAID - for finished videos (whole video) and live (while streaming).

Finished video: Whisper (the one the app already uses) writes down the whole video, then the same Gemini key
reads the transcript in ~12-minute parts and names the best moments with exact start / end times.
Works for streams, gameplay, podcasts and any long recording. Hindi, English and Hinglish.

Live: every ~25 s the newest stream sound is written down; every ~2 minutes Gemini reads the last ~2.5 minutes
and says if something funny / exciting just happened -> it is clipped right away (the stream keeps running).
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import numpy as np

from . import gamemode, listen
from .core import CFG, STATE, log

CHUNK = 120            # seconds of audio Whisper reads at once (10-minute pieces return no words)
PART = 12 * 60         # seconds of transcript Gemini reads at once
OVERLAP = 60


def cfg() -> dict:
    return CFG.get("highlights", {})


# ------------------------------------------------------------------ progress for the page
class Cancelled(Exception):
    pass


def progress(**kw):
    with STATE.lock:
        a = getattr(STATE, "analysis", None) or {}
        a.update(kw)
        a["updated"] = time.time()
        STATE.analysis = a
        cancel = a.get("cancel")
        snap = {k: v for k, v in a.items() if k != "cancel"}
    try:                                               # saved so a closed app can show + resume it
        from .process import LAST
        LAST.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    if cancel:
        raise Cancelled("Cancelled by you")


# ------------------------------------------------------------------ 1. write down the whole video
def transcript(path: Path, info: dict, language: str | None, track: int, stage: int = 2, base: float = 0.0,
               span: float = 1.0) -> list[dict]:
    """All words of the video with absolute times. Saved next to the video, so a second run is instant."""
    cache = path.with_suffix(f".words2-{language or 'settings'}.json")
    if cache.exists() and cache.stat().st_mtime >= path.stat().st_mtime - 5:
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    total = info["duration"]
    words, t0 = [], time.time()
    pos = 0.0
    part = cache.with_suffix(".partial.json")            # resume: continue where it stopped
    if part.exists():
        try:
            d = json.loads(part.read_text(encoding="utf-8"))
            words, pos = d["words"], float(d["pos"])
            log.info("Transcript of %s: resuming at %.0f min", path.name, pos / 60)
        except Exception:  # noqa: BLE001
            words, pos = [], 0.0
    start_pos = pos
    while pos < total:
        gamemode.wait(lambda: progress(step=f"Paused: {gamemode.WAITS}", eta=None))
        n = min(CHUNK, total - pos)
        audio = listen.load_audio(path, pos, n, track)
        if audio.size:
            ws = listen.transcribe(path, pos, n, track, language=language, audio=audio, beam=1)
            words += [dict(w, s=round(w["s"] + pos, 2), e=round(w["e"] + pos, 2)) for w in ws]
        pos += n
        part.write_text(json.dumps({"pos": pos, "words": words}, ensure_ascii=False), encoding="utf-8")
        took = time.time() - t0
        left = took / (pos - start_pos) * (total - pos) if pos > start_pos else None
        progress(stage=stage, stage_pct=round(base + span * pos / total, 3), eta=round(left) if left else None,
                 step=f"Analysing audio: writing down speech {pos/60:.0f} of {total/60:.0f} min (Whisper)")
    cache.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
    part.unlink(missing_ok=True)
    log.info("Transcript of %s: %d words in %.0f s (%.0f min video)", path.name, len(words), time.time() - t0, total / 60)
    return words


def lines(words: list[dict], a: float, b: float) -> str:
    """Transcript a..b as short timestamped lines (a new line at every pause or every ~12 words)."""
    out, cur, start, last_e = [], [], None, None
    for w in words:
        if w["s"] < a or w["s"] > b:
            continue
        if cur and (w["s"] - last_e > 0.8 or len(cur) >= 12):
            out.append(f"[{start:.1f}] {' '.join(cur)}")
            cur = []
        if not cur:
            start = w["s"]
        cur.append(w["w"])
        last_e = w["e"]
    if cur:
        out.append(f"[{start:.1f}] {' '.join(cur)}")
    return "\n".join(out)


SCHEMA = {"type": "object", "properties": {
    "moments": {"type": "array", "items": {"type": "object", "properties": {
        "start": {"type": "number", "description": "seconds, absolute (as in the [brackets]) - where the clip should start"},
        "end": {"type": "number", "description": "seconds, absolute - where the clip should end"},
        "score": {"type": "integer", "description": "1-10: would a stranger watch this as a Short?"},
        "kind": {"type": "string", "enum": ["funny", "shock", "hype", "fail", "story", "wholesome", "insight", "drama"]},
        "why": {"type": "string"}},
        "required": ["start", "end", "score", "kind", "why"]}}},
    "required": ["moments"]}


def _prompt(text: str, a: float, b: float, title: str, n: int, loud: list[float]) -> str:
    s = CFG["streamer"]
    hint = ", ".join(f"{t:.0f}" for t in loud[:20]) or "none"
    return f"""You find the best moments for YouTube Shorts in a long video by {s['handle']} ({title}).
Below is what is said from second {a:.0f} to {b:.0f} (Hindi, English or Hinglish, written down by speech-to-text,
so some words may be wrong). [number] = seconds from the start of the video.
Also: very LOUD moments (game sound / reactions) at seconds: {hint}

Pick up to {n} moments that would work as a 15-60 second Short on their own: funny lines, shocking events,
hype / big reactions, fails, a short complete story, a strong opinion or insight (podcasts).
Rules:
- start a little BEFORE the setup (so the viewer understands), end right AFTER the payoff or the reaction.
  Never cut in the middle of a sentence. 15-60 seconds long.
- score strictly: boring / normal talk / menus = 1-4 (do not list it). Only list moments with score 6+.
- Fewer is better than weak ones. An empty list is fine.

TRANSCRIPT:
{text}
"""


def find(path: Path, info: dict, words: list[dict], title: str, loud: list[float], max_clips: int, stage: int = 4,
         base: float = 0.0, span: float = 1.0, prefs: dict | None = None) -> list[dict]:
    """Ask Gemini part by part. Returns moments with absolute start / end, best first."""
    from . import understand
    total = info["duration"]
    pr = prefs or {}
    lo, hi = float(pr.get("min_seconds", 18)), float(pr.get("max_seconds", 75))
    # the transcript alone is a rough first look: keep anything near the bar, the later checks decide
    floor = min(6, int(pr.get("min_score", cfg().get("min_score", 6))))
    dup_share = 0.4 if pr.get("avoid_duplicates", True) else 0.85
    parts, a = [], 0.0
    while a < total:
        parts.append((a, min(total, a + PART)))
        a += PART - OVERLAP
    found = []
    per = max(2, min(5, round(max_clips / max(1, len(parts)) * 2) + 1))
    memo_f = path.with_suffix(".highlights.json")        # resume: parts already read are not asked again
    try:
        memo = json.loads(memo_f.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        memo = {}
    for i, (a, b) in enumerate(parts):
        progress(stage=stage, stage_pct=round(base + span * i / len(parts), 3), eta=round((len(parts) - i) * 8),
                 step=f"Detecting highlights: AI reads the transcript, part {i + 1} of {len(parts)} ({a/60:.0f}-{b/60:.0f} min)")
        text = lines(words, a, b)
        if len(text) < 80:
            continue
        key = f"{a:.0f}-{b:.0f}-{per}"
        if key in memo:
            d = memo[key]
        else:
            try:
                d = understand.ask_text("highlights", _prompt(text[:60000], a, b, title, per, [t for t in loud if a <= t <= b]), SCHEMA)
            except Exception as e:  # noqa: BLE001
                log.warning("Highlights part %d failed: %s", i + 1, str(e)[:120])
                continue
            memo[key] = d
            memo_f.write_text(json.dumps(memo, ensure_ascii=False), encoding="utf-8")
        for m in d.get("moments") or []:
            try:
                s, e, sc = float(m["start"]), float(m["end"]), int(m["score"])
            except (KeyError, TypeError, ValueError):
                continue
            if not (a - 5 <= s < e <= b + 30) or sc < floor:
                continue
            if e - s < lo:                                # too short = no context: add setup before, reaction after
                need = lo - (e - s)
                s, e = s - min(need * 0.6, 8), e + need * 0.4
            s, e = max(0.0, s - 1.0), min(total, e)       # a little extra context before
            if e - s > hi:
                e = s + hi
            found.append({"start": round(s, 2), "end": round(e, 2), "score": sc, "kind": m.get("kind", ""),
                          "why": str(m.get("why", ""))[:160]})
    found.sort(key=lambda m: -m["score"])
    keep = []
    for m in found:                                       # no two clips of the same moment
        if all(min(m["end"], k["end"]) - max(m["start"], k["start"]) < dup_share * (m["end"] - m["start"]) for k in keep):
            keep.append(m)
    log.info("Highlights in %s: %d candidates, %d kept", path.name, len(found), len(keep))
    return keep


# ------------------------------------------------------------------ 2. live: what is said, while streaming
LIVE_SCHEMA = {"type": "object", "properties": {
    "moment": {"type": "boolean", "description": "true only if something clearly clip-worthy just happened"},
    "t": {"type": "number", "description": "seconds (as in the [brackets]) of the peak / punchline"},
    "score": {"type": "integer"}, "kind": {"type": "string"}, "why": {"type": "string"}},
    "required": ["moment", "t", "score", "kind", "why"]}


class LiveTalk:
    """Runs next to the live recorder. Light: a few seconds of GPU every ~25 s, one small text question every ~2 min."""

    def __init__(self, cap, fire, stop: threading.Event):
        self.cap, self.fire, self.stop = cap, fire, stop
        self.words: list[dict] = []                       # stream time T
        self.done_T = None
        self.last_ask = time.time()
        self.fired: list[float] = []

    def run(self):
        while not self.stop.is_set():
            self.stop.wait(25)
            c = cfg()
            if not c.get("live", True) or not self.cap or not self.cap.latest or gamemode.why():
                continue
            try:
                self._listen()
                if time.time() - self.last_ask >= float(c.get("live_every_seconds", 120)):
                    self.last_ask = time.time()
                    self._ask()
            except Exception as e:  # noqa: BLE001
                log.warning("Live talk check skipped: %s", str(e)[:150])

    def _listen(self):
        with self.cap.lock:
            blocks = list(self.cap.audio)
        if not blocks:
            return
        if self.done_T is not None:
            blocks = [(t, x) for t, x in blocks if t >= self.done_T]
        if len(blocks) < 5:
            return
        t0 = blocks[0][0]
        audio = np.concatenate([x for _, x in blocks]).astype(np.float32) / 32768
        ws = listen.transcribe(None, 0, 0, 0, audio=audio, beam=1)
        self.words += [dict(w, s=round(w["s"] + t0, 2), e=round(w["e"] + t0, 2)) for w in ws]
        self.done_T = t0 + len(audio) / 16000
        keep = self.done_T - 400
        self.words = [w for w in self.words if w["s"] >= keep]

    def _ask(self):
        from . import understand
        now = self.done_T or 0
        a = now - 150
        text = lines(self.words, a, now)
        if len(text) < 60:
            return
        prompt = f"""Live stream by {CFG['streamer']['handle']}. What was said in the last ~2.5 minutes
(speech-to-text, Hindi / English / Hinglish, words may be wrong). [number] = stream seconds.
Did something clearly clip-worthy for a YouTube Short just happen (a really funny line, a shock, a big reaction,
a hype moment)? Normal talk / gameplay = moment false. Be strict: most checks should be false.

{text}
"""
        d = understand.ask_text("live_check", prompt, LIVE_SCHEMA, temperature=0.2, lite_first=True)
        if not d.get("moment") or int(d.get("score") or 0) < int(cfg().get("live_min_score", 7)):
            return
        t = float(d.get("t") or now)
        if not (a - 5 <= t <= now + 2) or any(abs(t - f) < 60 for f in self.fired):
            return
        self.fired = [f for f in self.fired if now - f < 900] + [t]
        log.info("Live talk moment at T=%.1f: %s (%s)", t, d.get("why", "")[:100], d.get("_model"))
        self.fire("ai_talk", t, {"score": d.get("score"), "what": d.get("kind"), "why": str(d.get("why", ""))[:120]})
