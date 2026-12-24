"""MOMENTS: what kind of moment a candidate is, how good it is, and whether it may become a clip.

Not a second detection system: the EXISTING detectors (live sound / shout / WASTED screen / chat / live talk
check / F9, finished-video transcript reader + close look) find candidates, and the EXISTING Gemini calls
judge them. This module adds, to those same Gemini answers (no extra request):
  - a category (12 kinds, each can be switched off),
  - 5 factor scores -> one weighted overall score out of 10 (computed here, not guessed by the AI),
  - confidence, a short reason, and where it came from (detection source),
and the shared rules: category on/off, minimum score, Strict, duplicates, context-aware boundaries,
automatic / manual approval.

Provider-neutral: anything that returns the fields of SCHEMA_PROPS can be judged here (Gemini today).
"""
from __future__ import annotations

import re
import time

from .core import CFG

# id: (label, what it covers - also told to the AI)
CATEGORIES = {
    "funny": ("Funny / Comedy", "unexpected funny situations, funny NPC behaviour, physics glitches, accidental deaths, "
                                 "funny conversations, awkward situations, unexpected laughter, funny streamer reactions"),
    "action": ("Action / Intensity", "police chases, shootouts, explosions, close calls, escapes, boss fights, clutch moments, "
                                      "last-second survival, chaos and destruction"),
    "unexpected": ("Unexpected Moments", "sudden betrayals, surprise attacks, unexpected NPC interactions, random accidents, "
                                          "unexpected game events, sudden gameplay changes"),
    "reaction": ("Streamer Reactions", "shock, surprise, rage, genuine laughter, screaming, excitement, celebration, disbelief, "
                                        "emotional reactions, funny arguments"),
    "skill": ("Gaming Skills", "impressive aim, perfect shots, clutch wins, advanced movement, stunts, difficult mission "
                                "completed, rare achievements"),
    "story": ("Story / Cinematic", "story reveals, emotional dialogue, dramatic confrontations, character introductions, "
                                    "memorable cutscenes, cinematic gameplay"),
    "viral": ("Viral / Social Media", "memorable quotes, funny one-liners, relatable gaming situations, strong opening hooks, "
                                       "moments that make people comment, standalone entertaining moments"),
    "npc": ("NPC Interactions", "talking to / fighting with / being surprised by non-player characters"),
    "fail": ("Fails / Rage", "failures, crashes, deaths, WASTED / BUSTED, rage and frustration"),
    "emotional": ("Emotional Moments", "genuinely emotional, touching or heartfelt moments"),
    "rare": ("Rare / Secret Events", "rare events, secrets, easter eggs, things almost nobody sees"),
    "conversation": ("Interesting Conversations", "an interesting or entertaining conversation, with friends, chat or characters"),
}
FACTORS = {   # id: (label, weight)
    "entertainment": ("Entertainment value", 0.25),
    "intensity": ("Intensity / reaction", 0.20),
    "context": ("Context and completeness", 0.20),
    "uniqueness": ("Uniqueness", 0.15),
    "short_form": ("Short-form potential", 0.20),
}
SOURCES = {"shout": "Streamer voice", "game_loud": "Game sound", "game_action": "Gameplay picture", "wasted": "WASTED / BUSTED screen",
           "chat": "Chat", "chat_burst": "Chat", "talk": "Live talk check (transcript)", "ai_highlight": "Transcript (AI)",
           "hotkey": "F9 / hotkey", "manual": "Clip It Now", "mark": "Mark start", "loud": "Loudness", "scan": "Whole-stream scan"}


# ------------------------------------------------------------------ settings (one shared store: config.toml)
def cfg() -> dict:
    c = CFG.get("moments", {})
    cats = c.get("categories")
    if not isinstance(cats, list):
        cats = list(CATEGORIES)
    return {"categories": [x for x in cats if x in CATEGORIES],
            "live_mode": "manual" if c.get("live_mode") == "manual" else "auto",
            "finished_mode": "manual" if c.get("finished_mode") == "manual" else "auto",
            "pre_roll": float(c.get("pre_roll", 1.5)), "post_roll": float(c.get("post_roll", 2.0)),
            "max_tasks": max(1, min(4, int(c.get("max_tasks", 2))))}


def enabled(cat: str | None) -> bool:
    return not cat or cat in cfg()["categories"]


def mode_for(j: dict) -> str:
    return cfg()["live_mode"] if j.get("source") == "live" else cfg()["finished_mode"]


# ------------------------------------------------------------------ what the AI is asked for (added to the existing calls)
SCHEMA_PROPS = {
    "category": {"type": "string", "enum": list(CATEGORIES), "description": "the ONE category this moment fits best"},
    "also": {"type": "array", "items": {"type": "string", "enum": list(CATEGORIES)}, "description": "0-2 other categories it also fits"},
    "factors": {"type": "object", "description": "each 1-10", "properties": {k: {"type": "integer"} for k in FACTORS},
                "required": list(FACTORS)},
    "confidence": {"type": "number", "description": "0-1: how sure you are this is a real, complete moment"},
    "moment_why": {"type": "string", "description": "one short sentence: what happens and why it is worth a clip"},
}
REQUIRED = ["category", "factors", "confidence", "moment_why"]


def prompt_part(game: str = "") -> str:
    cats = "\n".join(f"   - {k}: {v[1]}" for k, v in CATEGORIES.items())
    from . import game as _game, learning, memory
    game = game or _game.current()["name"]
    tips = "".join(f"\n   - {f['body']['text']}" for f in memory.insights(("clip", "hook"), game, 3))
    tips = "\n   Advice the creator approved from studied videos (helps to pick start and end; it never raises a score):" + tips if tips else ""
    own = learning.text("clip", game)
    tip = learning.try_text(getattr(learning._now, "t", None), learning.TRY_AREAS)
    own = "".join("\n   " + x for x in (own, tip) if x)
    return f"""MOMENT RATING (be honest and strict; use the same scale every time)
   category = the ONE that fits best, also = 0-2 others:
{cats}
   factors, each 1-10:
   - entertainment: would a stranger enjoy it?
   - intensity: how strong is the action / the reaction?
   - context: is the moment COMPLETE inside the clip - setup, the event / punchline, and the reaction? (cut-off = low)
   - uniqueness: rare and fresh, or seen a hundred times?
   - short_form: does it work ALONE as a Short, understood in 2 seconds?
   A loud sound or an explosion alone is NOT a moment: rate what actually happens and how people react.
   Normal driving, menus, loading, nothing happening = all factors 1-3.
   confidence 0-1. moment_why: one short sentence.{tips}{own}"""


# An average of 5 factors sits 1-2 points under a single "how good is it" score (one middling factor, usually
# uniqueness, pulls it down). Your thresholds (live 9, finished 8) were set on that single-score scale, so the raw
# weighted average is mapped onto it (fitted on clips scored both ways: old 10 -> raw 7.7-8.0, old 9 -> 7.2-8.0).
# (raw weighted, shown score); straight lines in between. Weights and ranking are unchanged.
SCALE = [(1.0, 1.0), (5.0, 5.0), (6.5, 7.0), (7.5, 9.0), (8.3, 10.0), (10.0, 10.0)]


def raw_weighted(f: dict | None) -> float | None:
    """The plain weighted average (25 / 20 / 20 / 15 / 20) of the 5 factors."""
    if not isinstance(f, dict) or not all(isinstance(f.get(k), (int, float)) for k in FACTORS):
        return None
    return sum(max(1.0, min(10.0, float(f[k]))) * w for k, (_, w) in FACTORS.items())


def rescale(raw: float) -> float:
    for (x0, y0), (x1, y1) in zip(SCALE, SCALE[1:]):
        if raw <= x1:
            return y0 + (y1 - y0) * (max(raw, x0) - x0) / (x1 - x0)
    return 10.0


def overall(f: dict | None) -> float | None:
    """The moment's score out of 10: weighted factors, on the same scale as your minimum-score settings."""
    r = raw_weighted(f)
    return None if r is None else round(rescale(r), 1)


def source_of(triggers: list[dict] | None) -> str:
    kinds = []
    for t in triggers or []:
        n = SOURCES.get(t.get("type"), (t.get("type") or "").replace("_", " ").capitalize())
        if n and n not in kinds:
            kinds.append(n)
    return " + ".join(kinds) or "Unknown"


def from_answer(d: dict, triggers=None, start=None, end=None, title=None) -> dict:
    """The moment record kept on a job / candidate."""
    f = d.get("factors") if isinstance(d.get("factors"), dict) else None
    cat = d.get("category") if d.get("category") in CATEGORIES else None
    m = {"category": cat, "also": [x for x in (d.get("also") or []) if x in CATEGORIES and x != cat][:2],
         "factors": {k: int(max(1, min(10, f[k]))) for k in FACTORS} if f and overall(f) is not None else None,
         "overall": overall(f), "weighted": round(raw_weighted(f), 2) if overall(f) is not None else None, "confidence": round(max(0.0, min(1.0, float(d.get("confidence") or 0))), 2) if d.get("confidence") is not None else None,
         "why": (d.get("moment_why") or d.get("why") or d.get("score_reason") or "")[:240],
         "source": source_of(triggers), "at": time.time()}
    if start is not None and end is not None:
        m.update(start=round(float(start), 2), end=round(float(end), 2), duration=round(float(end) - float(start), 1))
    if title:
        m["title"] = title
    return m


# ------------------------------------------------------------------ the rules
def check(m: dict, min_score: float, strict: bool) -> tuple[bool, str]:
    """Category on? Score high enough? Strict: also complete + confident. (Clips YOU asked for skip this.)"""
    if m.get("category") and not enabled(m["category"]):
        return False, f"category '{CATEGORIES[m['category']][0]}' is turned off"
    sc = m.get("overall")
    if sc is None:
        return True, "passed"                            # an old-style answer: the normal score rule decides
    if sc < min_score:
        return False, f"score {sc:g} is under your minimum {min_score:g}/10"
    if strict:
        f = m.get("factors") or {}
        if f.get("context", 10) < 6:
            return False, f"Strict: the moment is not complete in the clip (context {f.get('context')}/10)"
        if (m.get("confidence") is not None) and m["confidence"] < 0.6:
            return False, f"Strict: the AI is not sure it is a real moment (confidence {m['confidence']:.0%})"
        if f.get("intensity", 0) >= 7 and f.get("entertainment", 10) <= 4 and f.get("short_form", 10) <= 4:
            return False, "Strict: loud / intense but nothing really happens"
    return True, "passed"


_WORD = re.compile(r"[a-z0-9ऀ-ॿ]{3,}")
_STOP = {"the", "and", "his", "her", "him", "with", "for", "that", "this", "gta", "game", "streamer", "moment", "when", "into",
         "from", "they", "was", "are", "has", "have", "very", "just", "then", "while", "after", "about", "clip"}


def _words(s: str) -> set[str]:
    return {w for w in _WORD.findall((s or "").lower()) if w not in _STOP}


def similar(a: dict, b: dict) -> float:
    """0-1: how alike two moment descriptions are (same category counts a bit)."""
    wa, wb = _words(a.get("why", "") + " " + (a.get("title") or "")), _words(b.get("why", "") + " " + (b.get("title") or ""))
    if not wa or not wb:
        return 0.0
    j = len(wa & wb) / len(wa | wb)
    return min(1.0, j + (0.15 if a.get("category") and a.get("category") == b.get("category") else 0.0))


def duplicate_of(m: dict, t: float, others: list[tuple[str, dict, float]], near: float = 300.0) -> str | None:
    """A job id when the same event was already clipped: close in time AND described alike, or heavily overlapping."""
    for oid, om, ot in others:
        gap = abs(ot - t)
        if gap < 20:
            return oid
        if gap < near and similar(m, om) >= 0.45:
            return oid
    return None


# ------------------------------------------------------------------ context-aware boundaries
def bounds(bs: float, be: float, words: list[dict], dur: float, hi: float, lo: float = 0.0) -> tuple[float, float]:
    """Widen the AI's start / end a little so the setup and the reaction are in, and never cut a sentence:
    pre-roll / post-roll seconds of context, then move the edges to the nearest pause in speech
    (at most 4 s further). Stays inside 0..dur and at most hi seconds long. words: [{s, e}] same time base."""
    c = cfg()
    ws = sorted((float(w["s"]), float(w["e"])) for w in words or [] if "s" in w and "e" in w)
    a, b = max(0.0, bs - c["pre_roll"]), min(dur, be + c["post_roll"])

    def inside(t):                    # the speech phrase t is in (gaps < 0.45 s join words)
        for i, (s, e) in enumerate(ws):
            if s - 0.05 <= t <= e + 0.05:
                return i
        return None
    i = inside(a)
    if i is not None:
        while i > 0 and ws[i][0] - ws[i - 1][1] < 0.45 and a - ws[i - 1][0] < 4:
            i -= 1
        a = max(0.0, min(a, ws[i][0] - 0.15))
    k = inside(b)
    if k is not None:
        while k < len(ws) - 1 and ws[k + 1][0] - ws[k][1] < 0.45 and ws[k + 1][1] - b < 4:
            k += 1
        b = min(dur, max(b, ws[k][1] + 0.25))
    if b - a > hi:                     # too long: give back pre-roll first, then post-roll (never the moment itself)
        a = min(bs, max(a, b - hi))
        if b - a > hi:
            b = max(be, a + hi)
    if lo and b - a < lo:
        b = min(dur, a + lo)
    return round(a, 2), round(b, 2)
