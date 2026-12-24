"""Two separate rule sets - never mixed:

  [finished]      Clip Generation Settings   -> pasted links + uploaded files (finished streams, long videos)
  [live_filter]   Live Clip Quality Filter   -> clips made automatically WHILE you stream

Candidates are scored by the same Gemini step as always. A candidate that does not pass is never rendered:
its job ends in state "skipped" with the reason (Queue page). Clips YOU ask for (F9, Clip It Now, Mark)
are never blocked by the live filter.
"""
from __future__ import annotations

import time

from .core import CFG, STATE

QUANTITIES = ["auto", "3", "5", "10", "15", "20", "custom"]
USER_TRIGGERS = {"hotkey", "manual", "mark"}
FINAL = ("ready", "failed", "ai_failed", "cancelled", "skipped")   # a job in one of these is finished


# ------------------------------------------------------------------ finished videos
def finished_prefs() -> dict:
    c = CFG.get("finished", {})
    q = str(c.get("quantity", "auto"))
    if q not in QUANTITIES:
        q = "auto"
    count = None if q == "auto" else int(c.get("custom_count", 8)) if q == "custom" else int(q)
    return {"quantity": q, "count": count, "custom_count": int(c.get("custom_count", 8)),
            "min_seconds": float(c.get("min_seconds", 18)), "max_seconds": float(c.get("max_seconds", 75)),
            "avoid_duplicates": bool(c.get("avoid_duplicates", True)), "min_score": float(c.get("min_score", 6)),
            "strict": bool(c.get("strict", False)), "make_weak": bool(c.get("make_weak", True))}


def legacy_prefs(max_clips) -> dict:
    """The after-stream scan + the command line keep the old rules (they are not 'Clip It' on a finished video)."""
    return {"quantity": "fixed", "count": max_clips, "min_seconds": 18.0, "max_seconds": 75.0, "avoid_duplicates": True,
            "min_score": float(CFG.get("highlights", {}).get("min_score", 6)), "gate": False}


# ------------------------------------------------------------------ live
def live_prefs() -> dict:
    c, m = CFG.get("live_filter", {}), CFG["moment"]
    return {"min_score": float(c.get("min_score", 9)), "strict": bool(c.get("strict", True)),
            "cooldown_seconds": float(c.get("cooldown_seconds", 120)), "avoid_duplicates": bool(c.get("avoid_duplicates", True)),
            "min_seconds": float(m.get("tight_min_seconds", 12)), "max_seconds": float(m.get("tight_max_seconds", 30))}


# ------------------------------------------------------------------ live clip generation limit (per stream)
LIMIT_OPTIONS = ("5", "10", "15", "20", "30", "50", "custom", "unlimited")
_limit_told: set[str] = set()


def live_limit() -> int | None:
    """Max clips the app makes BY ITSELF per live stream (None = unlimited). Read every time: change it live."""
    c = CFG.get("live_filter", {})
    q = str(c.get("max_clips", "unlimited"))
    if q == "unlimited" or q not in LIMIT_OPTIONS:
        return None
    if q == "custom":
        return max(1, int(c.get("custom_max_clips", 25)))
    return int(q)


def live_session_counts(all_jobs: list[dict], url: str | None = None) -> dict:
    """This stream's automatic live clips: made (ready) and in the making (passed, not finished yet)."""
    url = url if url is not None else (STATE.stream_url or "")
    mine = [j for j in all_jobs if j.get("source") == "live" and not is_user_clip(j) and not j.get("force_render")
            and j.get("gate") == "passed" and (j.get("stream_url") or "") == url]
    made = sum(1 for j in mine if j.get("state") == "ready")
    busy = sum(1 for j in mine if j.get("state") in ("rendering", "copying"))
    lim = live_limit()
    return {"made": made, "in_progress": busy, "limit": lim, "mode": "Unlimited" if lim is None else "Limited",
            "remaining": None if lim is None else max(0, lim - made - busy), "reached": lim is not None and made + busy >= lim}


def is_user_clip(j: dict) -> bool:
    return any(t.get("type") in USER_TRIGGERS for t in j.get("triggers") or [])


def lengths_for(j: dict) -> tuple[float, float]:
    """Min / max seconds for this clip - from its OWN workflow's settings."""
    if j.get("source") == "live":
        p = live_prefs()
        return p["min_seconds"], p["max_seconds"]
    gp = j.get("gen_prefs") or {}
    if gp:
        return float(gp.get("min_seconds", 18)), float(gp.get("max_seconds", 75))
    m = CFG["moment"]                                   # after-stream scan / old clips: as before
    return float(m.get("tight_min_seconds", 12)), float(m.get("tight_max_seconds", 30))


def live_gate(j: dict, score: float, all_jobs: list[dict]) -> tuple[bool, str]:
    """Live only. True = render it. False = skip it (with the reason)."""
    p = live_prefs()
    if is_user_clip(j) or j.get("force_render"):
        return True, "asked for by you"
    if p["strict"] and score < p["min_score"]:
        return False, f"score {score:g} is under your minimum {p['min_score']:g}/10"
    lc = live_session_counts(all_jobs, j.get("stream_url") or "")
    if lc["reached"]:
        url = j.get("stream_url") or ""
        if url not in _limit_told:
            _limit_told.add(url)
            STATE.event(f"Live clip limit reached ({lc['limit']} clips this stream). Still recording and watching - "
                        f"new moments are not rendered. Raise the limit in Live Clip Generation Limit to continue.", "info")
        return False, f"live clip limit reached ({lc['made'] + lc['in_progress']}/{lc['limit']} this stream)"
    _limit_told.discard(j.get("stream_url") or "")
    T = j.get("moment_ts")
    if T is None:
        return True, "passed"
    same = [o for o in all_jobs if o["id"] != j["id"] and o.get("source") == "live" and o.get("moment_ts") is not None
            and (o.get("stream_url") or "") == (j.get("stream_url") or "") and o.get("gate") == "passed"
            and o.get("state") not in ("cancelled", "skipped")]
    if p["avoid_duplicates"]:
        reach = max(60.0, p["max_seconds"] + 15)
        for o in same:
            if abs(o["moment_ts"] - T) < reach:
                return False, f"same moment as a clip already made ({abs(o['moment_ts'] - T):.0f} s apart)"
    if p["cooldown_seconds"] > 0:
        for o in same:
            if is_user_clip(o):
                continue
            gap = abs(o["moment_ts"] - T)
            if gap < p["cooldown_seconds"]:
                return False, f"cooldown: the last clip was {gap:.0f} s earlier (cooldown {p['cooldown_seconds']:g} s)"
    return True, "passed"


def clamp_window(window: dict, caps: list[dict], lo: float, hi: float, raw_dur: float | None,
                 focus: tuple[float, float] | None = None) -> tuple[dict, list[dict]]:
    """Keep the clip between lo and hi seconds. Captions are relative to the window start, so they move with it."""
    s, e = float(window["start"]), float(window["end"])
    if e - s > hi + 0.5:
        if focus:                                         # keep the part Gemini said matters, centred
            mid = s + (focus[0] + focus[1]) / 2
        else:
            mid = s + (e - s) * 0.45
        ns = max(s, min(e - hi, mid - hi / 2))
        s2, e2 = ns, ns + hi
    elif e - s < lo - 0.5:
        need = lo - (e - s)
        top = raw_dur if raw_dur else e + need
        e2 = min(top, e + need * 0.6)
        s2 = max(0.0, s - (lo - (e2 - s)))
        e2 = min(top, max(e2, s2 + lo))
    else:
        return window, caps
    shift = s - s2                                        # captions: new times = old + shift
    out = []
    for w in caps:
        a, b = w["s"] + shift, w["e"] + shift
        if b > 0 and a < e2 - s2:
            out.append(dict(w, s=round(max(0.0, a), 2), e=round(min(e2 - s2, b), 2)))
    return {"start": round(s2, 2), "end": round(e2, 2)}, out


# ------------------------------------------------------------------ dashboard numbers
def live_stats(all_jobs: list[dict]) -> dict:
    p = live_prefs()
    url = STATE.stream_url or ""
    lamp = (STATE.lamps.get("chat") or ("off", ""))
    live = lamp[0] in ("green", "yellow")             # the chat reader runs only while you are live on YouTube
    mine = [j for j in all_jobs if j.get("source") == "live" and not is_user_clip(j)
            and (not url or (j.get("stream_url") or "") == url) and j.get("created", 0) > time.time() - 12 * 3600]
    scored = [j for j in mine if j.get("score") is not None]
    passed = [j for j in scored if j.get("gate") == "passed"]
    skipped = [j for j in mine if j.get("state") == "skipped"]
    waiting = [j for j in mine if j.get("state") in ("saving", "copying", "listening", "thinking", "waiting_ai")]
    thr = f"{p['min_score']:g}/10" + ("" if p["min_score"] >= 10 else f" or 10/10")
    if not live:
        msg = "Not live right now. The filter starts with your next stream."
    elif not passed:
        msg = f"No {thr} highlights found yet. Still monitoring your stream." if p["strict"] else \
              "No clips yet. Still monitoring your stream."
    else:
        msg = f"{len(passed)} clip{'s' if len(passed) != 1 else ''} passed this stream. Still monitoring."
    best = max((j.get("score") or 0 for j in scored), default=None)
    return {"live": live, "scored": len(scored), "passed": len(passed), "skipped": len(skipped), "waiting": len(waiting),
            "best": best, "message": msg,
            "recent_skips": [{"score": j.get("score"), "why": j.get("gate_reason", "")} for j in
                             sorted(skipped, key=lambda j: -j.get("created", 0))[:3]]}
