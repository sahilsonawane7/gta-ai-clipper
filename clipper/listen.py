"""LISTEN: every word and when it was said (faster-whisper), and cutting on pauses."""
from __future__ import annotations

import gc
import json
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

from .core import CFG, FFMPEG, FFPROBE, MODELS, log

_model = None
_used = 0.0                             # when the model last worked


class _Lock:
    """One piece of speech at a time; remembers when the model was last used."""

    def __init__(self):
        self.lock = threading.Lock()

    def __enter__(self):
        self.lock.acquire()

    def __exit__(self, *_):
        global _used
        _used = time.time()
        self.lock.release()


_model_lock = _Lock()
NO_WINDOW = 0x08000000  # don't flash console windows


def run(cmd: list[str], timeout=600) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=NO_WINDOW)


def probe(path: str | Path) -> dict:
    r = run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], 60)
    info = json.loads(r.stdout or b"{}")
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
    a = [s for s in info.get("streams", []) if s.get("codec_type") == "audio"]
    dur = float(info.get("format", {}).get("duration") or v.get("duration") or 0)
    return {"duration": dur, "width": int(v.get("width") or 0), "height": int(v.get("height") or 0),
            "audio_tracks": len(a)}


def load_audio(path, start: float, dur: float, track: int = 0, sr: int = 16000) -> np.ndarray:
    r = run([FFMPEG, "-v", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(path),
             "-map", f"0:a:{track}", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"], 300)
    return np.frombuffer(r.stdout, dtype=np.float32).copy()


def voice_track(info: dict) -> int:
    """Track 2 in OBS = only your mic. It makes captions much more accurate."""
    return 1 if info.get("audio_tracks", 0) >= 2 else 0


def model_name() -> tuple[str, str, str]:
    from .core import has_nvidia
    if has_nvidia():
        return "large-v3", "cuda", "float16"
    return "large-v3-turbo", "cpu", "int8"


def get_model():
    global _model
    with _model_lock:
        if _model is None:
            from faster_whisper import WhisperModel
            name, dev, ct = model_name()
            log.info("Loading speech model %s on %s (first time downloads ~3 GB)...", name, dev)
            _model = WhisperModel(name, device=dev, compute_type=ct, download_root=str(MODELS))
            log.info("Speech model ready")
        return _model


def unload(idle: float) -> bool:
    """Nobody used the model for this long: its 4 GB of graphics memory are free again. It loads by itself when needed (about 4 s)."""
    global _model
    if _model is None or not _model_lock.lock.acquire(blocking=False):      # it works right now
        return False
    try:
        if time.time() - _used < idle:
            return False
        _model = None
    finally:
        _model_lock.lock.release()
    gc.collect()
    return True


def lang_code(language: str | None = None) -> str | None:
    """'hi' / 'en' / 'hinglish' (= Hindi speech) / 'auto' -> code for Whisper (None = detect)."""
    l = (language or CFG["streamer"]["whisper_language"] or "").lower()
    return None if l in ("auto", "") else ("hi" if l == "hinglish" else l)


def detect(audio) -> str | None:
    """The language really spoken in this sound ('en', 'hi', ...). Game characters often speak another
    language than the streamer, and speech forced into the wrong language becomes nonsense words."""
    try:
        model = get_model()
        with _model_lock:
            lang, p, every = model.detect_language(audio, vad_filter=True, language_detection_segments=4)
        return lang if p >= 0.6 else None
    except Exception as e:  # noqa: BLE001   (no speech in it)
        log.info("Spoken language not clear: %s", str(e)[:80])
        return None


def speech_parts(audio, sr: int = 16000, join: float = 0.7, longest: float = 24.0) -> list[tuple[float, float]]:
    """(from, to) in seconds where somebody speaks. Short breaks stay inside a part."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    out: list[list[float]] = []
    for x in get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=300, speech_pad_ms=200)):
        a, b = x["start"] / sr, x["end"] / sr
        if out and a - out[-1][1] < join and b - out[-1][0] <= longest:
            out[-1][1] = b
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def exact_words(path, start: float, dur: float, track: int, language: str | None = None, audio=None) -> tuple[list[dict], str | None]:
    """The words that are really said, each at its real time (for captions). -> (words, language).
    Every stretch of speech is transcribed by itself, so a word can't slide into the silence before it."""
    if audio is None:
        audio = load_audio(path, start, dur, track)
    if audio.size == 0:
        return [], None
    model = get_model()
    parts = speech_parts(audio)
    if not parts:
        return [], None
    main = detect(audio)                                  # None = not clear: every part decides for itself
    words, secs = [], {}
    for a, b in parts:
        piece = audio[int(a * 16000):int(b * 16000)]
        lang, got = _hear(model, piece, main, lang_code(language))
        if got:
            secs[lang] = secs.get(lang, 0.0) + b - a
        for w in got:
            e = min(b, a + w.end)
            st = max(a + w.start, e - 1.2, words[-1]["e"] if words else 0.0)
            if e - st >= 0.04:
                words.append({"w": w.word.strip(), "s": round(st, 2), "e": round(e, 2), "p": round(w.probability, 2), "l": lang})
    return words, (max(secs, key=secs.get) if secs else main)


def _hear(model, piece, main: str | None, yours: str | None) -> tuple[str, list]:
    """One stretch of speech in its own language: (language, words). People and game characters mix Hindi and English, so a
    part that clearly sounds like another language is written in that one; unclear parts are tried in each and the surest wins."""
    sure = None
    if len(piece) >= 16000 * 1.5:
        try:
            with _model_lock:
                lg, p, _ = model.detect_language(piece)
            sure = lg if p >= (0.8 if main else 0.7) else None
        except Exception:  # noqa: BLE001
            pass
    if sure and main and sure != main and sure not in {"hi", "en", "mr", "ur", yours}:
        sure = None                                       # a short shout is not suddenly Welsh
    if sure == "ur":
        sure = "hi"                                       # the same spoken language; Hindi letters are what the app can turn into Roman
    tries = [sure] if sure else [main] if main and main != "ur" else list(dict.fromkeys(["en", "hi", *([yours] if yours else [])]))
    best = (-9.0, tries[0], [])
    for lg in tries:
        with _model_lock:
            segs, _ = model.transcribe(piece, language=lg, word_timestamps=True, vad_filter=False, beam_size=5,
                                       condition_on_previous_text=False, no_speech_threshold=0.6)
            segs = list(segs)
        ok, score, n = [], 0.0, 0
        for s in segs:
            ws = [w for w in (s.words or []) if w.word.strip()]
            if not ws or s.avg_logprob < -1.1 or sum(w.probability for w in ws) / len(ws) < 0.4:
                continue                                  # shots, engines and music are not words
            ok += ws
            score, n = score + s.avg_logprob * len(ws), n + len(ws)
        if n and score / n > best[0]:
            best = (score / n, lg, ok)
    return best[1], best[2]


def transcribe(path, start: float, dur: float, track: int, language: str | None = None, audio=None,
               beam: int = 5) -> list[dict]:
    """Returns words with times relative to `start`. language: None = the one in Settings."""
    if audio is None:
        audio = load_audio(path, start, dur, track)
    if audio.size == 0:
        return []
    model = get_model()
    with _model_lock:
        segs, _ = model.transcribe(audio, language=lang_code(language), word_timestamps=True,
                                   vad_filter=True, vad_parameters={"min_silence_duration_ms": 300},
                                   beam_size=beam, condition_on_previous_text=False)
        words = []
        for s in segs:
            for w in (s.words or []):
                txt = w.word.strip()
                if txt:
                    words.append({"w": txt, "s": round(w.start, 2), "e": round(w.end, 2), "p": round(w.probability, 2)})
    return words


def snap_to_pauses(words: list[dict], start: float, end: float, total: float) -> tuple[float, float]:
    """Move start and end to the nearest pause of >= 0.25 s. Never cut in the middle of a word.
    words are absolute times in the file."""
    gap = CFG["moment"]["min_pause_seconds"]
    if not words:
        return start, end
    # pauses: (from, to) where nobody speaks
    pauses = [(0.0, words[0]["s"])]
    for a, b in zip(words, words[1:]):
        if b["s"] - a["e"] >= gap:
            pauses.append((a["e"], b["s"]))
    pauses.append((words[-1]["e"], total))
    pauses = [p for p in pauses if p[1] - p[0] >= gap or p[0] == 0.0 or p[1] == total]

    def best(t, prefer_end_side):
        best_t, best_d = t, 1e9
        for a, b in pauses:
            if a <= t <= b:  # already silent here
                cand = t
            else:
                # inside the pause, close to speech: for the start, just before the next word;
                # for the end, just after the last word
                cand = max(a, b - 0.15) if not prefer_end_side else min(b, a + 0.25)
            d = abs(cand - t)
            if d < best_d:
                best_t, best_d = cand, d
        return best_t

    ns = max(0.0, best(start, False))
    ne = min(total, best(end, True))
    if ne - ns < 8:  # never shrink to nothing
        return start, end
    return round(ns, 2), round(ne, 2)


def words_in(words: list[dict], start: float, end: float) -> list[dict]:
    return [dict(w, s=round(w["s"] - start, 2), e=round(w["e"] - start, 2)) for w in words
            if w["s"] >= start - 0.05 and w["e"] <= end + 0.05]
