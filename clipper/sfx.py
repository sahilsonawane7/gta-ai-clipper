"""Meme sound effects + emoji stickers - copyright-free.

Sounds come from two places (Settings > Clip Generation):
  1. made by the app itself (synthesised here, a NEW variation for every clip -> no two videos share audio)
  2. CC0 / Pixabay sounds YOU put in  sounds/<kind>/  AND list in  sounds/licenses.csv  (unlisted files are ignored)
Rules: at most 3 per clip, only on real moments (fail / shock / funny line), always quieter than the clip's own
sound (voice/game), even quieter when someone is talking.
Emoji stickers: Google Noto Emoji pictures (Apache License 2.0), downloaded once into assets/emoji/.
"""
from __future__ import annotations

import csv
import hashlib
import json
import random
import re
import threading
import urllib.request
import wave
from pathlib import Path

import numpy as np

from .core import CFG, DATA, ROOT, log

SR = 48000
KINDS = ["boom", "whoosh", "ding", "fail", "scratch", "pop", "bonk", "riser", "dramatic"]
# which sounds fit which moment (the AI only marks fail / shock / funny moments)
FIT = {"fail": ["fail", "bonk", "scratch", "boom"], "shock": ["boom", "dramatic", "whoosh", "riser"],
       "funny": ["pop", "ding", "bonk", "scratch"]}
EMOJI_FIT = {"fail": ["💀", "🤡", "😵", "🫠"], "shock": ["🤯", "😳", "😱", "👀"], "funny": ["😂", "🗿", "🤣", "😹"]}
SOUNDS_DIR = ROOT / "sounds"
EMOJI_DIR = ROOT / "assets" / "emoji"
HISTORY = DATA / "sfx_history.json"
ALLOWED_LICENSES = {"cc0", "pixabay"}
_lock = threading.Lock()


def cfg() -> dict:
    return CFG.get("sfx", {})


# ------------------------------------------------------------------ the app's own sounds (synthesised)
def _env(n, attack, decay_k):
    t = np.arange(n) / SR
    a = np.clip(t / max(attack, 1e-4), 0, 1)
    return a * np.exp(-t * decay_k)


def _noise(rng, n, color=1.0):
    w = rng.standard_normal(n)
    if color <= 0:
        return w
    f = np.fft.rfft(w)
    fr = np.fft.rfftfreq(n, 1 / SR)
    f[1:] /= (fr[1:] ** (color / 2))          # 1 = pink, 2 = brown
    out = np.fft.irfft(f, n)
    return out / (np.abs(out).max() + 1e-9)


def _sweep(f0, f1, n, curve="exp"):
    t = np.linspace(0, 1, n)
    f = f0 * (f1 / f0) ** t if curve == "exp" else f0 + (f1 - f0) * t
    return 2 * np.pi * np.cumsum(f) / SR


def _bandpass_sweep(x, lo0, lo1, rng):
    """Moving band of noise (whoosh / riser): filter in short blocks."""
    n, blk = len(x), 1024
    out = np.zeros(n)
    for i in range(0, n, blk):
        seg = x[i:i + blk]
        c = lo0 + (lo1 - lo0) * (i / n)
        F = np.fft.rfft(seg, blk)
        fr = np.fft.rfftfreq(blk, 1 / SR)
        F *= np.exp(-((np.log(fr + 1) - np.log(c)) ** 2) / 0.5)
        out[i:i + blk] = np.fft.irfft(F, blk)[:len(seg)]
    return out


def make(kind: str, seed: int) -> np.ndarray:
    """One sound. The seed changes pitch, length, tone and texture -> every clip gets its own version."""
    r = np.random.default_rng(seed)
    u = lambda a, b: float(r.uniform(a, b))
    if kind == "boom":
        n = int(SR * u(0.7, 1.4))
        body = np.sin(_sweep(u(60, 95), u(28, 38), n)) * _env(n, 0.003, u(3.5, 6))
        click = _noise(r, n, 0) * _env(n, 0.0005, 90) * u(0.15, 0.35)
        x = np.tanh((body + click) * u(1.5, 3.0))
    elif kind == "whoosh":
        n = int(SR * u(0.35, 0.8))
        x = _bandpass_sweep(_noise(r, n, u(0.5, 1.2)), u(300, 700), u(2500, 6000), r)
        t = np.linspace(0, 1, n)
        x *= np.sin(np.pi * t) ** u(1.2, 2.5)
        if r.random() < 0.5:
            x = x[::-1].copy()
    elif kind == "ding":
        n = int(SR * u(0.9, 1.6))
        f = u(780, 1500)
        t = np.arange(n) / SR
        x = sum(a * np.sin(2 * np.pi * f * m * t) * np.exp(-t * d)
                for m, a, d in ((1, 1, u(2.5, 4)), (2.76, .45, 6), (5.4, .25, 9), (8.9, .12, 14)))
        x = x * np.clip(t / 0.002, 0, 1)
    elif kind == "fail":
        base = u(220, 330)
        notes = [0, -1, -2, -3.5] if r.random() < .5 else [0, -1.5, -3, -5]
        parts = []
        for k, semi in enumerate(notes):
            n = int(SR * (u(0.22, 0.32) if k < 3 else u(0.7, 1.0)))
            f = base * 2 ** (semi / 12)
            t = np.arange(n) / SR
            vib = 1 + (0.012 * np.sin(2 * np.pi * 5.5 * t) if k == 3 else 0)
            ph = 2 * np.pi * np.cumsum(f * vib * (1 - (0.06 * t if k == 3 else 0))) / SR
            tone = sum(np.sin(ph * h) / h for h in range(1, 7))        # brassy
            parts.append(np.tanh(tone * 1.4) * _env(n, 0.02, 1.2 if k == 3 else 3))
        x = np.concatenate(parts)
    elif kind == "scratch":
        n = int(SR * u(0.3, 0.55))
        t = np.arange(n) / SR
        lfo = np.sin(2 * np.pi * u(5, 9) * t)
        ph = 2 * np.pi * np.cumsum(u(250, 450) * (1 + 0.9 * lfo)) / SR
        x = (np.sign(np.sin(ph)) * 0.4 + _bandpass_sweep(_noise(r, n, 0), 1500, 3500, r) * 0.8) * (np.abs(lfo) ** 0.5)
        x *= np.sin(np.pi * np.linspace(0, 1, n))
    elif kind == "pop":
        n = int(SR * u(0.07, 0.14))
        x = np.sin(_sweep(u(900, 1400), u(250, 400), n)) * _env(n, 0.001, u(25, 45))
    elif kind == "bonk":
        n = int(SR * u(0.25, 0.4))
        t = np.arange(n) / SR
        f = u(380, 620)
        x = (np.sin(2 * np.pi * f * t) + 0.5 * np.sin(2 * np.pi * f * 2.3 * t)) * np.exp(-t * u(18, 30))
        x += _noise(r, n, 0) * _env(n, 0.0003, 160) * 0.4
    elif kind == "riser":
        n = int(SR * u(1.0, 1.8))
        t = np.linspace(0, 1, n)
        x = _bandpass_sweep(_noise(r, n, 0.8), 400, u(4000, 8000), r) * 0.7
        x += 0.3 * np.sin(_sweep(u(150, 250), u(900, 1500), n)) * t
        x *= t ** 1.6
    elif kind == "dramatic":                                         # "dun dun dunnn" (own melody)
        base = u(98, 130)
        parts = []
        for k, (semi, d) in enumerate(((0, .3), (1, .3), (-2 if r.random() < .5 else -4, 1.1))):
            n = int(SR * d * u(0.9, 1.1))
            ph = 2 * np.pi * base * 2 ** (semi / 12) * np.arange(n) / SR
            tone = sum(np.sin(ph * h) / h ** 1.2 for h in range(1, 9))
            parts.append(np.tanh(tone * 1.8) * _env(n, 0.01, 2 if k == 2 else 5))
            parts.append(np.zeros(int(SR * 0.04)))
        x = np.concatenate(parts)
    else:
        raise ValueError(kind)
    return x / (np.abs(x).max() + 1e-9) * 0.89


def write_wav(path: Path, x: np.ndarray):
    d = (np.clip(x, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(d.tobytes())


# ------------------------------------------------------------------ your CC0 sounds
def licensed_files() -> dict[str, list[Path]]:
    """sounds/<kind>/<file> that are listed in sounds/licenses.csv as CC0 or Pixabay. Others are ignored."""
    lic = SOUNDS_DIR / "licenses.csv"
    ok: dict[str, list[Path]] = {}
    if not lic.exists():
        return ok
    with open(lic, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            p = SOUNDS_DIR / (row.get("file") or "").strip()
            l = (row.get("license") or "").strip().lower()
            if l not in ALLOWED_LICENSES:
                continue
            kind = p.parent.name
            if p.is_file() and kind in KINDS and SOUNDS_DIR in p.resolve().parents:
                ok.setdefault(kind, []).append(p)
    if CFG.get("music", {}).get("use_effects", True):     # sound effects you downloaded from the YouTube Audio Library
        from . import music
        for kind, files in music.effects().items():
            ok.setdefault(kind, []).extend(files)
    return ok


def _history() -> dict:
    try:
        return json.loads(HISTORY.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"files": {}, "kinds": []}


def _save_history(h: dict):
    h["kinds"] = h["kinds"][-40:]
    HISTORY.write_text(json.dumps(h, indent=1), encoding="utf-8")


# ------------------------------------------------------------------ pick the moments
def _clean_moments(job: dict, dur: float, start_shift: float) -> list[dict]:
    """Real moments only: the AI's fail / shock / funny marks. Without them: a WASTED / BUSTED screen only."""
    out = []
    for m in (job.get("ai") or {}).get("moments") or []:
        k = str(m.get("kind", "")).lower()
        try:
            t = float(m.get("t")) - start_shift
        except (TypeError, ValueError):
            continue
        try:
            st = int(m.get("strength") or 2)              # judged before strength existed -> "clear"
        except (TypeError, ValueError):
            st = 2
        if k in FIT and 0.4 <= t <= dur - 0.3 and st >= int(cfg().get("min_strength", 2)):
            out.append({"t": round(t, 2), "kind": k, "emoji": str(m.get("emoji") or "")[:8], "why": str(m.get("why", ""))[:80],
                        "strength": st})
    if not out:
        g = (job.get("picture") or {}).get("grey_at")
        if g is not None:
            t = float(g) - (job["edits"].get("start", job["window"]["start"]) - job["window"]["start"]) - 0.4
            if 0.4 <= t <= dur - 0.3:
                out.append({"t": round(t, 2), "kind": "fail", "emoji": "💀", "why": "WASTED / BUSTED screen", "strength": 3})
    out.sort(key=lambda m: (-m["strength"], m["t"]))      # strongest first
    keep = []
    for m in out:                                      # at least 3 s apart
        if all(abs(m["t"] - k["t"]) >= 3 for k in keep):
            keep.append(m)
    cap = max(0, min(3, int(cfg().get("max_per_clip", 2))))
    if len(keep) > 1 and not all(m["strength"] >= 3 for m in keep[:2]):
        cap = min(cap, 1)                              # a 2nd sound only when both moments are huge
    return sorted(keep[:cap], key=lambda m: m["t"])


def decide(job: dict, moments: list[dict], hist: dict) -> tuple[bool, str]:
    """Does this clip get meme sounds / emojis at all? Same answer on every re-render of the clip."""
    ed = job.get("edits") or {}
    if "show_sfx" in ed:
        return bool(ed["show_sfx"]), "set by you"
    memo = hist.setdefault("decided", {})
    if job["id"] in memo:
        return memo[job["id"]], "decided before"
    if not moments:
        ok, why = False, "no strong moment"
    elif max(m["strength"] for m in moments) >= 3:
        ok, why = True, "huge moment"
    else:
        last = [v for _, v in list(memo.items())[-10:]]
        share = sum(last) / len(last) if last else 0
        ok = share < int(cfg().get("share", 40)) / 100
        why = "clear moment" if ok else f"skipped: {round(share * 100)}% of the last clips already had sounds"
    memo[job["id"]] = ok
    if len(memo) > 300:
        for k in list(memo)[:-300]:
            memo.pop(k)
    return ok, why


def plan(job: dict, folder: Path, dur: float, words: list[dict]) -> dict:
    """Returns {"sounds": [(t, wav_path, gain_db)], "stickers": [(t0, t1, png_path, where)]} for this render.
    Every clip gets its own sound variations (seeded by the clip id), sound kinds rotate between clips."""
    c = cfg()
    ed = job.get("edits", {})
    want_sfx = ed.get("show_sfx", c.get("enabled", True))
    want_stk = ed.get("show_stickers", c.get("stickers", True))
    res = {"sounds": [], "stickers": []}
    if not (want_sfx or want_stk):
        return res
    shift = ed.get("start", job["window"]["start"]) - job["window"]["start"]
    moments = _clean_moments(job, dur, shift)
    with _lock:
        hist0 = _history()
        go, why = decide(job, moments, hist0)
        _save_history(hist0)
    job["sfx_decision"] = why
    if not go:
        if moments:
            log.info("Clip %s: no meme sounds / emojis (%s)", job["id"], why)
        return res
    seed = int(hashlib.sha1(job["id"].encode()).hexdigest()[:8], 16)
    rng = random.Random(seed)
    from .cut import looks as _looks                  # keep emoji pop-ups away from the captions
    lk = _looks().get(job.get("look") or CFG["render"].get("look", ""), {})
    cy = float(lk.get("cap_y") or 0.69)
    sticker_y = cy + 0.16 if cy < 0.55 else cy - 0.22
    with _lock:
        hist = _history()
        files = licensed_files() if c.get("use_sounds_folder", True) else {}
        recent = hist["kinds"][-6:]
        d = folder / "sfx"
        if d.exists():
            for f in d.glob("*.wav"):
                f.unlink(missing_ok=True)
        d.mkdir(exist_ok=True)
        for i, m in enumerate(moments):
            if want_sfx:
                # a kind that fits the moment and was not used in the last few clips
                opts = FIT[m["kind"]]
                fresh = [k for k in opts if k not in recent] or opts
                kind = rng.choice(fresh)
                recent.append(kind)
                hist["kinds"].append(kind)
                src = None
                mine = list(files.get(kind, []))
                if mine and (not c.get("use_generated", True) or rng.random() < 0.5):
                    mine.sort(key=lambda p: hist["files"].get(str(p), 0))     # least recently used first
                    src = mine[0]
                    hist["files"][str(src)] = __import__("time").time()
                if src is None and c.get("use_generated", True):
                    src = d / f"{i}-{kind}.wav"
                    write_wav(src, make(kind, seed * 31 + i * 7 + KINDS.index(kind)))
                if src is not None:
                    talking = any(w["s"] - 0.2 <= m["t"] <= w["e"] + 0.2 for w in words)
                    res["sounds"].append({"t": m["t"], "file": str(Path(src).resolve()), "kind": kind, "talking": talking,
                                          "pitch": round(rng.uniform(0.92, 1.08), 3) if Path(src).parent.resolve() != d.resolve() else 1.0,
                                          "why": m["why"]})
            if want_stk:
                # the AI's emoji, unless it was used in the last few videos (or is the over-used 😭): then another that fits
                e = (m["emoji"] or "").strip()
                recent_e = hist.setdefault("emojis", [])[-6:]
                if not e or e in recent_e or e.startswith("😭"):
                    fresh_e = ([x for x in EMOJI_FIT[m["kind"]] if x not in recent_e]
                               or [x for x in EMOJI_FIT[m["kind"]] if x not in recent_e[-3:]] or EMOJI_FIT[m["kind"]])
                    e = rng.choice(fresh_e)
                hist["emojis"].append(e)
                hist["emojis"] = hist["emojis"][-40:]
                png = emoji_png(e)
                if png:
                    res["stickers"].append({"t0": m["t"], "t1": min(dur, m["t"] + 1.6), "png": str(png.resolve()),
                                            "x": rng.uniform(0.3, 0.7), "y": sticker_y + rng.uniform(-0.03, 0.03)})
        _save_history(hist)
    if moments:
        log.info("Clip %s: %d meme sound(s) %s, %d sticker(s)", job["id"], len(res["sounds"]),
                 [f"{s['kind']}@{s['t']}s" for s in res["sounds"]], len(res["stickers"]))
    return res


# ------------------------------------------------------------------ loudness: always under the clip's own sound
def gain_db(raw: str, start: float, dur: float, s: dict) -> float:
    """dB gain for one sound so its loudness stays BELOW the clip's own sound at that moment."""
    from . import listen
    try:
        a = listen.load_audio(raw, max(0.0, start + s["t"] - 1.5), 3.0, 0, 16000).astype(np.float32)
        ref = 20 * np.log10(np.sqrt(np.mean(a ** 2)) + 1e-6)
    except Exception:  # noqa: BLE001
        ref = -20.0
    ref = max(ref, -32.0)                                   # in silence: still quiet, never loud
    sr, x = _read(s["file"])
    win = max(1, int(sr * 0.05))                            # the LOUDEST 50 ms of the sound counts, not its average
    pw = np.convolve(x ** 2, np.ones(win) / win, mode="valid") if len(x) > win else np.array([np.mean(x ** 2)])
    sfx_rms = 10 * np.log10(float(pw.max()) + 1e-12)
    below = float(cfg().get("below_voice_db", 6))
    vol = max(0, min(100, int(cfg().get("volume", 60)))) / 100
    g = ref - sfx_rms - below + (20 * np.log10(vol) if vol > 0 else -60)
    if s.get("talking"):
        g -= 4                                             # someone talks -> even quieter
    return round(min(g, 0.0), 1)


def _read(path):
    if str(path).lower().endswith(".wav"):
        try:
            with wave.open(str(path)) as w:
                n = w.getnframes()
                d = np.frombuffer(w.readframes(n), dtype="<i2").astype(np.float32) / 32768
                ch = w.getnchannels()
                return w.getframerate(), d.reshape(-1, ch).mean(axis=1)
        except wave.Error:
            pass
    from . import listen
    return 16000, listen.load_audio(path, 0, 10, 0, 16000).astype(np.float32)


# ------------------------------------------------------------------ emoji pictures (Noto, Apache 2.0)
EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF☀-➿]")
NOTO = "https://raw.githubusercontent.com/googlefonts/noto-emoji/main/2D/png/512/emoji_u{}.png"


def emoji_png(e: str) -> Path | None:
    cps = "_".join(f"{ord(ch):x}" for ch in e if ord(ch) not in (0xFE0F, 0x200D))
    if not cps:
        return None
    EMOJI_DIR.mkdir(parents=True, exist_ok=True)
    p = EMOJI_DIR / f"emoji_u{cps}.png"
    if p.exists():
        return p
    try:
        with urllib.request.urlopen(NOTO.format(cps), timeout=20) as r:
            data = r.read()
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        p.write_bytes(data)
        lic = EMOJI_DIR / "LICENSE-noto-emoji.txt"
        if not lic.exists():
            lic.write_text("Emoji pictures: Noto Emoji by Google, Apache License 2.0\n"
                           "https://github.com/googlefonts/noto-emoji (LICENSE)\n", encoding="utf-8")
        return p
    except Exception as e2:  # noqa: BLE001
        log.info("Emoji %r not available: %s", e, str(e2)[:80])
        return None
