"""AI PROVIDERS: Gemini first, ChatGPT (your plan) as the automatic back-up.

One small health tracker per provider, used by the existing Gemini functions in understand.py - not a second
AI system. Rules:
  - one failed request never switches anything (understand.py already tries every Gemini model first);
  - Gemini counts as UNAVAILABLE after `fail_threshold` failed requests in a row (default 2) - at once for a
    wrong / blocked key or a used-up quota (those are not retried every minute);
  - while Gemini is unavailable, eligible work goes to ChatGPT - only if ChatGPT is connected WITH plan usage
    (chatgpt.usable()); otherwise the work waits (jobs stay in "waiting for AI", nothing is lost);
  - Gemini is tested again with one tiny real request after 1, 2, 4, 8, then every 15 minutes
    (bad key / quota: every 30 minutes); when it answers, new work goes back to Gemini. Work already sent
    to ChatGPT finishes there (the job keeps one result - no double processing).
There is no OpenAI API key and no API-billing path anywhere in DrekQuel.
"""
from __future__ import annotations

import threading
import time

from .core import CFG, STATE, log

_lock = threading.Lock()


def _cfg() -> dict:
    c = CFG.get("ai_providers", {})
    return {"failover": bool(c.get("failover", True)), "fail_threshold": max(1, int(c.get("fail_threshold", 2))),
            "probe_max_minutes": float(c.get("probe_max_minutes", 15))}


class Health:
    def __init__(self, name: str):
        self.name = name
        self.fails = 0               # failed requests in a row
        self.down = False            # circuit open
        self.kind = None             # busy / timeout / auth / quota / invalid
        self.reason = ""
        self.down_since = None
        self.next_probe = 0.0
        self.probes = 0
        self.active = 0              # requests running right now
        self.last_ok = None
        self.last_used = None
        self.uses = 0
        self.probing = False

    def snapshot(self) -> dict:
        return {"down": self.down, "kind": self.kind, "reason": self.reason, "down_since": self.down_since,
                "next_probe": self.next_probe if self.down else None, "fails": self.fails, "active": self.active,
                "last_ok": self.last_ok, "last_used": self.last_used, "uses": self.uses}


GEMINI = Health("gemini")
CHATGPT = Health("chatgpt")


def classify(e: Exception) -> str:
    """busy / timeout / auth / quota / invalid / other."""
    from .understand import AIKeyProblem
    m = str(e).lower()
    if isinstance(e, AIKeyProblem) or "key is wrong" in m or "api_key_invalid" in m or "turned off" in m:
        return "auth"
    if "per day" in m or "perday" in m or "daily" in m or ("quota" in m and "exceeded" in m):
        return "quota"
    if "timed out" in m or "timeout" in m or "did not answer" in m:
        return "timeout"
    if "json" in m or "invalid" in m:
        return "invalid"
    return "busy"


def _event(text: str):
    STATE.event(text, "ai_error")
    log.warning("AI providers: %s", text)


# ------------------------------------------------------------------ Gemini results (called by understand.py)
def gemini_started():
    with _lock:
        GEMINI.active += 1
        GEMINI.last_used = time.time()


def gemini_finished():
    with _lock:
        GEMINI.active = max(0, GEMINI.active - 1)


def gemini_ok():
    with _lock:
        was_down = GEMINI.down
        GEMINI.fails, GEMINI.down, GEMINI.kind, GEMINI.reason, GEMINI.probes = 0, False, None, "", 0
        GEMINI.last_ok, GEMINI.uses = time.time(), GEMINI.uses + 1
    if was_down:
        _event("Gemini connection restored. Switched back to primary provider.")


def gemini_failed(e: Exception):
    kind = classify(e)
    c = _cfg()
    with _lock:
        GEMINI.fails += 1
        opened = False
        if not GEMINI.down and (kind in ("auth", "quota") or GEMINI.fails >= c["fail_threshold"]):
            GEMINI.down, GEMINI.down_since, GEMINI.probes, opened = True, time.time(), 0, True
        if GEMINI.down:
            GEMINI.kind, GEMINI.reason = kind, str(e)[:200]
            GEMINI.next_probe = time.time() + _probe_wait(kind, GEMINI.probes)
    if opened:
        if fallback_ready():
            _event(f"Gemini unavailable ({_kind_text(kind)}). ChatGPT has taken over AI processing.")
        else:
            _event(f"Gemini unavailable ({_kind_text(kind)}). AI analysis is paused - pending clips wait and continue "
                   f"by themselves" + ("" if _cfg()["failover"] else " (automatic ChatGPT back-up is off)") + ".")


def _kind_text(k):
    return {"busy": "busy / over its limit", "timeout": "not answering in time", "auth": "key wrong, blocked or turned off",
            "quota": "daily quota used up", "invalid": "invalid answers"}.get(k, k)


def _probe_wait(kind: str, n: int) -> float:
    if kind in ("auth", "quota"):
        return 30 * 60
    return min(_cfg()["probe_max_minutes"], 2 ** n) * 60          # 1, 2, 4, 8, 15, 15 ... minutes


def gemini_available() -> bool:
    """False while Gemini is marked unavailable (a probe is due -> run it, then answer)."""
    if not GEMINI.down:
        return True
    if time.time() >= GEMINI.next_probe and not GEMINI.probing:
        probe_gemini()
    return not GEMINI.down


def probe_gemini() -> bool:
    """One tiny REAL request. Success = Gemini is back."""
    from . import understand
    with _lock:
        if GEMINI.probing:
            return not GEMINI.down
        GEMINI.probing = True
    try:
        STATE.event("Checking if Gemini is back...", "info")
        d = understand._gemini_json('Reply with {"ok": true}', {"type": "object", "properties": {"ok": {"type": "boolean"}},
                                                               "required": ["ok"]}, temperature=0, lite_first=True)
        if d.get("ok") is not True:
            raise ValueError("Gemini health check: invalid answer")
        gemini_ok()
        return True
    except Exception as e:  # noqa: BLE001
        with _lock:
            GEMINI.probes += 1
            GEMINI.kind, GEMINI.reason = classify(e), str(e)[:200]
            GEMINI.next_probe = time.time() + _probe_wait(GEMINI.kind, GEMINI.probes)
        log.info("Gemini still unavailable (%s) - next check in %.0f min", GEMINI.kind, (GEMINI.next_probe - time.time()) / 60)
        return False
    finally:
        GEMINI.probing = False


# ------------------------------------------------------------------ ChatGPT as back-up
def fallback_ready() -> bool:
    """ChatGPT may take over: back-up switched on AND connected with verified plan usage (never API billing)."""
    if not _cfg()["failover"]:
        return False
    try:
        from . import chatgpt
        return chatgpt.usable()
    except Exception:  # noqa: BLE001
        return False


def use_chatgpt_now() -> bool:
    """Should the next eligible AI task go to ChatGPT instead of Gemini?"""
    return (not gemini_available()) and fallback_ready()


def chatgpt_started(fallback: bool):
    with _lock:
        CHATGPT.active += 1
        CHATGPT.last_used = time.time()
        CHATGPT.uses += 1
        if fallback:
            CHATGPT.kind = "fallback"


def chatgpt_finished(ok: bool, e: Exception | None = None):
    with _lock:
        CHATGPT.active = max(0, CHATGPT.active - 1)
        if ok:
            CHATGPT.last_ok, CHATGPT.fails = time.time(), 0
        else:
            CHATGPT.fails += 1
            CHATGPT.reason = str(e)[:200] if e else ""


# ------------------------------------------------------------------ status for the dashboard (real state only)
def status() -> dict:
    from . import chatgpt
    g, c = GEMINI, CHATGPT
    now = time.time()
    has_key = bool(__import__("clipper.core", fromlist=["secret"]).secret("GEMINI_API_KEY"))
    gem_on = CFG.get("ai_providers", {}).get("gemini_enabled", True) is not False
    if not gem_on or not has_key:
        gs, gt = "error", "turned off in Settings" if not gem_on else "no Gemini key"
    elif g.down and g.kind == "auth":
        gs, gt = "error", "key wrong or blocked - " + g.reason[:80]
    elif g.down and g.probing:
        gs, gt = "recovering", "checking if Gemini is back..."
    elif g.down:
        gs, gt = "unavailable", f"{_kind_text(g.kind)} · next check in {max(0, g.next_probe - now) / 60:.0f} min"
    elif g.active:
        gs, gt = "active", f"working ({g.active} request{'s' if g.active > 1 else ''})"
    else:
        gs, gt = "ready", "primary"
    st = chatgpt.status()
    conn = st.get("connected") and st.get("plan_usage")
    fb = g.down and fallback_ready()
    if not chatgpt.enabled():
        cs, ct = "standby", "turned off in Settings"
    elif not st.get("connected"):
        cs, ct = "unavailable", "not signed in"
    elif not st.get("plan_usage"):
        cs, ct = "unavailable", "plan usage not authorised - paused"
    elif st.get("state") == "limit":
        cs, ct = "unavailable", "usage limit reached"
    elif not chatgpt.usable():
        cs, ct = "error", st.get("text", "not usable")
    elif fb:
        cs, ct = "fallback", "Active - Fallback (Gemini unavailable)" + (f" · {c.active} running" if c.active else "")
    elif c.active:
        cs, ct = "active", f"working ({c.active})"
    else:
        cs, ct = "standby" if conn else "ready", "back-up" if _cfg()["failover"] else "ready (automatic back-up off)"
    active = "chatgpt" if fb else ("gemini" if gs in ("ready", "active") else "none")
    return {"gemini": {"state": gs, "text": gt, **g.snapshot()}, "chatgpt": {"state": cs, "text": ct, **c.snapshot()},
            "active": active, "failover": _cfg()["failover"]}
