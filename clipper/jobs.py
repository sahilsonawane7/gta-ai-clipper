"""Every clip is a folder data/clips/<id>/ with job.json. Saved after every step, so
half-done clips finish by themselves after a restart."""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import uuid
from pathlib import Path

from .core import CLIPS, RAW, CFG, log

_lock = threading.RLock()

# steps a clip goes through
STATES = ["saving", "listening", "thinking", "waiting_ai", "rendering", "candidate", "ready", "failed", "ai_failed", "skipped"]


def new_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]


def folder(jid: str) -> Path:
    return CLIPS / jid


def save(job: dict) -> dict:
    with _lock:
        job["updated"] = time.time()
        d = folder(job["id"])
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / "job.json.tmp"
        tmp.write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, d / "job.json")
    return job


def load(jid: str) -> dict | None:
    p = folder(jid) / "job.json"
    if not p.exists():
        return None
    with _lock:
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None


def update(jid: str, force: bool = False, **changes) -> dict | None:
    with _lock:
        job = load(jid)
        if job is None:
            return None
        if job.get("state") == "cancelled" and "state" in changes and not force:
            changes.pop("state")                          # cancelled by you: a late worker cannot undo that
        if "state" in changes and changes["state"] != job.get("state"):
            changes.setdefault("state_at", time.time())     # Queue page: how long in this stage
        job.update(changes)
        return save(job)


def all_jobs() -> list[dict]:
    out = []
    for d in CLIPS.iterdir():
        if d.is_dir():
            j = load(d.name)
            if j:
                out.append(j)
    out.sort(key=lambda j: j.get("created", 0), reverse=True)
    return out


def create(source: str, moment_ts: float, triggers: list[dict], **extra) -> dict:
    if "game" not in extra:                     # lock the stream's game into the clip (never guessed per clip)
        from . import game
        extra["game"] = game.current()
    job = {
        "id": new_id(), "created": time.time(), "source": source, "moment_ts": moment_ts,
        "triggers": triggers, "state": "saving", "status": "Waiting for the reaction...",
        "score_bonus": 0.0, "approved": None, "attempts": 0, "next_try": 0,
        "look": None, "youtube_id": None, "edits": {}, **extra,
    }
    return save(job)


def delete(jid: str) -> None:
    shutil.rmtree(folder(jid), ignore_errors=True)


VIDEO = (".mkv", ".mp4", ".mov", ".webm", ".ts", ".flv", ".avi", ".m4v")


def active(j: dict) -> bool:
    """A project you may still work on: being made, failed (can be retried), waiting for your choice, or a finished clip
    that is not on YouTube yet and not rejected."""
    if j.get("approved") is False:
        return False
    if j.get("state") in ("skipped", "cancelled"):
        return False
    return not (j.get("state") == "ready" and j.get("youtube_id"))


def footage() -> list[dict]:
    """Every footage file with the time it will be deleted, or why it is kept (delete_at None). The ONLY list the automatic
    clean-up and 'Clear cache' work from."""
    days = max(7, CFG["moment"]["keep_raw_days"])
    off, need, broken = RAW.parent / "offline", {}, False
    for d in CLIPS.iterdir():
        if (d / "job.json").exists():
            j = load(d.name)
            if j is None:
                broken = True                               # can't tell what this clip needs: delete nothing
            elif j.get("raw"):
                need.setdefault(os.path.normcase(os.path.abspath(j["raw"])), []).append(j)
    works = {os.path.dirname(p) for p, js in need.items() if any(active(j) for j in js)}
    out = []

    def add(f: Path, what: str, keep: str | None, title: str = ""):
        try:
            if f.is_file():
                st = f.stat()
                out.append({"path": f, "name": f.name, "what": what, "title": title, "bytes": st.st_size,
                            "keep": "a clip record can't be read" if broken else keep,
                            "delete_at": None if broken or keep else st.st_mtime + days * 86400})
        except OSError:
            pass
    for f in RAW.glob("*"):
        js = need.get(os.path.normcase(os.path.abspath(f)), [])
        t = next(((j.get("edits") or {}).get("title") or (j.get("ai") or {}).get("title") or "" for j in js), "")
        add(f, "raw footage", "active project" if any(active(j) for j in js) else None, t)
    top = [f for f in off.glob("*") if f.is_file()]
    for f in top:                                           # whole recordings + the notes that belong to them
        add(f, "original recording" if f.suffix.lower() in VIDEO else "notes of a recording", "original recording")
    for f in (off / "work").rglob("*"):
        add(f, "working file", "active project" if os.path.normcase(os.path.abspath(f.parent)) in works else None)
    for n in ("source.mp4", "source.json", "trimsrc.mp4", "trimsrc.json"):
        for f in CLIPS.glob("*/" + n):
            j = load(f.parent.name)
            add(f, "preview copy", "active project" if j and active(j) else None)
    return out


def cleanup_raw() -> None:
    """Footage older than your 'Keep raw footage for' setting, only when you switched that on. Never original recordings or
    footage of active projects."""
    if not CFG.get("storage", {}).get("auto_clean_footage", False):
        return
    now = time.time()
    for x in footage():
        if x["delete_at"] and x["delete_at"] < now:
            try:
                x["path"].unlink()
                log.info("Deleted old %s %s (older than %s days)", x["what"], x["name"], CFG["moment"]["keep_raw_days"])
            except OSError:
                pass
