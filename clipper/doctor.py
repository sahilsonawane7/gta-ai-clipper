"""doctor: checks every part and says in plain words what to fix."""
from __future__ import annotations

import os
import shutil
import sys

from .core import CFG, FFMPEG, MODELS, RAW, ROOT, find_ffmpeg, secret

OK, FIX, NOTE = "  OK  ", " FIX  ", " NOTE "
results: list[tuple[str, str, str]] = []


def say(kind, part, text):
    results.append((kind, part, text))
    print(f"[{kind}] {part:<14} {text}", flush=True)


def check_pc(deep=False):
    v = sys.version_info
    say(OK if v >= (3, 10) else FIX, "Python", f"{v.major}.{v.minor}.{v.micro}" + ("" if sys.prefix != sys.base_prefix else "  (not inside .venv!)"))
    p = str(ROOT)
    if "onedrive" in p.lower():
        say(FIX, "Folder", f"{p} is inside OneDrive - move it to a short local folder like C:\\gta6clipper2.0")
    elif len(p) > 60:
        say(FIX, "Folder", f"Path is long ({len(p)} letters). Long paths break the speech model.")
    else:
        say(OK, "Folder", p)
    ff = find_ffmpeg()
    if not ff:
        say(FIX, "ffmpeg", "Not found. Run: winget install Gyan.FFmpeg")
    else:
        from .listen import run
        flt = run([FFMPEG, "-hide_banner", "-filters"]).stdout.decode(errors="ignore")
        enc = run([FFMPEG, "-hide_banner", "-encoders"]).stdout.decode(errors="ignore")
        libass = " ass " in flt
        nv = "h264_nvenc" in enc
        say(OK if libass else FIX, "ffmpeg", ("captions (libass) OK" if libass else "this ffmpeg has no libass - install Gyan.FFmpeg full build")
            + (", NVIDIA encoder OK" if nv else ", no NVIDIA encoder (CPU will be used)"))
    try:
        import torch
        if torch.cuda.is_available():
            say(OK, "GPU", f"{torch.cuda.get_device_name(0)} (CUDA {torch.version.cuda})")
        else:
            say(NOTE, "GPU", "No NVIDIA GPU visible - speech model will run on CPU (slower)")
    except Exception as e:  # noqa: BLE001
        say(FIX, "GPU", f"torch problem: {e}")
    from .listen import model_name
    name = model_name()[0]
    have = any(MODELS.glob(f"models--Systran--faster-whisper-{name}/snapshots/*/model.bin")) or \
        any(MODELS.glob(f"models--*{name}*/snapshots/*/model.bin"))
    if not have:
        say(FIX, "Speech model", f"{name} not downloaded yet. Run: doctor --deep (downloads ~3 GB once)")
    elif deep:
        try:
            import time
            import numpy as np
            from .listen import get_model
            t = time.time()
            m = get_model()
            list(m.transcribe(np.zeros(16000, dtype=np.float32), language="hi")[0])
            say(OK, "Speech model", f"{name} loads and runs ({time.time() - t:.1f} s)")
        except Exception as e:  # noqa: BLE001
            say(FIX, "Speech model", f"{name} fails to run: {e}")
    else:
        say(OK, "Speech model", f"{name} downloaded")
    free = shutil.disk_usage(RAW).free / 1e9
    say(OK if free > 30 else FIX, "Disk", f"{free:.0f} GB free" + ("" if free > 30 else " - free up space (raw clips need room)"))


def check_obs():
    if not secret("OBS_PASSWORD"):
        say(FIX, "OBS", "No OBS password yet. Put it after OBS_PASSWORD= in the .env file (Phase 1)")
        return None
    from .obs import OBS
    o = OBS()
    if not o.connect():
        say(FIX, "OBS", o.last_error + "  (Is OBS open? Tools > WebSocket Server Settings > Enable, port 4455)")
        return None
    say(OK, "OBS", f"connected to {CFG['obs']['host']}:{CFG['obs']['port']}")
    try:
        names = {i["inputName"]: i["inputKind"] for i in o.inputs()}
        for key, label in (("mic_input", "Mic"), ("game_input", "Game audio")):
            n = CFG["obs"][key]
            if not n:
                say(FIX, label, f"not chosen yet. Sources in OBS: {', '.join(names)}")
            elif n in names:
                say(OK, label, f"'{n}' found")
            else:
                say(FIX, label, f"'{n}' is not in OBS any more. Sources now: {', '.join(names)}")
        fc = CFG["obs"]["facecam_source"]
        if fc:
            r = o.facecam_rect()
            say(OK if r else NOTE, "Facecam", f"'{fc}' at {[round(r[k]) for k in ('x','y','w','h')]}" if r else f"'{fc}' not visible in the scene on air")
        else:
            say(NOTE, "Facecam", "none set - gameplay-only layout (fine)")
        try:
            active = o.replay_active()
            say(OK if active else FIX, "Replay Buffer", "ON" if active else "OFF - press 'Start Replay Buffer' in OBS (or enable it in Settings > Output > Replay Buffer)")
        except Exception as e:  # noqa: BLE001
            say(FIX, "Replay Buffer", f"not enabled in OBS Settings > Output (Advanced) > Replay Buffer ({e})")
        d = o.record_dir()
        ok = os.path.isdir(d) and os.access(d, os.R_OK | os.W_OK)
        say(OK if ok else FIX, "Replay folder", d + ("" if ok else "  - cannot read/delete files here"))
    finally:
        o.disconnect()
    return True


def check_youtube_capture():
    say(NOTE, "Capture", "mode = youtube (PS5 streams to YouTube, this PC records the live stream). "
        "With a capture card later: set [capture] mode = \"obs\" in config.toml")
    try:
        import yt_dlp
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True, "playlistend": 1}) as y:
            info = y.extract_info(CFG["streamer"]["channel_url"], download=False)
        say(OK, "Channel", f"found: {info.get('channel') or info.get('title')}")
    except Exception as e:  # noqa: BLE001
        say(FIX, "Channel", f"cannot open {CFG['streamer']['channel_url']}: {str(e)[:150]}")
    from .watch import ChatWatcher
    vid, _ = ChatWatcher(lambda *a: None).find_live()
    say(OK if vid else NOTE, "Live now", f"yes - https://youtu.be/{vid}" if vid else "not live right now (fine - it starts recording when you go live)")
    say(NOTE, "Clip key", f"{CFG['youtube_capture']['pc_hotkey']} on this PC's keyboard")
    try:
        from . import music
        music.ensure_folders()
        c = music.counts()
        if c["songs"] or c["effects"]:
            moods = ", ".join(f"{k} {v}" for k, v in c["by_mood"].items())
            say(OK, "Music", f"{c['songs']} songs ({moods}), {c['effects']} effects from the YouTube Audio Library")
        else:
            say(NOTE, "Music", "no Audio Library songs yet - put them in sounds/youtube-library/music/<mood> (see HOW-TO.txt there)")
    except Exception as e:  # noqa: BLE001
        say(NOTE, "Music", f"could not check: {e}")


def check_ai():
    from .core import CFG as _C
    if _C.get("ai_providers", {}).get("gemini_enabled", True) is False:
        say(NOTE, "Gemini", "turned OFF in Settings -> AI Providers - new clips wait until it is on again")
        return
    if not secret("GEMINI_API_KEY"):
        say(FIX, "Gemini", "No key yet. Paste it after GEMINI_API_KEY= in the .env file (Phase 5)")
        return
    try:
        from .understand import pick_models
        m = pick_models(force=True)
        if not m:
            say(FIX, "Gemini", "Key works but no Flash model with audio is available to it")
        else:
            say(OK, "Gemini", f"using {m[0]}" + (f" (back-ups: {', '.join(m[1:])})" if len(m) > 1 else ""))
            say(NOTE, "Gemini tier", "If your key is FREE tier, its daily limit can run out mid-stream. "
                "Check aistudio.google.com/apikey -> 'Plan'. Turning on billing fixes it.")
    except Exception as e:  # noqa: BLE001
        say(FIX, "Gemini", f"key does not work: {str(e)[:200]}")


def check_chatgpt():
    """Optional: Sign in with ChatGPT (plan usage). Not connected is fine - Gemini does everything then."""
    try:
        from . import chatgpt as G
        t = "DrekQuel AI Clipper/ChatGPT/doctor-test"
        G._cred_write(t, b"ok")
        good = G._cred_read(t) == b"ok"
        G._cred_delete(t)
        if not good:
            say(FIX, "Credential Manager", "Windows Credential Manager did not keep a test value - ChatGPT sign-in can't be saved")
            return
        s = G.status()
        if not s["connected"]:
            say(NOTE, "ChatGPT", "not connected (optional) - Settings -> AI Providers -> Continue with ChatGPT. Gemini is used.")
        elif s["plan_usage"]:
            say(OK, "ChatGPT", f"{s['text']} - plan usage authorised (tokens in Windows Credential Manager)")
        else:
            say(NOTE, "ChatGPT", f"{s['text']} - plan usage not authorised, Gemini is used")
    except Exception as e:  # noqa: BLE001
        say(NOTE, "ChatGPT", f"could not check: {type(e).__name__}")


def check_youtube():
    from . import post
    st, txt = post.check()
    say(OK if st == "green" else FIX if st == "red" else NOTE, "YouTube", txt)


def main(deep=False):
    results.clear()
    print("\n=== GTA 6 AI Clipper - doctor ===\n")
    check_pc(deep)
    if CFG["capture"]["mode"] == "youtube":
        check_youtube_capture()
    else:
        check_obs()
    check_ai()
    check_chatgpt()
    check_youtube()
    fixes = [r for r in results if r[0] == FIX]
    print()
    print("ALL GOOD - DONE" if not fixes else f"{len(fixes)} thing(s) to fix (see FIX lines above)")
    return results
