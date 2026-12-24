"""Commands:
  python -m clipper run              start the watcher + review page (start-clipper.bat does this)
  python -m clipper doctor [--deep]  check every part
  python -m clipper research         one short research check while the app is closed (the Windows task does this)
  python -m clipper obs-inputs       list the sources OBS has
  python -m clipper login-youtube    log in to YouTube (browser)
  python -m clipper offline <file or link>   find clips in an old stream
  python -m clipper test-clip <file> [start] [end]   run one clip through the whole pipeline
"""
from __future__ import annotations

import sys
import threading
import time
import webbrowser


def cmd_run(open_browser=True):
    import socket
    from .core import CFG as _C
    # only ONE clipper at a time: if it is already running, just open its page
    with socket.socket() as so:
        if so.connect_ex(("127.0.0.1", _C["app"]["port"])) == 0:
            print("The clipper is already running - opening its page.")
            if open_browser:
                webbrowser.open(f"http://127.0.0.1:{_C['app']['port']}")
            sys.exit(0)
    import uvicorn
    from . import server
    from .core import CFG, log
    from .engine import Engine
    eng = Engine(live=True)
    server.ENGINE = eng
    eng.start()
    port = CFG["app"]["port"]
    url = f"http://127.0.0.1:{port}"
    log.info("Review page: %s", url)
    if open_browser and CFG["app"].get("open_browser", True):
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    # the speech model is not loaded here: it takes 4 GB of graphics memory and loads by itself at the first clip
    try:
        uvicorn.run(server.app, host="127.0.0.1", port=port, log_level="warning")
    finally:
        eng.shutdown()


def cmd_obs_inputs():
    from .obs import OBS
    o = OBS()
    if not o.connect():
        print("Could not connect:", o.last_error)
        return
    for i in o.inputs():
        print(f"  {i['inputName']!r:40} ({i['inputKind']})")
    o.disconnect()


def cmd_test_clip(path, start=None, end=None):
    """Runs one file through LISTEN -> UNDERSTAND -> CUT without OBS."""
    from . import jobs, listen
    from .engine import Engine
    info = listen.probe(path)
    s = float(start) if start else max(0, info["duration"] / 2 - 26)
    e = float(end) if end else min(info["duration"], s + 52)
    job = jobs.create("offline", s, [{"type": "test", "ts": s, "numbers": {}}], raw=str(path), info=info,
                      state="listening", window={"start": s, "end": e}, status="Test clip")
    eng = Engine(live=False)
    t = time.time()
    eng.process_listen(jobs.load(job["id"]))
    j = jobs.load(job["id"])
    print(f"LISTEN  {j.get('listen_seconds')} s  window {j['window']}  ({len(j.get('words', []))} words)  state={j['state']}")
    if j["state"] == "thinking":
        eng.process_ai(j)
        j = jobs.load(job["id"])
        ai = j.get("ai") or {}
        print(f"GEMINI  state={j['state']}  score={j.get('score')}  title={ai.get('title')!r}  {j.get('status')}")
    if j["state"] == "rendering":
        eng.process_render(j)
        j = jobs.load(job["id"])
        print(f"CUT     {j.get('render_seconds')} s  look={j.get('look')}  -> {jobs.folder(j['id']) / 'clip.mp4'}")
    print(f"TOTAL   {time.time() - t:.1f} s   state={j['state']}  {j.get('status')}")
    return j


def main(argv):
    if not argv or argv[0] == "run":
        cmd_run("--no-browser" not in argv)
    elif argv[0] == "doctor":
        from . import doctor
        doctor.main(deep="--deep" in argv)
    elif argv[0] == "research":
        from . import scout
        from .core import log
        log.info("Research with the app closed: %s", scout.once()[:400])
    elif argv[0] == "obs-inputs":
        cmd_obs_inputs()
    elif argv[0] == "login-youtube":
        from . import post
        print("Opening the browser. Pick your channel and press Allow...")
        print("Logged in as:", post.login())
    elif argv[0] == "offline":
        from . import offline
        from .engine import Engine
        ids = offline.run(" ".join(argv[1:]))
        print(f"{len(ids)} moments queued. Processing...")
        eng = Engine(live=False)
        from . import jobs
        for jid in ids:
            j = jobs.load(jid); eng.process_listen(j)
            j = jobs.load(jid)
            if j["state"] == "thinking":
                eng.process_ai(j)
            j = jobs.load(jid)
            if j["state"] == "rendering":
                eng.process_render(j)
        done = sorted((jobs.load(i) for i in ids), key=lambda j: j.get("score") or 0, reverse=True)
        print("\nBEST 5:")
        for j in done[:5]:
            print(f"  {j.get('score')}  at {int(j['at']//60)}:{int(j['at']%60):02d}  {(j.get('ai') or {}).get('title')}  ({j['state']})")
    elif argv[0] == "test-clip":
        cmd_test_clip(*argv[1:4])
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
