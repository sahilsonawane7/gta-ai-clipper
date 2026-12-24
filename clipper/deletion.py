"""DELETION: the ONE place where clips are permanently deleted - by you (one / several) and when a
rejected clip's waiting time is over (never a clip that is on YouTube: its record belongs to your history).
Low-scoring clips are only set aside (skipped), never deleted.

What is deleted: the clip's own folder (video, clean video, thumbnail, previews, temporary files, its record)
and the app-made raw cut of that moment in data/raw - but only when no other clip uses that file.
NEVER deleted: original stream recordings, the live buffer, downloaded / uploaded source videos
(anything outside data/clips and data/raw), files another clip still uses, clips being made or uploaded.
A clip counts as deleted only after its files are really gone; otherwise the error is reported and the record kept.
Every deletion is written to data/deletions.jsonl (id, title, score, why, when).
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
from pathlib import Path

from . import jobs
from .core import CFG, CLIPS, DATA, RAW, STATE, log

AUDIT = DATA / "deletions.jsonl"
BUSY = ("saving", "copying", "listening", "thinking", "waiting_ai", "rendering")
_lock = threading.Lock()


def _inside(p: Path, root: Path) -> bool:
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def can_delete(j: dict) -> str | None:
    """None = may be deleted; else the reason it may not (right now)."""
    if j.get("state") in BUSY:
        return ("it is being re-rendered right now - wait until it is ready" if j.get("rendered_at")
                else "it is still being made - stop it first (Queue) or wait")
    if j.get("upload_state") == "uploading":
        return "it is uploading to YouTube right now"
    return None


def _raw_shared(j: dict, all_jobs: list[dict]) -> bool:
    raw = os.path.normcase(os.path.abspath(j.get("raw") or ""))
    return any(o["id"] != j["id"] and os.path.normcase(os.path.abspath(o.get("raw") or "")) == raw for o in all_jobs if o.get("raw"))


def delete_clip(jid: str, why: str, by: str = "you", all_jobs: list[dict] | None = None) -> dict:
    """Permanently delete one clip. {ok, id, title, error?, files}."""
    with _lock:
        j = jobs.load(jid)
        folder = jobs.folder(jid)
        if not j:
            if folder.exists() and _inside(folder, CLIPS):          # a broken folder without a record
                shutil.rmtree(folder, ignore_errors=True)
            return {"ok": not folder.exists(), "id": jid, "title": "", "error": None if not folder.exists() else "could not remove the folder", "files": []}
        title = (j.get("edits") or {}).get("title") or (j.get("ai") or {}).get("title") or jid
        no = can_delete(j)
        if no:
            return {"ok": False, "id": jid, "title": title, "error": f"Not deleted: {no}", "files": []}
        if not _inside(folder, CLIPS):
            return {"ok": False, "id": jid, "title": title, "error": "Not deleted: the clip folder is not inside data/clips", "files": []}
        removed, errors = [], []
        # 1. the clip's own files (everything except the record, which goes last)
        for f in sorted(folder.rglob("*"), key=lambda x: -len(x.parts)):
            if f.name == "job.json":
                continue
            try:
                if f.is_dir():
                    f.rmdir()
                else:
                    f.unlink()
                    removed.append(f.name)
            except OSError as e:
                errors.append(f"{f.name}: {e.strerror or e}")
        # 2. the app-made raw cut of this moment - never a source video, never a file another clip uses
        raw = Path(j.get("raw") or "")
        raw_note = None
        if raw.name and raw.exists():
            if not _inside(raw, RAW):
                raw_note = "source / original footage kept"
            elif _raw_shared(j, all_jobs if all_jobs is not None else jobs.all_jobs()):
                raw_note = "raw footage kept (another clip uses it)"
            else:
                try:
                    raw.unlink()
                    removed.append("raw:" + raw.name)
                except OSError as e:
                    errors.append(f"raw footage: {e.strerror or e}")
        if errors:                                    # keep the record: the clip is NOT reported as deleted
            jobs.update(jid, delete_error="; ".join(errors)[:300], delete_error_at=time.time())
            log.warning("Delete %s failed: %s", jid, errors)
            return {"ok": False, "id": jid, "title": title, "error": "Could not delete: " + "; ".join(errors)[:300], "files": removed}
        # 3. the record + folder
        try:
            (folder / "job.json").unlink()
            if by == "you":
                from . import learning
                learning.note(jid, j, "delete")
            folder.rmdir()
        except OSError as e:
            return {"ok": False, "id": jid, "title": title, "error": f"Could not remove the record: {e.strerror or e}", "files": removed}
        audit = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "id": jid, "title": title, "score": j.get("score"),
                 "source": j.get("source"), "why": why, "by": by, "files": len(removed), "note": raw_note}
        try:
            with open(AUDIT, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(audit, ensure_ascii=False) + "\n")
        except OSError:
            pass
        log.info("Deleted clip %s (%s) - %s", jid, title[:60], why)
        return {"ok": True, "id": jid, "title": title, "error": None, "files": removed, "note": raw_note}


def delete_many(ids: list[str], why: str, by: str = "you") -> dict:
    alls = jobs.all_jobs()
    res = [delete_clip(i, why, by, alls) for i in dict.fromkeys(ids)]
    return {"deleted": [r for r in res if r["ok"]], "failed": [r for r in res if not r["ok"]]}


# ------------------------------------------------------------------ space: scheduled clips that are safely on YouTube
FREE_FROM = 1796947200.0                               # 11 Dec 2026: only uploads after you asked for this
KEEP_FILES = ("job.json", "thumb.jpg")                 # the record, its numbers and the small picture stay


def _youtube_has(ids: list[str]) -> set[str]:
    """The videos YouTube has fully received and processed. Reads only: nothing on YouTube is changed."""
    from . import post
    ok = set()
    for i in range(0, len(ids), 50):
        r = post.service().videos().list(part="status,processingDetails", id=",".join(ids[i:i + 50])).execute(num_retries=2)
        for x in r.get("items") or []:
            st = x.get("status") or {}
            if (st.get("uploadStatus") == "processed" and (st.get("publishAt") or st.get("privacyStatus") == "public")
                    and (x.get("processingDetails") or {}).get("processingStatus", "succeeded") == "succeeded"):
                ok.add(x["id"])
    return ok


def free_waiting(all_jobs: list[dict]) -> list[dict]:
    return [j for j in all_jobs if j.get("youtube_id") and j.get("upload_state") == "done" and j.get("state") == "ready"
            and (j.get("publish_at") or j.get("upload_reason") == "scheduled") and not j.get("space_freed_at")
            and (j.get("upload_started") or 0) >= FREE_FROM and j.get("source") != "zztest"]


def free_uploaded() -> int:
    """Deletes the local video files of scheduled clips once YouTube has them. The YouTube video, the clip's record,
    its numbers and its small picture stay. -> bytes freed"""
    if CFG.get("storage", {}).get("free_scheduled", True) is False:
        return 0
    alls = jobs.all_jobs()
    todo = free_waiting(alls)
    if not todo:
        return 0
    there, total = _youtube_has([j["youtube_id"] for j in todo]), 0
    for old in todo:
        with _lock:
            j = jobs.load(old["id"])
            if not j or j.get("youtube_id") not in there or j.get("space_freed_at") or can_delete(j):
                continue
            folder, got, left = jobs.folder(j["id"]), 0, 0
            if not _inside(folder, CLIPS):
                continue
            files = [f for f in folder.rglob("*") if f.is_file() and not (f.parent == folder and f.name in KEEP_FILES)]
            raw = Path(j.get("raw") or "")
            if raw.name and raw.is_file() and _inside(raw, RAW) and not _raw_shared(j, alls):
                files.append(raw)
            for f in files:
                try:
                    n = f.stat().st_size
                    f.unlink()
                    got += n
                except OSError:
                    left += 1                           # in use right now: next round
            for d in sorted((d for d in folder.rglob("*") if d.is_dir()), key=lambda d: -len(d.parts)):
                try:
                    d.rmdir()
                except OSError:
                    pass
            total += got
            if not left:
                jobs.update(j["id"], space_freed_at=time.time(), freed_bytes=got)
            title = (j.get("edits") or {}).get("title") or (j.get("ai") or {}).get("title") or j["id"]
            try:
                with open(AUDIT, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "id": j["id"], "title": title, "score": j.get("score"),
                                         "source": j.get("source"), "why": "space freed: scheduled and safely on YouTube (record kept)",
                                         "by": "app", "files": len(files) - left, "note": f"youtube {j['youtube_id']}"}, ensure_ascii=False) + "\n")
            except OSError:
                pass
            log.info("Space freed for %s: %.0f MB (it is on YouTube as %s)", j["id"], got / 1e6, j["youtube_id"])
    if total:
        STATE.event(f"{total / 1e6:.0f} MB freed: scheduled clips that are safely on YouTube", "storage")
    return total


# ------------------------------------------------------------------ automatic low-score deletion
def auto_cfg() -> dict:
    c = CFG.get("cleanup", {})
    return {"enabled": bool(c.get("auto_delete_low", False)), "min_score": float(c.get("auto_delete_below", 8)),
            "live": bool(c.get("auto_delete_live", True)), "finished": bool(c.get("auto_delete_finished", True)),
            "since": float(c.get("auto_delete_since", 0) or 0)}


def low_score_applies(j: dict) -> tuple[bool, str]:
    """Only NEW clips the app made BY ITSELF, with a real final score. Never clips you asked for, never a clip
    without a score (an AI error is not a zero), never clips from before the rule was switched on."""
    from .quality import is_user_clip
    c = auto_cfg()
    if not c["enabled"]:
        return False, "off"
    if is_user_clip(j) or j.get("force_render") or j.get("gate_reason") == "approved by you":
        return False, "asked for / approved by you"
    if (j.get("created") or 0) < c["since"]:
        return False, "made before the low-score rule was switched on"
    live = j.get("source") == "live"
    if (live and not c["live"]) or (not live and not c["finished"]):
        return False, "not for this kind of clip"
    sc = j.get("score")
    if not isinstance(sc, (int, float)) or not j.get("ai") or j.get("state") in ("ai_failed", "waiting_ai"):
        return False, "no final score (kept for review)"
    if sc >= c["min_score"]:
        return False, f"score {sc:g} meets {c['min_score']:g}"
    return True, f"score {sc:g} is under your low-score limit {c['min_score']:g}/10"


# ------------------------------------------------------------------ rejected clips: deleted after the waiting time
def retention_cfg() -> dict:
    c = CFG.get("cleanup", {})
    h = c.get("reject_retention_hours", 24)
    if str(h) == "custom":
        h = c.get("reject_custom_hours", 12)
    try:
        h = float(h)
    except (TypeError, ValueError):
        h = 24.0
    return {"enabled": bool(c.get("reject_auto_delete", False)), "hours": max(1.0, h)}


def reject_deadline(j: dict) -> float | None:
    if j.get("approved") is not False or not j.get("rejected_at"):
        return None
    return float(j["rejected_at"]) + retention_cfg()["hours"] * 3600


def expire_rejected() -> list[dict]:
    """Delete rejected clips whose waiting time is over (also those that ran out while the app was closed)."""
    if not retention_cfg()["enabled"]:
        return []
    now = time.time()
    alls = jobs.all_jobs()
    out = []
    for j in alls:
        d = reject_deadline(j)
        if d is not None and d <= now and not j.get("youtube_id"):
            what = "clip" if j.get("state") == "ready" else "moment"
            r = delete_clip(j["id"], f"rejected {what}, {retention_cfg()['hours']:g} h after the reject", "automatic (rejected)", alls)
            out.append(r)
            if r["ok"]:
                STATE.event(f"Deleted rejected {what} '{r['title'][:50]}' (rejected {retention_cfg()['hours']:g} h ago)", "info")
            else:
                STATE.event(f"Could not delete rejected {what} '{r['title'][:50]}': {r['error']} - tried again later", "info")
    return out


def worker(stop: threading.Event):
    """Runs at start (catches up on deadlines missed while the app was closed), then every 10 minutes."""
    while True:
        try:
            expire_rejected()
        except Exception as e:  # noqa: BLE001
            log.warning("Rejected-clip cleanup failed: %s", e)
        if stop.wait(600):
            return
