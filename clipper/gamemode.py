"""Game mode: while you play or record on this PC, the graphics card and the processor belong to the game.

On = a full-screen game is in front, or OBS on this PC is recording / streaming. Then:
- heavy work (speech to text, Smart Crop, rendering, research) waits and goes on by itself afterwards; nothing is lost
- the AI models leave the graphics card
A live stream is still recorded and its moments are still found and saved; only making the clips waits.
Always (also without a game): the app runs below normal priority, and models nobody used for 5 minutes leave the graphics card.
Switch: Settings > General > Game mode. Nothing here touches the game, OBS or its settings: it only looks.
"""
from __future__ import annotations

import ctypes
import os
import socket
import threading
import time
from ctypes import wintypes

from .core import CFG, STATE, log

CHECK_S = 5
STAY_S = 45                                  # a quick look at another window does not start the heavy work
IDLE_S, IDLE_PLAY_S = 300, 10                # models leave after this long without work (while you play: at once)
DOING = "Game mode: clips are made when you stop playing"
WAITS = "waits until you stop playing / recording"
# full screen, but not a game
NOT_GAMES = {"chrome", "msedge", "firefox", "brave", "opera", "opera_gx", "vivaldi", "vlc", "mpc-hc64", "mpc-be64", "mpv", "powerpnt",
             "explorer", "applicationframehost", "lockapp", "logonui", "searchhost", "shellexperiencehost", "screenclippinghost",
             "snippingtool", "dwm", "obs64", "code", "windowsterminal", "python", "pythonw", "claude", "discord", "spotify", "steam",
             "steamwebhelper", "nvidia overlay", "nvidia app", "remoteplay", "photos", "wallpaper32", "wallpaper64", "msedgewebview2"}
_now = {"why": "", "seen": 0.0, "count": 0}


def switched_on() -> bool:
    return (CFG.get("performance") or {}).get("game_mode", True) is not False


def why() -> str:
    """Why heavy work waits ("" = it may run)."""
    return _now["why"] if switched_on() else ""


# ------------------------------------------------------------------ looking
def _program(hwnd) -> str:
    k, u = ctypes.windll.kernel32, ctypes.windll.user32
    k.OpenProcess.restype = wintypes.HANDLE
    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    h = k.OpenProcess(0x1000, False, pid.value)                  # only its name
    if not h:
        return ""
    try:
        buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        ok = k.QueryFullProcessImageNameW(wintypes.HANDLE(h), 0, buf, ctypes.byref(n))
        return os.path.splitext(os.path.basename(buf.value))[0].lower() if ok else ""
    finally:
        k.CloseHandle(wintypes.HANDLE(h))


class _MON(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


def full_screen() -> str | None:
    """The program whose window in front covers its whole screen (None = there is none)."""
    if os.name != "nt":
        return None
    u = ctypes.windll.user32
    u.GetForegroundWindow.restype = u.MonitorFromWindow.restype = wintypes.HANDLE
    hwnd = u.GetForegroundWindow()
    if not hwnd:
        return None
    cls = ctypes.create_unicode_buffer(64)
    u.GetClassNameW(wintypes.HWND(hwnd), cls, 64)
    if cls.value in ("Progman", "WorkerW", "Shell_TrayWnd"):     # the desktop
        return None
    r, m = wintypes.RECT(), _MON()
    m.cbSize = ctypes.sizeof(_MON)
    if not (u.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
            and u.GetMonitorInfoW(wintypes.HANDLE(u.MonitorFromWindow(wintypes.HWND(hwnd), 2)), ctypes.byref(m))):
        return None
    s = m.rcMonitor
    return _program(hwnd) if r.left <= s.left and r.top <= s.top and r.right >= s.right and r.bottom >= s.bottom else None


class _Obs:
    """Asks OBS on this PC "are you recording?". OBS closed or its WebSocket server off = no."""

    def __init__(self):
        self.client, self.next_try = None, 0.0

    def busy(self) -> bool:
        if CFG["capture"].get("mode") == "obs" or CFG["obs"]["host"] not in ("127.0.0.1", "localhost"):
            return False                                         # there OBS is the clipper's own camera
        try:
            if self.client is None:
                if time.time() < self.next_try:
                    return False
                self.next_try = time.time() + 20
                with socket.socket() as so:                      # closed: no noise in the log
                    so.settimeout(0.3)
                    if so.connect_ex((CFG["obs"]["host"], CFG["obs"]["port"])) != 0:
                        return False
                import obsws_python

                from .core import secret
                self.client = obsws_python.ReqClient(host=CFG["obs"]["host"], port=CFG["obs"]["port"], password=secret("OBS_PASSWORD"), timeout=3)
            return bool(self.client.get_record_status().output_active or self.client.get_stream_status().output_active)
        except Exception:  # noqa: BLE001   (closed meanwhile, wrong password)
            try:
                self.client and self.client.disconnect()
            except Exception:  # noqa: BLE001
                pass
            self.client, self.next_try = None, time.time() + 60
            return False


_obs = _Obs()


def look() -> str:
    """What is going on right now, in words for the page."""
    name = full_screen()
    if name is not None and name not in NOT_GAMES:
        return "a game is running on this PC"
    return "OBS is recording" if _obs.busy() else ""


def step(seen: str, now: float) -> None:
    """One look: on after two in a row, off after STAY_S without one."""
    if seen:
        _now["count"] += 1
        _now["seen"] = now
        if _now["count"] >= 2 and not _now["why"]:
            log.info("Game mode on: %s", seen)
            _now["why"] = seen
            STATE.set_doing(DOING)
        elif _now["why"]:
            _now["why"] = seen
        return
    _now["count"] = 0
    if _now["why"] and now - _now["seen"] >= STAY_S:
        _now["why"] = ""
        log.info("Game mode off: waiting clips are made now")
        STATE.set_doing("Watching. Waiting for a moment...")


# ------------------------------------------------------------------ doing
def low_priority() -> None:
    """Windows gives the game the processor first. Programs started by the app (FFmpeg) get the same priority."""
    if os.name == "nt":
        k = ctypes.windll.kernel32
        k.GetCurrentProcess.restype = wintypes.HANDLE
        if not k.SetPriorityClass(wintypes.HANDLE(k.GetCurrentProcess()), 0x00004000):      # below normal
            log.warning("Priority not changed")


def free_models() -> None:
    from . import listen, smartcrop
    idle = IDLE_PLAY_S if why() else IDLE_S
    if listen.unload(idle):
        log.info("Speech model left the graphics card (not used)")
    if smartcrop.unload(idle):
        log.info("Smart crop detector left the graphics card (not used)")


def worker(stop: threading.Event) -> None:
    low_priority()
    while not stop.is_set():
        try:
            step(look() if switched_on() else "", time.time())
            free_models()
        except Exception as e:  # noqa: BLE001
            log.warning("Game mode check skipped: %s", str(e)[:150])
        stop.wait(CHECK_S)


def wait(tick=None) -> None:
    """Long jobs call this between two pieces of work. tick() runs while waiting (it may raise: cancelled)."""
    while why():
        if tick:
            tick()
        time.sleep(2)
