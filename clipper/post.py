"""POST: uploads to YouTube as PRIVATE only. One at a time, speed-capped, max 70 automatic a day.
A human makes each one public in YouTube Studio."""
from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from pathlib import Path

from .core import CFG, DATA, ROOT, STATE, log, secret, set_secret

CLIENT_FILE = ROOT / "youtube_client.json"
SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly",
          "https://www.googleapis.com/auth/youtube"]          # "youtube" = may change a video (schedule it public)
NEED_RELOGIN = ("Scheduling needs one more YouTube permission. Double-click youtube-login.bat, "
                "pick your channel and press Allow, then try again.")
UPLOADS_LOG = DATA / "uploads.json"
_lock = threading.Lock()


class LoginExpired(Exception):
    pass


EXPIRED_HELP = ("YouTube login EXPIRED (invalid_grant). While your Google app is in 'Testing' the login only lasts "
                "7 days. Fix: double-click 'youtube-login.bat' (or run: .venv\\Scripts\\python -m clipper login-youtube), "
                "pick your channel, press Allow. Clips waiting to upload will go up after that.")


def creds():
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    raw = secret("YOUTUBE_TOKEN")
    if not raw:
        return None
    info = json.loads(raw)
    c = Credentials.from_authorized_user_info(info, info.get("scopes") or SCOPES)
    if not c.valid:
        try:
            c.refresh(Request())
            set_secret("YOUTUBE_TOKEN", c.to_json())
        except Exception as e:  # noqa: BLE001
            if "invalid_grant" in str(e):
                STATE.lamp("youtube", "red", "Login expired - run youtube-login.bat")
                log.error(EXPIRED_HELP)
                raise LoginExpired(EXPIRED_HELP) from e
            raise
    return c


def login():
    """Opens the browser; you pick your channel and press Allow."""
    from google_auth_oauthlib.flow import InstalledAppFlow
    if not CLIENT_FILE.exists():
        raise FileNotFoundError("youtube_client.json is missing in the clipper folder.")
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_FILE), SCOPES)
    c = flow.run_local_server(port=0, prompt="consent", access_type="offline",
                              success_message="Done! You can close this tab and go back to the clipper.")
    set_secret("YOUTUBE_TOKEN", c.to_json())
    return channel_name(c)


def service(c=None):
    from googleapiclient.discovery import build
    return build("youtube", "v3", credentials=c or creds(), cache_discovery=False)


def channel_name(c=None) -> str:
    r = service(c).channels().list(part="snippet", mine=True).execute()
    items = r.get("items") or []
    return items[0]["snippet"]["title"] if items else "?"


def check() -> tuple[str, str]:
    try:
        if not CLIENT_FILE.exists():
            return "off", "youtube_client.json missing (Phase 8)"
        if not secret("YOUTUBE_TOKEN"):
            return "off", "Not logged in - run youtube-login.bat"
        return "green", f"Logged in: {channel_name()}"
    except LoginExpired:
        return "red", "Login expired - run youtube-login.bat"
    except Exception as e:  # noqa: BLE001
        return "red", f"YouTube error: {str(e)[:120]}"


# ------------------------------------------------------------------ daily cap
def _uploads() -> list[dict]:
    if UPLOADS_LOG.exists():
        return json.loads(UPLOADS_LOG.read_text(encoding="utf-8"))
    return []


def auto_count_24h() -> int:
    now = time.time()
    return sum(1 for u in _uploads() if u.get("auto") and now - u["ts"] < 86400)


def _record(job_id, vid, auto):
    u = _uploads()
    u.append({"ts": time.time(), "job": job_id, "video": vid, "auto": auto})
    UPLOADS_LOG.write_text(json.dumps(u[-1000:], indent=1), encoding="utf-8")


# ------------------------------------------------------------------ upload
DEFAULT_DESC = "{title}\n\n{hashtags}\n\nFull stream: {stream_link}\n\n{handle} - {channel}"


def _fill(template: str, job: dict) -> str:
    """Settings > YouTube templates. A line with {stream_link} is dropped when there is no link."""
    ai = job.get("ai") or {}
    link = job.get("stream_url") or STATE.stream_url
    if not CFG["upload"].get("full_stream_link", True):
        link = ""
    vals = {"title": job["edits"].get("title", ai.get("title", "")),
            "hashtags": " ".join(job["edits"].get("hashtags", ai.get("hashtags", []))),
            "game": (job.get("game") or {}).get("name", ""), "handle": CFG["streamer"]["handle"],
            "channel": CFG["streamer"]["channel_url"], "stream_link": link,
            "date": time.strftime("%d %b %Y", time.localtime(job.get("created", time.time()))),
            "description": ai_description(job)}
    lines = [ln for ln in template.split("\n") if not ("{stream_link}" in ln and not link)]
    out = "\n".join(lines)
    for k, v in vals.items():
        out = out.replace("{" + k + "}", v or "")
    while "\n\n\n" in out:
        out = out.replace("\n\n\n", "\n\n")
    return out.strip()


def ai_description(job: dict) -> str:
    """The written description (yours from the editor, else the AI one - Settings -> AI Providers)."""
    return (job.get("edits") or {}).get("description", (job.get("copy") or {}).get("description", "")) or ""


def description(job: dict) -> str:
    tpl = CFG["upload"].get("description_template") or DEFAULT_DESC
    d = _fill(tpl, job)
    extra = ai_description(job)
    if extra and "{description}" not in tpl and CFG.get("ai_providers", {}).get("use_ai_description", True) is not False:
        d = extra.strip() + "\n\n" + d                     # your template stays as it is, the text goes on top
    m = job.get("music_used") or {}
    if m.get("credit"):                                    # YouTube Audio Library: "Attribution required"
        d = d.rstrip() + "\n\nMusic: " + m["credit"]
    return d[:4900]


def privacy() -> str:
    """The privacy for MANUAL uploads (Settings > YouTube). Automatic uploads are ALWAYS private."""
    p = CFG["upload"].get("privacy", "private")
    return p if p in ("private", "unlisted", "public") else "private"


def privacy_for(job: dict, auto: bool) -> str:
    """Private unless YOU clicked this clip and confirmed public/unlisted (stored as upload_privacy)."""
    if auto or job.get("publish_at"):
        return "private"
    p = job.get("upload_privacy") or "private"
    return p if p in ("private", "unlisted", "public") else "private"


def _future(iso: str) -> bool:
    from datetime import datetime, timezone
    try:
        return datetime.fromisoformat(iso).astimezone(timezone.utc) > datetime.now(timezone.utc)
    except Exception:
        return False


def can_schedule() -> bool:
    raw = secret("YOUTUBE_TOKEN")
    return bool(raw) and "https://www.googleapis.com/auth/youtube" in (json.loads(raw).get("scopes") or [])


def schedule(video_id: str, publish_at: str | None):
    """publish_at = ISO time with timezone -> YouTube makes it public then. None = keep private (cancel)."""
    if not can_schedule():
        raise PermissionError(NEED_RELOGIN)
    # publishAt must be sent as null to CANCEL - leaving it out keeps the old schedule on YouTube
    status = {"privacyStatus": "private", "selfDeclaredMadeForKids": False, "publishAt": publish_at or None}
    try:
        y = service()                                   # YouTube switches off what is not sent: read the rest first and keep it
        old = ((y.videos().list(part="status", id=video_id).execute().get("items") or [{}])[0].get("status")) or {}
        status.update({k: old[k] for k in ("embeddable", "license", "publicStatsViewable", "containsSyntheticMedia") if k in old})
        y.videos().update(part="status", body={"id": video_id, "status": status}).execute()
    except Exception as e:  # noqa: BLE001
        if "insufficient" in str(e).lower() or "403" in str(e):
            raise PermissionError(NEED_RELOGIN) from e
        raise
    log.info("Scheduled %s public at %s", video_id, publish_at) if publish_at else log.info("Schedule cancelled for %s", video_id)


SHORT_MAX = 180                                         # YouTube: upright or square AND at most 3 minutes = a Short. There is no switch for it.
_SHORT_TAG = re.compile(r"(?<![\w#])#(?:yt|youtube)?shorts?(?:video|feed)?(?!\w)", re.I)


def kind(file: Path) -> dict:
    """What YouTube will make of this file, by its shape as it is SHOWN (a phone video can be stored turned) and its length."""
    from .core import FFPROBE
    r = subprocess.run([FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(file)], capture_output=True,
                       text=True, encoding="utf-8", timeout=60, creationflags=0x08000000)
    d = json.loads(r.stdout or "{}")
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")), None)
    if not v or not v.get("width"):
        return {"kind": "", "w": 0, "h": 0, "seconds": 0}
    w, h = float(v["width"]), float(v["height"])
    a, _, b = str(v.get("sample_aspect_ratio") or "1:1").partition(":")
    if a.isdigit() and b.isdigit() and int(a) and int(b):
        w = w * int(a) / int(b)
    turn = next((x["rotation"] for x in v.get("side_data_list") or [] if "rotation" in x), 0)
    if round(abs(float(turn))) % 180 == 90:
        w, h = h, w
    secs = float((d.get("format") or {}).get("duration") or v.get("duration") or 0)
    return {"kind": "short" if w <= h and 0 < secs <= SHORT_MAX else "video", "w": round(w), "h": round(h), "seconds": round(secs)}


def not_a_short(body: dict, file: Path) -> dict:
    """A wide or long video is sent as a normal video: no #shorts in its title, description or tags."""
    try:
        if kind(file)["kind"] != "video":
            return body
    except Exception as e:  # noqa: BLE001   never stops an upload
        log.warning("Shape of %s not read: %s", file.name, str(e)[:120])
        return body
    sn = dict(body["snippet"])
    for k in ("title", "description"):
        t = sn.get(k) or ""
        if _SHORT_TAG.search(t):
            t = re.sub(r"[ \t]{2,}", " ", _SHORT_TAG.sub("", t))
            sn[k] = "\n".join(x.strip() for x in t.split("\n")).strip() or ("Video" if k == "title" else "")
    sn["tags"] = [t for t in sn.get("tags") or [] if not _SHORT_TAG.fullmatch("#" + t.replace(" ", ""))]
    return dict(body, snippet=sn)


def send(body: dict, file: Path, at) -> str:
    """One upload at a time (shared with the clips). at(0..1) = progress; it may raise to stop the upload."""
    with _lock:
        at(0.0)
        return _send(body, file, at)


def _send(body: dict, file: Path, at) -> str:
    """The sending itself: in pieces, at most max_mbps, so a stream never loses its internet."""
    from googleapiclient.http import MediaFileUpload
    body = not_a_short(body, file)
    chunk = 1024 * 1024
    media = MediaFileUpload(str(file), mimetype="video/mp4" if file.suffix.lower() == ".mp4" else "video/*", chunksize=chunk, resumable=True)
    req = service().videos().insert(part="snippet,status", body=body, media_body=media)
    max_bps = CFG["upload"]["max_mbps"] * 1_000_000 / 8
    resp = None
    while resp is None:
        t0 = time.time()
        status, resp = req.next_chunk(num_retries=5)
        took = time.time() - t0
        need = chunk / max_bps
        if took < need and resp is None:
            time.sleep(need - took)
        if status:
            at(status.progress())
    return resp["id"]


def upload(job: dict, file: Path, auto: bool) -> str:
    """Uploads one file as PRIVATE, at most max_mbps. Returns the video id."""
    with _lock:   # one upload at a time
        ai = job.get("ai") or {}
        title = _fill(CFG["upload"].get("title_template") or "{title}", job) or job["edits"].get("title", ai.get("title", ""))
        title = title or f"{(job.get('game') or {}).get('name', 'Game')} moment"
        tags = [t.lstrip("#") for t in job["edits"].get("hashtags", ai.get("hashtags", []))]
        body = {
            "snippet": {"title": title[:100], "description": description(job), "tags": tags[:15],
                        "categoryId": "20", "defaultLanguage": CFG["streamer"]["whisper_language"],
                        "defaultAudioLanguage": CFG["streamer"]["whisper_language"]},
            "status": {"privacyStatus": privacy_for(job, auto), "selfDeclaredMadeForKids": False},
        }
        if job.get("voice") and job["edits"].get("voice", True) is not False:
            body["status"]["containsSyntheticMedia"] = True      # a copy of your voice speaks: YouTube is told
        pa = job.get("publish_at")
        if pa and _future(pa):
            body["status"]["privacyStatus"] = "private"   # YouTube needs private + publishAt
            body["status"]["publishAt"] = pa          # YouTube makes it public at this time by itself

        def at(f):
            STATE.set_doing(f"Uploading '{title[:40]}' {int(f * 100)}%")
            STATE.prog(job["id"], "Uploading to YouTube", pct=round(f, 3))
        vid = _send(body, file, at)
        _record(job["id"], vid, auto)
        pv = body["status"]["privacyStatus"].upper()
        log.info("Uploaded %s: https://youtu.be/%s  (%s)", pv, vid, title)
        STATE.event(f"Uploaded as {pv}: {title[:50]}", "upload_done")
        return vid
