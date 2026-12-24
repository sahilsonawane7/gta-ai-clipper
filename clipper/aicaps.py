"""The second caption version of a clip: written by Gemini, which hears the sound and sees pictures of the clip.

Every clip has two versions, kept apart:
  captions     built-in = the words the app hears by itself (listen.py, understand.spoken_captions)
  captions_ai  Gemini = what is said, as Gemini hears it, and short story lines where nobody talks
The editor hides or shows each one (edits.show_cap_built / edits.show_cap_ai); cut.caption_tracks() draws them.
"""
from __future__ import annotations

from .core import CFG, FFMPEG, log

SCHEMA = {"type": "object", "properties": {"captions": {"type": "array", "items": {"type": "object", "properties": {
    "text": {"type": "string", "description": "1-3 words, at most 18 characters"},
    "start": {"type": "number", "description": "seconds from the start of the sound"},
    "end": {"type": "number"},
    "story": {"type": "boolean", "description": "true = nobody says this, it tells what happens"}},
    "required": ["text", "start", "end", "story"]}}}, "required": ["captions"]}


def _prompt(dur: float, words: list[dict], times: list[float], game: str) -> str:
    roman = CFG["streamer"].get("caption_script") == "roman"
    heard = "\n".join(f"{w['s']:.2f}-{w['e']:.2f} {w['w']}" for w in words) or "(it heard no words)"
    return f"""You write the captions of a short vertical gaming video ({game}), {dur:.1f} seconds long.
You get its SOUND and {len(times)} pictures, taken at {', '.join(f'{t:.1f}' for t in times)} s.

1. Caption everything that is SAID: the streamer, friends and game characters. Use the words you hear, in the language they
   are said in. Never translate, shorten or improve them. {"Hindi / Marathi in easy ROMAN letters (bhai ye kya hua), never Devanagari." if roman else "Hindi / Marathi in Devanagari."}
   Put 1-3 words in one caption (at most 18 characters). It starts when its first word is heard and ends with its last word.
2. Where nobody says anything for 3 seconds or longer, write a short story line for what is really happening there: 1-3 words
   in CAPS, 1-2 seconds long, story = true. At most one in 4 seconds, only for something you clearly see or hear. Plain
   words, nothing invented, no emoji. Nothing happens: no caption.
3. In order of time, never two at the same moment, all between 0 and {dur:.1f}.

A speech program heard these words. Its times are good, its words are sometimes wrong, trust your ears:
{heard}"""


def clean(items, dur: float, shift: float = 0.0) -> list[dict]:
    """Gemini's answer -> caption list like the built-in one: in order, inside the clip, never two at once, swear words starred."""
    from . import understand
    sw, rows = understand._swears(), []
    for c in items if isinstance(items, list) else []:
        try:
            s, e, t = float(c["start"]), float(c["end"]), " ".join(str(c["text"]).split())[:60]
        except (KeyError, TypeError, ValueError):
            continue
        if t and 0 <= s < dur and e > s:
            rows.append([s, min(e, s + 4.0, dur), t, bool(c.get("story"))])
    rows.sort(key=lambda r: r[0])
    out, used = [], set()
    for i, (s, e, t, story) in enumerate(rows):
        nxt = rows[i + 1][0] if i + 1 < len(rows) else dur
        if nxt - s < 0.15:                              # would only flash: the next one is already there
            continue
        e = min(max(e, s + 0.25), nxt)
        n = int(s * 1000)
        while n in used:
            n += 1
        used.add(n)
        t = " ".join(understand.star(x, sw) for x in t.split())
        out.append({"id": f"g{n}", "w": t, "s": round(s + shift, 2), "e": round(e + shift, 2), "spk": "story" if story else "streamer"})
    return out


def make(job: dict, window: dict | None = None) -> list[dict]:
    """Ask Gemini. Times are stored relative to the clip's window, like the built-in captions. Raises when Gemini can't answer."""
    from . import listen, understand, vision
    w = window or job["window"]
    ed = {} if window else job.get("edits") or {}
    a, b = min(ed.get("start", w["start"]), w["start"]), max(ed.get("end", w["end"]), w["end"])
    dur = round(b - a, 2)
    mp3 = listen.run([FFMPEG, "-v", "error", "-ss", f"{a:.3f}", "-t", f"{dur:.3f}", "-i", job["raw"], "-map", "0:a:0", "-ac", "1",
                      "-ar", "24000", "-b:a", "64k", "-f", "mp3", "-"], 120).stdout
    n = max(4, min(10, int(dur / 4)))
    frames = vision.jpeg_frames(job["raw"], a, dur, n=n, width=480)
    base = (job.get("window_full") or job["window"])["start"]          # the heard words are stored from the first window
    words = [dict(x, s=x["s"] + base - a, e=x["e"] + base - a) for x in job.get("words") or []]
    words = [x for x in words if x["e"] > 0 and x["s"] < dur]
    d = understand._gemini_json(_prompt(dur, words, [dur * (i + 0.5) / n for i in range(n)], (job.get("game") or {}).get("name") or "a game"),
                                SCHEMA, temperature=0.2, lite_first=True, audio_mp3=mp3, images=frames)
    out = clean(d.get("captions"), dur, round(a - w["start"], 2))
    if any(understand._DEVA.search(c["w"]) for c in out):
        out = understand.romanise(out) or []
    log.info("Gemini captions %s: %d lines (%d story), %s", job["id"], len(out), sum(c["spk"] == "story" for c in out), d.get("_model"))
    return out


def try_make(job: dict, window: dict) -> list[dict] | None:
    """For new clips: a clip never waits or fails because of its second captions (the editor can make them later)."""
    try:
        return make(job, window)
    except Exception as e:  # noqa: BLE001
        log.warning("Gemini captions for %s not made: %s", job.get("id"), str(e)[:160])
        return None
