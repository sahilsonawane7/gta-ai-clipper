"""SCOUT: finds popular new videos and channels about your game by itself, and studies them one by one. No links to paste.

  finds    YouTube's own official search, sorted by YouTube: popular Shorts and videos of the last 7 days about your game.
           Kept: link, title, channel name, date, in the table that forgets after 30 days (YouTube's rule). View numbers of other
           channels are not asked for, kept or ranked (trends.COMPETITOR_STATS).
  review   one found video at a time goes through study.py, Shorts and long videos in turn. Its tips wait there for a test on your clips.

App closed: a small Windows task (settings: trends.when_closed) runs `python -m clipper research` every 4 hours. One short check, then the
program ends, so nothing stays in memory. It never uses the graphics card (no Qwen, no speech model) and does nothing while the app or OBS runs.
"""
from __future__ import annotations

import html
import json
import os
import re
import subprocess
import time

from . import memory
from .core import CFG, ROOT, log

TASK = "DrekQuel AI Clipper research"
KINDS = {"short": ("short", "#shorts"), "long": ("medium", "gameplay")}       # -> (YouTube's length filter, extra search word)
DAYS = 7
_NOWIN = 0x08000000


def _game() -> str:
    from . import game
    return game.current()["name"]


def found(kind: str | None = None) -> list[dict]:
    """What the search found in the last 30 days, newest search first, with what was done with it."""
    tried = {o["key"]: o["value"] for o in memory.observations("scout_try")}
    with memory.db() as c:
        rows = c.execute("SELECT key,value,fetched FROM youtube_public WHERE kind='found' AND expires>? ORDER BY fetched DESC, rowid", (time.time(),)).fetchall()
    studied = {m.group(1) for f in memory.findings("video", None, limit=5000) if (m := re.search(r"v=([\w\-]{11})", f["source_url"] or ""))}
    out = []
    for k, v, at in rows:
        d = dict(json.loads(v), id=k, found=at, url=f"https://www.youtube.com/watch?v={k}")
        d["state"] = "studied" if k in studied else "skipped" if tried.get(k, {}).get("final") else "waiting"
        d["why"] = tried.get(k, {}).get("why", "")
        if kind in (None, d["type"]):
            out.append(d)
    return out


def channels() -> list[dict]:
    """The channels behind the found videos: name and link only."""
    out: dict[str, dict] = {}
    for v in found():
        c = out.setdefault(v["channel_id"], {"id": v["channel_id"], "name": v["channel"], "url": "https://www.youtube.com/channel/" + v["channel_id"],
                                             "game": v["game"], "found": v["found"], "videos": []})
        c["videos"].append({"title": v["title"], "url": v["url"], "type": v["type"]})
    return list(out.values())


def job_finds() -> str:
    from . import post
    yt, g, n = post.service(), _game(), {}
    mine = yt.channels().list(part="id", mine=True).execute(num_retries=2)["items"][0]["id"]
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - DAYS * 86400))
    for kind, (length, word) in KINDS.items():
        r = yt.search().list(part="snippet", type="video", q=f"{g} {word}", videoDuration=length, videoCategoryId="20", order="viewCount",
                             maxResults=15, publishedAfter=since, safeSearch="moderate").execute(num_retries=2)
        n[kind] = 0
        for i in r.get("items") or []:
            s = i["snippet"]
            if s["channelId"] == mine or s.get("liveBroadcastContent") in ("live", "upcoming"):
                continue
            memory.keep_public("found", i["id"]["videoId"], {"title": html.unescape(s["title"])[:150], "channel": html.unescape(s["channelTitle"])[:80],
                                                             "channel_id": s["channelId"], "at": s["publishedAt"][:10], "type": kind, "game": g})
            n[kind] += 1
    return f"{n['short']} popular Shorts and {n['long']} long videos about {g} found"


def job_review() -> str:
    """Studies the next found video. Videos that can't be studied are skipped for good; busy AIs mean: later."""
    from . import study, trends
    todo, done = [v for v in found() if v["state"] == "waiting"], [o["value"].get("type") for o in memory.observations("scout_try")]
    if not todo:
        return "nothing new to study"
    if trends.ai_used() + 2 > trends.AI_PER_DAY:
        raise trends.Busy("today's research questions are used up")
    if not study._gemini_free():
        raise trends.Busy("Gemini is not free right now")
    want = "long" if done and done[-1] == "short" else "short"
    v = next((x for x in todo if x["type"] == want), todo[0])
    if not study._busy.acquire(blocking=False):
        raise trends.Busy("a video is being studied right now")

    def tried(final: bool, why: str = ""):
        memory.observe("scout_try", [(v["id"], {"type": v["type"], "final": final, "why": why[:160]})], "app", slot=f"{time.time():.3f}")
    try:
        r = study.study("url", v["url"], must_watch=True)
        tried(True)
        return f"studied a {'Short' if v['type'] == 'short' else 'long video'}: {r['title'][:70]}"
    except study.Refused as e:
        tried("few minutes" not in str(e), str(e))
        return f"skipped one video: {str(e)[:100]}"
    except trends.Busy:
        raise
    except Exception as e:  # noqa: BLE001
        again = sum(o["key"] == v["id"] for o in memory.observations("scout_try"))
        tried(again >= 2, str(e))                                      # three failures: leave it
        raise
    finally:
        study._busy.release()


# ------------------------------------------------------------------ while the app is closed
def app_runs() -> bool:
    import socket
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", CFG["app"]["port"])) == 0


def obs_runs() -> bool:
    try:
        r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq obs64.exe", "/NH"], capture_output=True, text=True, timeout=20, creationflags=_NOWIN)
        return "obs64.exe" in r.stdout.lower()
    except Exception:  # noqa: BLE001
        return True                                                    # unknown: rather do nothing


def once() -> str:
    """One check with the app closed: your own numbers, then whatever research is due. Ends by itself."""
    from . import analytics, study, trends
    if (CFG.get("trends") or {}).get("when_closed", False) is not True:
        return "switched off in Settings"
    was = trends.why_busy

    def busy() -> str:
        return "the app is open" if app_runs() else "OBS is open" if obs_runs() else was()
    trends.why_busy = busy                                             # asked again before every step
    w = busy()
    if w:
        return w
    try:
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00004000)      # below normal
    except Exception:  # noqa: BLE001
        pass
    study.LIGHT = True
    if time.time() - (analytics._load().get("updated") or 0) >= 2 * 3600:
        analytics.refresh()                                            # the 3-day views of a tip test must not be missed
    out = trends.run(trends.due())
    return "; ".join(f"{k}: {v}" for k, v in out.items()) or "nothing was due"


def task_on() -> bool:
    r = subprocess.run(["schtasks", "/Query", "/TN", TASK], capture_output=True, timeout=30, creationflags=_NOWIN)
    return r.returncode == 0


def task_set(on: bool) -> None:
    """Adds / removes the Windows task (your user only, no admin rights, does not wake the PC)."""
    if on:
        exe = ROOT / ".venv" / "Scripts" / "pythonw.exe"
        q = lambda p: str(p).replace("'", "''")                        # noqa: E731
        ps = (f"$a=New-ScheduledTaskAction -Execute '{q(exe)}' -Argument '-m clipper research' -WorkingDirectory '{q(ROOT)}';"
              "$t=New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(20) -RepetitionInterval (New-TimeSpan -Hours 4);"
              "$s=New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 15) -MultipleInstances IgnoreNew -Priority 8;"
              f"Register-ScheduledTask -TaskName '{TASK}' -Action $a -Trigger $t -Settings $s -Force -ErrorAction Stop | Out-Null")
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=60, creationflags=_NOWIN)
    elif task_on():
        r = subprocess.run(["schtasks", "/Delete", "/TN", TASK, "/F"], capture_output=True, text=True, timeout=30, creationflags=_NOWIN)
    else:
        return
    if r.returncode or task_on() != on:
        raise RuntimeError("Windows did not change the task: " + (r.stderr or r.stdout or "")[:200])
    log.info("Research while the app is closed: %s", "on" if on else "off")
