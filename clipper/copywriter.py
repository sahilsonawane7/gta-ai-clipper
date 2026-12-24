"""COPYWRITER: the text around a clip - title, hashtags, hook, YouTube description, Instagram caption,
caption fixes and thumbnail ideas - written by the provider you picked for each task
(Settings -> AI Providers). Runs in its OWN worker thread, so Gemini keeps analysing the next clip and
FFmpeg keeps rendering while ChatGPT writes.

Only text goes out: the clip's transcript (Gemini's captions), Gemini's notes about the scene, the game,
your channel style and a few trending titles. Never the video.

Rules:
- Gemini's clip analysis already wrote a title / hashtags / hook / captions. If ChatGPT can't answer
  (limit, busy, signed out, turned off), those stay as Gemini wrote them - no new request anywhere.
- Description / Instagram caption / thumbnail ideas routed to ChatGPT then wait ("pending") and are
  retried by themselves when ChatGPT works again - unless YOU set "When ChatGPT can't answer" to
  "Ask Gemini instead".
- No OpenAI API billing exists in this app; nothing is bought.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time

from .core import CFG, DATA, STATE, log

TASKS = {   # id: (label, default provider, burned into the video?)
    "title": ("Video title", "chatgpt", False),
    "description": ("YouTube description", "chatgpt", False),
    "instagram": ("Instagram caption", "chatgpt", False),
    "hashtags": ("Hashtags", "chatgpt", False),
    "hook": ("Hook text", "chatgpt", True),
    "caption_fix": ("Caption correction", "chatgpt", True),
    "thumb_ideas": ("Thumbnail concepts", "chatgpt", False),
}
EXTRA = ("description", "instagram", "thumb_ideas")       # not made by Gemini's clip analysis
WAIT_S = 180                                              # a clip waits at most this long for its text, then renders
_busy: set[str] = set()                                   # clips being written right now (no double requests)
_lock = threading.Lock()


def cfg() -> dict:
    return CFG.get("ai_providers", {})


def provider(task: str) -> str:
    return "gemini" if cfg().get(task, TASKS[task][1]) == "gemini" else "chatgpt"


def enabled() -> bool:
    return cfg().get("copy_enabled", True) is not False


# ------------------------------------------------------------------ what we send
def _context(j: dict) -> dict:
    ai = j.get("ai") or {}
    caps = j.get("captions") or []
    game = (j.get("game") or {}).get("name") or "the game"
    lines, cur, spk = [], [], None
    for w in caps:
        if w.get("spk") != spk and cur:
            lines.append(f"{spk or 'streamer'}: {' '.join(cur)}")
            cur = []
        spk = w.get("spk")
        cur.append(w["w"])
    if cur:
        lines.append(f"{spk or 'streamer'}: {' '.join(cur)}")
    top = []
    try:
        from . import understand
        t = understand.cached_trends(game)                             # the cached file only: no network here
        top = [x["title"] for x in (t.get("top_48h") or [])[:8] if x.get("title")]
        top += [x["title"] for x in (t.get("mine") or [])[:5] if x.get("title")]
    except Exception:  # noqa: BLE001
        pass
    w = j.get("window") or {}
    return {"game": game, "game_tags": (j.get("game") or {}).get("hashtags", [])[:2],
            "duration": round((w.get("end", 0) - w.get("start", 0)), 1),
            "lines": lines, "words": [x["w"] for x in caps],
            "mood": ai.get("mood"), "event": ai.get("game_event"), "why": ai.get("score_reason"),
            "beats": [m.get("why") for m in ai.get("moments") or [] if m.get("why")][:3],
            "draft": {"title": (ai.get("gemini_text") or ai).get("title"), "hook": (ai.get("gemini_text") or ai).get("hook"),
                      "hashtags": (ai.get("gemini_text") or ai).get("hashtags")},
            "trends": top}


def _schema(tasks: list[str]) -> dict:
    p = {
        "title": {"type": "string", "description": "YouTube Shorts title, max 70 characters"},
        "hashtags": {"type": "array", "items": {"type": "string"}, "description": "5-8 hashtags, each starting with #"},
        "hook": {"type": "string", "description": "2-3 word opening label in CAPS"},
        "description": {"type": "string", "description": "2-3 short lines for the YouTube description, no hashtags, no links"},
        "instagram": {"type": "string", "description": "Instagram Reels caption: 1-3 lines then 5-10 hashtags"},
        "thumb_ideas": {"type": "array", "items": {"type": "object", "properties": {
            "idea": {"type": "string", "description": "what the thumbnail shows"},
            "text": {"type": "string", "description": "max 4 words of text on the image"}}, "required": ["idea", "text"]}},
        "caption_fixes": {"type": "array", "description": "only clear speech-to-text mistakes; [] if all fine",
                          "items": {"type": "object", "properties": {"i": {"type": "integer"}, "text": {"type": "string"}},
                                    "required": ["i", "text"]}},
    }
    keys = [("caption_fixes" if t == "caption_fix" else t) for t in tasks]
    return {"type": "object", "properties": {k: p[k] for k in keys}, "required": keys}


def _prompt(c: dict, tasks: list[str]) -> str:
    s = CFG["streamer"]
    want = []
    if "title" in tasks:
        want.append("title: catchy and honest to what really happens, max 70 characters, in the channel's style, 1-2 emoji at the end")
    if "hashtags" in tasks:
        want.append(f"hashtags: 5-8, these first: {' '.join(c['game_tags']) or '(none)'}, then fitting ones; no spaces inside a tag")
    if "hook" in tasks:
        want.append("hook: 2-3 words in CAPS shown in the first second (e.g. NO WAY, HE DID WHAT)")
    if "description" in tasks:
        want.append("description: 2-3 short lines about the moment (no hashtags, no links - they are added separately)")
    if "instagram" in tasks:
        want.append("instagram: a Reels caption, 1-3 lines, then 5-10 hashtags")
    if "thumb_ideas" in tasks:
        want.append("thumb_ideas: 3 different thumbnail concepts (what is shown + max 4 words of text)")
    if "caption_fix" in tasks:
        want.append("caption_fixes: look at the numbered caption words; fix ONLY clear speech-to-text mistakes or spelling, "
                    f"in the same script ({s.get('caption_script', 'as written')}); same meaning, never add words, keep *** as it is; "
                    "return [] when nothing needs fixing")
    numbered = " ".join(f"{i}:{w}" for i, w in enumerate(c["words"])) if "caption_fix" in tasks else ""
    return f"""You write the packaging for one YouTube Short by {s['handle']} ({c['game']}).
Audience language: {s.get('language', 'Hindi')} (Hinglish is fine). Clip length: {c['duration']} s.

What happens (Gemini watched and heard it): mood {c['mood']}, game event {c['event']}. {c['why'] or ''}
Beats: {'; '.join(c['beats']) or '-'}

What is said:
{chr(10).join(c['lines']) or '(no speech)'}

Gemini's draft - title: {c['draft']['title']!r}, hook: {c['draft']['hook']!r}, hashtags: {c['draft']['hashtags']}
Titles that work right now for this game / on the channel: {' | '.join(c['trends']) or '-'}
{('Numbered caption words: ' + numbered) if numbered else ''}

Write:
- {(chr(10) + '- ').join(want)}
Never invent things that are not in the clip."""


# ------------------------------------------------------------------ run
def _gemini_extra(c: dict, tasks: list[str]) -> dict:
    from . import understand
    if cfg().get("gemini_enabled", True) is False:
        raise understand.AIKeyProblem("Gemini is turned off")
    return understand.ask_json(_prompt(c, tasks), _schema(tasks), temperature=0.6, lite_first=True)


def write(jid: str, burned: bool, only: list[str] | None = None) -> dict:
    """Writes the text for one clip. burned=True: also hook + caption fixes (before the render).
    only: just these tasks (a retry). Returns the job's new "copy" block."""
    from . import captionai, chatgpt, jobs, understand
    with _lock:
        if jid in _busy:
            return {"busy": True}
        _busy.add(jid)
    try:
        j = jobs.load(jid)
        if not j:
            return {}
        ai = dict(j.get("ai") or {})
        if "gemini_text" not in ai:                       # Gemini's own words, kept for good
            ai["gemini_text"] = {"title": ai.get("title"), "hook": ai.get("hook"), "hashtags": ai.get("hashtags"),
                                 "model": ai.get("_model")}
        cp = dict(j.get("copy") or {})
        by = dict(cp.get("by") or {})
        tasks = [t for t in (only or TASKS) if burned or not TASKS[t][2]]
        # ---- Dual AI captions: Gemini + ChatGPT write options, one reviews, repeats are filtered (captionai.py)
        dual, covered = None, []
        if "title" in tasks and captionai.enabled():
            STATE.prog(jid, "Gemini + ChatGPT are writing caption options")
            try:
                dual = captionai.run(jid, dict(j, ai=ai))
            except Exception as e:  # noqa: BLE001
                log.warning("Dual captions failed for %s: %s", jid, str(e)[:200])
            if dual and dual.get("final"):
                covered = [t for t in ("title", "hashtags", "hook", "description", "instagram") if t in tasks]
                tasks = [t for t in tasks if t not in covered]
        chat = [t for t in tasks if provider(t) == "chatgpt"]
        gem = [t for t in tasks if provider(t) == "gemini"]
        ctx = _context(dict(j, ai=ai))
        now = time.time()
        gm = ai["gemini_text"].get("model") or "gemini"
        for t in gem:                                     # Gemini's analysis already made these
            if t not in EXTRA:
                by[t] = {"p": "gemini", "m": gm, "at": now}
        pending, err, res = [], None, {}
        if chat:
            if chatgpt.usable() and chatgpt.enabled():
                try:
                    STATE.prog(jid, "ChatGPT is writing the " + ", ".join(TASKS[t][0].lower() for t in chat))
                    res = chatgpt.ask_json(_prompt(ctx, chat), _schema(chat), task="copy")
                    m = res.pop("_model", "chatgpt:?").split(":", 1)[1]
                    for t in chat:
                        by[t] = {"p": "chatgpt", "m": m, "at": time.time()}
                except chatgpt.ChatGPTError as e:
                    err = f"ChatGPT: {e}"
            else:
                st = chatgpt.status()
                err = ("ChatGPT is turned off" if not chatgpt.enabled() else
                       "ChatGPT not connected" if not st["connected"] else
                       "ChatGPT usage limit reached" if st["state"] in ("limit", "limit_retry") else
                       "ChatGPT plan usage not authorised" if not st["plan_usage"] else f"ChatGPT: {st['text']}")
            if err:
                for t in chat:
                    if t not in EXTRA:                     # keep Gemini's (already made, no new request)
                        if not (cp.get("by") or {}).get(t, {}).get("p") == "chatgpt":
                            by[t] = {"p": "gemini", "m": gm, "at": now, "note": err + " - kept Gemini's"}
                        if not TASKS[t][2]:
                            pending.append(t)              # title / hashtags: try ChatGPT again later
                    else:
                        pending.append(t)
                if cfg().get("when_unavailable", "wait") == "gemini":
                    ext = [t for t in pending if t in EXTRA]
                    if ext:
                        try:
                            r = _gemini_extra(ctx, ext)
                            gmm = r.pop("_model", "gemini")
                            res.update(r)
                            for t in ext:
                                by[t] = {"p": "gemini", "m": gmm, "at": time.time(), "note": err + " - asked Gemini (your setting)"}
                            pending = [t for t in pending if t not in ext]
                        except Exception as e:  # noqa: BLE001
                            err += f"; Gemini: {str(e)[:80]}"
        ext_g = [t for t in gem if t in EXTRA]
        if ext_g:
            try:
                r = _gemini_extra(ctx, ext_g)
                gmm = r.pop("_model", "gemini")
                res.update(r)
                for t in ext_g:
                    by[t] = {"p": "gemini", "m": gmm, "at": time.time()}
            except Exception as e:  # noqa: BLE001
                pending += ext_g
                err = (err + "; " if err else "") + f"Gemini: {str(e)[:100]}"
        # ---- apply
        upd = {}
        late = burned and not (jobs.load(jid) or {}).get("writing")
        if late:                                          # it rendered meanwhile (took too long): text-only fields now
            burned = False
            for t in ("hook", "caption_fix"):
                if t in by and by[t].get("p") == "chatgpt":
                    by[t]["note"] = "came after the render started - not used"
        if covered:
            f, pkg, rw = dual["final"], dual.get("pkg") or {}, dual.get("reviewer") or {}
            at = time.time()
            mk = lambda p, m, **kw: dict({"p": p, "m": m, "at": at}, **kw)  # noqa: E731
            rnote = {"review": "+".join(dual.get("judges") or []) or None, "style": f["style"]}
            ai["title"] = f["title"].strip()[:100]
            by["title"] = mk(f["p"], f.get("m"), **rnote)
            if burned and f.get("hook") and "hook" in covered:
                ai["hook"] = f["hook"][:40]
                by["hook"] = mk(f["p"], f.get("m"), **rnote)
            if pkg.get("hashtags"):
                ai["hashtags"] = pkg["hashtags"][:10]
                by["hashtags"] = mk(rw.get("p"), rw.get("m"))
            for k in ("description", "instagram", "tiktok"):
                if pkg.get(k):
                    cp[k] = pkg[k]
                    by[k] = mk(rw.get("p"), rw.get("m"))
            cp["captions"] = {k: dual.get(k) for k in ("final", "options", "reviewer", "judges", "writers", "why", "errors", "seconds", "frames", "at", "avoided")}
            captionai.remember(jid, jobs.load(jid) or j, dual)
        if res.get("title"):
            ai["title"] = res["title"].strip()[:100]
        if res.get("hashtags"):
            own = [h for h in ctx["game_tags"]]
            tags = ["#" + h.strip().lstrip("#").replace(" ", "") for h in res["hashtags"] if h.strip().lstrip("#")]
            ai["hashtags"] = own + [h for h in tags if h.lower() not in {o.lower() for o in own}][:10]
        if burned and res.get("hook"):
            ai["hook"] = res["hook"].strip().upper()[:40]
        if burned and "caption_fixes" in res:
            caps = [dict(w) for w in j.get("captions") or []]
            if not j.get("captions_gemini"):
                upd["captions_gemini"] = j.get("captions") or []
            sw, n = understand._swears(), 0
            for f in res.get("caption_fixes") or []:
                i, t = f.get("i"), (f.get("text") or "").strip()
                if isinstance(i, int) and 0 <= i < len(caps) and t and len(t) <= 3 * len(caps[i]["w"]) + 12 and not re.search(r"\w\*+\w|^\w\*$", caps[i]["w"]):
                    if t != caps[i]["w"]:
                        caps[i]["w"] = understand.star(t, sw)
                        n += 1
            upd["captions"] = caps
            cp["caption_fixes"] = n
        for k in ("description", "instagram"):
            if res.get(k):
                cp[k] = res[k].strip()
        if res.get("thumb_ideas"):
            cp["thumb_ideas"] = [{"idea": x.get("idea", ""), "text": x.get("text", "")} for x in res["thumb_ideas"][:5]]
        prev = set(cp.get("pending") or [])
        done = {t for t in tasks if t not in pending} | set(covered)
        left = sorted((prev - done) | set(pending))
        cp.update(by=by, pending=left, error=err if left else None, at=time.time(), key=_key(ctx),
                  tries=(int(cp.get("tries") or 0) + 1) if (left and not burned) else 0)
        upd.update(ai=ai, copy=cp)
        if burned:
            upd.update(writing=False, status="Rendering the Short...")
        jobs.update(jid, **upd)
        log.info("Copy %s: %s%s", jid, ", ".join(f"{t}={by[t]['p']}" for t in list(covered) + tasks if t in by),
                 f" (pending: {', '.join(pending)} - {err})" if pending else "")
        return cp
    finally:
        _busy.discard(jid)
        STATE.prog(jid)


def _key(ctx: dict) -> str:
    return hashlib.sha1(json.dumps([ctx["words"], ctx["game"], cfg()], sort_keys=True, default=str).encode()).hexdigest()[:12]


def needed() -> bool:
    return enabled()


# ------------------------------------------------------------------ worker
def worker(stop: threading.Event):
    """Own thread: clips waiting for their text (before the render), then gentle retries of pending text."""
    from . import chatgpt, jobs
    last_retry = 0.0
    while not stop.is_set():
        try:
            js = sorted([j for j in jobs.all_jobs() if j.get("state") == "rendering" and j.get("writing")],
                        key=lambda j: j.get("created", 0))
            for j in js:
                write(j["id"], burned=True)
            if not js and time.time() - last_retry > 60 and chatgpt.usable() and chatgpt.enabled():
                last_retry = time.time()
                for j in sorted(jobs.all_jobs(), key=lambda j: -j.get("created", 0)):
                    p = (j.get("copy") or {}).get("pending")
                    if j.get("state") == "ready" and p and j["id"] not in _busy and int((j.get("copy") or {}).get("tries") or 0) < 3:
                        write(j["id"], burned=False, only=[t for t in p if not TASKS[t][2]])
                        break                              # one per minute: gentle on your plan
        except Exception as e:  # noqa: BLE001
            log.warning("Copy writer: %s", str(e)[:200])
        stop.wait(1)
