"""Upload page: any video of yours -> YouTube with the title / description you typed, and changing videos already on your channel.

Clips made by the app have their own upload (post.upload). Here nothing happens without your click; private unless you choose otherwise.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import post
from .core import CFG, DATA, STATE, log

STORE = DATA / "ytpost.json"
FILES = DATA / "downloads" / "to-youtube"          # copies of files you picked in the browser; removed after the upload
VIDEO = (".mp4", ".mkv", ".mov", ".webm", ".flv", ".ts", ".m4v", ".avi")
CATEGORIES = {"20": "Gaming", "24": "Entertainment", "23": "Comedy", "22": "People & Blogs", "10": "Music", "17": "Sports",
              "19": "Travel", "25": "News", "26": "How-to & Style", "27": "Education", "28": "Science & Technology", "1": "Film", "2": "Cars"}
KEEP = 40
_lock = threading.RLock()
_items: list[dict] | None = None
_stop: set[str] = set()


class Stopped(Exception):
    pass


def _load() -> list[dict]:
    global _items
    with _lock:
        if _items is None:
            try:
                _items = json.loads(STORE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                _items = []
            for x in _items:
                if x["state"] in ("waiting", "uploading"):
                    x.update(state="failed", error="The app was closed during the upload. Look in YouTube Studio first: if the video is not there, press Try again.")
        return _items


def _save():
    with _lock:
        tmp = STORE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_items, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, STORE)


def _get(i: str) -> dict:
    x = next((x for x in _load() if x["id"] == i), None)
    if not x:
        raise KeyError(i)
    return x


def listing() -> dict:
    with _lock:
        return {"items": [{k: v for k, v in x.items() if k not in ("file", "copy", "details", "clip", "thumb")} | {"thumb": bool(x.get("thumb"))} for x in _load()],
                "categories": CATEGORIES, "can_schedule": post.can_schedule()}


# ------------------------------------------------------------------ what you typed
def details(b: dict) -> dict:
    """Checked title / description / tags / visibility. ValueError = what to change. Nothing is cut off silently."""
    title = " ".join(str(b.get("title") or "").split())
    desc = str(b.get("description") or "").replace("\r\n", "\n").strip()
    if not title:
        raise ValueError("The video needs a title")
    if len(title) > 100:
        raise ValueError(f"The title is too long: {len(title)} of 100 characters")
    if len(desc.encode("utf-8")) > 5000:
        raise ValueError("The description is too long for YouTube (5000 characters; Hindi letters count as 3)")
    if re.search(r"[<>]", title + desc):
        raise ValueError("YouTube does not allow < or > in the title or description")
    tags = list(dict.fromkeys(t for t in (t.strip().lstrip("#").strip() for t in re.split(r"[,\n]", str(b.get("tags") or ""))) if t))
    if sum(len(t) + 1 + (2 if " " in t else 0) for t in tags) > 500 or any(c in t for t in tags for c in "<>\""):
        raise ValueError("Too many tags (500 characters together), or a tag contains < > \"")
    pv, pa = str(b.get("privacy") or "private"), None
    if pv not in ("private", "unlisted", "public", "schedule"):
        raise ValueError("Unknown visibility")
    if pv == "schedule":
        try:
            t = datetime.fromisoformat(str(b.get("publish_at") or "").replace("Z", "+00:00"))
            if t.tzinfo is None:
                raise ValueError
        except ValueError:
            raise ValueError("Pick the date and time it should go public") from None
        ahead = CFG["schedule"]["min_minutes_ahead"]
        if t < datetime.now(timezone.utc) + timedelta(minutes=ahead):
            raise ValueError(f"Pick a time at least {ahead} minutes from now")
        pa, pv = t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "private"
    if b.get("privacy") not in (None, "private") and b.get("confirm") != b.get("privacy"):
        raise ValueError("Please confirm that it may be seen by others")
    cat = str(b.get("category") or "20")
    if not re.fullmatch(r"\d{1,3}", cat):
        raise ValueError("Unknown category")
    return {"title": title, "description": desc, "tags": tags, "privacy": pv, "publish_at": pa, "category": cat}


def tidy(title: str, desc: str, tags) -> dict:
    """Text that came with a download, made to fit the form (you see and change it before anything is sent)."""
    d = re.sub(r"[<>]", "", desc or "").encode("utf-8")[:5000].decode("utf-8", "ignore")
    keep, n = [], 0
    for t in tags or []:
        t = re.sub(r"[<>\",]", "", t).strip()
        n += len(t) + 3
        if t and n <= 500:
            keep.append(t)
    return {"title": re.sub(r"[<>]", "", title or "")[:100].strip(), "description": d.strip(), "tags": ", ".join(keep)}


def from_download(i: str, n: int = 0) -> dict:
    from . import grab
    x = grab._get(i)
    p = Path(x["files"][n]["path"])
    if not p.exists():
        raise ValueError("The downloaded file is not there any more")
    return {"file": p.name, "size": p.stat().st_size, "kind": kind(p), "site": x["site"], "by": x.get("by") or "", **tidy(x["title"], x.get("desc", ""), x.get("tags"))}


def kind(p: Path) -> str:
    """"short" / "video" / "" (not known): how YouTube will show this file."""
    try:
        return post.kind(p)["kind"]
    except Exception as e:  # noqa: BLE001
        log.warning("Shape of %s not read: %s", p.name, str(e)[:120])
        return ""


def picked(token: str) -> Path:
    """A file the browser sent (upload_file in server.py). Only names inside our own folder."""
    p = FILES / Path(token).name
    if not token or not p.is_file():
        raise ValueError("Choose the video file again")
    return p


# ------------------------------------------------------------------ upload
def add(b: dict) -> dict:
    from . import upedit
    d = details(b)
    clip = upedit.clip_job(b["clip"]) if b.get("clip") else None
    if clip and (clip.get("source") != "upload" or clip.get("state") != "ready"):
        raise ValueError("This edited video is not ready yet")
    p, copy = upedit.locate(b), not b.get("download")
    if (b.get("download") or clip and clip.get("own_needed")) and b.get("mine") is not True:
        raise ValueError("Tick the box first: is this your video, or do you have permission?")
    if b.get("thumb"):
        upedit.shot_file(str(b["thumb"]))
    if not post.secret("YOUTUBE_TOKEN"):
        raise RuntimeError("You are not logged in to YouTube. Open Settings and log in first.")
    with _lock:
        if any(x["state"] in ("waiting", "uploading") and (x["file"] == str(p) or clip and x.get("clip") == clip["id"]) for x in _load()):
            raise RuntimeError("This video is already being uploaded")
    if clip:                                               # its own copy: you can go on editing while it uploads
        FILES.mkdir(parents=True, exist_ok=True)
        own = FILES / f"{time.strftime('%Y%m%d-%H%M%S')}-{clip['id'][-4:]}-edited.mp4"
        if p.stat().st_size + 2e9 > shutil.disk_usage(FILES).free:
            raise RuntimeError("Not enough free space on this PC")
        shutil.copyfile(p, own)
        p = own
    with _lock:
        x = {"id": uuid.uuid4().hex[:10], "file": str(p), "copy": copy, "details": d, "title": d["title"], "privacy": d["privacy"], "kind": kind(p),
             "publish_at": d["publish_at"], "state": "waiting", "pct": 0, "error": "", "video": "", "size": p.stat().st_size, "added": time.time(),
             "clip": clip["id"] if clip else "", "thumb": str(b.get("thumb") or ""), "note": ""}
        _items.insert(0, x)
        for old in [y for y in _items[KEEP:] if y["state"] not in ("waiting", "uploading")]:
            _drop(old)
        _save()
    threading.Thread(target=_send, args=(x,), daemon=True, name="ytpost").start()
    return x


def _drop(x: dict):
    _items.remove(x)
    _free(x)


def _free(x: dict):
    """The app's own copy of a file goes away, unless an edit still needs it. Your files and downloads always stay."""
    from . import upedit
    if x["copy"] and not upedit.in_use(x["file"]):
        Path(x["file"]).unlink(missing_ok=True)


def _send(x: dict):
    d = x["details"]
    status = {"privacyStatus": d["privacy"], "selfDeclaredMadeForKids": False}
    if d["publish_at"]:
        status["publishAt"] = d["publish_at"]
    body = {"snippet": {"title": d["title"], "description": d["description"], "tags": d["tags"], "categoryId": d["category"]}, "status": status}

    def at(f):
        if x["id"] in _stop:
            raise Stopped
        x["state"], x["pct"] = "uploading", round(f, 3)
    try:
        vid = post.send(body, Path(x["file"]), at)
        post._record("page-" + x["id"], vid, False)
        note = ""
        if x.get("thumb"):                                 # a refused thumbnail never makes the upload fail
            from . import upedit
            note = upedit.set_thumb(vid, x["thumb"])
        with _lock:
            x.update(state="done", video=vid, pct=1, note=note)
            _save()
            _free(x)
        log.info("Uploaded %s from the Upload page: https://youtu.be/%s (%s)", d["privacy"].upper(), vid, d["title"])
        STATE.event(f"Uploaded to YouTube: {d['title'][:50]}", "upload_done")
    except Exception as e:  # noqa: BLE001
        stopped = isinstance(e, Stopped)
        with _lock:
            x.update(state="cancelled" if stopped else "failed", error="" if stopped else plain(e))
            _save()
        if not stopped:
            log.warning("Upload page: '%s' failed: %s", d["title"], str(e)[:400])
    finally:
        _stop.discard(x["id"])


def plain(e: Exception) -> str:
    m = str(e)
    low = m.lower()
    if isinstance(e, post.LoginExpired):
        return "The YouTube login has expired. Log in again in Settings, then press Try again."
    if isinstance(e, FileNotFoundError):
        return "The video file is not there any more."
    if "quotaexceeded" in low or "exceeded your" in low and "quota" in low:
        return "YouTube's daily limit for this app is used up. Try again tomorrow after about 1:30 PM."
    if "uploadlimitexceeded" in low:
        return "Your channel has reached YouTube's upload limit for today. Try again tomorrow."
    if "insufficient" in low:
        return post.NEED_RELOGIN
    if any(k in low for k in ("timed out", "connection", "getaddrinfo", "unable to find the server", "ssl")):
        return "The internet connection was lost. Press Try again."
    return "YouTube said: " + m[:200]


def retry(i: str):
    with _lock:
        x = _get(i)
        if x["state"] not in ("failed", "cancelled"):
            return
        if not Path(x["file"]).exists():
            raise RuntimeError("The video file is not there any more. Choose it again above.")
        pa = x["details"]["publish_at"]
        if pa and not post._future(pa):
            raise RuntimeError("The time you picked has passed. Remove this and upload it with a new time.")
        x.update(state="waiting", error="", pct=0)
        _stop.discard(i)
        _save()
    threading.Thread(target=_send, args=(x,), daemon=True, name="ytpost").start()


def cancel(i: str):
    if _get(i)["state"] in ("waiting", "uploading"):
        _stop.add(i)


def remove(i: str):
    """Only the line here. A video on YouTube stays there."""
    with _lock:
        x = _get(i)
        if x["state"] in ("waiting", "uploading"):
            raise RuntimeError("Cancel it first")
        _drop(x)
        _save()


# ------------------------------------------------------------------ videos already on your channel
def video_id(text: str) -> str:
    text = (text or "").strip()
    if re.fullmatch(r"[\w-]{11}", text):
        return text
    m = re.search(r"studio\.youtube\.com/video/([\w-]{11})", text)
    if m:
        return m.group(1)
    from . import grab
    site, url = grab.clean(text)
    if site != "YouTube":
        raise ValueError("Paste the link of a video on your YouTube channel")
    return url[-11:]


def _mine(y, vid: str) -> dict:
    ch = y.channels().list(part="id", mine=True).execute().get("items") or [{}]
    v = (y.videos().list(part="snippet,status", id=vid).execute().get("items") or [None])[0]
    if not v:
        raise ValueError("YouTube does not know this video. It was deleted, or the link is wrong.")
    if v["snippet"]["channelId"] != ch[0].get("id"):
        raise ValueError("This video is not on your channel, so it can't be changed.")
    return v


def latest() -> list[dict]:
    y = post.service()
    ch = (y.channels().list(part="contentDetails", mine=True).execute().get("items") or [None])[0]
    if not ch:
        return []
    r = y.playlistItems().list(part="snippet,status", maxResults=30, playlistId=ch["contentDetails"]["relatedPlaylists"]["uploads"]).execute()
    return [{"id": i["snippet"]["resourceId"]["videoId"], "title": i["snippet"]["title"], "privacy": (i.get("status") or {}).get("privacyStatus", "")}
            for i in r.get("items", [])]


def read(text: str) -> dict:
    vid = video_id(text)
    v = _mine(post.service(), vid)
    s, st = v["snippet"], v["status"]
    return {"id": vid, "title": s["title"], "description": s.get("description", ""), "tags": ", ".join(s.get("tags") or []), "category": s.get("categoryId", "20"),
            "privacy": "schedule" if st.get("publishAt") else st["privacyStatus"], "publish_at": st.get("publishAt"), "src": here(vid)}


def here(vid: str) -> dict | None:
    """The file of this video when it is still on this PC (for a thumbnail screenshot)."""
    from . import jobs
    ids = [j["id"] for j in jobs.all_jobs() if j.get("youtube_id") == vid] + [x["clip"] for x in _load() if x["video"] == vid and x.get("clip")]
    return next(({"clip": i} for i in ids if (jobs.folder(i) / "clip.mp4").exists()), None)


def change(vid: str, b: dict) -> str:
    """-> "" or why the thumbnail was not taken. Writes your text to YouTube. Everything this form does not show (language, licence, embedding ...) is read first and kept."""
    from . import upedit
    d = details(b)
    if b.get("thumb"):
        upedit.shot_file(str(b["thumb"]))
    y = post.service()
    v = _mine(y, video_id(vid))
    sn = {k: v["snippet"][k] for k in ("defaultLanguage", "defaultAudioLanguage") if v["snippet"].get(k)}
    sn.update(title=d["title"], description=d["description"], tags=d["tags"], categoryId=d["category"])
    st = {k: v["status"][k] for k in ("embeddable", "license", "publicStatsViewable", "selfDeclaredMadeForKids", "containsSyntheticMedia") if k in v["status"]}
    st["privacyStatus"] = d["privacy"]
    if d["publish_at"] or v["status"].get("publishAt"):
        st["publishAt"] = d["publish_at"]                                        # None = the old schedule is taken away
    y.videos().update(part="snippet,status", body={"id": v["id"], "snippet": sn, "status": st}).execute()
    with _lock:
        for x in _load():
            if x["video"] == v["id"]:
                x.update(title=d["title"], privacy=d["privacy"], publish_at=d["publish_at"])
        _save()
    log.info("Changed on YouTube: %s (%s, %s)", v["id"], d["title"], d["privacy"])
    return upedit.set_thumb(v["id"], str(b["thumb"])) if b.get("thumb") else ""
