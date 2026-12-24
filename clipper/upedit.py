"""Upload page: edit a video before it goes to YouTube (the same editor as for clips) and take its thumbnail from the video.

The chosen file or download is never changed. An edit is a clip folder of its own with source "upload": no score, no moment rules,
no automatic upload, not in the clip gallery. Nothing here is deleted by itself.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
import uuid
from pathlib import Path

from . import cut, jobs, post
from .core import DATA, FFMPEG, FFPROBE, log

SHOTS = DATA / "thumbnails"                          # your screenshots (kept)
NAMED = {"16:9": 16 / 9, "9:16": 9 / 16, "1:1": 1.0, "4:5": 4 / 5}
OFF = {"show_title": False, "show_captions": False, "show_hook": False, "show_music": False, "show_sfx": False}
_NW = 0x08000000


def _run(cmd: list, cwd=None, timeout=900) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], cwd=cwd, capture_output=True, timeout=timeout, creationflags=_NW)


# ------------------------------------------------------------------ which file is meant
def clip_job(i) -> dict:
    j = jobs.load(str(i)) if re.fullmatch(r"[\w-]{4,40}", str(i or "")) else None
    if not j:
        raise ValueError("This edited video is not there any more")
    return j


def locate(b: dict) -> Path:
    """{clip} = an edited video / a clip, {download, n} = a finished download, {file} = the file you chose."""
    from . import grab, ytpost
    if b.get("clip"):
        p = jobs.folder(clip_job(b["clip"])["id"]) / "clip.mp4"
        if not p.exists():
            raise ValueError("This video is not ready yet")
        return p
    if b.get("download"):
        try:
            p = Path(grab._get(str(b["download"]))["files"][int(b.get("n") or 0)]["path"])
        except (KeyError, IndexError):
            raise ValueError("This download is not in the list any more") from None
        if not p.exists():
            raise ValueError("The downloaded file is not there any more")
        return p
    return ytpost.picked(str(b.get("file") or ""))


def same(a, b) -> bool:
    return os.path.normcase(os.path.abspath(str(a or ""))) == os.path.normcase(os.path.abspath(str(b or "")))


def in_use(p) -> bool:
    """An edit still needs this file, so it is not removed after an upload."""
    return any(j.get("source") == "upload" and same(j.get("raw"), p) for j in jobs.all_jobs())


# ------------------------------------------------------------------ the edit
def _streams(p: Path) -> dict:
    r = _run([FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", p], timeout=60)
    d = json.loads(r.stdout or b"{}")
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")), None)
    if not v:
        raise ValueError("There is no picture in this file")
    a = [s for s in d.get("streams", []) if s.get("codec_type") == "audio"]
    return {"v": v, "a": a, "seconds": float((d.get("format") or {}).get("duration") or v.get("duration") or 0)}


def _size(p: Path) -> tuple[int, int]:
    """Width and height as it is really shown (a phone video can be stored turned)."""
    k = post.kind(p)
    return k["w"], k["h"]


def _aspect(w: int, h: int) -> str:
    r = w / h
    return next((k for k, v in NAMED.items() if abs(r - v) < 0.004), f"c:{w}:{h}" if 0.4 <= r <= 2.5 else ("c:5:2" if r > 1 else "c:2:5"))


def edit(b: dict) -> dict:
    """Opens the editor for this video. The same video again = your earlier edit of it."""
    if b.get("clip"):
        j = clip_job(b["clip"])
        if j.get("source") != "upload":
            raise ValueError("Edit this clip on the Clips page")
        return {"id": j["id"]}
    src = locate(b)
    old = next((j for j in jobs.all_jobs() if j.get("source") == "upload" and same(j.get("from_file"), src) and j.get("state") != "copying"), None)
    if old:
        return {"id": old["id"]}
    s = _streams(src)
    if s["seconds"] < 3:
        raise ValueError("The editor needs a video of at least 3 seconds")
    w, h = _size(src)
    title = " ".join(str(b.get("title") or "").split())[:100] or src.stem[:100]
    first = {**OFF, "aspect": _aspect(w, h), "facecam": {"pos": "off"}, "title": title}
    info = {"duration": s["seconds"], "width": w, "height": h, "audio_tracks": len(s["a"])}
    j = jobs.create("upload", time.time(), [{"type": "upload", "numbers": {}}], game=None, state="copying", status="Opening the video...",
                    raw=str(src), from_file=str(src), info=info, window={"start": 0.0, "end": s["seconds"]}, captions=[], words=[], ai={},
                    score=None, edits=dict(first), first_edits=first, source_name=src.name, own_needed=bool(b.get("download")),
                    look=cut.pick_look(), out_short=max(1080, min(2160, min(w, h))))
    folder = jobs.folder(j["id"])
    try:
        raw = src
        if not s["a"]:                                     # the editor and the render need a sound track: a silent one
            raw = folder / "silent.mkv"
            r = _run([FFMPEG, "-y", "-v", "error", "-i", src, "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-map", "0:v:0", "-map", "1:a",
                      "-c:v", "copy", "-c:a", "aac", "-shortest", raw])
            if r.returncode:
                raise RuntimeError(r.stderr.decode("utf-8", "replace")[-200:])
            info["audio_tracks"] = 1
        ready = _playable(raw, s, folder)
        jobs.update(j["id"], raw=str(raw), info=info, state="ready" if ready else "rendering",
                    status="Ready" if ready else "Making a copy that this page can play...")
    except Exception as e:  # noqa: BLE001
        log.warning("Edit of %s not opened: %s", src.name, str(e)[:300])
        jobs.delete(j["id"])                               # only the empty edit folder made a moment ago
        raise RuntimeError("This video could not be opened for editing") from e
    log.info("Upload page: editing %s as %s (%dx%d, %.0f s)", src.name, j["id"], w, h, s["seconds"])
    return {"id": j["id"]}


def _playable(raw: Path, s: dict, folder: Path) -> bool:
    """clip.mp4 + clean.mp4 for the editor without a render, when a browser can play the video. The original is only linked or copied."""
    v = s["v"]
    if v.get("codec_name") not in ("h264", "vp9", "av1") or v.get("pix_fmt") not in ("yuv420p", "yuvj420p"):
        return False
    good = not s["a"] or s["a"][0].get("codec_name") in ("aac", "opus", "mp3")
    out = folder / "clip.mp4"
    linked = False
    if raw.suffix.lower() == ".mp4" and good and len(s["a"]) == 1:
        try:
            os.link(raw, out)
            linked = True
        except OSError:
            pass                                           # another disk: a copy
    if not linked:
        r = _run([FFMPEG, "-y", "-v", "error", "-i", raw, "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy",
                  *(["-c:a", "copy"] if good else ["-c:a", "aac", "-b:a", "192k"]), "-movflags", "+faststart", out])
        if r.returncode or not out.exists():
            out.unlink(missing_ok=True)
            return False
    try:
        os.link(out, folder / "clean.mp4")
    except OSError:
        _run([FFMPEG, "-y", "-v", "error", "-i", out, "-map", "0:v:0", "-c", "copy", "-movflags", "+faststart", folder / "clean.mp4"])
    _run([FFMPEG, "-y", "-v", "error", "-ss", min(1.2, s["seconds"] / 2), "-i", out, "-frames:v", "1", "-vf", "scale=360:-2", folder / "thumb.jpg"], timeout=60)
    return True


def edited(j: dict) -> bool:
    return bool(j.get("rendered_at")) and j.get("edits") != j.get("first_edits")


def state(i: str) -> dict:
    j = clip_job(i)
    p = jobs.folder(j["id"]) / "clip.mp4"
    from . import ytpost
    return {"id": j["id"], "title": j["edits"].get("title") or j.get("source_name") or "", "name": j.get("source_name") or "", "state": j["state"],
            "status": j.get("status"), "edited": edited(j), "own_needed": bool(j.get("own_needed")), "ready": j["state"] == "ready" and p.exists(),
            "size": p.stat().st_size if p.exists() else 0, "kind": ytpost.kind(p) if p.exists() else ""}


def listing() -> list[dict]:
    return [{"id": j["id"], "title": j["edits"].get("title") or j.get("source_name") or "", "state": j["state"]}
            for j in jobs.all_jobs() if j.get("source") == "upload" and j["state"] in ("ready", "rendering") and edited(j)]


# ------------------------------------------------------------------ the thumbnail
def shot_file(token: str) -> Path:
    p = SHOTS / f"{token}.jpg"
    if not re.fullmatch(r"[\w-]{8,40}", str(token or "")) or not p.is_file():
        raise ValueError("Take the screenshot again")
    return p


def shot(b: dict) -> dict:
    """The picture you see at b.t seconds, in full quality (YouTube: JPEG, at most 2 MB)."""
    p = locate(b)
    s = _streams(p)
    try:
        t = max(0.0, float(b.get("t") or 0))
    except (TypeError, ValueError):
        raise ValueError("Pick a moment in the video first") from None
    n, _, d = str(s["v"].get("avg_frame_rate") or "30/1").partition("/")
    try:
        step = float(d or 1) / float(n)
    except (ValueError, ZeroDivisionError):
        step = 1 / 30
    t = min(t, max(0.0, s["seconds"] - step))
    SHOTS.mkdir(parents=True, exist_ok=True)
    token = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    out = SHOTS / f"{token}.jpg"
    at = max(0.0, t - step + 0.002)                        # the player shows the frame that began before t, not the next one
    for q, side in ((2, 1920), (3, 1920), (4, 1280), (8, 1280)):
        r = _run([FFMPEG, "-y", "-v", "error", "-ss", f"{at:.4f}", "-i", p, "-map", "0:v:0", "-frames:v", "1", "-vf",
                  f"scale='if(gt(a,1),min({side},iw),-2)':'if(gt(a,1),-2,min({side},ih))':flags=lanczos,setsar=1,format=yuvj420p",
                  "-q:v", q, out], timeout=120)
        if r.returncode or not out.exists():
            out.unlink(missing_ok=True)
            raise RuntimeError("This moment could not be read from the video. Try a little earlier")
        if out.stat().st_size <= 2_000_000:
            break
    from PIL import Image
    with Image.open(out) as im:
        w, h = im.size
    return {"thumb": token, "t": round(t, 2), "w": w, "h": h, "size": out.stat().st_size}


def set_thumb(video: str, token: str) -> str:
    """Puts the screenshot on YouTube. -> "" or what went wrong, in plain words. The video itself is never affected."""
    from googleapiclient.http import MediaFileUpload

    from . import ytpost
    try:
        post.service().thumbnails().set(videoId=video, media_body=MediaFileUpload(str(shot_file(token)), mimetype="image/jpeg")).execute(num_retries=3)
        log.info("Thumbnail set on %s", video)
        return ""
    except Exception as e:  # noqa: BLE001
        log.warning("Thumbnail of %s not set: %s", video, str(e)[:300])
        m = str(e).lower()
        if "permission" in m or "forbidden" in m:
            return "YouTube did not take the thumbnail. Your channel must be verified by phone first: youtube.com/verify"
        if "too many" in m or "ratelimit" in m:
            return "YouTube takes no more thumbnails for now. Try again later with Change video."
        return "The thumbnail was not set: " + ytpost.plain(e)
