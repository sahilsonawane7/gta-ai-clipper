"""Creator analytics, upload calendar and performance tracking.

READ ONLY on YouTube: it only asks YouTube for numbers (views, likes, comments, privacy, dates).
It never changes a video. Numbers are saved over time in data/stats.json so growth can be shown.
Uses the Data API (1 quota unit per 50 videos) - a few calls every couple of hours, nothing during renders.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import jobs, post
from .core import CFG, ROOT, log

STATS = ROOT / "data" / "stats.json"
EVERY = 2 * 3600                    # refresh numbers every 2 hours (and when you press Refresh)
_lock = threading.Lock()


def _load() -> dict:
    try:
        return json.loads(STATS.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"videos": {}, "channel": [], "updated": 0, "error": ""}


def _save(d: dict):
    tmp = STATS.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STATS)


def _iso(t: str | None) -> float | None:
    if not t:
        return None
    try:
        return datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def refresh() -> dict:
    """Ask YouTube for the latest numbers of every clip we uploaded + the channel totals."""
    with _lock:
        d = _load()
        if not post.secret("YOUTUBE_TOKEN"):
            d["error"] = "Not logged in to YouTube"
            _save(d)
            return d
        now = time.time()
        try:
            yt = post.service()
            ch = yt.channels().list(part="statistics,snippet,contentDetails", mine=True).execute().get("items", [])
            if ch:
                st = ch[0]["statistics"]
                d["channel"].append({"t": now, "subs": int(st.get("subscriberCount", 0)),
                                     "views": int(st.get("viewCount", 0)), "videos": int(st.get("videoCount", 0)),
                                     "hidden_subs": st.get("hiddenSubscriberCount", False)})
                d["channel"] = d["channel"][-2000:]
                d["channel_name"] = ch[0]["snippet"]["title"]
                th = ch[0]["snippet"].get("thumbnails") or {}
                d["channel_thumb"] = (th.get("default") or th.get("medium") or {}).get("url", "")
            ids = [j["youtube_id"] for j in jobs.all_jobs() if j.get("youtube_id")]
            # every video on the channel (its "uploads" list - private + scheduled ones too, because it is you asking)
            up_list = ((ch[0].get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads") if ch else None
            if up_list:
                tok = None
                for _ in range(40):                                   # up to 2000 videos
                    r = yt.playlistItems().list(part="contentDetails", playlistId=up_list, maxResults=50, pageToken=tok).execute()
                    ids += [it["contentDetails"]["videoId"] for it in r.get("items", [])]
                    tok = r.get("nextPageToken")
                    if not tok:
                        break
            ids = list(dict.fromkeys(ids))
            seen = set()
            for i in range(0, len(ids), 50):
                r = yt.videos().list(part="snippet,statistics,status,contentDetails,liveStreamingDetails",
                                     id=",".join(ids[i:i + 50])).execute()
                for v in r.get("items", []):
                    seen.add(v["id"])
                    st, s = v.get("statistics", {}), v["status"]
                    rec = d["videos"].setdefault(v["id"], {"points": []})
                    th = v["snippet"].get("thumbnails") or {}
                    rec.update(title=v["snippet"]["title"], privacy=s.get("privacyStatus"),
                               publish_at=_iso(s.get("publishAt")), uploaded=_iso(v["snippet"].get("publishedAt")),
                               duration=v.get("contentDetails", {}).get("duration"), gone=False,
                               seconds=_secs(v.get("contentDetails", {}).get("duration")),
                               live=bool(v.get("liveStreamingDetails")) or v["snippet"].get("liveBroadcastContent") in ("live", "upcoming"),
                               thumb=(th.get("medium") or th.get("default") or {}).get("url", ""))
                    rec["points"].append({"t": now, "views": int(st.get("viewCount", 0)),
                                          "likes": int(st.get("likeCount", 0)), "comments": int(st.get("commentCount", 0))})
                    rec["points"] = rec["points"][-500:]
            # schedules made in YouTube Studio: show them in the app too (the app only READS them here)
            for j in jobs.all_jobs():
                v = d["videos"].get(j.get("youtube_id") or "")
                if not v or j["youtube_id"] not in seen:
                    continue
                yt_pa = v.get("publish_at")
                want = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(yt_pa)) if (yt_pa and v.get("privacy") == "private") else None
                if v.get("privacy") == "public" and not j.get("publish_at"):
                    want = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(v.get("uploaded") or time.time()))
                if (j.get("publish_at") or None) != want and (want or j.get("publish_at")):
                    jobs.update(j["id"], publish_at=want)
                    log.info("Clip %s: schedule read from YouTube -> %s", j["id"], want or "not scheduled")
            for vid in ids:
                if vid not in seen and vid in d["videos"]:
                    d["videos"][vid]["gone"] = True       # deleted on YouTube
            d["updated"], d["error"] = now, ""
            log.info("Analytics: refreshed %d videos", len(seen))
        except Exception as e:  # noqa: BLE001
            d["error"] = f"Could not get numbers from YouTube: {str(e)[:160]}"
            log.warning("Analytics refresh failed: %s", e)
        _save(d)
        return d


_prof = {"mt": None, "v": {}}


def profile() -> dict:
    """Channel name + picture for the sidebar (from the last refresh, cached)."""
    try:
        mt = STATS.stat().st_mtime
    except OSError:
        return {}
    if _prof["mt"] != mt:
        d = _load()
        _prof.update(mt=mt, v={"name": d.get("channel_name", ""), "thumb": d.get("channel_thumb", "")})
    return _prof["v"]


def watch(stop: threading.Event):
    """Background: refresh every 2 hours (first one shortly after start)."""
    stop.wait(60)
    while not stop.is_set():
        if time.time() - _load().get("updated", 0) >= EVERY - 60:
            refresh()
        stop.wait(600)


def _secs(iso: str | None) -> int:
    """PT1H2M3S -> 3723"""
    import re
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def _kind(v: dict) -> str:
    if v.get("live"):
        return "live"
    return "short" if 0 < (v.get("seconds") or 0) <= 180 else "video"


def _at(points, ago):
    """views at (now - ago) from the saved points (closest older point)."""
    cut = time.time() - ago
    old = [p for p in points if p["t"] <= cut]
    return old[-1] if old else None


_MOOD = {"funny": "Funny", "shock": "Shock", "fail": "Fails", "action": "Action", "hype": "Hype", "chaos": "Chaos",
         "wholesome": "Wholesome", "rage": "Rage"}


def _category(j: dict | None) -> str:
    """The clip's real category: the moment detector's category, else the AI's mood, else Other (never guessed)."""
    if not j:
        return "Other"
    from . import moments as M
    c = (j.get("moment") or {}).get("category")
    if c in M.CATEGORIES:
        return M.CATEGORIES[c][0].split(" / ")[0]
    m = (j.get("ai") or {}).get("mood")
    return _MOOD.get(m, "Other")


def _title(j):
    return (j.get("edits") or {}).get("title") or (j.get("ai") or {}).get("title") or j["id"]


def report() -> dict:
    d = _load()
    now = time.time()
    all_j = jobs.all_jobs()
    rows = []
    for j in all_j:
        vid = j.get("youtube_id")
        v = d["videos"].get(vid) if vid else None
        pts = (v or {}).get("points") or []
        last = pts[-1] if pts else None
        day = _at(pts, 86400)
        row = {"id": j["id"], "title": (v or {}).get("title") or _title(j), "youtube_id": vid,
               "score": j.get("score"), "look": j.get("look"), "source": j.get("source"),
               "made": j.get("created"), "uploaded": (v or {}).get("uploaded"),
               "privacy": (v or {}).get("privacy") or ("not uploaded" if not vid else "unknown"),
               "publish_at": (v or {}).get("publish_at") or _iso(j.get("publish_at")),
               "gone": (v or {}).get("gone", False),
               "views": last["views"] if last else None, "likes": last["likes"] if last else None,
               "comments": last["comments"] if last else None,
               "views_24h": (last["views"] - day["views"]) if (last and day) else None,
               "history": [[round(p["t"]), p["views"]] for p in pts][-120:],
               "state": j.get("state"), "category": _category(j), "seconds": (v or {}).get("seconds") or
               (round(j["window"]["end"] - j["window"]["start"]) if (j.get("window") or {}).get("end") is not None else None)}
        if row["views"]:
            row["like_rate"] = round(100 * (row["likes"] or 0) / row["views"], 1)
        rows.append(row)
    up = [r for r in rows if r["youtube_id"] and not r["gone"]]
    pub = [r for r in up if r["privacy"] == "public"]
    viewed = [r for r in up if r["views"] is not None]
    tot_views = sum(r["views"] or 0 for r in viewed)
    ch = d.get("channel") or []
    ch_last = ch[-1] if ch else None
    ch_week = _at(ch, 7 * 86400) if ch else None

    def group(key, label=lambda k: str(k)):
        g = {}
        for r in pub:                     # public only: private views are mostly your own checks
            if r["views"] is None:
                continue
            k = key(r)
            if k is None:
                continue
            x = g.setdefault(label(k), {"n": 0, "views": 0})
            x["n"] += 1
            x["views"] += r["views"] or 0
        return [{"name": k, "clips": x["n"], "avg_views": round(x["views"] / x["n"], 1)} for k, x in
                sorted(g.items(), key=lambda kv: -kv[1]["views"] / kv[1]["n"])]

    def bucket(s):
        if s is None:
            return None
        return "8-10" if s >= 8 else "6-8" if s >= 6 else "under 6"

    def hour(r):
        t = r["publish_at"] if r["privacy"] == "public" and r["publish_at"] else r["uploaded"]
        return time.localtime(t).tm_hour if t else None

    cal = []
    for r in rows:
        if r["gone"]:
            continue
        if r["publish_at"] and r["publish_at"] > now and r["privacy"] == "private":
            cal.append({"t": r["publish_at"], "kind": "scheduled", "id": r["id"], "title": r["title"]})
        if r["uploaded"]:
            cal.append({"t": r["uploaded"], "kind": "public" if r["privacy"] == "public" else "uploaded",
                        "id": r["id"], "title": r["title"]})
        elif r["state"] == "ready" and not r["youtube_id"]:
            cal.append({"t": j_time(r), "kind": "ready", "id": r["id"], "title": r["title"]})
    # ------------------------------------------------ every video on the channel
    clip_of = {j["youtube_id"]: j["id"] for j in all_j if j.get("youtube_id")}
    job_of = {j["youtube_id"]: j for j in all_j if j.get("youtube_id")}
    allv = []
    for vid, v in d["videos"].items():
        if v.get("gone"):
            continue
        pts = v.get("points") or []
        last = pts[-1] if pts else None
        day = _at(pts, 86400)
        week = _at(pts, 7 * 86400)
        allv.append({"youtube_id": vid, "title": v.get("title", ""), "kind": _kind(v), "seconds": v.get("seconds") or _secs(v.get("duration")),
                     "privacy": v.get("privacy"), "uploaded": v.get("uploaded"), "publish_at": v.get("publish_at"),
                     "thumb": v.get("thumb", ""), "clip_id": clip_of.get(vid),
                     "look": (job_of.get(vid) or {}).get("look"), "score": (job_of.get(vid) or {}).get("score"),
                     "category": _category(job_of.get(vid)),
                     "views": last["views"] if last else None, "likes": last["likes"] if last else None,
                     "comments": last["comments"] if last else None,
                     "views_24h": (last["views"] - day["views"]) if (last and day) else None,
                     "views_7d": (last["views"] - week["views"]) if (last and week) else None,
                     "like_rate": round(100 * last["likes"] / last["views"], 1) if last and last["views"] else None,
                     "history": [[round(p["t"]), p["views"]] for p in pts][-120:]})
    allv = [r for r in allv if r["kind"] == "short"]          # Shorts only (no live streams / long videos)
    allv.sort(key=lambda r: -(r["uploaded"] or 0))
    pubv = [r for r in allv if r["privacy"] == "public"]

    def kind_sum(k):
        x = [r for r in pubv if r["kind"] == k]
        return {"count": sum(1 for r in allv if r["kind"] == k), "public": len(x),
                "views": sum(r["views"] or 0 for r in x),
                "avg_views": round(sum(r["views"] or 0 for r in x) / len(x)) if x else None,
                "median_views": sorted(r["views"] or 0 for r in x)[len(x) // 2] if x else None}

    def month_sum():
        g = {}
        for r in pubv:
            if not r["uploaded"]:
                continue
            k = time.strftime("%Y-%m", time.localtime(r["uploaded"]))
            x = g.setdefault(k, {"month": k, "videos": 0, "views": 0})
            x["videos"] += 1
            x["views"] += r["views"] or 0
        return [g[k] for k in sorted(g)][-12:]

    for r in allv:                                             # show channel uploads on the calendar too
        if r["clip_id"]:
            continue
        if r["privacy"] == "private" and r["publish_at"] and r["publish_at"] > now:
            cal.append({"t": r["publish_at"], "kind": "scheduled", "id": None, "yt": r["youtube_id"], "title": r["title"]})
        elif r["uploaded"]:
            cal.append({"t": r["uploaded"], "kind": "public" if r["privacy"] == "public" else "uploaded", "id": None,
                        "yt": r["youtube_id"], "title": r["title"]})
    clip_pub = [r for r in pubv if r["clip_id"]]
    other_pub = [r for r in pubv if not r["clip_id"]]
    avg = lambda x: round(sum(r["views"] or 0 for r in x) / len(x)) if x else None
    channel_all = {"videos": allv, "shorts": kind_sum("short"),
                   "best": pubv and max(pubv, key=lambda r: r["views"] or 0),
                   "clipper_vs_other": {"clipper": {"public": len(clip_pub), "avg_views": avg(clip_pub)},
                                        "other": {"public": len(other_pub), "avg_views": avg(other_pub)}},
                   "top": sorted(pubv, key=lambda r: -(r["views"] or 0))[:5], "by_month": month_sum(),
                   "views_24h": sum(r["views_24h"] or 0 for r in allv if r["views_24h"] is not None)}
    return {
        "channel_all": channel_all,
        "updated": d.get("updated", 0), "error": d.get("error", ""), "channel_name": d.get("channel_name", ""),
        "tz": (CFG.get("schedule") or {}).get("timezone") or _tz_name(), "now": now,     # the scheduling timezone
        "channel": {"subs": ch_last and ch_last["subs"], "views": ch_last and ch_last["views"],
                    "videos": ch_last and ch_last["videos"], "hidden_subs": ch_last and ch_last.get("hidden_subs"),
                    "subs_7d": (ch_last["subs"] - ch_week["subs"]) if (ch_last and ch_week) else None,
                    "views_7d": (ch_last["views"] - ch_week["views"]) if (ch_last and ch_week) else None,
                    "history": [[round(p["t"]), p["subs"], p["views"]] for p in ch]},
        "totals": {"clips": len(rows), "ready": sum(1 for r in rows if r["state"] == "ready"),
                   "uploaded": len(up), "public": len(pub), "private": len(up) - len(pub),
                   "views": tot_views, "likes": sum(r["likes"] or 0 for r in viewed),
                   "avg_views_public": round(sum(r["views"] or 0 for r in pub) / len(pub), 1) if pub else None,
                   "views_24h": sum(r["views_24h"] or 0 for r in viewed if r["views_24h"] is not None)},
        "by_score": group(lambda r: bucket(r["score"])),
        "by_look": group(lambda r: r["look"]),
        "by_hour": group(hour, lambda h: f"{h:02d}:00"),
        "rows": rows, "calendar": sorted(cal, key=lambda c: c["t"]),
    }


def _tz_name() -> str:
    """The timezone from config.toml (the one scheduling uses), else the PC's."""
    def find(c):
        for v in c.values():
            if isinstance(v, dict):
                f = find(v)
                if f:
                    return f
        return c.get("timezone") if isinstance(c.get("timezone"), str) else None
    return find(CFG) or ""


def j_time(r):
    return r.get("made") or time.time()
