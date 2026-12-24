"""Queue page data: what is being processed, how far it is, what is waiting, what failed - and retry."""
from __future__ import annotations

import re
import statistics
import time
from pathlib import Path

from . import gamemode, jobs, post
from .core import CFG, ROOT, STATE, redact

ACTIVE = ["saving", "copying", "listening", "thinking", "waiting_ai", "rendering"]
STAGE = {"saving": ("Saving the footage", 0), "copying": ("Copying the footage", 0), "listening": ("Listening", 1),
         "thinking": ("AI detection", 2), "waiting_ai": ("AI detection (waiting to retry)", 2), "rendering": ("Rendering", 3)}
STEPS = ["Footage", "Listening", "AI", "Rendering", "Ready"]
UPLOADING = ["uploading", "queued", "queued_auto", "blocked"]


def _median(vals, default):
    vals = [float(v) for v in vals if isinstance(v, (int, float)) and v > 0][-20:]
    return round(statistics.median(vals), 1) if vals else default


def averages(all_jobs) -> dict:
    """Typical seconds per stage, from the last finished clips (used for the time estimates)."""
    done = sorted([j for j in all_jobs if j.get("render_seconds")], key=lambda j: j.get("created", 0))
    return {"listening": _median([j.get("listen_seconds") for j in done], 20.0),
            "thinking": _median([(j.get("ai") or {}).get("_seconds") for j in done], 25.0),
            "rendering": _median([j.get("render_seconds") for j in done], 25.0),
            "samples": len(done)}


def _encode_pct(p: dict) -> float | None:
    f, dur = p.get("file"), p.get("dur")
    if not f or not dur:
        return None
    try:
        txt = Path(f).read_text(encoding="utf-8", errors="ignore")[-600:]
        us = re.findall(r"out_time_us=(\d+)", txt)
        return round(min(1.0, int(us[-1]) / 1e6 / float(dur)), 3) if us else 0.0
    except OSError:
        return None


def _title(j) -> str:
    return (j.get("edits") or {}).get("title") or (j.get("ai") or {}).get("title") or j.get("source_name") or j["id"]


def _retry(j) -> tuple[bool, str]:
    """Can this failed job be tried again, and what would happen."""
    raw_ok = bool(j.get("raw")) and Path(j["raw"]).exists()
    st = j.get("status") or ""
    if j["state"] == "ai_failed":
        return True, "Ask the AI again"
    if not raw_ok:
        return False, "The footage of this clip is gone, so it can't be tried again."
    if st.startswith("Render failed"):
        return True, "Render it again"
    return True, "Start again from listening"


def snapshot() -> dict:
    now = time.time()
    all_j = jobs.all_jobs()
    avg = averages(all_j)
    prog = dict(STATE.progress)
    play = gamemode.why()
    order = ["rendering", "thinking", "waiting_ai", "listening", "copying", "saving"]
    active = sorted([j for j in all_j if j.get("state") in ACTIVE],
                    key=lambda j: (order.index(j["state"]), j.get("created", 0)))
    out_active = []
    line: dict[str, int] = {}
    for j in active:
        st = j["state"]
        label, step = STAGE[st]
        p = prog.get(j["id"]) or {}
        since = p.get("since") or j.get("state_at") or j.get("updated") or j.get("created") or now
        el = max(0.0, now - since)
        pct = p.get("pct")
        if p.get("file"):
            pct = _encode_pct(p)
        working = bool(p)
        if not working and st in ("listening", "thinking", "rendering"):
            line[st] = line.get(st, 0) + 1                       # waiting behind another clip in the same stage
        # time left: this stage (from % or the typical time) + the stages after it
        eta = None
        if st == "waiting_ai":
            eta = max(0.0, (j.get("next_try") or now) - now) + avg["thinking"] + avg["rendering"]
        elif st == "saving":
            eta = max(0.0, (j.get("save_at") or now) - now) + avg["listening"] + avg["thinking"] + avg["rendering"]
        elif st in avg:
            whole = avg[st]
            stage_el = max(0.0, now - (j.get("state_at") or since)) if working else 0.0
            if pct and pct > 0.08 and p.get("file"):
                left = (now - p["since"]) / pct * (1 - pct) + 2       # encoding: from its real speed
            else:
                left = max(3.0, whole - stage_el)
            if st == "rendering" and not (jobs.folder(j["id"]) / "smartcrop.json").exists() and "encoding" not in (p.get("step") or ""):
                w = j.get("window") or {}
                left = max(left, (w.get("end", 0) - w.get("start", 0)) * 0.3 + 4 - stage_el)   # first look by Smart Crop
            later = {"listening": avg["thinking"] + avg["rendering"], "thinking": avg["rendering"], "rendering": 0}[st]
            ahead = (line.get(st, 0) - 1) * whole if not working and line.get(st) else 0
            eta = left + later + max(0, ahead)
        out_active.append({
            "id": j["id"], "title": _title(j), "state": st, "stage": label, "step": step, "steps": STEPS,
            "status": j.get("status") or "", "detail": p.get("step") or (("waiting in line" if not play else gamemode.WAITS) if not working and st in avg else ""),
            "pct": pct, "elapsed": round(el, 1), "eta": round(eta) if eta is not None and (working or not play) else None,
            "source": j.get("source"), "score": j.get("score"), "attempt": j.get("ai_attempts"),
            "provider": j.get("ai_provider_now") if st in ("thinking", "waiting_ai") else None,
            "pct_measured": bool(p.get("file")),           # True only while FFmpeg reports its real encoding position
            "created": j.get("created"),
        })
    ups = []
    for j in sorted([j for j in all_j if j.get("state") == "ready" and j.get("upload_state") in UPLOADING],
                    key=lambda j: (UPLOADING.index(j["upload_state"]), j.get("created", 0))):
        p = prog.get(j["id"]) or {}
        pct = p.get("pct") if j["upload_state"] == "uploading" else None
        eta = None
        if pct and pct > 0.02:
            eta = (now - (j.get("upload_started") or p.get("since") or now)) / pct * (1 - pct)
        elif j["upload_state"] in ("uploading", "queued", "queued_auto"):
            f = jobs.folder(j["id"]) / "clip.mp4"
            size = f.stat().st_size if f.exists() else 0
            eta = size * 8 / (float(CFG["upload"].get("max_mbps", 8)) * 1e6) + 5 if size else None
        auto = j["upload_state"] == "queued_auto" or j.get("upload_reason") == "auto"
        ups.append({"id": j["id"], "title": _title(j), "upload_state": j["upload_state"], "msg": j.get("upload_msg") or "",
                    "pct": pct, "eta": round(eta) if eta else None, "auto": auto, "score": j.get("score"),
                    "privacy": post.privacy_for(j, auto).upper(), "publish_at": j.get("publish_at")})
    failed = []
    for j in sorted(all_j, key=lambda j: -(j.get("updated") or 0)):
        if j.get("state") in ("failed", "ai_failed"):
            ok, how = _retry(j)
            failed.append({"id": j["id"], "title": _title(j), "what": "job", "error": j.get("status") or "",
                           "when": j.get("updated"), "can_retry": ok, "retry": how})
        elif j.get("upload_state") == "failed":
            failed.append({"id": j["id"], "title": _title(j), "what": "upload", "error": j.get("upload_msg") or "",
                           "when": j.get("updated"), "can_retry": True, "retry": "Upload again (same privacy as before)"})
    skipped = [{"id": j["id"], "title": _title(j), "score": j.get("score"), "why": j.get("gate_reason") or "",
                "source": j.get("source"), "when": j.get("updated"),
                "can_make": bool(j.get("raw")) and Path(j["raw"]).exists()}
               for j in sorted(all_j, key=lambda j: -(j.get("updated") or 0)) if j.get("state") == "skipped"][:30]
    recent = [{"id": j["id"], "title": _title(j), "render_seconds": j.get("render_seconds"), "at": j.get("rendered_at"),
               "score": j.get("score")}
              for j in sorted([j for j in all_j if j.get("rendered_at")], key=lambda j: -j["rendered_at"])[:5]]
    from . import offline
    an = dict(STATE.analysis or {})
    an["busy"] = offline.busy()
    if not an.get("source") or (an.get("done") and now - (an.get("updated") or 0) > 3600):
        an = None
    return {"analysis": an, "active": out_active, "uploads": ups, "failed": failed, "skipped": skipped, "recent": recent, "averages": avg,
            "doing": STATE.doing, "now": now}


def retry(engine, jid: str, what: str) -> str:
    j = jobs.load(jid)
    if not j:
        raise ValueError("Clip not found")
    if what == "upload":
        if j.get("upload_state") != "failed":
            raise ValueError("This upload has not failed")
        jobs.update(jid, upload_state="queued", upload_msg="Trying the upload again...")
        return "Upload queued again"
    if j.get("state") == "skipped":                   # the quality filter said no -> YOU say yes (no new AI question)
        from .core import gen_stopped
        if gen_stopped():
            raise ValueError("Clip generation is stopped - press Resume clip generation first")
        if not j.get("raw") or not Path(j["raw"]).exists():
            raise ValueError("The footage of this candidate is gone - it cannot be made any more")
        from . import copywriter
        wr = copywriter.needed()
        jobs.update(jid, state="rendering", force_render=True, gate="passed", writing=wr, writing_until=time.time() + copywriter.WAIT_S,
                    status="Made by you anyway. " + ("Writing the text..." if wr else "Rendering..."))
        engine.wake.set()
        return "Rendering it - made anyway by you"
    if j.get("state") == "cancelled":                 # cancelled by you -> start it again from the footage
        if not j.get("raw") or not Path(j["raw"]).exists():
            raise ValueError("The footage of this clip was not saved before it was cancelled - it cannot be made again")
        if j.get("source") == "ranking":
            from . import countdown
            countdown.again(j)
        else:
            jobs.update(jid, force=True, state="listening", status="Started again...")
        engine.wake.set()
        return "Started again"
    if j.get("state") not in ("failed", "ai_failed"):
        raise ValueError("This clip has not failed")
    if j.get("source") == "ranking":
        from . import countdown
        countdown.again(j)
        engine.wake.set()
        return "Making the ranking video again"
    ok, how = _retry(j)
    if not ok:
        raise ValueError(how)
    if j["state"] == "ai_failed":
        engine.retry_ai(jid)
    elif (j.get("status") or "").startswith("Render failed"):
        engine.rerender(jid)
    else:
        jobs.update(jid, state="listening", status="Trying again...")
        engine.wake.set()
    return how


LOG = ROOT / "data" / "logs" / "clipper.log"


def logs(n: int = 200, q: str = "", level: str = "") -> list[dict]:
    """Last lines of the log, secrets hidden. q = text filter (e.g. a clip id), level = WARNING / ERROR."""
    n = max(10, min(1000, n))
    try:
        with open(LOG, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 600_000))
            lines = f.read().decode("utf-8", "replace").splitlines()[1:]
    except OSError:
        return []
    out = []
    rx = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\s+(\w+)\s+(\S+)\s+(.*)$")
    for ln in lines:
        m = rx.match(ln)
        if m:
            out.append({"t": m.group(1), "level": m.group(2), "src": m.group(3), "msg": m.group(4)})
        elif out:                                             # traceback lines belong to the line before
            out[-1]["msg"] += "\n" + ln
    if level:
        rank = {"INFO": 0, "WARNING": 1, "ERROR": 2, "CRITICAL": 3}
        out = [x for x in out if rank.get(x["level"], 0) >= rank.get(level.upper(), 0)]
    if q:
        out = [x for x in out if q.lower() in x["msg"].lower()]
    out = out[-n:]
    for x in out:
        x["msg"] = redact(x["msg"])[:4000]
    return out


# ------------------------------------------------------------------ Live Clip Processing tracker (dashboard)
FEED_WORD = {"saving": "Detected", "copying": "Detected", "listening": "Processing", "thinking": "Processing",
             "waiting_ai": "Processing", "rendering": "Rendering", "candidate": "Waiting for approval", "ready": "Completed",
             "failed": "Failed", "ai_failed": "Failed", "skipped": "Rejected", "cancelled": "Cancelled"}


def tracker(limit: int = 12) -> dict:
    """Real per-task state only. pct is a number only while FFmpeg encodes (measured from its progress file);
    every other stage shows elapsed time + an activity indicator - never an invented percentage."""
    snap = snapshot()
    now = time.time()
    recent = [j for j in jobs.all_jobs() if (j.get("created") or 0) > now - 6 * 3600 and j.get("source") in ("live", "scan", "offline", "remote")]
    feed = []
    for j in recent[:limit]:
        st = j.get("state")
        word = FEED_WORD.get(st, st)
        if st == "skipped" and str(j.get("gate_reason", "")).startswith("live clip limit"):
            word = "Limit reached"
        elif st == "skipped" and str(j.get("gate_reason", "")).startswith("same moment"):
            word = "Duplicate"
        feed.append({"id": j["id"], "at": j.get("created"), "moment_ts": j.get("moment_ts"), "status": word, "state": st,
                     "score": j.get("score"), "why": j.get("gate_reason") or (j.get("moment") or {}).get("why") or "",
                     "category": (j.get("moment") or {}).get("category"), "title": _title(j) if j.get("ai") else "",
                     "provider": "chatgpt" if str((j.get("ai") or {}).get("_model", "")).startswith("chatgpt") else ("gemini" if j.get("ai") else None),
                     "trigger": ((j.get("triggers") or [{}])[0]).get("type")})
    recent_ids = {j["id"] for j in recent}
    failed = [dict(f, error=redact(f.get("error") or "")[:160]) for f in snap.get("failed", []) if f["id"] in recent_ids and f.get("what") == "job"]
    return {"tasks": snap["active"], "failed": failed[:3], "feed": feed, "now": now}
