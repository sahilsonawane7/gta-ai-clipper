"""Downloads page: one YouTube / Instagram link -> the whole video in the best quality the site gives, saved on this PC.

Not the same as offline.py / remote.py (those make clips). Nothing is re-encoded: the best picture and the best sound are
fetched and put together in one MP4. One download at a time. While you are live, recording or playing it waits, so it never
takes the internet away from your stream; it goes on where it stopped.
yt-dlp needs the package yt-dlp-ejs in the version it names itself (pip show / METADATA), otherwise YouTube hides formats.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .core import CFG, DATA, FFPROBE, STATE, log

STORE = DATA / "downloads.json"
WORK = DATA / "downloads" / "parts"
KEEP = 60                                         # lines in the list; files are never removed by the app
FORMATS = {
    "best": "bv*+ba/b",                           # yt-dlp's own order: resolution, fps, HDR, then the better codec
    "easy": "bv*[vcodec^=avc1]+ba[acodec^=mp4a]/b[vcodec^=avc1]/bv*+ba/b",      # H.264 + AAC: every editor and phone
}
ACTIVE = ("waiting", "downloading", "joining")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_lock = threading.RLock()
_items: list[dict] | None = None
_stop: set[str] = set()
_worker: threading.Thread | None = None


def folder() -> Path:
    v = (CFG.get("downloads") or {}).get("folder")
    return Path(v) if v else Path.home() / "Downloads" / "DrekQuel"


# ------------------------------------------------------------------ the link
def clean(text: str) -> tuple[str, str]:
    """(site, tidy link). ValueError = the reason, in plain words."""
    m = re.search(r"(?:https?://)?(?:[\w-]+\.)*(?:youtube\.com|youtu\.be|instagram\.com)(?:/[^\s\"'<>]*)?", text or "", re.I)
    u = urlparse(m.group(0) if m and "://" in m.group(0) else "https://" + m.group(0)) if m else None
    host = (u.hostname or "").lower() if u else ""
    if m and m.start() and (text[m.start() - 1].isalnum() or text[m.start() - 1] in "-.@/"):
        host = ""                                                                # notyoutube.com, other.com/youtube.com/...
    parts = [p for p in u.path.split("/") if p] if u else []
    if host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com"):
        if host == "youtu.be":
            vid = parts[0] if parts else ""
        elif parts and parts[0] in ("shorts", "live", "embed", "v"):
            vid = parts[1] if len(parts) > 1 else ""
        else:
            vid = (parse_qs(u.query).get("v") or [""])[0]
        if re.fullmatch(r"[\w-]{11}", vid):
            return "YouTube", "https://www.youtube.com/watch?v=" + vid
        raise ValueError("That is a channel, playlist or incomplete link. Open one video and copy its link.")
    if host == "instagram.com" or host.endswith(".instagram.com"):
        for i, p in enumerate(parts[:-1]):
            if p in ("p", "reel", "reels", "tv") and "share" not in parts[:i] and re.fullmatch(r"[\w-]{5,}", parts[i + 1]):
                return "Instagram", f"https://www.instagram.com/{'p' if p == 'p' else 'reel'}/{parts[i + 1]}/"
        if "stories" in parts:
            raise ValueError("Instagram only shows stories to people who are logged in, so the app can't get them.")
        raise ValueError("Open one reel or post on Instagram and copy its link (it contains /reel/ or /p/).")
    raise ValueError("Paste a YouTube or Instagram video link.")


def plain(msg: str) -> str:
    """yt-dlp's error in plain words."""
    m = re.sub(r"\x1b\[[0-9;]*m", "", msg).lower()
    if "no video in this post" in m or "no video formats" in m:
        return "There is no video in this post (only pictures)."
    if "private" in m:
        return "This video is private."
    if "members-only" in m or "members only" in m or "join this channel" in m:
        return "This video is only for paying members of the channel."
    if "confirm your age" in m or "age-restricted" in m or "inappropriate for some users" in m:
        return "This video has an age limit and only plays when logged in."
    if "not a bot" in m or "rate-limit" in m or "rate limit" in m or "429" in m:
        return "The site blocks downloads from your internet for now (too many requests). Try again in an hour."
    if "empty media response" in m or "login" in m or "log in" in m or "sign in" in m or "cookies" in m or "not granting access" in m:
        return "The site only shows this video to people who are logged in (private account or limited post), or it was deleted."
    if "not available in your country" in m or "geo" in m:
        return "This video is blocked in your country."
    if "unavailable" in m or "404" in m or "does not exist" in m or "been removed" in m or "terminated" in m:
        return "The video was not found. It was deleted, or the link is wrong."
    if "drm" in m:
        return "This video is copy-protected and can't be downloaded."
    if "no space" in m or "errno 28" in m:
        return "Not enough free space on this PC."
    if any(x in m for x in ("timed out", "connection", "getaddrinfo", "resolve", "network", "incompleteread")):
        return "The internet connection was lost. Press Try again: it goes on where it stopped."
    return "It did not work: " + re.sub(r"^error:\s*(\[[^\]]*\]\s*)?", "", re.sub(r"\x1b\[[0-9;]*m", "", msg), flags=re.I)[:200]


# ------------------------------------------------------------------ the list
def _load() -> list[dict]:
    global _items
    with _lock:
        if _items is None:
            try:
                _items = json.loads(STORE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                _items = []
            for x in _items:
                if x["state"] in ACTIVE:
                    x.update(state="failed", error="The app was closed. Press Try again: it goes on where it stopped.")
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
        out = []
        for x in _load():
            files = [{**{k: v for k, v in f.items() if k != "path"}, "name": Path(f["path"]).name, "there": Path(f["path"]).exists()}
                     for f in x.get("files") or []]
            out.append({**{k: v for k, v in x.items() if k not in ("desc", "tags")}, "files": files})
        return {"items": out, "folder": str(folder())}


def add(text: str, quality: str = "best") -> dict:
    site, url = clean(text)
    if quality not in FORMATS:
        raise ValueError("Unknown quality")
    with _lock:
        if any(x["url"] == url and x["quality"] == quality and x["state"] in ACTIVE for x in _load()):
            raise RuntimeError("This video is already in the list.")
        x = {"id": uuid.uuid4().hex[:10], "url": url, "site": site, "quality": quality, "state": "waiting", "title": "",
             "note": "", "error": "", "got": 0, "total": 0, "speed": 0, "eta": None, "files": [], "added": time.time()}
        _items.insert(0, x)
        for old in [y for y in _items[KEEP:] if y["state"] not in ACTIVE]:
            _items.remove(old)
            shutil.rmtree(WORK / old["id"], ignore_errors=True)
        _save()
    _wake()
    return x


def cancel(i: str):
    with _lock:
        x = _get(i)
        if x["state"] == "waiting":
            x.update(state="cancelled", note="")
            shutil.rmtree(WORK / i, ignore_errors=True)
            _save()
        elif x["state"] == "downloading":
            _stop.add(i)
        elif x["state"] == "joining":
            raise RuntimeError("It is almost done: the video is being put together.")


def retry(i: str):
    with _lock:
        x = _get(i)
        if x["state"] not in ("failed", "cancelled", "done"):
            return
        _stop.discard(i)
        x.update(state="waiting", error="", note="", got=0, total=0, speed=0, eta=None, files=[])
        _save()
    _wake()


def remove(i: str):
    """Only the line in the list. A finished video stays in its folder."""
    with _lock:
        x = _get(i)
        if x["state"] in ACTIVE:
            raise RuntimeError("Cancel it first.")
        _items.remove(x)
        shutil.rmtree(WORK / i, ignore_errors=True)
        _save()


def show(i: str = "", play: bool = False):
    f = next((Path(f["path"]) for f in (_get(i).get("files") or []) if Path(f["path"]).exists()), None) if i else None
    if i and not f:
        raise RuntimeError("The file is not there any more (moved or deleted).")
    if f and play:
        os.startfile(f)                                                          # noqa: S606 - a video this module saved
    elif f:
        subprocess.Popen(f'explorer /select,"{f}"')
    else:
        folder().mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["explorer", str(folder())])


# ------------------------------------------------------------------ the work
class _Wait(Exception):
    """You went live / started a game in the middle."""


def _busy() -> str:
    from . import trends
    try:
        return trends.live_now()
    except Exception as e:  # noqa: BLE001
        log.info("Downloads: live check failed: %s", e)
        return ""


def _wake():
    global _worker
    with _lock:
        if not (_worker and _worker.is_alive()):
            _worker = threading.Thread(target=_run, daemon=True, name="downloads")
            _worker.start()


def _run():
    global _worker
    while True:
        with _lock:
            x = next((x for x in reversed(_load()) if x["state"] == "waiting"), None)
            if not x:
                _worker = None                                                   # under the lock: add() starts a new one
                return
        why = _busy()
        if why:
            x["note"] = f"Waits: {why}"
            time.sleep(5)
            continue
        with _lock:
            if x["state"] != "waiting":
                continue
            x.update(state="downloading", note="Looking for the best quality")
            _save()
        new = {}
        try:
            files = _fetch(x)
            new = {"state": "done", "files": files, "note": "", "speed": 0, "eta": None}
            log.info("Downloaded %s (%s): %s", x["url"], x["quality"], ", ".join(Path(f["path"]).name for f in files))
            STATE.event(f"Downloaded: {x['title'][:80]}", "info")
        except _Wait:
            new = {"state": "waiting", "speed": 0, "eta": None}
        except Exception as e:  # noqa: BLE001
            if x["id"] in _stop:
                new = {"state": "cancelled", "note": ""}
            else:
                new = {"state": "failed", "error": str(e) if isinstance(e, ValueError) else plain(str(e)), "note": ""}
                log.warning("Download failed (%s): %s", x["url"], str(e)[:400])
        with _lock:
            if new["state"] in ("done", "cancelled"):
                shutil.rmtree(WORK / x["id"], ignore_errors=True)
            _stop.discard(x["id"])
            x.update(new)
            _save()


def _size(v: dict) -> int:
    fs = v.get("requested_formats") or [v]
    return int(sum(f.get("filesize") or f.get("filesize_approx") or (f.get("tbr") or 0) * 125 * (v.get("duration") or 0) for f in fs))


def _fetch(x: dict) -> list[dict]:
    import yt_dlp
    out, part, got, seen = folder(), WORK / x["id"], {}, {"t": time.time(), "wait": False}
    out.mkdir(parents=True, exist_ok=True)
    part.mkdir(parents=True, exist_ok=True)
    made: list[str] = []

    def hook(d):
        if x["id"] in _stop:
            raise yt_dlp.utils.DownloadCancelled("cancelled")
        if time.time() - seen["t"] > 5:
            seen["t"] = time.time()
            if _busy():
                seen["wait"] = True
                raise yt_dlp.utils.DownloadCancelled("wait")
        got[d.get("filename") or ""] = d.get("downloaded_bytes") or d.get("total_bytes") or 0
        x["got"] = sum(got.values())
        x["total"] = max(x["total"], x["got"])
        x["speed"] = d.get("speed") or 0
        x["eta"] = round((x["total"] - x["got"]) / x["speed"]) if x["speed"] else None

    def joining(d):
        if d.get("status") == "started" and d.get("postprocessor") == "Merger":
            x.update(state="joining", note="Putting picture and sound together", speed=0, eta=None)
        elif d.get("status") == "finished" and x["state"] == "joining":
            x.update(state="downloading", note="")                               # a post can have several videos

    tag = "" if x["quality"] == "best" else " easy"
    opts = {"quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True, "format": FORMATS[x["quality"]],
            "merge_output_format": "mp4", "paths": {"home": str(out), "temp": str(part)}, "windowsfilenames": True,
            "outtmpl": "%(title).120B [%(id)s] %(width)sx%(height)s" + tag + ".%(ext)s", "updatetime": False,
            "retries": 10, "fragment_retries": 10, "concurrent_fragment_downloads": 4, "socket_timeout": 30,
            "progress_hooks": [hook], "postprocessor_hooks": [joining], "post_hooks": [made.append]}
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(x["url"], download=False)
        vids = [v for v in (info.get("entries") or [info]) if v]
        if not vids:
            raise ValueError("There is no video in this post (only pictures).")
        if any(v.get("is_live") or v.get("live_status") in ("is_live", "is_upcoming", "post_live") for v in vids):
            raise ValueError("This stream is still live or YouTube is still preparing it. Try again after it has ended.")
        who = info.get("uploader") or info.get("channel") or ""
        x.update(title=(info.get("title") or x["url"])[:200], by=who, desc=info.get("description") or vids[0].get("description") or "",
                 tags=info.get("tags") or [], total=sum(map(_size, vids)), note="")
        free = min(shutil.disk_usage(out).free, shutil.disk_usage(part).free)
        if x["total"] * 2 + 2e9 > free:                                           # the parts and the finished file exist together for a moment
            raise ValueError(f"Not enough free space: this video needs about {x['total'] * 2 / 1e9 + 2:.0f} GB while it is made, {free / 1e9:.0f} GB is free.")
        _save()
        try:
            y.process_ie_result(info, download=True)
        except yt_dlp.utils.DownloadCancelled as e:
            if seen["wait"]:
                raise _Wait from e
            raise
    files = [f for f in (facts(Path(p)) for p in dict.fromkeys(made)) if f]
    if not files:
        raise RuntimeError("the site sent no video file")
    x["got"] = x["total"] = sum(f["size"] for f in files)
    return files


def facts(p: Path) -> dict | None:
    """What is really in the finished file (not what the site promised)."""
    if not p.exists():
        return None
    r = subprocess.run([FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(p)], capture_output=True,
                       text=True, encoding="utf-8", timeout=60, creationflags=NO_WINDOW)
    d = json.loads(r.stdout or "{}")
    v = next((s for s in d.get("streams", []) if s["codec_type"] == "video"), None)
    a = next((s for s in d.get("streams", []) if s["codec_type"] == "audio"), None)
    if not v:
        return None
    n, _, q = (v.get("avg_frame_rate") or "0/1").partition("/")
    return {"path": str(p), "size": p.stat().st_size, "w": v["width"], "h": v["height"],
            "fps": round(int(n) / int(q or 1)) if int(q or 1) else 0, "codec": v["codec_name"], "sound": a["codec_name"] if a else "",
            "hdr": v.get("color_transfer") in ("smpte2084", "arib-std-b67"), "seconds": round(float(d["format"].get("duration") or 0))}
