"""TRENDS: what you make, which games get attention, what to post next, which of your own footage fits, what worked.

Everything learned goes into the Intelligence Memory (memory.py). Three kinds of data are never mixed into one number:
  your clips      made by this app (category, score, scene notes)
  your channel    your own YouTube numbers (your login)
  games           Steam's public charts and store lists, official PlayStation / Xbox news, PC Gamer headlines

Other channels: found by YouTube's own search (scout.py) or added by you, with AI notes about single videos. Their statistics, rankings and
scores are NOT collected: YouTube only allows that for accepted apps. See COMPETITOR_STATS and
docs/youtube-approval-plan.md.

Research only runs while nothing else does (why_busy()): never while you are live, recording, making clips or uploading.
Gemini is only asked on its lite models, at most AI_PER_DAY questions a day for both AIs together.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import statistics
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from . import jobs, memory, moments
from .core import CFG, STATE, log

COMPETITOR_STATS = False            # stays False until Google has accepted the app (collector goes on memory.youtube_public)
AI_PER_DAY = 12
DAY = 86400
EVERY = {"channel": DAY / 2, "games": DAY, "news": DAY / 2, "learn": DAY / 2, "finds": DAY / 2, "review": DAY / 3, "ideas": 7 * DAY}
LABEL = {"channel": "Your channel", "games": "Games (Steam)", "news": "Gaming news + topics",
         "learn": "Results of your Shorts", "finds": "Finding popular videos", "review": "Studying a found video", "ideas": "Content ideas"}
REGIONS = {"global": "Global", "in": "India", "us": "United States"}
FEEDS = [("PlayStation Blog", "https://blog.playstation.com/feed/"), ("Xbox Wire", "https://news.xbox.com/en-us/feed/"),
         ("PC Gamer", "https://www.pcgamer.com/rss/")]
engine = None                       # set by the app
_run = threading.Lock()
now_doing = ""


class Busy(Exception):
    """The PC or the AIs are needed for your stream / clips: research waits."""


# ------------------------------------------------------------------ only when idle
def live_now() -> str:
    """You are live or recording: nothing heavy may start."""
    cap = getattr(engine, "cap", None)
    if cap is not None:
        if getattr(cap, "recording", False):
            return "your stream is being recorded"
        find = getattr(cap, "current_video", None)
        if callable(find) and find():
            return "you are live"
    if getattr(engine, "mode", "") == "obs" and STATE.lamps.get("replay", ("",))[0] == "green":
        return "OBS is recording"
    from . import gamemode
    return gamemode.why()


def why_busy() -> str:
    live = live_now()
    if live:
        return live
    from . import offline
    if offline.busy():
        return "a finished video is being processed"
    for j in jobs.all_jobs():
        if j.get("source") == "zztest":
            continue
        if j.get("state") in ("saving", "copying", "listening", "thinking", "waiting_ai", "rendering"):
            return "clips are being made"
        if j.get("state") == "ready" and j.get("upload_state") == "uploading":
            return "a clip is uploading"
    return ""


def _gate():
    w = why_busy()
    if w:
        raise Busy(w)


# ------------------------------------------------------------------ helpers
def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (game news reader)"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read(8_000_000)


def slug(t: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (t or "").lower()).strip("-")[:80]


def game_key(t: str | None) -> str:
    """'Grand Theft Auto VI' and 'GTA 6' are the same game."""
    return re.sub(r"-vi$", "-6", re.sub(r"-v$", "-5", slug(t).replace("grand-theft-auto", "gta"))).replace("gta6", "gta-6")


def ai_used() -> int:
    return len(memory.observations("ai_call", since=time.time() - DAY))


def _count_ai(p: str):
    if ai_used() >= AI_PER_DAY:
        raise Busy(f"today's {AI_PER_DAY} research questions are used up")
    memory.observe("ai_call", [(p, {})], "app", slot=f"{time.time():.4f}")


def _ask(prompt: str, schema: dict, only: str | None = None) -> tuple[dict, str]:
    """Gemini answers, ChatGPT when Gemini can't (only=: exactly that one). -> (answer, "provider:model")"""
    from . import captionai
    errs = []
    for p in [only] if only else ["gemini", "chatgpt"]:
        _gate()
        if not (captionai._gemini_ok() if p == "gemini" else captionai._chatgpt_ok()):
            errs.append(f"{p} not available")
            continue
        _count_ai(p)
        try:
            d, who = captionai._ask(p, prompt, schema, None, 0.4, "trends")
            memory.keep_record(now_doing or "research", f"{who['p']}:{who['m']}", prompt, d)
            return d, f"{who['p']}:{who['m']}"
        except Exception as e:  # noqa: BLE001
            errs.append(f"{p}: {str(e)[:120]}")
    raise RuntimeError("; ".join(errs))


S = {"type": "string"}
INT = {"type": "integer"}


def _obj(**p) -> dict:
    return {"type": "object", "properties": p, "required": list(p)}


def _arr(x) -> dict:
    return {"type": "array", "items": x}


def _enum(*x) -> dict:
    return {"type": "string", "enum": list(x)}


def _pick(nums, items: list) -> list:
    """The items an AI pointed at; numbers that don't exist are ignored."""
    return [items[i] for i in dict.fromkeys(nums or []) if isinstance(i, int) and 0 <= i < len(items)]


def _conf(n: int) -> str:
    return "High" if n >= 15 else "Medium" if n >= 5 else "Low"


def _recent(f: dict, days: float = 8) -> bool:
    return time.time() - f["last_seen"] < days * DAY


# ------------------------------------------------------------------ 1. your channel
def my_clips() -> list[dict]:
    """Every moment this app found in your own footage."""
    out = []
    for j in jobs.all_jobs():
        ai, m = j.get("ai") or {}, j.get("moment") or {}
        if j.get("source") == "zztest" or not ai:
            continue
        cat = m.get("category")
        out.append({"id": j["id"], "game": (j.get("game") or {}).get("name") or "", "cat": cat,
                    "label": moments.CATEGORIES[cat][0] if cat in moments.CATEGORIES else "Not sorted",
                    "title": (j.get("edits") or {}).get("title") or ai.get("title") or "",
                    "why": m.get("why") or ai.get("score_reason") or "", "event": ai.get("game_event") or "",
                    "said": " ".join(w.get("w", "") for w in j.get("captions") or [])[:300], "score": j.get("score"),
                    "state": j.get("state"), "rejected": j.get("approved") is False, "youtube_id": j.get("youtube_id"),
                    "created": j.get("created") or 0, "raw": j.get("raw")})
    return out


def my_videos() -> list[dict]:
    """Your public Shorts and videos with their latest numbers (live streams and private ones don't count)."""
    from . import analytics, game
    out = []
    for vid, v in (analytics._load().get("videos") or {}).items():
        p, kind = v.get("points") or [], analytics._kind(v)
        if v.get("privacy") == "public" and not v.get("gone") and p and kind != "live":
            k = game.match_text(v.get("title", ""))[0]
            out.append({"id": vid, "title": v.get("title", ""), "kind": kind, "game": game.info(k)["name"] if k else "", "views": p[-1]["views"], "likes": p[-1]["likes"],
                        "comments": p[-1]["comments"], "at": v.get("uploaded") or 0})
    return out


def channel_numbers() -> dict:
    """Plain counting, no AI: what you make, and how the published ones do."""
    clips, vids = my_clips(), {v["id"]: v for v in my_videos()}

    def group(key):
        g = {}
        for c in clips:
            x = g.setdefault(c[key] or "Unknown", {"clips": 0, "views": []})
            x["clips"] += 1
            if c["youtube_id"] in vids:
                x["views"].append(vids[c["youtube_id"]]["views"])
        return [{"name": k, "clips": x["clips"], "share": round(100 * x["clips"] / len(clips)), "published": len(x["views"]),
                 "views": sum(x["views"]), "avg_views": round(sum(x["views"]) / len(x["views"])) if x["views"] else None,
                 "confidence": _conf(len(x["views"]))} for k, x in sorted(g.items(), key=lambda kv: -kv[1]["clips"])]
    return {"clips": len(clips), "games": group("game"), "categories": group("label"),
            "public_shorts": sum(v["kind"] == "short" for v in vids.values()),
            "public_videos": sum(v["kind"] != "short" for v in vids.values())}


def _own_analytics() -> str:
    from . import ytanalytics
    if not ytanalytics.connected():
        return ""
    end = time.strftime("%Y-%m-%d")
    r = ytanalytics.report(time.strftime("%Y-%m-%d", time.localtime(time.time() - 365 * DAY)), end)
    d = r["report"]
    if not d or r["status"]["state"] != "ok":
        return f", YouTube Analytics: {r['status']['text'][:120]}"
    final = time.strftime("%Y-%m-%d", time.localtime(time.time() - 4 * DAY))        # YouTube still changes the last days
    for x in d["days"]:
        if x["day"] < final:
            memory.observe("own_day", [("channel", {k: v for k, v in x.items() if k != "day"})], "youtube_own", slot=x["day"],
                           at=time.mktime(time.strptime(x["day"], "%Y-%m-%d")))
    memory.observe("own_watch", [(v["video"], {k: x for k, x in v.items() if k != "video"}) for v in d["videos"]], "youtube_own")
    return f", {len(d['days'])} days of YouTube Analytics"


def trusted_notes() -> tuple[list[str], str]:
    """What you trusted about your own videos (for the channel summary) + a fingerprint that changes with it ("" = nothing trusted)."""
    al = sorted((f for k in ("video", "video_tip", "video_guess") for f in memory.findings(k, limit=5000)
                 if f["trust"] == "trusted" and f["body"].get("own")), key=lambda f: -f["last_seen"])
    sig = "|".join(sorted(f"{f['id']}:{f['title']}:{json.dumps(f['body'], sort_keys=True)}" for f in al))
    text = [{"video": "Video: ", "video_tip": "Tip: ", "video_guess": "Unproven idea: "}[f["kind"]] + str(f["body"].get("short") or f["body"].get("text") or f["title"]) for f in al]
    return text, hashlib.sha1(sig.encode()).hexdigest() if al else ""


def job_channel() -> str:
    extra = _own_analytics()
    notes, sig = trusted_notes()
    clips, num = my_clips(), channel_numbers()
    vids = my_videos()
    key = hashlib.sha1(",".join(sorted([c["id"] for c in clips] + [v["id"] for v in vids])).encode()).hexdigest()
    old = next(iter(memory.findings("niche", None)), None)
    if not clips or (old and old["body"].get("based_on") == key and old["body"].get("trusted_sig", "") == sig):
        return f"{len(clips)} moments, nothing new{extra}"
    look = sorted(clips, key=lambda c: -c["created"])[:120]
    lst = "\n".join(f"{i}. [{c['game']}] {c['label']}: {c['title']} - {c['why'][:110]}" for i, c in enumerate(look))
    d, who = _ask(f"""These are the gameplay moments a gaming creator recorded (found by their own clipping tool):
{lst}

The creator's public videos (oldest ones may be from an earlier phase):
{chr(10).join(f"- {time.strftime('%b %Y', time.localtime(v['at']))}, {v['kind']}, {v['views']} views: {v['title'][:90]}" for v in sorted(vids, key=lambda v: -v['at'])[:60]) or "-"}

Notes about their own videos that the creator approved:
{chr(10).join('- ' + x[:200] for x in notes[:15]) or '-'}

Describe what this creator really makes. main: the main niche in 2-6 words. summary: 2 plain sentences (moments AND public videos).
subs: 3-8 specific sub-niches you can SEE in the list (your own words, no fixed categories); for each, the numbers of ALL
moments that belong to it. Only use what is in the list. Plain English.""",
                  _obj(main=S, summary=S, subs=_arr(_obj(name=S, moments=_arr(INT)))))
    subs = []
    for s in d["subs"]:
        ids = [c["id"] for c in _pick(s["moments"], look)]
        if len(ids) >= 2:
            subs.append({"name": s["name"][:60], "moments": len(ids), "share": round(100 * len(ids) / len(look)),
                         "confidence": _conf(len(ids)), "examples": ids[:6]})
    memory.learn("niche", "my-channel", d["main"][:80],
                 {"summary": d["summary"][:500], "subs": sorted(subs, key=lambda s: -s["moments"]), "looked_at": len(look),
                  "games": num["games"], "categories": num["categories"], "based_on": key, "trusted_sig": sig}, who, "your own clips")
    return f"{len(clips)} moments, niche updated{extra}"


# ------------------------------------------------------------------ 2. games
def stage_of(o: dict) -> str:
    """From Steam's own ranks (this week against last week) and the lists the game is on."""
    r, last = o.get("rank"), o.get("last_week") or 0
    if r and last > 0:
        if last - r >= max(3, 0.15 * last):
            return "Growing"
        if r - last >= max(3, 0.15 * last):
            return "Declining"
        return "Popular" if r <= 25 else "Established"
    if r or (o.get("new") and o.get("seller")):
        return "Emerging"                                              # new AND people really play / buy it
    return "New release" if o.get("new") else "Upcoming" if o.get("soon") else "Popular"


def _steam_info(app: int) -> dict | None:
    a = (json.loads(_get(f"https://store.steampowered.com/api/appdetails?appids={app}&l=en")) or {}).get(str(app)) or {}
    if not a.get("success"):
        return None
    x, rel = a["data"], a["data"].get("release_date") or {}
    return {"name": x["name"], "type": x.get("type"), "genres": [q["description"] for q in x.get("genres") or []][:3],
            "image": x.get("header_image"), "release": rel.get("date"), "coming_soon": rel.get("coming_soon"),
            "about": (x.get("short_description") or "")[:260],
            "adult": bool({3, 4} & set((x.get("content_descriptors") or {}).get("ids") or []))}      # Steam's own sexual-content marks


def job_games() -> str:
    chart = json.loads(_get("https://api.steampowered.com/ISteamChartsService/GetMostPlayedGames/v1/"))["response"]["ranks"]
    games: dict[int, dict] = {}
    for r in chart[:60]:
        games[r["appid"]] = {"rank": r["rank"], "last_week": r.get("last_week_rank"), "peak": r.get("peak_in_game"),
                             "regions": ["global"]}
    for cc in ("in", "us"):
        _gate()
        d = json.loads(_get(f"https://store.steampowered.com/api/featuredcategories?cc={cc}&l=en"))
        for k, flag in (("top_sellers", "seller"), ("new_releases", "new"), ("coming_soon", "soon")):
            for n, it in enumerate((d.get(k) or {}).get("items") or [], 1):
                if it.get("type") not in (0, None) or not it.get("id"):
                    continue
                g = games.setdefault(it["id"], {"regions": []})
                g.setdefault(flag, {}).setdefault(cc, n)
                g["name"], g["image"] = it.get("name"), it.get("header_image")
                if cc not in g["regions"]:
                    g["regions"].append(cc)
    known = {f["key"]: f for f in memory.findings("game", None, limit=5000)}
    rows, looked = [], 0
    for app, o in games.items():
        k = f"steam-{app}"
        info = (known.get(k) or {}).get("body", {}).get("info")
        if not info and looked < 90:                                   # details are asked once per game, slowly
            _gate()
            looked += 1
            time.sleep(1.6)
            try:
                info = _steam_info(app)
            except Exception as e:  # noqa: BLE001
                log.info("Steam details %s: %s", app, str(e)[:80])
        if not info or info["type"] != "game" or info.get("adult") or any(q in ("Utilities", "Software", "Animation & Modeling") for q in info["genres"]):
            continue
        ev = []
        if o.get("rank"):
            lw = o.get("last_week") or 0
            ev.append(f"#{o['rank']} most played on Steam " + (f"(last week #{lw})" if lw > 0 else "(not in last week's chart)"))
        ev += [f"#{v} on Steam's top sellers list, {REGIONS[cc]}" for cc, v in (o.get("seller") or {}).items()]
        ev += ["On Steam's new releases list"] if o.get("new") else []
        ev += ["On Steam's coming soon list"] if o.get("soon") else []
        now = {q: o[q] for q in ("rank", "last_week", "peak", "seller", "new", "soon") if o.get(q)}
        rows.append((k, now))
        memory.learn("game", k, info["name"], {"info": info, "stage": stage_of(o), "now": now, "regions": o["regions"], "evidence": ev},
                     "app", "Steam", f"https://store.steampowered.com/app/{app}/")
    memory.observe("game_rank", rows, "steam", "https://store.steampowered.com/charts/mostplayed")
    return f"{len(rows)} games"


# ------------------------------------------------------------------ 3. news -> topics
def _headlines() -> tuple[list[dict], list[str]]:
    news, bad = [], []
    for name, url in FEEDS:
        _gate()
        try:
            for it in ET.fromstring(_get(url)).iter("item"):
                t, link = (it.findtext("title") or "").strip(), (it.findtext("link") or "").strip()
                try:
                    at = parsedate_to_datetime(it.findtext("pubDate") or "").timestamp()
                except (TypeError, ValueError):
                    continue
                if t and link.startswith("https://") and time.time() - at < 14 * DAY:
                    news.append({"title": t[:200], "url": link, "source": name, "at": at})
        except Busy:
            raise
        except Exception as e:  # noqa: BLE001
            bad.append(f"{name}: {str(e)[:60]}")
    return sorted(news, key=lambda x: -x["at"]), bad


def job_news() -> str:
    news, bad = _headlines()
    if not news:
        raise RuntimeError("no news source answered: " + "; ".join(bad))
    have = {o["key"] for o in memory.observations("headline")}
    new = [x for x in news if x["url"] not in have]
    detail = f"{len(new)} new headlines" + (f" - failed: {'; '.join(bad)}" if bad else "")
    if not new:
        return detail
    news = news[:110]
    known = {f["key"]: f for f in memory.findings("topic", None)}
    lst = "\n".join(f"{i}. ({x['source']}, {time.strftime('%d %b', time.localtime(x['at']))}) {x['title']}" for i, x in enumerate(news))
    d, who = _ask(f"""Gaming headlines of the last 14 days:
{lst}

Find up to 12 specific topics a gaming Shorts creator could use (a game launch, an update or DLC, a discovery, a challenge, a
much discussed event). Skip hardware, deals, sales, puzzle answers, business and politics. For each: topic (short name),
game ("" if none), kind, why (one sentence, only what the headlines say), headlines (the numbers of ALL headlines about it).
Never invent anything. If it is the same as one of these known topics, use exactly that name:
{' | '.join(f['title'] for f in list(known.values())[:60]) or '-'}""",
                  _obj(topics=_arr(_obj(topic=S, game=S, kind=_enum("launch", "update", "discovery", "challenge", "event", "announcement"),
                                        why=S, headlines=_arr(INT)))))
    n = 0
    for t in d["topics"]:
        ev, name = _pick(t["headlines"], news), t["topic"].strip()[:90]
        if not ev or not name:
            continue
        before = ((known.get(slug(name)) or {}).get("body") or {}).get("evidence") or []
        seen = {e["url"]: e for e in before + ev}
        src = sorted({e["source"] for e in seen.values()})
        fresh = any(time.time() - e["at"] < 3 * DAY for e in seen.values())
        memory.learn("topic", slug(name), name, {
            "game": t["game"][:60], "kind": t["kind"], "why": t["why"][:300],
            "stage": "Growing" if before and len(seen) > len(before) else "Emerging" if fresh else "Established",
            "evidence": sorted(seen.values(), key=lambda e: -e["at"])[:20],
            "confidence": "High" if len(src) >= 3 else "Medium" if len(src) == 2 or len(seen) >= 3 else "Low"},
            who, ", ".join(src), ev[0]["url"])
        n += 1
    memory.observe("headline", [(x["url"], {k: x[k] for k in ("title", "source", "at")}) for x in new], "news", slot="once")
    return f"{detail}, {n} topics"


# ------------------------------------------------------------------ 4. what to post next
GROUPS = ["Post Now", "Create This Week", "Experiment", "Watch This Trend", "Avoid for Now"]


def evidence() -> list[dict]:
    """Everything the ideas may be based on, numbered. An idea without real evidence is thrown away."""
    ev = []
    for c in channel_numbers()["categories"][:8]:
        done = f"{c['published']} are public, {c['avg_views']} views on average" if c["published"] else "none of them is public yet"
        ev.append({"kind": "your clips", "text": f"You have {c['clips']} moments of type '{c['name']}'; {done}"})
    for v in sorted(my_videos(), key=lambda v: -v["views"])[:8]:
        ev.append({"kind": "your videos", "text": f"Your public {v['kind']} '{v['title'][:80]}': {v['views']} views"})
    for r in caption_results():
        if r["videos"] >= 3:
            ev.append({"kind": "your results", "text": f"Your titles in the '{r['style']}' style: {r['videos']} public videos, {r['avg_views']} views on average"})
    for f in memory.findings("niche"):
        if f["trust"] != "trusted":                                    # an AI's reading counts only after you trusted it
            continue
        ev += [{"kind": "your clips", "text": f"Your sub-niche: {s['name']} ({s['moments']} moments)"} for s in f["body"]["subs"][:6]]
    for f in memory.findings("experiment")[:20]:
        if f["body"].get("result"):
            ev.append({"kind": "your results", "text": f"Earlier idea '{f['title']}': {f['body']['result']}"})
    hot = [f for f in memory.findings("game") if f["body"]["stage"] in ("Emerging", "Growing") and _recent(f)]
    for f in hot[:14]:
        b = f["body"]
        ev.append({"kind": "Steam", "url": f["source_url"],
                   "text": f"{f['title']} ({', '.join(b['info']['genres'])}): {b['stage']}. {'; '.join(b['evidence'])}"})
    seen = set()
    for f in [f for f in memory.findings("topic") if _recent(f, 21)][:14]:
        if f["trust"] == "trusted":
            ev.append({"kind": "news", "text": f"{f['title']}: {f['body']['why']}", "url": f["source_url"]})
            continue
        for h in f["body"]["evidence"][:2]:                            # not trusted: only the headlines themselves, word for word
            if h["url"] not in seen:
                seen.add(h["url"])
                ev.append({"kind": "news", "text": f"Headline, {h['source']}, {time.strftime('%d %b', time.localtime(h['at']))}: {h['title']}", "url": h["url"]})
    for f in [f for f in memory.findings("video") if f["trust"] == "trusted"][:8]:
        ev.append({"kind": "video notes", "text": f"{f['title']}: {f['body'].get('format')} {f['body'].get('structure')}"[:300],
                   "url": f["source_url"]})
    for f in memory.insights(("content", "clip", "hook", "title"), n=8):
        ev.append({"kind": "video notes", "text": f"Tip you approved ({f['body']['game'] or 'any game'}): {f['body']['text']}", "url": f["source_url"]})
    return ev


def job_ideas() -> str:
    ev = evidence()
    if len(ev) < 3:
        raise RuntimeError("not enough research yet - run the other checks first")
    no = [f["title"] for f in memory.findings("idea", "archived")][:30]
    have = [f["title"] for f in memory.findings("idea")][:30]
    lst = "\n".join(f"{i}. [{e['kind']}] {e['text']}" for i, e in enumerate(ev))
    d, who = _ask(f"""You help one small gaming channel decide what to post next. The creator streams on PS5 and can only use their OWN footage.
Steam is a PC store: a game listed there may not exist on PS5. Only suggest PLAYING a game if the evidence shows it is on PS5 or
the creator already plays it; otherwise it belongs in Watch This Trend or Avoid for Now.
EVIDENCE (numbered, the only facts you may use):
{lst}

Give 7-10 ideas over these groups: Post Now (the footage exists already), Create This Week (needs a short session), Experiment
(a new game or format that fits them), Watch This Trend (promising, too early), Avoid for Now (popular but a bad fit: say why).
Never promise views. Each idea: title (max 70 characters), group, game (the video game's name exactly as
in the evidence, never a console; the creator's clips are from: {', '.join(g['name'] for g in channel_numbers()['games'] if g['name'] != 'Unknown')}), format, type (kind of moment), category (the closest
one), why (1-2 sentences), evidence (the numbers it is based on, at least 1), title_direction (an example title), hook (the
opening 2 seconds), footage (what must be visible), words (4-8 single English words to search the creator's clip notes with).
Already suggested, don't repeat: {' | '.join(have) or '-'}
The creator turned these down: {' | '.join(no) or '-'}""",
                  _obj(ideas=_arr(_obj(title=S, group=_enum(*GROUPS), game=S, format=_enum("Short", "Long video"), type=S,
                                       category=_enum(*moments.CATEGORIES), why=S, evidence=_arr(INT), title_direction=S, hook=S,
                                       footage=S, words=_arr(S)))))
    ideas = []
    for x in d["ideas"]:
        x["evidence"], x["title"] = _pick(x["evidence"], ev), x["title"].strip()[:90]
        if x["evidence"] and x["title"] and x["title"] not in have + no:
            ideas.append(x)
    rev, rwho = {}, None
    try:                                                              # the OTHER AI reviews; an AI never reviews itself
        r, rwho = _ask("Review these content ideas for a small PS5 gaming channel. Be critical: is each one really supported by its "
                       "evidence, and realistic?\n" + "\n".join(
                           f"{i}. [{x['group']}] {x['title']} - {x['why']} EVIDENCE: {' / '.join(e['text'] for e in x['evidence'])}"
                           for i, x in enumerate(ideas))
                       + "\nFor each number: verdict, and note (one short sentence: the main weakness or a better angle).",
                       _obj(reviews=_arr(_obj(i=INT, verdict=_enum("strong", "fair", "weak"), note=S))),
                       only="chatgpt" if who.startswith("gemini") else "gemini")
        rev = {q["i"]: q for q in r["reviews"]}
    except Exception as e:  # noqa: BLE001
        log.info("Trends: ideas not reviewed (%s)", str(e)[:120])
    for i, x in enumerate(ideas):
        q = rev.get(i)
        x["review"] = {"by": rwho, "verdict": q["verdict"], "note": q["note"][:300]} if q else None
        x["footage_found"] = len(match(x))
        v = (q or {}).get("verdict")
        pts = (len({e["kind"] for e in x["evidence"]}) >= 2) + (x["footage_found"] >= 3) + (v == "strong") - (v == "weak")
        x["confidence"] = "High" if pts >= 3 else "Medium" if pts >= 1 else "Low"
        if x["group"] == "Post Now" and not x["footage_found"]:
            x["group"] = "Create This Week"                            # nothing to post now without footage
        memory.learn("idea", slug(x["title"]), x["title"], {k: v for k, v in x.items() if k != "title"}, who, "evidence list")
    return f"{len(ideas)} ideas by {who.split(':')[0]}, " + (f"reviewed by {rwho.split(':')[0]}" if rwho else "not reviewed")


STOP = {"game", "video", "clip", "moment", "player", "gameplay", "gta", "the", "and", "with", "funny", "short"}


def match(idea: dict, n: int = 12) -> list[dict]:
    """Your own unpublished moments that fit an idea. No AI, so it costs nothing and always works."""
    ws = {w for x in idea.get("words") or [] for w in re.findall(r"[a-z]{3,}", x.lower())} - STOP
    game, out = game_key(idea.get("game")), []
    for c in my_clips():
        g = game_key(c["game"])
        if c["youtube_id"] or c["rejected"] or c["state"] not in ("ready", "candidate", "skipped"):
            continue
        if game and g and g not in game and game not in g:
            continue
        text = " ".join((c["title"], c["why"], c["event"], c["said"])).lower()
        hit = sorted(w for w in ws if re.search(r"\b" + (w[:-1] if len(w) > 4 and w.endswith("s") else w), text))
        same = c["cat"] == idea.get("category")
        footage = bool(c["raw"] and os.path.exists(c["raw"]))
        if (len(hit) >= 2 or (same and hit)) and (footage or c["state"] == "ready"):
            out.append({"id": c["id"], "title": c["title"], "category": c["label"], "score": c["score"], "state": c["state"],
                        "game": c["game"], "footage": footage, "fits": (["same kind of moment"] if same else []) + hit,
                        "r": len(hit) + 2 * same + (c["score"] or 0) / 5})
    return sorted(out, key=lambda x: -x["r"])[:n]


def use_clip(i: int, jid: str) -> dict:
    """You picked a clip for an idea: from now on its result teaches the app."""
    f, j = memory.finding(i), jobs.load(jid)
    if not f or f["kind"] != "idea" or not j:
        raise KeyError(i)
    memory.decide(i, "accept", jid)
    memory.learn("experiment", f"{f['key']}--{jid}", f["title"], {
        "idea": i, "clip": jid, "group": f["body"]["group"], "game": f["body"]["game"], "category": f["body"]["category"],
        "chosen": time.time(), "result": None}, "you", "your choice")
    memory.protect()
    return {"ok": True}


# ------------------------------------------------------------------ 5. learning
MIN_AGE, MIN_OTHERS = 7, 5


def sync_captions() -> int:
    """Caption memory -> Intelligence Memory. The caption file keeps the newest 400; here every title is kept for good."""
    from . import captionai
    n = 0
    for x in captionai.history():
        if x.get("text") and x.get("clip") and not x["clip"].startswith("zz"):
            n += memory.observe("caption", [(x["clip"], {k: x.get(k) for k in ("text", "game", "category", "provider", "style", "reviewer")})], "app",
                                slot=hashlib.sha1(x["text"].encode()).hexdigest()[:12], at=x.get("at") or None)
    return n


def caption_results() -> list[dict]:
    """Average views per caption style. Only videos whose YouTube title really is that caption."""
    caps, vids, g = {}, {v["id"]: v for v in my_videos()}, {}
    for o in memory.observations("caption"):
        caps.setdefault(o["key"], []).append(o["value"])
    for c in my_clips():
        v = vids.get(c["youtube_id"])
        cap = next((x for x in reversed(caps.get(c["id"], [])) if v and slug(x["text"]) == slug(v["title"])), None)
        if cap:
            g.setdefault(cap.get("style") or ("your own" if cap.get("provider") == "you" else "older titles"), []).append(v["views"])
    return [{"style": k, "videos": len(x), "avg_views": round(sum(x) / len(x))} for k, x in sorted(g.items(), key=lambda kv: -len(kv[1]))]


def job_learn() -> str:
    """Once a day: the numbers of your public videos. After a week public: how an idea's video did next to your others."""
    vids = my_videos()
    clip = {c["youtube_id"]: c for c in my_clips() if c["youtube_id"]}
    rows = []
    for v in vids:
        c = clip.get(v["id"]) or {}
        rows.append((v["id"], {**{k: v[k] for k in ("views", "likes", "comments", "kind")}, "clip": c.get("id"),
                               "game": c.get("game"), "category": c.get("cat")}))
    memory.observe("own_video", rows, "youtube_own")
    from . import learning
    new, tried = sync_captions(), learning.judge()
    pub, n = {v["id"]: v for v in vids}, 0
    for f in memory.findings("experiment", None):
        b = dict(f["body"])
        v = pub.get((jobs.load(b["clip"]) or {}).get("youtube_id") or b.get("youtube_id") or "")
        if not v:
            continue
        b.update(youtube_id=v["id"], published=v["at"])
        age = (time.time() - v["at"]) / DAY
        rest = [x["views"] for x in vids if x["kind"] == v["kind"] and x["id"] != v["id"] and time.time() - x["at"] > MIN_AGE * DAY]
        if age >= MIN_AGE and len(rest) >= MIN_OTHERS:
            mid = statistics.median(rest)
            b["verdict"] = "above usual" if v["views"] > 1.3 * mid else "below usual" if v["views"] < 0.7 * mid else "about usual"
            b["result"] = (f"{b['verdict']}: {v['views']} views after {age:.0f} days, your middle video has {mid:.0f} "
                           "(one video is no proof)")
            n += 1
        if b != f["body"]:
            memory.learn("experiment", f["key"], f["title"], b, "app", "your channel")
    return f"{len(vids)} public videos saved, {new} new titles, {n} idea results" + (", " + tried if tried else "")


# ------------------------------------------------------------------ 6. other channels: what you add, plus AI notes
def add_channel(url: str, name: str, note: str = "") -> int:
    m = re.match(r"^https://(?:www\.|m\.)?youtube\.com/(@[\w.\-%]{2,60}|channel/UC[\w\-]{22})", url.strip())
    if not m or not name.strip():
        raise ValueError("Paste a channel link like https://www.youtube.com/@name and give it a name")
    i = memory.learn("channel", m.group(1).lower(), name.strip()[:80], {"note": note[:1000]}, "you", "added by you",
                     "https://www.youtube.com/" + m.group(1))
    memory.decide(i, "restore", "added")
    return i


def video_id(url: str) -> str | None:
    m = re.match(r"^https://(?:(?:www\.|m\.)?youtube\.com/(?:watch\?(?:.*&)?v=|shorts/)|youtu\.be/)([\w\-]{11})", url.strip())
    return m.group(1) if m else None


# ------------------------------------------------------------------ running
def _scout(name: str):
    def go() -> str:
        from . import scout
        return getattr(scout, name)()
    return go


JOBS = {"channel": job_channel, "games": job_games, "news": job_news, "learn": job_learn, "finds": _scout("job_finds"), "review": _scout("job_review"), "ideas": job_ideas}


def run(which: list[str] | None = None) -> dict:
    """Runs research, one part after the other. Stops (and continues another time) as soon as you go live."""
    global now_doing
    if not _run.acquire(blocking=False):
        return {"busy": "research is already running"}
    out = {}
    try:
        for k in which or JOBS:
            now_doing = LABEL[k]
            try:
                _gate()
                out[k] = JOBS[k]()
                memory.ran(k, True, out[k])
                log.info("Trends %s: %s", k, out[k])
            except Busy as e:
                out["busy"] = str(e)
                break
            except Exception as e:  # noqa: BLE001
                out[k] = "failed: " + str(e)[:200]
                memory.ran(k, False, str(e))
                log.warning("Trends %s failed: %s", k, str(e)[:200])
        memory.purge_youtube()
        memory.backup()
        memory.protect()
    finally:
        now_doing = ""
        _run.release()
    return out


def due() -> list[str]:
    """Parts whose time has come. A failed part waits an hour."""
    r, t, out = memory.runs(), time.time(), []
    for k in JOBS:
        x = r.get(k) or {}
        if t - (x.get("last_ok") or 0) >= EVERY[k] and (x.get("ok", True) or t - x["at"] >= 3600):
            out.append(k)
    if "channel" not in out:                                           # you trusted / untrusted something since the last summary
        x, n = r.get("channel") or {}, next(iter(memory.findings("niche", None)), None)
        if n and n["body"].get("trusted_sig", "") != trusted_notes()[1] and t - (x.get("at") or 0) >= (600 if x.get("ok", True) else 3600):
            out.insert(0, "channel")
    return out


def watch(stop: threading.Event):
    """Background: only after the app has been idle for 10 minutes."""
    idle = None
    while not stop.wait(60):
        try:
            if CFG.get("trends", {}).get("background", True) is False or why_busy():
                idle = None
                continue
            idle = idle or time.time()
            if time.time() - idle >= 600:
                d = due()
                if d and "busy" in run(d):
                    idle = time.time()                                 # try again in 10 minutes, not every minute
        except Exception as e:  # noqa: BLE001
            log.warning("Trends: %s", str(e)[:200])


# ------------------------------------------------------------------ for the page
def _daily_views() -> tuple[list, str]:
    days = [[o["slot"], o["value"]["views"]] for o in memory.observations("own_day")]
    if days:
        return days, "YouTube Analytics"
    from . import analytics
    last = {}                                                          # without it: change between the totals the app saved
    for p in analytics._load().get("channel") or []:
        last[time.strftime("%Y-%m-%d", time.localtime(p["t"]))] = p["views"]
    k = sorted(last)
    return [[b, max(0, last[b] - last[a])] for a, b in zip(k, k[1:])], "channel totals saved by the app (views while it was off count on the next day it ran)"


def overview() -> dict:
    from . import analytics, game, learning, scout, ytanalytics
    r, al = memory.runs(), memory.findings(None, None, limit=3000)
    days, src = _daily_views()

    def act(kind):
        return [f for f in al if f["kind"] == kind and f["status"] == "active"]
    return {"now": time.time(), "busy": why_busy(), "doing": now_doing, "regions": REGIONS, "groups": GROUPS,
            "jobs": [{"id": k, "name": LABEL[k], **(r.get(k) or {"at": None, "ok": None, "detail": "", "last_ok": None}),
                      "next": ((r.get(k) or {}).get("last_ok") or 0) + EVERY[k]} for k in JOBS],
            "ai": {"used": ai_used(), "max": AI_PER_DAY}, "channel": channel_numbers(), "days": days, "days_source": src, "my_videos": my_videos(), "captions": caption_results(),
            "youtube_updated": analytics._load().get("updated"), "analytics_login": ytanalytics.connected(),
            "niche": next(iter(act("niche")), None), "games": act("game"), "topics": act("topic"), "ideas": act("idea"),
            "channels": act("channel"), "found": scout.found(), "found_channels": scout.channels(), "when_closed": (CFG.get("trends") or {}).get("when_closed") is True, "videos": act("video"), "video_parts": act("video_fact") + act("video_tip") + act("video_guess"), "experiments": act("experiment"),
            "saved": [f for f in al if f["saved"]], "memory": memory.counts(), "runs": memory.last_runs(), "competitor_stats": COMPETITOR_STATS,
            "learning": {"game": game.current()["name"], "sources": learning.build(game.current()["name"])["sources"], "tries": learning.tries()}}
