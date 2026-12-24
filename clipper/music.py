"""Background music + sound effects from the YouTube Audio Library (downloaded by YOU in YouTube Studio).

YouTube Studio > Audio Library has no download API, so the files are downloaded by hand and dropped here:

  sounds/youtube-library/music/<mood>/   songs   (mood = funny, happy, dramatic, dark, action, chill - or none)
  sounds/youtube-library/effects/<kind>/ effects (kind = boom, whoosh, ding, fail, scratch, pop, bonk, riser, dramatic)

If a track says "Attribution required" in the Audio Library, copy its credit text into a .txt file with the
same name next to the song (Song Name.mp3 -> Song Name.txt). The credit is added to the video description.

Music is always far under the clip's own sound, ducks (gets quieter) while there is talking/game sound,
fades in and out, and the same song is not used again until several others were used.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

import numpy as np

from .core import CFG, DATA, ROOT, log

LIB = ROOT / "sounds" / "youtube-library"
MUSIC = LIB / "music"
EFFECTS = LIB / "effects"
MOODS = ["funny", "happy", "dramatic", "dark", "action", "chill"]
AUDIO = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac"}
# AI mood of the clip -> which music folders fit (first = best)
FIT = {"funny": ["funny", "happy"], "shock": ["dramatic", "dark"], "fail": ["funny", "happy"], "action": ["action", "dramatic"],
       "hype": ["action", "happy"], "chaos": ["action", "dramatic"], "wholesome": ["happy", "chill"], "rage": ["action", "dark"],
       "sad": ["chill", "dramatic"], "calm": ["chill", "happy"]}
HISTORY = DATA / "music_history.json"

README = """YouTube Audio Library -> AI Clipper
====================================
1. Open YouTube Studio > Audio Library (studio.youtube.com, left menu "Audio Library").
2. Download songs you like (the download arrow on each track).
3. Put them in the folder that fits the mood:
     music\\funny  music\\happy  music\\dramatic  music\\dark  music\\action  music\\chill
   (or straight into music\\ if it fits anything)
4. Sound effects (the "Sound effects" tab) go into effects\\<kind>:
     boom whoosh ding fail scratch pop bonk riser dramatic
5. If the track says "Attribution required": make a .txt file with the SAME name as the song
   and paste the credit text into it. It is added to the video description automatically.

Only put files from the YouTube Audio Library (or other music you are allowed to use) here.
The clipper picks a song that fits the clip's mood, keeps it quiet under the game / your voice,
and does not repeat the same song until others were used.
"""


def cfg() -> dict:
    return CFG.get("music", {})


def ensure_folders():
    for m in MOODS:
        (MUSIC / m).mkdir(parents=True, exist_ok=True)
    from .sfx import KINDS
    for k in KINDS:
        (EFFECTS / k).mkdir(parents=True, exist_ok=True)
    r = LIB / "HOW-TO.txt"
    if not r.exists():
        r.write_text(README, encoding="utf-8")


def _audio(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in AUDIO) if folder.is_dir() else []


def tracks() -> dict[str, list[Path]]:
    """mood -> songs.  '' = songs straight in music/ (fit any mood)."""
    out = {"": _audio(MUSIC)}
    for m in MOODS:
        out[m] = _audio(MUSIC / m)
    return out


def effects() -> dict[str, list[Path]]:
    from .sfx import KINDS
    return {k: _audio(EFFECTS / k) for k in KINDS if _audio(EFFECTS / k)}


def credit(track: Path) -> str:
    t = track.with_suffix(".txt")
    try:
        return t.read_text(encoding="utf-8-sig").strip()[:600] if t.exists() else ""
    except OSError:
        return ""


def counts() -> dict:
    t = tracks()
    return {"songs": sum(len(v) for v in t.values()), "by_mood": {k or "any": len(v) for k, v in t.items() if v},
            "effects": sum(len(v) for v in effects().values()), "folder": str(LIB)}


def _history() -> list:
    try:
        return json.loads(HISTORY.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []


def _duration(p: Path) -> float:
    from . import listen
    try:
        return float(listen.probe(str(p))["duration"])
    except Exception:  # noqa: BLE001
        return 0.0


def pick(job: dict, dur: float) -> dict | None:
    """Choose a song for this clip (or None). Same clip + same song list -> same choice (re-render keeps it)."""
    c = cfg()
    ed = job.get("edits") or {}
    all_t = tracks()
    if not any(all_t.values()):
        return None
    ok, why = decide(job, dur)
    job["music_decision"] = why
    if not ok:
        log.info("Clip %s: no music (%s)", job["id"], why)
        return None
    ai_m = (job.get("ai") or {}).get("music") or {}
    mood = str(ai_m.get("mood") or (job.get("ai") or {}).get("mood") or "").lower()
    prev = job.get("music_used") or {}
    if prev.get("rel"):                                           # re-render: keep the song it had
        p = LIB / prev["rel"]
        if p.is_file():
            return _plan(job, p, dur, keep=True)
    pool = []
    for m in ([mood] if mood in MOODS else []) + FIT.get(mood, []):
        pool = all_t.get(m, []) + all_t[""]
        if all_t.get(m):
            break
    if not pool:
        pool = [p for v in all_t.values() for p in v]
    hist = _history()
    recent = set(hist[-max(1, min(len(pool) - 1, int(c.get("avoid_repeat", 8)))):]) if len(pool) > 1 else set()
    fresh = [p for p in pool if str(p.relative_to(LIB)) not in recent] or pool
    rng = random.Random(job["id"])
    p = rng.choice(fresh)
    hist.append(str(p.relative_to(LIB)))
    HISTORY.write_text(json.dumps(hist[-200:]), encoding="utf-8")
    return _plan(job, p, dur)


DECIDED = DATA / "music_decided.json"


def decide(job: dict, dur: float) -> tuple[bool, str]:
    """Music for this clip? Only when the AI says it clearly helps, the clip is not mostly talking,
    and not too many recent clips had music. Same answer on every re-render. Your tick box always wins."""
    c = cfg()
    ed = job.get("edits") or {}
    if "show_music" in ed:
        return bool(ed["show_music"]), "set by you"
    if not c.get("enabled", True):
        return False, "music is off in Settings"
    try:
        memo = json.loads(DECIDED.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        memo = {}
    if job["id"] in memo:
        v = memo[job["id"]]
        return v, "decided before"
    ai_m = (job.get("ai") or {}).get("music")
    words = job.get("words") or []
    talk = sum(max(0.0, w["e"] - w["s"]) for w in words) / max(1.0, dur)
    if not isinstance(ai_m, dict):
        ok, why = False, "the AI did not judge music for this clip"
    elif not ai_m.get("fit"):
        ok, why = False, "the AI: " + str(ai_m.get("why") or "music would not help")[:80]
    elif talk > float(c.get("max_talking", 0.55)):
        ok, why = False, f"mostly talking ({round(talk * 100)}% of the clip)"
    else:
        last = list(memo.values())[-10:]
        share = sum(last) / len(last) if last else 0
        ok = share < int(c.get("share", 30)) / 100
        why = ("the AI: " + str(ai_m.get("why") or "fits")[:80]) if ok else f"skipped: {round(share * 100)}% of the last clips already had music"
    memo[job["id"]] = ok
    DECIDED.write_text(json.dumps(dict(list(memo.items())[-300:])), encoding="utf-8")
    return ok, why


def _plan(job, p: Path, dur: float, keep=False) -> dict | None:
    total = _duration(p)
    if total < 3:
        log.warning("Music: %s is too short or unreadable - skipped", p.name)
        return None
    rng = random.Random(job["id"] + p.name)
    prev = job.get("music_used") or {}
    if keep and prev.get("start") is not None:
        off = float(prev["start"])
    else:   # start somewhere in the first 60 % (skips the quiet intro, still leaves room)
        off = 0.0 if total <= dur + 4 else round(rng.uniform(min(8.0, total * 0.1), max(min(8.0, total * 0.1), (total - dur) * 0.6)), 1)
    return {"file": str(p.resolve()), "rel": str(p.relative_to(LIB)), "start": off, "loop": total - off < dur,
            "credit": credit(p), "name": p.stem}


def gain_db(raw: str, start: float, dur: float, m: dict) -> float:
    """Song level: far under the clip's own sound (whole clip), set by the volume slider."""
    from . import listen
    try:
        a = listen.load_audio(raw, start, min(dur, 60), 0, 16000).astype(np.float32)
        ref = 20 * np.log10(np.sqrt(np.mean(a ** 2)) + 1e-6)
    except Exception:  # noqa: BLE001
        ref = -20.0
    ref = max(ref, -30.0)
    try:
        b = listen.load_audio(m["file"], m["start"], min(dur, 30), 0, 16000).astype(np.float32)
        mus = 20 * np.log10(np.sqrt(np.mean(b ** 2)) + 1e-6)
    except Exception:  # noqa: BLE001
        mus = -18.0
    c = cfg()
    vol = max(0, min(100, int(c.get("volume", 25)))) / 100
    g = ref - mus - float(c.get("below_clip_db", 16)) + (20 * np.log10(vol / 0.5) if vol > 0 else -60)   # 50 % = the base level
    return round(min(g, -6.0), 1)


def mix_filters(k: int, dur: float, g: float, m: dict, voice_label: str) -> tuple[str, str]:
    """ffmpeg filter text for input #k (the song) -> label [mus]; ducked by voice_label (a copy of the clip sound)."""
    fade_out = max(0.0, dur - 1.2)
    f = (f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,"
         f"volume={g}dB,afade=t=in:st=0:d=0.8,afade=t=out:st={fade_out:.2f}:d=1.2[mraw]")
    if cfg().get("duck", True):
        f += f";[mraw]{voice_label}sidechaincompress=threshold=0.02:ratio=8:attack=30:release=450:makeup=1[mus]"
    else:
        f += f";[mraw]anull[mus];{voice_label}anullsink"
    return f, "[mus]"
