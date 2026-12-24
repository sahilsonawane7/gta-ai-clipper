"""Shared basics: settings, paths, secrets, logging, ffmpeg location, GPU DLLs."""
from __future__ import annotations

import glob
import json
import logging
import os
import shutil
import site
import sys
import threading
import time
import tomllib
from logging.handlers import RotatingFileHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW = DATA / "raw"
CLIPS = DATA / "clips"
LOGS = DATA / "logs"
OFFLINE = DATA / "offline"
MODELS = ROOT / "models"
LOOKS = ROOT / "looks"
ENV_FILE = ROOT / ".env"
for _d in (RAW, CLIPS, LOGS, OFFLINE, MODELS):
    _d.mkdir(parents=True, exist_ok=True)

os.environ.setdefault("PYTHONIOENCODING", "utf-8")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def load_config() -> dict:
    with open(ROOT / "config.toml", "rb") as f:
        return tomllib.load(f)


CFG = load_config()


# ---------------------------------------------------------------- secrets
def read_env() -> dict:
    out = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


# Windows DPAPI: a secret saved as "dpapi:..." can only be read by YOUR Windows account on THIS PC.
def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    import ctypes.wintypes as wt

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    buf = ctypes.create_string_buffer(data, len(data))
    inp, out = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), BLOB()
    fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(inp), None, None, None, None, 0x1, ctypes.byref(out)):   # 0x1 = never show a prompt
        raise OSError("Windows could not " + ("protect" if protect else "unlock") + " the secret")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


_plain_cache: dict[str, str] = {}


def _plain(v: str) -> str:
    if not v.startswith("dpapi:"):
        return v
    if v not in _plain_cache:
        import base64
        _plain_cache[v] = _dpapi(base64.b64decode(v[6:]), False).decode("utf-8")
    return _plain_cache[v]


def secret(name: str) -> str:
    v = read_env().get(name, "")
    try:
        return _plain(v) if v else os.environ.get(name, "")
    except OSError:
        return ""


def secret_names() -> list[str]:
    return [k for k, v in read_env().items() if v]


def secrets_encrypted() -> bool:
    vals = [v for v in read_env().values() if v]
    return bool(vals) and all(v.startswith("dpapi:") for v in vals)


_env_lock = threading.RLock()


def set_secret(name: str, value: str | None) -> None:
    """Saves (or with None removes) one secret in .env. Encrypted with Windows DPAPI when
    [security] encrypt_secrets = true."""
    with _env_lock:                        # two logins may renew at the same moment: never lose one
        _set_secret(name, value)


def _set_secret(name: str, value: str | None) -> None:
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.exists() else []
    if value and CFG.get("security", {}).get("encrypt_secrets"):
        import base64
        value = "dpapi:" + base64.b64encode(_dpapi(value.encode("utf-8"), True)).decode("ascii")
    out, found = [], False
    for line in lines:
        if line.split("=", 1)[0].strip() == name:
            found = True
            if value:
                out.append(f"{name}={value}")
            continue
        out.append(line)
    if not found and value:
        out.append(f"{name}={value}")
    tmp = ENV_FILE.with_suffix(".tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    tmp.replace(ENV_FILE)


def reencrypt_secrets() -> int:
    """Rewrites every secret with the current [security] encrypt_secrets setting. Returns how many."""
    names = secret_names()
    plain = {n: secret(n) for n in names}
    for n, v in plain.items():
        if v:
            set_secret(n, v)
    return len(plain)


def set_config_value(section: str, key: str, value) -> None:
    """Change one simple value in config.toml, keeping all comments."""
    path = ROOT / "config.toml"
    lines = path.read_text(encoding="utf-8").splitlines()
    cur = None
    rendered = json.dumps(value, ensure_ascii=False)
    done, sec_end = False, None
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("[") and "]" in s and "=" not in s.split("]")[0]:
            if cur == section and sec_end is None:
                sec_end = i
            cur = s[1:s.index("]")]
            continue
        if cur == section and "=" in s and not s.startswith("#") and s.split("=", 1)[0].strip() == key:
            rest = line.split("=", 1)[1]
            comment = rest[rest.index("  #"):].strip() if "  #" in rest else ""
            new = f"{key} = {rendered}"
            lines[i] = (new.ljust(36) + " " + comment) if comment else new
            done = True
            break
    if not done:                                    # new key (or new section): add it
        if section in CFG or any(l.strip() == f"[{section}]" for l in lines):
            if sec_end is None:
                sec_end = len(lines)
            while sec_end > 0 and not lines[sec_end - 1].strip():
                sec_end -= 1
            lines.insert(sec_end, f"{key} = {rendered}")
        else:
            lines += ["", f"[{section}]", f"{key} = {rendered}"]
    import tomllib as _t
    _t.loads("\n".join(lines))                     # never write a broken config.toml
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(path)
    CFG.setdefault(section, {})[key] = value


# ---------------------------------------------------------------- logging
def redact(msg: str) -> str:
    """Hide every secret from .env (and the tokens inside the YouTube login) in a text."""
    for k, v in read_env().items():
        try:
            vals = [v, _plain(v)] if v else []
        except OSError:
            vals = [v]
        if k == "YOUTUBE_TOKEN" and len(vals) > 1:       # the tokens inside the login, too
            try:
                d = json.loads(vals[1])
                vals += [d.get(x) for x in ("token", "refresh_token", "client_secret") if d.get(x)]
            except Exception:  # noqa: BLE001
                pass
        for x in vals:
            if x and len(x) > 5 and x in msg:
                msg = msg.replace(x, f"<{k} hidden>")
    return msg


class _Redact(logging.Filter):
    def filter(self, record):
        record.msg, record.args = redact(record.getMessage()), ()
        return True


def _setup_logging():
    fmt = logging.Formatter("%(asctime)s  %(levelname)-7s %(name)-10s %(message)s", "%Y-%m-%d %H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fh = RotatingFileHandler(LOGS / "clipper.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    fh.addFilter(_Redact())
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    sh.addFilter(_Redact())
    root.handlers = [fh, sh]
    for noisy in ("httpx", "urllib3", "googleapiclient", "faster_whisper", "uvicorn.access", "google_genai", "obsws_python", "httpx2", "huggingface_hub", "google_auth_oauthlib", "google_auth_oauthlib.flow"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


_setup_logging()
logging.getLogger("asyncio").setLevel(logging.CRITICAL)   # harmless Windows "connection lost" noise
log = logging.getLogger("clipper")

_trig_lock = threading.Lock()


def log_trigger(kind: str, **numbers) -> None:
    """Every trigger goes to data/logs/triggers.jsonl with time, type and numbers."""
    rec = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "ts": round(time.time(), 2), "type": kind, **numbers}
    with _trig_lock, open(LOGS / "triggers.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    logging.getLogger("trigger").info("%s  %s", kind.upper(), json.dumps(numbers, ensure_ascii=False))


# ---------------------------------------------------------------- tools
def find_ffmpeg(name: str = "ffmpeg") -> str | None:
    p = shutil.which(name)
    if p:
        return p
    pats = [
        os.path.expandvars(rf"%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg*\ffmpeg-*\bin\{name}.exe"),
        rf"C:\ffmpeg\bin\{name}.exe",
    ]
    for pat in pats:
        hits = sorted(glob.glob(pat))
        if hits:
            return hits[-1]
    return None


FFMPEG = find_ffmpeg("ffmpeg") or "ffmpeg"
FFPROBE = find_ffmpeg("ffprobe") or "ffprobe"
if find_ffmpeg("ffmpeg"):
    os.environ["PATH"] = str(Path(FFMPEG).parent) + os.pathsep + os.environ["PATH"]


for _deno in glob.glob(os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Packages\DenoLand.Deno*\deno.exe")):
    os.environ["PATH"] = str(Path(_deno).parent) + os.pathsep + os.environ["PATH"]   # yt-dlp needs it for YouTube


def add_cuda_dlls() -> None:
    """faster-whisper needs NVIDIA's cuBLAS/cuDNN DLLs; they come as pip packages."""
    dirs = []
    for sp in site.getsitepackages() + [site.getusersitepackages()]:
        dirs += glob.glob(os.path.join(sp, "nvidia", "*", "bin"))
        dirs += glob.glob(os.path.join(sp, "torch", "lib"))
    for d in dirs:
        try:
            os.add_dll_directory(d)
        except Exception:
            pass
        os.environ["PATH"] = d + os.pathsep + os.environ["PATH"]


add_cuda_dlls()


def has_nvidia() -> bool:
    return shutil.which("nvidia-smi") is not None and os.system("nvidia-smi -L >nul 2>&1") == 0


def stay_awake(on: bool = True) -> None:
    """Ask Windows not to sleep while the clipper runs."""
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_AWAYMODE_REQUIRED = 0x80000000, 0x00000001, 0x00000040
        flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED if on else 0)
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


# ---------------------------------------------------------------- live state shown on the page
def gen_stopped() -> bool:
    """You pressed 'Stop clip generation': no new clips at all until you press Resume (kept after a restart)."""
    return (DATA / "generation_stopped").exists()


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.lamps = {"obs": ("off", "Not connected"), "mic": ("off", "Not found"),
                      "replay": ("off", "Unknown"), "chat": ("off", "Not live"),
                      "ai": ("off", "No key"), "youtube": ("off", "Not logged in")}
        self.doing = "Starting..."
        self.analysis: dict = {}                          # the finished video being analysed (Queue page)
        self.mic_db: list[tuple[float, float]] = []      # (time, dB per second)
        self.chat_rate: list[tuple[float, int]] = []     # (time, messages per bucket)
        self.clip_line_db = None
        self.chat_line = None
        self.stream_url = ""
        self.events: list[dict] = []

    lamp_notes: dict = {}                               # e.g. {"obs": " · no facecam (auto)"} - always shown

    def lamp(self, name, color, text):
        note = self.lamp_notes.get(name, "")
        if note and " · " in text:
            text = text.split(" · ")[0]
        with self.lock:
            self.lamps[name] = (color, text + note)

    progress: dict = {}                                 # job id -> {"step", "since", "pct", "file", "dur"} (live only)

    def prog(self, jid, step=None, **kw):
        """What a job is doing right now (for the Queue page). step=None = finished."""
        with self.lock:
            if step is None:
                self.progress.pop(jid, None)
            else:
                cur = self.progress.get(jid) or {}
                if cur.get("step") != step:
                    cur = {"step": step, "since": time.time()}
                cur.update(kw)
                self.progress[jid] = cur

    def set_doing(self, text):
        with self.lock:
            self.doing = text
        logging.getLogger("doing").info(text)

    def event(self, text, kind: str = "info"):
        """kind: clip_ready, upload_done, upload_failed, ai_error, capture_lost -> desktop notification
        on the review page (each can be switched off in Settings > Notifications)."""
        with self.lock:
            self._eid = getattr(self, "_eid", 0) + 1
            self.events.append({"id": self._eid, "t": time.strftime("%H:%M:%S"), "text": text, "kind": kind})
            self.events = self.events[-60:]

    def snapshot(self):
        with self.lock:
            now = time.time()
            return {
                "lamps": {k: {"color": c, "text": t} for k, (c, t) in self.lamps.items()},
                "doing": self.doing,
                "mic": [(round(t - now, 1), round(v, 1)) for t, v in self.mic_db if now - t < 120],
                "chat": [(round(t - now, 1), v) for t, v in self.chat_rate if now - t < 300],
                "clip_line_db": self.clip_line_db,
                "chat_line": self.chat_line,
                "events": list(reversed(self.events[-25:])),
                "stream_url": self.stream_url,
                "gen_stopped": gen_stopped(),
            }


STATE = State()
