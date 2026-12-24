"""Your own channel's YouTube Analytics (views, watch time, subscribers won / lost, engagement). READ ONLY.

A SEPARATE sign-in with exactly one permission (SCOPE), kept as YOUTUBE_ANALYTICS_TOKEN next to the upload login
(YOUTUBE_TOKEN), which is never changed here. Both use the same Google app (youtube_client.json).

Disconnect only removes this login from the PC. It must NEVER call Google's revoke address: "Revocation removes all OAuth 2.0
scopes previously granted to a project", so it would end the upload login too.

Every question names your channel's ID (the channel the app uploads to), never "whatever channel this login has". Google answers only
when the login belongs to that channel; without a confirmed ID nothing is shown.

Numbers come from YouTube or are not shown. YouTube needs 2-3 days to finish a day's numbers."""
from __future__ import annotations

import datetime as dt
import json
import threading
import time

from .core import DATA, STATE, log, secret, set_secret
from .post import CLIENT_FILE

SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"
NAME = "YOUTUBE_ANALYTICS_TOKEN"
CACHE = DATA / "ytanalytics_cache.json"
TRIES = 2                           # extra tries after a temporary Google error (3 in all, waits of a few seconds)
FRESH = 3600                        # the same period is asked again after an hour (or when you press Sync now)
WAIT = 600                          # seconds you have to finish the Google page
TOTALS = ("views", "engagedViews", "estimatedMinutesWatched", "subscribersGained", "subscribersLost", "likes", "comments", "shares", "averageViewDuration")
PER_VIDEO = ("views", "estimatedMinutesWatched", "averageViewDuration", "averageViewPercentage", "subscribersGained", "likes", "comments", "shares")
_lock, _login = threading.RLock(), threading.Lock()
_st = {"state": "", "text": "", "url": "", "since": 0}        # last result; "" = not asked yet since the app started


class Problem(Exception):
    def __init__(self, state: str, text: str, url: str = ""):
        super().__init__(text)
        self.state, self.url = state, url


def _project() -> str:
    try:
        return next(iter(json.loads(CLIENT_FILE.read_text(encoding="utf-8")).values())).get("project_id") or ""
    except Exception:  # noqa: BLE001
        return ""


def explain(e: Exception) -> Problem:
    """What went wrong, in plain words, with the official Google page that fixes it."""
    if isinstance(e, Problem):
        return e
    t = f"{getattr(e, 'content', b'')!r} {e}"
    low, pr = t.lower(), _project()
    if "invalid_grant" in low or "expired or revoked" in low:
        return Problem("expired", "The Analytics login has expired or was removed at Google. Press Reconnect.")
    if "accessnotconfigured" in low or "service_disabled" in low or "has not been used in project" in low:
        return Problem("api_off", "Signed in, but the YouTube Analytics API is switched off in your Google project. Open the page, "
                       "press Enable, wait a minute, then press Sync now.",
                       f"https://console.cloud.google.com/apis/library/youtubeanalytics.googleapis.com?project={pr}")
    if "quota" in low or "ratelimit" in low or getattr(getattr(e, "resp", None), "status", 0) == 429:
        return Problem("quota", "Google's limit for today is used up. The last numbers stay; it is tried again later.")
    if "access_denied" in low:
        return Problem("denied", "Permission was not given. If Google said the app is blocked or not verified, add your Google "
                       "address under Test users on the page below, then press Connect again.",
                       f"https://console.cloud.google.com/auth/audience?project={pr}")
    if type(e).__name__ == "WSGITimeoutError":
        return Problem("timeout", f"The Google page was not finished within {WAIT // 60} minutes. Press Connect to try again.")
    code = int(getattr(getattr(e, "resp", None), "status", 0) or 0)
    if "insufficient" in low or "forbidden" in low or code in (401, 403):
        return Problem("forbidden", "Google refused these numbers: this login does not belong to your channel. Press Reconnect and pick the DrekQuel channel.")
    if code >= 500 or isinstance(e, (ConnectionError, TimeoutError)) or type(e).__name__ in ("ServerNotFoundError", "TransportError", "SSLError", "gaierror"):
        return Problem("busy", f"Google could not answer right now (tried {TRIES + 1} times). The last numbers stay; try again in a few minutes.")
    if code:
        return Problem("error", f"Google did not accept this question (code {code}). The last numbers stay.")
    return Problem("error", f"YouTube Analytics did not work: {type(e).__name__} {str(e)[:100]}")


def _set(state: str, text: str = "", url: str = ""):
    _st.update(state=state, text=text, url=url, since=time.time())


def connected() -> bool:
    return bool(secret(NAME))


def _cache() -> dict:
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"synced": None, "reports": {}}


def status() -> dict:
    if _login.locked():
        return {**_st, "state": "waiting", "connected": connected(), "scope": SCOPE, "synced": _cache().get("synced")}
    st = dict(_st)
    if not connected():
        if st["state"] not in ("denied", "timeout", "forbidden", "error"):
            st.update(state="off", text="Not connected", url="")
    elif not st["state"]:
        st.update(state="ok" if _cache().get("synced") else "new", text="Connected" if _cache().get("synced") else "Login saved, not checked yet")
    from .core import CFG
    return {**st, "connected": connected(), "scope": SCOPE, "synced": _cache().get("synced"),
            "encrypted": bool(CFG.get("security", {}).get("encrypt_secrets"))}


# ------------------------------------------------------------------ login
def _own_channel() -> str:
    """ID of the channel the app uploads to, asked with the upload login (read only). YouTube can't answer: the last confirmed ID."""
    try:
        from . import post
        it = post.service().channels().list(part="id", mine=True).execute(num_retries=TRIES).get("items") or []
        if it:
            return it[0]["id"]
        log.warning("Analytics: the upload login has no channel")
        return ""
    except Exception as e:  # noqa: BLE001
        log.info("Analytics: channel not asked (%s), using the last confirmed one", str(e)[:80])
        return _cache().get("channel") or ""


def _channel() -> str:
    ch = _own_channel()
    if not ch:
        raise Problem("unverified", "Your channel could not be confirmed, so no numbers are shown. Check the YouTube login in Settings, then press Sync now.")
    return ch


def _api(c):
    from googleapiclient.discovery import build
    return build("youtubeAnalytics", "v2", credentials=c, cache_discovery=False).reports()


def _verify(c):
    """One real question. The login must belong to the channel the app uploads to."""
    ch, end = _channel(), dt.date.today()
    _api(c).query(ids=f"channel=={ch}", startDate=(end - dt.timedelta(days=7)).isoformat(), endDate=end.isoformat(),
                  metrics="views").execute(num_retries=TRIES)


def login() -> dict:
    """Opens Google's own page in the browser and waits for the answer. A working older login stays until the new one is checked."""
    if not CLIENT_FILE.exists():
        raise Problem("error", "youtube_client.json is missing in the clipper folder")
    if not _login.acquire(blocking=False):
        return status()
    had = connected()
    _set("waiting", "Google's page is open in your browser: pick the DrekQuel channel and press Allow / Continue")

    def go():
        try:
            from google_auth_oauthlib.flow import InstalledAppFlow
            c = InstalledAppFlow.from_client_secrets_file(str(CLIENT_FILE), [SCOPE]).run_local_server(
                port=0, prompt="consent", access_type="offline", timeout_seconds=WAIT, authorization_prompt_message=None,
                success_message="Google has answered. Go back to the clipper: it shows whether the connection works.")
            if not c.refresh_token or SCOPE not in (c.granted_scopes or c.scopes or []):
                raise Problem("denied", "Google did not give the read-only Analytics permission. Press Connect and allow it.")
            try:
                _verify(c)
            except Exception as e:  # noqa: BLE001
                p = explain(e)
                if p.state in ("api_off", "quota", "busy", "unverified"):    # kept, but nothing is shown until the channel is confirmed
                    set_secret(NAME, c.to_json())
                raise p from e
            set_secret(NAME, c.to_json())
            _set("ok", "Connected")
            log.info("YouTube Analytics connected (read only, checked with a real question)")
            STATE.event("YouTube Analytics connected (read only)")
            report(*default_range(), force=True)
        except Exception as e:  # noqa: BLE001
            p = explain(e)
            _set(p.state, str(p) + (" Your earlier login was kept." if had and p.state in ("denied", "timeout", "forbidden") else ""), p.url)
            log.warning("Analytics login: %s", p.state)
            STATE.event(f"YouTube Analytics: {str(p)[:140]}", "ai_error")
        finally:
            _login.release()
    threading.Thread(target=go, daemon=True, name="analytics-login").start()
    return status()


def disconnect() -> dict:
    """Removes this login from the PC only (see the top of this file). Saved history stays."""
    with _lock:
        set_secret(NAME, None)
        _set("off", "Not connected")
    log.info("YouTube Analytics disconnected (login removed from this PC; upload login untouched)")
    return status()


def _creds():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    with _lock:
        raw = secret(NAME)
        if not raw:
            raise Problem("off", "Not connected")
        c = Credentials.from_authorized_user_info(json.loads(raw), [SCOPE])
        if not c.valid:
            c.refresh(Request())
            if connected():                                            # not disconnected in the meantime
                set_secret(NAME, c.to_json())
        return c


# ------------------------------------------------------------------ numbers
def default_range() -> tuple[str, str]:
    d = dt.date.today()
    return (d - dt.timedelta(days=30)).isoformat(), d.isoformat()


def _rows(r: dict) -> list[dict]:
    names = [h["name"] for h in r.get("columnHeaders") or []]
    return [dict(zip(names, x)) for x in r.get("rows") or []]


def _ask(q, metrics, **kw) -> tuple[list[dict], list[str]]:
    """Asks for all metrics; one YouTube doesn't offer here is left out and named, never filled in."""
    m, missing = list(metrics), []
    while True:
        try:
            return _rows(q(metrics=",".join(m), **kw).execute(num_retries=TRIES)), missing
        except Exception as e:  # noqa: BLE001
            if getattr(getattr(e, "resp", None), "status", 0) != 400 or len(m) <= 2:
                raise
            bad = next((x for x in m if f"({x})" in str(e)), None)          # only a metric Google names; any other mistake is a real error
            if not bad:
                raise
            m.remove(bad)
            missing.append(bad)


def fetch(start: str, end: str) -> dict:
    ch = _channel()
    q, base = _api(_creds()).query, {"ids": f"channel=={ch}"}
    a, b = dt.date.fromisoformat(start), min(dt.date.fromisoformat(end), dt.date.today())
    days, missing = _ask(q, TOTALS[:-1], dimensions="day", sort="day", startDate=a.isoformat(), endDate=b.isoformat(), **base)
    last = dt.date.fromisoformat(days[-1]["day"]) if days else b          # the newest day YouTube has finished
    if (b - a).days > 3700:                                              # "All time": begin at the channel's first day with numbers
        first = next((i for i, d in enumerate(days) if any(v for k, v in d.items() if k != "day")), 0)
        days = days[first:]
        a = dt.date.fromisoformat(days[0]["day"]) if days else a
        pre = False
    else:
        pre = (last - a).days < 366
    n = (last - a).days + 1
    pa, pb = a - dt.timedelta(days=n), a - dt.timedelta(days=1)
    per = {"startDate": a.isoformat(), "endDate": last.isoformat()}
    tot, m1 = _ask(q, TOTALS, **per, **base) if days else ([], [])         # YouTube's own totals: its average is not watch time / views
    prev = _ask(q, TOTALS, startDate=pa.isoformat(), endDate=pb.isoformat(), **base)[0] if pre and days else []
    types, m2 = _ask(q, ("views", "estimatedMinutesWatched", "averageViewDuration", "averageViewPercentage"), dimensions="creatorContentType", **per, **base)
    vids, m3 = _ask(q, PER_VIDEO, dimensions="video", sort="-views", maxResults=50, **per, **base)
    return {"channel": ch, "start": a.isoformat(), "end": last.isoformat(), "asked_end": b.isoformat(), "prev": [pa.isoformat(), pb.isoformat()] if prev else None,
            "totals": tot[0] if tot else {}, "prev_totals": prev[0] if prev else {}, "days": days, "types": types, "videos": vids,
            "missing": sorted(set(missing + m1 + m2 + m3)), "at": time.time()}


def report(start: str, end: str, force: bool = False) -> dict:
    """Saved numbers when they are under an hour old, else YouTube's. If YouTube can't answer: the last good ones + the reason."""
    key, c = f"{start}_{end}", _cache()
    old = c["reports"].get(key)
    if old and (not old.get("channel") or old["channel"] != c.get("channel")):
        old = None                                                     # not proven to be your channel's numbers
    if not connected():
        return {"status": status(), "report": None}
    if dt.date.fromisoformat(start) > dt.date.today():
        return {"status": {**status(), "text": "This period is in the future, so there are no numbers yet"}, "report": None}
    if old and not force and time.time() - old["at"] < FRESH:
        return {"status": status(), "report": old}
    if not force and _st["state"] in ("expired", "quota", "api_off", "forbidden", "busy", "unverified") and time.time() - _st["since"] < (300 if _st["state"] == "busy" else 900):
        return {"status": status(), "report": None if _st["state"] in ("unverified", "forbidden") else old}    # don't keep asking Google for something that just failed
    try:
        r = fetch(start, end)
    except Exception as e:  # noqa: BLE001
        p = explain(e)
        _set(p.state, str(p), p.url)
        log.warning("YouTube Analytics: %s", p.state)
        return {"status": status(), "report": None if p.state in ("unverified", "forbidden") else old}
    with _lock:
        c = _cache()
        c["reports"][key] = r
        c["reports"] = dict(sorted(c["reports"].items(), key=lambda kv: kv[1]["at"])[-12:])
        c["synced"], c["channel"] = r["at"], r["channel"]
        tmp = CACHE.with_suffix(".tmp")
        tmp.write_text(json.dumps(c), encoding="utf-8")
        tmp.replace(CACHE)
    _set("ok", "Connected")
    log.info("YouTube Analytics: %s to %s, %d days, %d videos", r["start"], r["end"], len(r["days"]), len(r["videos"]))
    return {"status": status(), "report": r}
