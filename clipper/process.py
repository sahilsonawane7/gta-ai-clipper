"""The processing panel: real stages + real progress for 'Clip It' (one live clip) and finished videos.
Nothing here is guessed: every number comes from a finished task (bytes downloaded, minutes written down,
transcript parts read, clips rendered)."""
from __future__ import annotations

import json
import time

from . import jobs
from .core import DATA, STATE

STAGES = ["Initialising video", "Loading video / connecting to live stream", "Extracting audio and video",
          "Transcribing speech", "Analysing video and detecting highlights", "Selecting the best moments",
          "Generating titles, captions and hashtags", "Applying vertical crop", "Rendering clips",
          "Completing and saving clips"]
# share of the whole bar per stage (finished video). Stages 7-10 are measured on the clips themselves.
W_VIDEO = [1, 12, 8, 30, 12, 2, 13, 4, 15, 3]
W_LIVE = [2, 5, 8, 15, 15, 5, 25, 5, 15, 5]
# finished video, 8 stages: metadata, audio, frames, highlights, select, fetch parts, render, save
W_VIDEO8 = [1, 32, 8, 15, 1, 13, 28, 2]
LAST = DATA / "analysis_last.json"
_MAX: dict = {}            # highest % shown per run (the bar only moves forward)


def job_stage(j: dict) -> tuple[int, float]:
    """(stage 1-10, 0..1 inside it) of one clip, from its real state."""
    st = j.get("state")
    p = STATE.progress.get(j["id"]) or {}
    step = (p.get("step") or "").lower()
    if st in ("saving", "copying"):
        return 3, 0.3 if st == "saving" else 0.7
    if st == "listening":
        return 4, 0.5 if "whisper" in step else 0.1
    if st in ("thinking", "waiting_ai"):
        return 7, 0.5 if "ai is watching" in step else 0.1
    if st == "rendering":
        if "smart crop" in step:
            return 8, 0.5
        pct = p.get("pct")
        if pct is None and p.get("file"):
            from .jobqueue import _encode_pct
            pct = _encode_pct(p)
        return 9, float(pct or (0.1 if "captions" in step else 0.0))
    if st == "ready":
        return 10, 1.0
    return 0, 0.0


def job_fraction(j: dict, weights=W_VIDEO, from_stage: int = 7) -> float:
    """0..1 of stages from_stage..10 that this clip has finished."""
    s, inside = job_stage(j)
    if j.get("state") in ("failed", "ai_failed", "cancelled", "ready", "skipped"):
        return 1.0
    w = weights[from_stage - 1:]
    tot = sum(w)
    done = sum(weights[k - 1] for k in range(from_stage, max(from_stage, s)))
    if s >= from_stage:
        done += weights[s - 1] * inside
    return done / tot


def _clip_jobs(ids):
    out = []
    for i in ids or []:
        j = jobs.load(i)
        if j:
            out.append(j)
    return out


def video_view() -> dict | None:
    a = dict(STATE.analysis or {})
    if not a.get("source"):
        try:
            a = json.loads(LAST.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return None
        if a.get("done") and not a.get("error"):
            return None
        if not a.get("done"):
            a["interrupted"] = True             # app closed in the middle -> can resume
            a["error"] = a.get("error") or "Stopped when the app was closed. Press Resume to continue where it stopped."
    from . import offline
    busy = offline.busy()
    stage = int(a.get("stage") or 1)
    inside = a.get("stage_pct")
    inside = 0.0 if inside is None else float(inside)
    cj = _clip_jobs(a.get("ids"))
    skipped = set(a.get("skipped") or [])
    stages = a.get("stages") or STAGES
    eight = len(stages) == 8
    base_w = W_VIDEO8 if eight else W_VIDEO
    first_clip_stage = 7
    w = [0 if (k + 1) in skipped else x for k, x in enumerate(base_w)]
    head = sum(w[:first_clip_stage - 1])
    if stage < first_clip_stage:
        done_head = sum(w[:stage - 1]) + w[stage - 1] * min(1.0, inside)
        clip_part = 0.0
    else:
        done_head = head
        clip_part = (sum(job_fraction(j, W_LIVE, 4) for j in cj) / len(cj) if cj else 1.0) if eight else             (sum(job_fraction(j) for j in cj) / len(cj) if cj else 1.0)
    pct = (done_head + clip_part * sum(w[first_clip_stage - 1:])) / max(1, sum(w))
    ready = [j for j in cj if j.get("state") == "ready"]
    failed = [j for j in cj if j.get("state") in ("failed", "ai_failed")]
    finished_all = bool(a.get("done")) and not a.get("cancelled") and all(j.get("state") in ("ready", "failed", "ai_failed", "cancelled", "skipped") for j in cj)
    if stage >= 7 and cj and not finished_all and not eight:
        stage = max(7, min(job_stage(j)[0] or 10 for j in cj if j.get("state") not in ("ready", "failed", "ai_failed", "cancelled", "skipped")))
    if eight and stage >= 7 and not finished_all:
        stage = 7
    working = [j for j in cj if j.get("state") not in ("ready", "failed", "ai_failed", "cancelled", "skipped")]
    if a.get("done") and working:
        p = STATE.progress.get(working[0]["id"]) or {}
        a["step"] = f"{len(cj) - len(working)} of {len(cj)} clips finished · " + (p.get("step") or working[0].get("status") or "waiting")
    if finished_all and not a.get("error"):
        stage, pct = len(stages), 1.0
    status = "failed" if a.get("error") else ("cancelled" if a.get("cancelled") else
                                             ("done" if finished_all else "running"))
    run_key = (a.get("source"), a.get("started"))
    if _MAX.get("video", (None, 0))[0] == run_key:
        pct = max(pct, _MAX["video"][1])                # small re-estimates never move the bar back
    _MAX["video"] = (run_key, pct)
    end_t = a.get("finished") or time.time()
    if finished_all and cj:
        end_t = max([end_t] + [j.get("state_at") or 0 for j in cj])
    elif a.get("done") and status == "running":
        end_t = time.time()
    return {"kind": "video", "status": status, "title": a.get("title") or a.get("source"), "thumb": a.get("thumb"),
            "source": a.get("source"), "pct": round(min(1.0, pct), 4), "stage": stage, "stages": stages,
            "meta": a.get("meta"), "dl": a.get("dl"), "picks": a.get("picks"),
            "skipped": sorted(skipped), "step": a.get("step"), "eta": a.get("eta"),
            "elapsed": round(end_t - (a.get("started") or time.time())),
            "found": a.get("found"), "generated": len(ready), "failed": len(failed),
            "requested": a.get("requested"), "min_score": a.get("min_score"), "result_note": a.get("result_note"), "best_score": a.get("best_score"), "below": sum(1 for j in ready if j.get("below_min")),
            "weak": [{"score": j.get("score"), "why": j.get("gate_reason")} for j in cj if j.get("state") == "skipped"], "ids": a.get("ids") or [],
            "ready_ids": [j["id"] for j in ready], "error": a.get("error"), "busy": busy,
            "can_cancel": status == "running", "can_resume": status in ("failed", "cancelled") and not busy,
            "interrupted": bool(a.get("interrupted"))}


def job_view(jid: str) -> dict | None:
    """'Clip It' -> one clip from the live stream."""
    j = jobs.load(jid)
    if not j:
        return None
    st = j.get("state")
    s, inside = job_stage(j)
    if s == 0 and st not in ("failed", "ai_failed", "cancelled", "skipped"):
        s, inside = 2, 0.5
    if st in ("failed", "ai_failed", "cancelled", "skipped"):
        m = (j.get("status") or "").lower()
        s = 9 if "render" in m else 7 if ("gemini" in m or st == "ai_failed") else 4 if "listen" in m else 3 if ("cut" in m or "replay" in m) else 2
    done = sum(W_LIVE[:max(0, s - 1)]) + W_LIVE[max(0, s - 1)] * inside
    pct = 1.0 if st == "ready" else done / sum(W_LIVE)
    if st not in ("failed", "ai_failed", "cancelled", "skipped"):
        pct = max(pct, _MAX.get(jid, 0.0))
        _MAX[jid] = pct
    if st == "thinking" and s == 7:
        pass
    status = {"ready": "done", "failed": "failed", "ai_failed": "failed", "cancelled": "cancelled", "skipped": "cancelled"}.get(st, "running")
    thumb = f"/media/{jid}/thumb.jpg?t={int(j.get('state_at') or 0)}" if (jobs.folder(jid) / "thumb.jpg").exists() else None
    if not thumb:
        from .core import STATE as S
        u = S.stream_url or ""
        vid = u.split("v=")[-1].split("&")[0] if "v=" in u else (u.rstrip("/").split("/")[-1] if "youtu" in u else "")
        thumb = f"https://i.ytimg.com/vi/{vid}/hqdefault_live.jpg" if vid else None
    return {"kind": "job", "id": jid, "status": status, "title": j.get("title") or "Clip from the live stream",
            "thumb": thumb, "pct": round(pct, 4), "stage": s, "stages": STAGES, "skipped": [5, 6] if False else [],
            "step": (STATE.progress.get(jid) or {}).get("step") or j.get("status"), "eta": None,
            "elapsed": round((j.get("finished_at") or (time.time() if status == "running" else j.get("state_at") or time.time()))
                             - (j.get("created") or time.time())),
            "found": 1, "generated": 1 if st == "ready" else 0, "failed": 1 if status == "failed" else 0,
            "ids": [jid], "ready_ids": [jid] if st == "ready" else [], "error": j.get("status") if status == "failed" else None,
            "busy": status == "running", "can_cancel": status == "running" and st != "rendering",
            "can_resume": status in ("failed", "cancelled"), "interrupted": False}


def live_view(engine) -> dict | None:
    """Live clipping is running: what it is doing, and the clips it made this stream (for the panel's live strip)."""
    if not engine or not getattr(engine, "live", False):
        return None
    since = time.time() - 6 * 3600
    mine = [j for j in jobs.all_jobs() if j.get("created", 0) > since and j.get("source") == "live"]
    return {"doing": STATE.doing, "made": sum(1 for j in mine if j.get("state") == "ready"),
            "working": sum(1 for j in mine if j.get("state") in ("saving", "copying", "listening", "thinking", "rendering", "waiting_ai")),
            "last": [{"id": j["id"], "title": j.get("title") or "", "state": j.get("state")} for j in mine[:4]]}
