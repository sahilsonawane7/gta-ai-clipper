"""CHATGPT: OpenAI's official "Sign in with ChatGPT" (ChatGPT plan usage for personal, local apps).

Docs: https://developers.openai.com/cookbook/articles/sign-in-with-chatgpt
      https://developers.openai.com/siwc/token-sharing-open-source/ (sign-in, profiles-and-sessions,
      models-and-inference, errors-and-recovery, token-reference, preview-limitations)

- OAuth 2 authorization code + PKCE (S256) in your normal browser, loopback redirect on 127.0.0.1.
  Your ChatGPT password is typed on OpenAI's own page only - the clipper never sees it.
- Tokens (access, refresh, ID) live ONLY in Windows Credential Manager (generic credentials,
  "DrekQuel AI Clipper/ChatGPT/..."), never in .env, config, the web page or the log.
- Model calls: https://api.openai.com/v1/responses with the access token (store false, stream true).
  They use your ChatGPT plan allowance. There is NO OpenAI API key and NO API billing path in this app:
  when the plan says "usage limit reached", ChatGPT requests simply stop (the task then uses Gemini,
  or waits, as you choose in Settings -> AI Providers).
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
import uuid
from pathlib import Path

from .core import CFG, DATA, STATE, log

AUTH = "https://auth.openai.com"
AUTHORIZE = AUTH + "/api/accounts/authorize"
TOKEN = AUTH + "/api/accounts/oauth/token"
REVOKE = AUTH + "/api/accounts/oauth/revoke"
JWKS = AUTH + "/.well-known/jwks.json"
RESOURCE = "https://api.openai.com/v1"
API = "https://api.openai.com/v1"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
APP_NAME = "DrekQuel AI Clipper"
MANAGE_USAGE = "https://chatgpt.com/settings/usage"
PORTS = (1455, 1456, 1457, 1458, 1459)
META = DATA / "chatgpt.json"              # NOT secret: host id, issued client id, account label, state
LIMIT_RETRY_S = 30 * 60                   # after "usage limit reached": try ChatGPT again at most every 30 min

_lock = threading.RLock()                 # one refresh at a time (refresh tokens rotate)
_login: dict = {}                         # the sign-in in progress (in memory only)
_models: dict = {"t": 0, "list": []}


class ChatGPTError(Exception):
    """Base: ChatGPT could not answer. .kind tells the UI what happened."""
    kind = "error"


class SignInNeeded(ChatGPTError):
    kind = "signin"


class UsageLimit(ChatGPTError):
    kind = "limit"


class NotAllowed(ChatGPTError):
    kind = "not_allowed"


class Unavailable(ChatGPTError):
    kind = "unavailable"


# ------------------------------------------------------------------ Windows Credential Manager
_TARGET = APP_NAME + "/ChatGPT"
_CHUNK = 2000                              # a generic credential holds at most 2560 bytes -> split


def _cred_api():
    import ctypes
    import ctypes.wintypes as wt

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [("Flags", wt.DWORD), ("Type", wt.DWORD), ("TargetName", wt.LPWSTR), ("Comment", wt.LPWSTR),
                    ("LastWritten", wt.FILETIME), ("CredentialBlobSize", wt.DWORD),
                    ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", wt.DWORD),
                    ("AttributeCount", wt.DWORD), ("Attributes", ctypes.c_void_p),
                    ("TargetAlias", wt.LPWSTR), ("UserName", wt.LPWSTR)]
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    adv.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIAL), wt.DWORD]
    adv.CredReadW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.POINTER(ctypes.POINTER(CREDENTIAL))]
    adv.CredDeleteW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD]
    adv.CredFree.argtypes = [ctypes.c_void_p]
    return ctypes, CREDENTIAL, adv


def _cred_write(target: str, data: bytes) -> None:
    ctypes, CREDENTIAL, adv = _cred_api()
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    c = CREDENTIAL(Type=1, TargetName=target, CredentialBlobSize=len(data), CredentialBlob=buf,
                   Persist=2, UserName=APP_NAME, Comment="DrekQuel AI Clipper - ChatGPT sign-in (do not edit)")
    if not adv.CredWriteW(ctypes.byref(c), 0):
        raise OSError(f"Windows Credential Manager refused to save (error {ctypes.get_last_error()})")


def _cred_read(target: str) -> bytes | None:
    ctypes, CREDENTIAL, adv = _cred_api()
    p = ctypes.POINTER(CREDENTIAL)()
    if not adv.CredReadW(target, 1, 0, ctypes.byref(p)):
        return None
    try:
        return ctypes.string_at(p.contents.CredentialBlob, p.contents.CredentialBlobSize)
    finally:
        adv.CredFree(p)


def _cred_delete(target: str) -> None:
    _, _, adv = _cred_api()
    adv.CredDeleteW(target, 1, 0)


def _vault_save(rec: dict) -> None:
    raw = json.dumps(rec).encode("utf-8")
    parts = [raw[i:i + _CHUNK] for i in range(0, len(raw), _CHUNK)]
    old = _vault_count()
    for i, p in enumerate(parts):
        _cred_write(f"{_TARGET}/{i}", p)
    _cred_write(_TARGET, str(len(parts)).encode())
    for i in range(len(parts), old):
        _cred_delete(f"{_TARGET}/{i}")


def _vault_count() -> int:
    n = _cred_read(_TARGET)
    try:
        return int(n) if n else 0
    except ValueError:
        return 0


def _vault_load() -> dict | None:
    n = _vault_count()
    if not n:
        return None
    chunks = [_cred_read(f"{_TARGET}/{i}") for i in range(n)]
    if any(c is None for c in chunks):
        return None
    try:
        return json.loads(b"".join(chunks).decode("utf-8"))
    except ValueError:
        return None


def _vault_clear() -> None:
    n = _vault_count()
    for i in range(max(n, 8)):
        _cred_delete(f"{_TARGET}/{i}")
    _cred_delete(_TARGET)


# ------------------------------------------------------------------ non-secret state
def _meta() -> dict:
    try:
        return json.loads(META.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _meta_set(**kw) -> dict:
    m = _meta()
    m.update(kw)
    for k in [k for k, v in m.items() if v is None]:
        m.pop(k)
    META.write_text(json.dumps(m, indent=1, ensure_ascii=False), encoding="utf-8")
    return m


def _host_id() -> str:
    m = _meta()
    if not m.get("host_id"):                       # one stable, opaque id per install (not a secret)
        m = _meta_set(host_id=f"urn:uuid:{uuid.uuid4()}")
    return m["host_id"]


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def _b64u_dec(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _http():
    import httpx
    return httpx.Client(timeout=httpx.Timeout(30.0, read=120.0), follow_redirects=False)


# ------------------------------------------------------------------ ID token check (RS256, JWKS)
def _verify_id_token(tok: str, client_id: str, nonce: str) -> dict:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    try:
        h64, p64, s64 = tok.split(".")
        head, claims = json.loads(_b64u_dec(h64)), json.loads(_b64u_dec(p64))
    except ValueError as e:
        raise ChatGPTError("OpenAI sent an ID token that could not be read") from e
    if head.get("alg") != "RS256":
        raise ChatGPTError("Unexpected ID token signature type")
    with _http() as c:
        keys = c.get(JWKS).raise_for_status().json().get("keys", [])
    k = next((k for k in keys if k.get("kid") == head.get("kid")), None)
    if not k:
        raise ChatGPTError("OpenAI signing key not found")
    pub = rsa.RSAPublicNumbers(int.from_bytes(_b64u_dec(k["e"]), "big"), int.from_bytes(_b64u_dec(k["n"]), "big")).public_key()
    try:
        pub.verify(_b64u_dec(s64), f"{h64}.{p64}".encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
    except Exception as e:  # noqa: BLE001
        raise ChatGPTError("ID token signature is not valid") from e
    aud = claims.get("aud")
    now = time.time()
    if claims.get("iss") != AUTH:
        raise ChatGPTError("ID token is from the wrong issuer")
    if client_id not in (aud if isinstance(aud, list) else [aud]):
        raise ChatGPTError("ID token is for a different app")
    if float(claims.get("exp", 0)) < now - 60:
        raise ChatGPTError("ID token has expired")
    if claims.get("nonce") != nonce:
        raise ChatGPTError("Sign-in reply does not match this sign-in (nonce)")
    if not claims.get("sub"):
        raise ChatGPTError("ID token has no account id")
    return claims


# ------------------------------------------------------------------ sign in (browser + loopback)
def sign_in() -> dict:
    """Starts the official sign-in in your browser. Returns at once; the page polls status()."""
    import webbrowser
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.parse import parse_qs, urlencode, urlparse

    with _lock:
        if _login.get("active") and time.time() - _login.get("t", 0) < 600:
            return {"ok": True, "message": "Sign-in already open in your browser - finish it there"}
        m, rec = _meta(), _vault_load() or {}
        verifier = _b64u(secrets.token_bytes(48))
        st = dict(state=_b64u(secrets.token_bytes(24)), nonce=_b64u(secrets.token_bytes(24)), verifier=verifier,
                  active=True, t=time.time(), error=None, done=False)
        srv = None
        for port in PORTS:                          # only the port may change; scheme / host / path never
            try:
                srv = HTTPServer(("127.0.0.1", port), BaseHTTPRequestHandler)
                break
            except OSError:
                continue
        if srv is None:
            raise ChatGPTError("Ports 1455-1459 are all busy - close the other sign-in and try again")
        redirect = f"http://127.0.0.1:{srv.server_address[1]}/auth/callback"
        st["redirect"] = redirect
        q = {"response_type": "code", "redirect_uri": redirect, "scope": SCOPES, "resource": RESOURCE,
             "state": st["state"], "nonce": st["nonce"], "code_challenge": _b64u(hashlib.sha256(verifier.encode()).digest()),
             "code_challenge_method": "S256", "ext_agent_host_id": _host_id()}
        if m.get("client_id"):                       # returning: the issued id, the saved ID token as hint
            q["client_id"] = m["client_id"]
            if rec.get("id_token"):
                q["id_token_hint"] = rec["id_token"]
            if m.get("email"):
                q["login_hint"] = m["email"]
        else:                                        # first time: dynamic registration
            q["client_id"] = "dynamic_agent_client"
            q["agent_name_hint"] = APP_NAME
        url = AUTHORIZE + "?" + urlencode(q)
        _login.clear()
        _login.update(st)

    def page(h, ok: bool, msg: str):
        body = (f"<!doctype html><meta charset=utf-8><title>{APP_NAME}</title><body style='font:16px system-ui;"
                f"background:#0D0F12;color:#F4F5F6;display:grid;place-items:center;height:90vh'><div style='max-width:460px'>"
                f"<h2>{'Connected to ChatGPT' if ok else 'ChatGPT sign-in did not finish'}</h2><p style='color:#B0B7C0'>{msg}</p>"
                f"<p style='color:#B0B7C0'>You can close this tab and go back to DrekQuel AI Clipper.</p></div>").encode()
        h.send_response(200)
        h.send_header("Content-Type", "text/html; charset=utf-8")
        h.send_header("Cache-Control", "no-store")
        h.end_headers()
        h.wfile.write(body)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):                   # never write the callback URL (it holds the code) to a log
            pass

        def do_GET(self):  # noqa: N802
            u = urlparse(self.path)
            if u.path != "/auth/callback":
                self.send_response(404)
                self.end_headers()
                return
            p = {k: v[0] for k, v in parse_qs(u.query).items()}
            if p.get("state") != _login.get("state"):
                page(self, False, "This reply is not from the sign-in DrekQuel started (state did not match). Nothing was saved.")
                return                                # keep waiting for the real one
            try:
                if p.get("error"):
                    raise ChatGPTError("You cancelled the sign-in" if p["error"] == "access_denied"
                                       else f"OpenAI said: {p.get('error_description') or p['error']}")
                msg = _finish(p)
                page(self, True, msg)
            except ChatGPTError as e:
                _login["error"] = str(e)
                page(self, False, str(e))
            except Exception as e:  # noqa: BLE001
                _login["error"] = "Sign-in failed: " + type(e).__name__
                log.warning("ChatGPT sign-in failed: %s", type(e).__name__)
                page(self, False, _login["error"])
            _login["active"] = False
            _login["done"] = True

    srv.RequestHandlerClass = Handler
    srv.timeout = 1

    def serve():
        try:
            while _login.get("active") and time.time() - _login["t"] < 600:
                srv.handle_request()
            if _login.get("active"):
                _login.update(active=False, error="Sign-in timed out (10 minutes) - press Continue with ChatGPT again")
        finally:
            srv.server_close()

    threading.Thread(target=serve, daemon=True, name="chatgpt-signin").start()
    webbrowser.open(url)                              # your normal browser, OpenAI's own page; the URL is never logged
    log.info("ChatGPT sign-in opened in the browser (loopback port %s)", srv.server_address[1])
    return {"ok": True, "message": "OpenAI's sign-in page opened in your browser - sign in there"}


def _finish(p: dict) -> str:
    m = _meta()
    got = p.get("client_id")
    if m.get("client_id") and got and got != m["client_id"]:
        raise ChatGPTError("OpenAI returned a different app registration - nothing was changed. Try again.")
    client_id = m.get("client_id") or got
    if not client_id or client_id == "dynamic_agent_client":
        raise ChatGPTError("OpenAI did not return an app registration")
    if not p.get("code"):
        raise ChatGPTError("OpenAI did not return a sign-in code")
    with _http() as c:
        r = c.post(TOKEN, data={"grant_type": "authorization_code", "client_id": client_id, "code": p["code"],
                                "code_verifier": _login["verifier"], "redirect_uri": _login["redirect"], "resource": RESOURCE})
    if r.status_code != 200:
        raise ChatGPTError(f"OpenAI refused the sign-in code ({_err_code(r) or r.status_code}) - try again")
    t = r.json()
    claims = _verify_id_token(t.get("id_token", ""), client_id, _login["nonce"])
    old = _meta()
    if old.get("sub") and old["sub"] != claims["sub"] and _vault_load():
        log.info("ChatGPT: a different account signed in - replacing the old one")
    scopes = (t.get("scope") or p.get("scope") or "").split()
    rec = {"access_token": t["access_token"], "refresh_token": t.get("refresh_token"), "id_token": t["id_token"],
           "expires_at": time.time() + float(t.get("expires_in") or 3600), "earliest_refresh_at": t.get("earliest_refresh_at"),
           "client_id": client_id, "saved_at": time.time()}
    with _lock:
        _vault_save(rec)
        plan = PLAN_SCOPE in scopes
        _meta_set(client_id=client_id, sub=claims["sub"], email=claims.get("email") or old.get("email"),
                  name=claims.get("name"), scopes=scopes, plan_usage=plan, state="ok" if plan else "no_plan",
                  connected_at=time.time(), limit_at=None, last_error=None,
                  welcome_seen=old.get("welcome_seen") if old.get("sub") == claims["sub"] else None)
    _models.update(t=0, list=[])
    log.info("ChatGPT connected (plan usage %s)", "allowed" if plan else "NOT allowed")
    STATE.event("ChatGPT connected" + ("" if plan else " - plan usage was not allowed, ChatGPT tasks use Gemini"), "ai")
    return ("Plan usage is allowed. DrekQuel can now use your ChatGPT plan for the AI tasks you picked." if plan else
            "You signed in, but ChatGPT plan usage was not allowed (or your plan is not eligible). DrekQuel keeps using Gemini.")


# ------------------------------------------------------------------ tokens
def _err_code(r) -> str:
    try:
        d = r.json()
    except ValueError:
        return ""
    e = d.get("error")
    if isinstance(e, dict):
        return str(e.get("code") or e.get("type") or "")
    if isinstance(e, str):
        return e
    return str(d.get("detail") or "")[:80]


REFRESH_DEAD = {"invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired",
                "refresh_token_invalidated", "refresh_token_reused"}


def _signed_out(why: str, state: str = "signin") -> None:
    _vault_clear()
    _meta_set(state=state, last_error=why, plan_usage=False)
    STATE.event(f"ChatGPT: {why} - sign in again in Settings -> AI Providers (Gemini is used meanwhile)", "ai")
    log.info("ChatGPT signed out: %s", why)


def _refresh(rec: dict) -> dict:
    with _http() as c:
        r = c.post(TOKEN, data={"grant_type": "refresh_token", "client_id": rec["client_id"],
                                "refresh_token": rec["refresh_token"], "resource": RESOURCE})
    if r.status_code == 200:
        t = r.json()
        rec.update(access_token=t["access_token"], refresh_token=t.get("refresh_token") or rec["refresh_token"],
                   expires_at=time.time() + float(t.get("expires_in") or 3600),
                   earliest_refresh_at=t.get("earliest_refresh_at"), saved_at=time.time())
        if t.get("id_token"):
            rec["id_token"] = t["id_token"]
        _vault_save(rec)                               # access + expiry + rotating refresh token, together
        if t.get("scope"):
            sc = t["scope"].split()
            _meta_set(scopes=sc, plan_usage=PLAN_SCOPE in sc)
        return rec
    code = _err_code(r)
    if code in REFRESH_DEAD or r.status_code in (400, 401):
        _signed_out("Your ChatGPT sign-in expired or was disconnected")
        raise SignInNeeded("ChatGPT sign-in expired or was disconnected - sign in again")
    if code == "invalid_client":
        _signed_out("The app registration is no longer valid", "signin")
        _meta_set(client_id=None)
        raise SignInNeeded("ChatGPT app registration is not valid any more - sign in again")
    raise Unavailable(f"ChatGPT sign-in server busy ({r.status_code})")


def _token(force_refresh: bool = False) -> str:
    with _lock:
        rec = _vault_load()
        if not rec or not rec.get("access_token"):
            raise SignInNeeded("Not connected to ChatGPT")
        if force_refresh or time.time() > float(rec.get("expires_at", 0)) - 300:
            if not rec.get("refresh_token"):
                _signed_out("Your ChatGPT sign-in expired")
                raise SignInNeeded("ChatGPT sign-in expired - sign in again")
            rec = _refresh(rec)
        return rec["access_token"]


# ------------------------------------------------------------------ status + choices
def connected() -> bool:
    return bool(_meta().get("client_id")) and _vault_count() > 0


def enabled() -> bool:
    """Settings -> AI Providers -> ChatGPT on/off (off = no ChatGPT request at all, the sign-in stays)."""
    return CFG.get("ai_providers", {}).get("chatgpt_enabled", True) is not False


def usable() -> bool:
    """On, connected, plan usage allowed, and not inside the pause after a usage limit."""
    if not enabled():
        return False
    m = _meta()
    if not (m.get("plan_usage") and connected()):
        return False
    if m.get("state") == "limit" and time.time() - float(m.get("limit_at") or 0) < LIMIT_RETRY_S:
        return False
    return m.get("state") != "not_allowed"


def status() -> dict:
    m = _meta()
    con = connected()
    st = m.get("state") if con else ("signin" if m.get("state") == "signin" and m.get("client_id") else "off")
    if con and st == "limit" and time.time() - float(m.get("limit_at") or 0) >= LIMIT_RETRY_S:
        st = "limit_retry"
    text = {"off": "Not connected", "signin": "Signed out - sign in again", "ok": "Connected",
            "no_plan": "Connected - plan usage NOT allowed", "limit": "Usage limit reached",
            "limit_retry": "Usage limit reached earlier - will try again on the next task",
            "not_allowed": "Connected - ChatGPT refused plan usage for this account",
            "unavailable": "Connected - ChatGPT was busy on the last try"}.get(st or "ok", "Connected")
    color = {"ok": "green", "limit_retry": "yellow", "unavailable": "yellow", "limit": "yellow",
             "no_plan": "yellow", "not_allowed": "red", "signin": "red"}.get(st, "off")
    out = {"color": color, "text": text, "state": st, "connected": con, "plan_usage": bool(con and m.get("plan_usage")),
           "email": m.get("email") if con else None, "name": m.get("name") if con else None,
           "connected_at": m.get("connected_at") if con else None, "last_error": m.get("last_error"),
           "signing_in": bool(_login.get("active")), "signin_error": _login.get("error") if _login.get("done") or not _login.get("active") else None,
           "manage_usage": MANAGE_USAGE, "welcome": bool(con and m.get("plan_usage") and not m.get("welcome_seen")),
           "last_used": m.get("last_used"), "last_model": m.get("last_model"), "api_billing": False,
           "enabled": enabled(), "images": image_generation()}
    return out


def welcome_seen() -> None:
    _meta_set(welcome_seen=True)


def models(refresh: bool = False) -> list[dict]:
    if _models["list"] and not refresh and time.time() - _models["t"] < 6 * 3600:
        return _models["list"]
    with _http() as c:
        r = c.get(API + "/models", headers={"Authorization": "Bearer " + _token()})
        if r.status_code == 401:
            r = c.get(API + "/models", headers={"Authorization": "Bearer " + _token(True)})
    if r.status_code != 200:
        _raise_for(r.status_code, _err_code(r))
    lst = [{"slug": m["slug"], "name": m.get("display_name") or m["slug"]}
           for m in r.json().get("models", []) if m.get("visibility") == "list" and m.get("slug")]
    _models.update(t=time.time(), list=lst)
    return lst


def _model() -> str:
    want = CFG.get("ai_providers", {}).get("chatgpt_model", "")
    lst = models()
    if want and any(m["slug"] == want for m in lst):
        return want
    if not lst:
        raise Unavailable("ChatGPT lists no models for this account")
    return lst[0]["slug"]                           # the server's own order


def disconnect() -> dict:
    """Revokes the refresh token at OpenAI, then removes everything from Credential Manager."""
    with _lock:
        rec = _vault_load() or {}
        revoked = False
        if rec.get("refresh_token"):
            for _ in range(3):
                try:
                    with _http() as c:
                        r = c.post(REVOKE, data={"token": rec["refresh_token"], "token_type_hint": "refresh_token",
                                                 "client_id": rec.get("client_id") or _meta().get("client_id")})
                    if r.status_code == 200:
                        revoked = True
                        break
                    if r.status_code < 500:
                        break
                except Exception:  # noqa: BLE001
                    time.sleep(1)
        _vault_clear()
        keep = {k: v for k, v in _meta().items() if k in ("host_id", "client_id")}   # the registration stays (docs)
        META.write_text(json.dumps(dict(keep, state="off"), indent=1), encoding="utf-8")
        _models.update(t=0, list=[])
    log.info("ChatGPT disconnected (revoked at OpenAI: %s)", revoked)
    return {"ok": True, "revoked": revoked,
            "message": "Disconnected from ChatGPT" if revoked else
            "Removed from this laptop, but OpenAI could not be reached to revoke it - also disconnect the app in ChatGPT Settings"}


# ------------------------------------------------------------------ ask (Responses API, streamed)
def _strict(s):
    """JSON schema for strict structured output: every object closed, every property required."""
    if isinstance(s, dict):
        s = {k: _strict(v) for k, v in s.items()}
        if s.get("type") == "object" and "properties" in s:
            s["additionalProperties"] = False
            s["required"] = list(s["properties"])
        return s
    if isinstance(s, list):
        return [_strict(x) for x in s]
    return s


def _raise_for(status: int, code: str):
    if code == "subscription_sharing_usage_limit_exceeded" or status == 429:
        _meta_set(state="limit", limit_at=time.time(), last_error="Usage limit reached")
        STATE.event("ChatGPT usage limit reached - review your plan or this app's limit in ChatGPT settings", "ai")
        raise UsageLimit("Usage limit reached")
    if code in ("subscription_sharing_invalid_user",) or status == 401:
        raise SignInNeeded("ChatGPT sign-in is not valid")
    if code in ("subscription_sharing_user_not_eligible", "chatpass_v2_scope_not_authorized",
                "chatpass_v2_invalid_authorization_context", "subscription_sharing_route_not_supported") or status == 403:
        _meta_set(state="not_allowed", last_error=f"ChatGPT refused plan usage ({code or status})")
        raise NotAllowed(f"ChatGPT refused plan usage ({code or status})")
    if status in (500, 502, 503, 504) or code in ("subscription_sharing_usage_unavailable", "subscription_sharing_user_unavailable"):
        raise Unavailable(f"ChatGPT busy ({code or status})")
    raise ChatGPTError(f"ChatGPT error ({code or status})")


def _stream(body: dict) -> tuple[str, str]:
    import httpx
    tries = 0
    while True:
        tok = _token()
        try:
            with _http() as c, c.stream("POST", API + "/responses", json=body,
                                        headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json",
                                                 "Accept": "text/event-stream"}) as r:
                if r.status_code != 200:
                    r.read()
                    code = _err_code(r)
                    if r.status_code == 401 and tries == 0 and code != "subscription_sharing_invalid_user":
                        tries += 1
                        _token(True)                           # the access token expired early: refresh once
                        continue
                    if r.status_code == 400 and code == "subscription_sharing_unsupported_capability":
                        raise _Unsupported(code)
                    if (r.status_code == 503 or code in ("subscription_sharing_usage_unavailable",)) and tries < 2:
                        tries += 1
                        time.sleep(3 * tries)                  # bounded back-off
                        continue
                    if r.status_code == 401:
                        _signed_out("ChatGPT no longer accepts this sign-in")
                    _raise_for(r.status_code, code)
                text, model, done = [], body["model"], False
                for line in r.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    try:
                        ev = json.loads(line[5:].strip())
                    except ValueError:
                        continue
                    ty = ev.get("type", "")
                    if ty == "response.output_text.delta":
                        text.append(ev.get("delta", ""))
                    elif ty == "response.completed":
                        done = True
                        model = (ev.get("response") or {}).get("model") or model
                        if not text:                           # no deltas: take the final text
                            for o in (ev.get("response") or {}).get("output", []):
                                for cpart in o.get("content", []) or []:
                                    if cpart.get("type") == "output_text":
                                        text.append(cpart.get("text", ""))
                        break
                    elif ty in ("response.failed", "error", "response.incomplete"):
                        err = (ev.get("response") or {}).get("error") or ev.get("error") or ev
                        code = str(err.get("code") or "") if isinstance(err, dict) else ""
                        if ty == "response.incomplete":
                            raise ChatGPTError("ChatGPT stopped before the answer was complete")
                        if code == "subscription_sharing_unsupported_capability":
                            raise _Unsupported(code)
                        _raise_for(503 if "unavailable" in code else 500, code)
                if not done:
                    raise Unavailable("ChatGPT answer was cut off")
                return "".join(text), model
        except httpx.TransportError as e:
            if tries < 2:
                tries += 1
                time.sleep(3 * tries)
                continue
            raise Unavailable("Could not reach ChatGPT (" + type(e).__name__ + ")") from e


class _Unsupported(ChatGPTError):
    pass


def ask_json(prompt: str, schema: dict, task: str = "", images: list[bytes] | None = None) -> dict:
    """One question (text, optionally a few JPEG pictures) -> JSON answer, on your ChatGPT plan.
    Raises a ChatGPTError subclass if it can't. Pictures not accepted here -> asked again with text only."""
    if images and _meta().get("images_ok") is False:
        images = None
    if not usable():
        st = status()["state"]
        if st == "limit":
            raise UsageLimit("Usage limit reached")
        raise SignInNeeded("ChatGPT is not connected with plan usage")
    model = _model()
    instr = "You are a careful assistant inside a YouTube Shorts clipping tool. Answer with JSON only."
    body = {"model": model, "instructions": instr, "store": False, "stream": True,
            "input": [{"role": "user", "content": [{"type": "input_text", "text": prompt}] + [
                {"type": "input_image", "image_url": "data:image/jpeg;base64," + base64.b64encode(b).decode(), "detail": "low"}
                for b in (images or [])[:4]]}],
            "text": {"format": {"type": "json_schema", "name": "answer", "schema": _strict(schema), "strict": True}}}
    try:
        try:
            out, used = _stream(body)
        except ChatGPTError as e:
            if not images or isinstance(e, (UsageLimit, SignInNeeded)) or "image" not in str(e).lower():
                raise
            log.info("ChatGPT did not take pictures here (%s) - asking with text only from now on", str(e)[:100])
            _meta_set(images_ok=False)
            body["input"][0]["content"] = body["input"][0]["content"][:1]
            out, used = _stream(body)
        if images:
            _meta_set(images_ok=True)
    except _Unsupported:                              # structured output not offered here: ask for plain JSON
        body.pop("text")
        body["input"][0]["content"][0]["text"] = prompt + "\n\nReply with ONLY a JSON object that matches this JSON schema:\n" + json.dumps(schema)
        out, used = _stream(body)
    s = out.strip()
    if s.startswith("```"):
        s = s.strip("`").split("\n", 1)[-1].rsplit("```", 1)[0]
    try:
        d = json.loads(s[s.index("{"): s.rindex("}") + 1])
    except ValueError as e:
        raise ChatGPTError("ChatGPT's answer was not valid JSON") from e
    m = _meta()
    if m.get("state") in ("limit", "unavailable", "not_allowed"):
        _meta_set(state="ok", limit_at=None, last_error=None)
    _meta_set(last_used=time.time(), last_model=used)
    d["_model"] = "chatgpt:" + used
    log.info("ChatGPT answered (%s, %s)", task or "task", used)
    return d


IMAGE_NOTE = ("Not available: OpenAI's ChatGPT plan usage for apps does not support image generation "
              "(developers.openai.com/siwc/token-sharing-open-source/preview-limitations). DrekQuel does not use "
              "the paid Images API, so no thumbnails are drawn by ChatGPT - it writes thumbnail ideas instead.")


def image_generation() -> dict:
    """Image generation through the authorised plan: officially unsupported in this preview -> off, said plainly."""
    return {"available": False, "text": IMAGE_NOTE}


def test() -> dict:
    """A tiny real request (uses a very small bit of your plan) to prove the connection works."""
    d = ask_json('Reply with {"ok": true}.', {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}, "test")
    return {"ok": bool(d.get("ok")), "model": d["_model"].split(":", 1)[1]}


Path(DATA).mkdir(exist_ok=True)
