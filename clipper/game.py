"""Which game am I playing? Decided ONCE at the start of a stream, then locked.

1. the YouTube live stream title  2. the OBS scene name  3. three frames to the AI (with a confidence).
A low-confidence picture guess is shown in yellow on the review page and waits for you to confirm;
until then the last game you confirmed is used. Every clip copies the locked game when it is made,
so the game is never guessed per clip. The exact names + hashtags come from [games.*] in config.toml.
"""
from __future__ import annotations

import json
import re
import threading
import time

from .core import CFG, DATA, STATE, log

GAME_FILE = DATA / "game.json"
_lock = threading.Lock()


# ------------------------------------------------------------------ the game list
def games() -> dict:
    return CFG.get("games") or {}


def info(key: str | None) -> dict:
    g = games().get(key or "")
    if not g:
        key = CFG["game_detect"]["default"]
        g = games().get(key) or {"name": key, "hashtags": []}
    return {"key": key, "name": g["name"], "hashtags": list(g.get("hashtags", []))}


def _norm(t: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip() + " "


def _aliases():
    out = []
    for key, g in games().items():
        for a in set(g.get("aliases", [])) | {g["name"]}:
            n = _norm(a)
            out.append((n, n.replace(" ", ""), key))
    out.sort(key=lambda x: -len(x[1]))          # longest first: "gta vi" is tried before "gta v"
    return out


def match_text(text: str) -> tuple[str | None, str]:
    """Finds a known game in a title / scene / file name. Returns (key, the words that matched)."""
    if not text:
        return None, ""
    n = _norm(text)
    tags = [t.lower() for t in re.findall(r"#(\w+)", text)]        # #GTA6Hindi, #GTAVIRP ...
    for spaced, compact, key in _aliases():
        if spaced in n:
            return key, spaced.strip()
        if len(compact) >= 4 and any(t.startswith(compact) for t in tags):
            return key, "#" + compact
    return None, ""


# ------------------------------------------------------------------ saved state
def _load() -> dict:
    try:
        return json.loads(GAME_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        d = CFG["game_detect"]["default"]
        return {"key": d, "confirmed_key": d, "source": "default", "confidence": 1.0, "needs_confirm": False,
                "detail": "the default in config.toml", "history": []}


def _save(s: dict):
    GAME_FILE.write_text(json.dumps(s, indent=1, ensure_ascii=False), encoding="utf-8")


def state() -> dict:
    with _lock:
        s = _load()
    use = s["confirmed_key"] if s.get("needs_confirm") else s["key"]
    s["using"] = info(use)
    s["suggested"] = info(s["key"]) if s.get("needs_confirm") else None
    s["options"] = [{"key": k, "name": g["name"]} for k, g in games().items()]
    return s


def current() -> dict:
    """The game every NEW clip is locked to right now."""
    st = state()
    g = st["using"]
    g["source"] = st.get("source")
    return g


def _remember(s: dict, text: str):
    s.setdefault("history", []).append({"t": time.strftime("%Y-%m-%d %H:%M"), "what": text})
    s["history"] = s["history"][-30:]


def set_detected(key: str | None, source: str, confidence: float, detail: str, stream_id: str | None = None,
                 title: str | None = None, scene: str | None = None) -> dict:
    """Locks the game for this stream. A weak picture guess waits for you to confirm."""
    with _lock:
        s = _load()
        before = s["confirmed_key"]
        s.update({"stream_id": stream_id, "title": title, "scene": scene, "source": source,
                  "confidence": round(float(confidence), 2), "detail": detail, "at": time.time()})
        low = key is None or (source == "picture" and confidence < CFG["game_detect"]["min_confidence"])
        if low:
            s["key"] = key or before
            s["needs_confirm"] = True
            msg = (f"Game: not sure ({detail}, {confidence:.0%}) - please confirm on the review page. "
                   f"Using {info(before)['name']} until then")
            STATE.event("Game not sure - confirm it at the top of the page")
        else:
            s["key"] = s["confirmed_key"] = key
            s["needs_confirm"] = False
            msg = f"Game: {info(key)['name']} (from the {source}: {detail})"
            if key != before:
                msg += f" - changed from {info(before)['name']}"
            STATE.event(f"Game: {info(key)['name']} (from {source})")
        _remember(s, msg)
        _save(s)
    log.info(msg)
    return s


def confirm(key: str) -> dict:
    """You picked / confirmed the game on the review page."""
    if key not in games():
        raise ValueError("Unknown game")
    with _lock:
        s = _load()
        before = s["confirmed_key"]
        s.update({"key": key, "confirmed_key": key, "needs_confirm": False, "source": "you",
                  "confidence": 1.0, "detail": "you picked it on the review page", "at": time.time()})
        _remember(s, f"You set the game to {info(key)['name']} (was {info(before)['name']})")
        _save(s)
    log.info("Game set by you: %s (was %s)", info(key)["name"], info(before)["name"])
    # clips of this stream that are not finished yet use the new game
    from . import jobs
    g = dict(info(key), source="you")
    n = 0
    for j in jobs.all_jobs():
        if (j.get("source") == "live" and j["state"] not in ("ready", "failed")    # live clips only, never old recordings
                and (j.get("game") or {}).get("key") != key):
            jobs.update(j["id"], game=g)
            n += 1
    if n:
        log.info("Game changed on %d unfinished clip(s)", n)
    return state()


# ------------------------------------------------------------------ the picture (AI)
def ask_picture(frames: list[bytes]) -> tuple[str | None, float, str]:
    """3 frames -> (key or None, confidence 0-1, what the AI said)."""
    from google.genai import types
    from . import understand
    names = [g["name"] for g in games().values()]
    prompt = (f"These {len(frames)} frames are from one live gameplay stream. Which video game is it?\n"
              f"Known games: {', '.join(names)}.\n"
              "Answer with the EXACT name from the list if it is one of them, otherwise the game's real name.\n"
              "Be careful with versions (e.g. GTA 5 vs GTA 6: GTA 6 is set in Leonida/Vice City with the new HUD; "
              "GTA 5 is Los Santos). confidence = 0..1, how sure you are. Use below 0.6 if you are unsure.")
    schema = {"type": "object", "properties": {"game": {"type": "string"}, "confidence": {"type": "number"},
                                               "why": {"type": "string"}}, "required": ["game", "confidence"]}
    parts = [types.Part.from_bytes(data=f, mime_type="image/jpeg") for f in frames] + [types.Part.from_text(text=prompt)]
    cfg = types.GenerateContentConfig(response_mime_type="application/json", response_schema=schema, temperature=0.1)
    last = None
    for model in understand.pick_models():
        try:
            r = understand.client().models.generate_content(
                model=model, contents=[types.Content(role="user", parts=parts)], config=cfg)
            d = json.loads(r.text)
            name, conf = str(d.get("game", "")), float(d.get("confidence", 0))
            key, _ = match_text(name)
            log.info("Game from the picture (%s): %r %.0f%% - %s", model, name, conf * 100, d.get("why", "")[:120])
            return key, conf, name
        except Exception as e:  # noqa: BLE001  (busy / limit / timeout -> next model)
            last = e
            continue
    raise RuntimeError(f"AI could not look at the picture: {str(last)[:150]}")


# ------------------------------------------------------------------ detect
def detect(title: str | None = None, scene: str | None = None, frames_fn=None, stream_id: str | None = None,
           title_word: str = "title") -> dict:
    """Runs title -> OBS -> picture (order from config) and locks the result."""
    for step in CFG["game_detect"]["order"]:
        if step == "title" and title:
            key, hit = match_text(title)
            if key:
                return set_detected(key, title_word, 1.0, f'"{hit}" in "{title[:70]}"', stream_id, title, scene)
        elif step == "obs" and scene:
            key, hit = match_text(scene)
            if key:
                return set_detected(key, "OBS", 1.0, f'OBS scene "{scene}"', stream_id, title, scene)
        elif step == "picture" and frames_fn:
            try:
                frames = frames_fn()
            except Exception as e:  # noqa: BLE001
                log.info("Game: no frames yet (%s)", e)
                frames = []
            if len(frames) >= 1:
                try:
                    key, conf, said = ask_picture(frames)
                    return set_detected(key, "picture", conf, f'AI says "{said}"', stream_id, title, scene)
                except Exception as e:  # noqa: BLE001
                    log.warning("Game from the picture failed: %s", e)
    return set_detected(None, "nothing", 0.0, "no game name in the title or scene, picture not ready",
                        stream_id, title, scene)


def detect_file(name: str, frames_fn) -> dict:
    """Old recordings: file name / video title first, then the picture. Returns the game for these clips
    (does NOT change the live stream's locked game)."""
    key, hit = match_text(name)
    if key:
        log.info("Old recording %r: game %s (from the name: %r)", name, info(key)["name"], hit)
        return dict(info(key), source="name", confidence=1.0)
    try:
        key, conf, said = ask_picture(frames_fn())
    except Exception as e:  # noqa: BLE001
        log.warning("Old recording %r: picture check failed (%s) - using %s", name, e, current()["name"])
        return dict(current(), source="last confirmed", confidence=0.0)
    if key and conf >= CFG["game_detect"]["min_confidence"]:
        log.info("Old recording %r: game %s (from the picture, %.0f%%)", name, info(key)["name"], conf * 100)
        return dict(info(key), source="picture", confidence=conf)
    log.info("Old recording %r: picture not sure (%r %.0f%%) - using %s", name, said, conf * 100, current()["name"])
    return dict(current(), source="last confirmed", confidence=conf, guess=said)


# ------------------------------------------------------------------ live watcher
def stream_title(video_id: str) -> str | None:
    import yt_dlp
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True,
                               "ignore_no_formats_error": True}) as y:
            return (y.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False, process=False)
                    or {}).get("title")
    except Exception as e:  # noqa: BLE001
        log.debug("stream title: %s", e)
        return None


def watch(stop: threading.Event, get_video, get_scene, get_frames):
    """Once per stream: detect and lock. Later only a NEW title or OBS scene that names another game changes it."""
    every = CFG["game_detect"]["recheck_minutes"] * 60
    seen_title, seen_scene = None, None
    while not stop.is_set():
        try:
            vid = get_video()
            scene = get_scene()
            if vid or scene:
                s = _load()
                title = stream_title(vid) if vid else None
                new_stream = vid and vid != s.get("stream_id")
                if new_stream or (s.get("source") == "nothing" and not s.get("needs_confirm")):
                    log.info("Stream %s started - finding the game (title %r, scene %r)", vid, title, scene)
                    detect(title, scene, get_frames, vid)
                    seen_title, seen_scene = title, scene
                elif s.get("needs_confirm") and s.get("source") == "nothing":
                    detect(title, scene, get_frames, vid)                  # picture was not ready - try again
                else:
                    for txt, seen, src in ((title, seen_title, "title"), (scene, seen_scene, "obs")):
                        if txt and seen is not None and txt != seen:
                            key, hit = match_text(txt)
                            locked = s["confirmed_key"]
                            if key and key != locked:
                                log.info("Game change? new %s %r", src, txt)
                                detect(title if src == "title" else None, scene if src == "obs" else None,
                                       None, vid)
                    seen_title, seen_scene = title or seen_title, scene or seen_scene
        except Exception as e:  # noqa: BLE001
            log.warning("Game watcher: %s", e)
        stop.wait(every)
