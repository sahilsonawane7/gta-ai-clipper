"""The editor sitting next to you: WATCH -> REMEMBER -> LISTEN -> UNDERSTAND -> CUT -> POST."""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
import traceback
from pathlib import Path

from . import gamemode, jobs, listen, understand, vision, cut, post, moments
from .core import CFG, FFMPEG, RAW, STATE, log, stay_awake
from .obs import OBS, wait_file_ready
from .watch import ChatWatcher, Moments, ShoutDetector



def moments_time(j: dict) -> float:
    """When the moment happened, in its source's own time (stream time / video time)."""
    if j.get("section") and j.get("at") is not None:      # a link: only parts were fetched, moment_ts counts inside the part
        return float(j["at"])
    if j.get("moment_ts") is not None:
        return float(j["moment_ts"])
    if j.get("at") is not None:
        return float(j["at"])
    w = j.get("window") or {}
    return float(w.get("start", 0))


def same_source(a: dict, b: dict) -> bool:
    if a.get("source") == "live" and b.get("source") == "live":
        return (a.get("stream_url") or "") == (b.get("stream_url") or "")
    ra, rb = a.get("source_ref") or a.get("source_name"), b.get("source_ref") or b.get("source_name")
    return bool(ra) and ra == rb and a.get("source") != "live" and b.get("source") != "live"

class Engine:
    def __init__(self, live=True):
        self.live = live
        self.stop = threading.Event()
        self.obs = OBS()
        self.moments = Moments(self._new_moment, self._merge)
        self.has_mic = CFG["streamer"]["has_mic"]
        self._cfg_has_mic = self.has_mic                 # "I use a mic" for YouTube mode (mic mixed into the stream)
        self.sources = {"facecam": None, "mic": None, "how": "not checked yet"}
        if self.has_mic:
            self.shout = ShoutDetector(self._fire)
        else:   # gameplay-only stream: big game moments instead of shouts
            self.shout = ShoutDetector(self._fire, "game_trigger", "game_loud")
        self.chat = ChatWatcher(self._fire)
        self.obs.on_mic_level = self.shout.feed if self.has_mic else None
        self.obs.on_game_level = self.shout.feed_game if self.has_mic else self.shout.feed
        self.obs.on_hotkey_save = self._hotkey
        self.mark_start_ts = None
        self.wake = threading.Event()
        self.mode = CFG["capture"]["mode"]
        self.cap = None
        if self.mode == "youtube":
            from .livecap import YouTubeCapture
            self.cap = YouTubeCapture(self.chat.find_live, lambda: self.chat.video_id)
            self.cap.on_audio = self.shout.feed if (self.has_mic or CFG["game_trigger"]["enabled"]) else None
            self.cap.on_wasted = lambda T, n: self.moments.fire("game_wasted", T, n)
            STATE.lamp("mic", "grey", "Voice: from the stream sound (mixed with game)" if self.has_mic
                       else "No mic - watching for big game moments")
            STATE.lamp("obs", "grey", "Capture: YouTube live stream")

    # ---------------------------------------------------------------- facecam / mic (auto + override)
    def _set_mic(self, on: bool):
        if on == self.has_mic:
            return
        self.has_mic = on
        CFG["streamer"]["has_mic"] = on                   # this run only (config.toml is not changed)
        self.shout = ShoutDetector(self._fire) if on else ShoutDetector(self._fire, "game_trigger", "game_loud")
        self.obs.on_mic_level = self.shout.feed if on else None
        self.obs.on_game_level = self.shout.feed_game if on else self.shout.feed
        if self.cap:
            self.cap.on_audio = self.shout.feed if (on or CFG["game_trigger"]["enabled"]) else None
        log.info("Mic %s: %s", "ON" if on else "OFF", "shout trigger + voice captions" if on else "big game moments + chat + hotkey")

    def apply_sources(self, why=""):
        """Facecam and mic for this stream: found in OBS (auto) or forced in Settings. Shown on the lamps."""
        c = CFG["capture"]
        fm, mm = c.get("facecam_mode", "auto"), c.get("mic_mode", "auto")
        det, how = {"facecam": None, "mic": None}, "YouTube mode (no OBS)"
        if self.mode == "obs":
            if self.obs.connected:
                try:
                    det, how = self.obs.detect_sources(), "found in OBS"
                except Exception as e:  # noqa: BLE001
                    how = f"OBS check failed: {str(e)[:60]}"
            else:
                how = "OBS not connected"
        if fm == "off":
            cam, cam_src = "", "off in Settings"
        elif fm == "on":
            cam = det["facecam"] or CFG["obs"]["facecam_source"] or ""
            cam_src = "on in Settings" + ("" if cam else " - but no camera source found in OBS")
        else:
            cam, cam_src = det["facecam"] or "", "auto, " + how
        if mm == "off":
            mic_on, mic_src = False, "off in Settings"
        elif mm == "on":
            mic_on, mic_src = True, "on in Settings"
        elif self.mode == "obs":
            mic_on, mic_src = bool(det["mic"]), "auto, " + how
        else:
            mic_on, mic_src = self._cfg_has_mic, "auto, YouTube mode"
        self.obs.facecam_name = cam
        self.obs.mic_name = det["mic"] or CFG["obs"]["mic_input"] or None
        self._set_mic(mic_on)
        self.sources = {"facecam": cam or None, "mic": (det["mic"] or "stream sound") if mic_on else None,
                        "facecam_how": cam_src, "mic_how": mic_src, "checked": time.time(), "why": why}
        STATE.lamp_notes["obs"] = f" · facecam: {cam} ({cam_src})" if cam else f" · no facecam ({cam_src})"
        cur = STATE.lamps.get("obs") or ("grey", "Capture: YouTube live stream")
        STATE.lamp("obs", *cur)                         # re-draw with the note
        if mic_on:
            self.obs.mic_lamp = ("green", f"Mic: {self.sources['mic']} ({mic_src}) - shout trigger + voice captions")
        else:
            self.obs.mic_lamp = ("grey", f"No mic ({mic_src}) - big game moments + chat + hotkey")
        STATE.lamp("mic", *self.obs.mic_lamp)
        log.info("Sources%s: facecam=%s (%s), mic=%s (%s)", f" [{why}]" if why else "", cam or "none", cam_src,
                 self.sources["mic"] or "none", mic_src)

    def _sources_watch(self):
        """Check at start, when OBS (re)connects, when a stream starts, and when the Settings change."""
        last_key, was_live = None, False
        while not self.stop.is_set():
            c = CFG["capture"]
            live = self.obs.streaming() if (self.mode == "obs" and self.obs.connected) else False
            key = (c.get("facecam_mode", "auto"), c.get("mic_mode", "auto"), self.obs.connected)
            if last_key is None:
                why = "app start"
            elif live and not was_live:
                why = "stream started"
            elif key[:2] != last_key[:2]:
                why = "settings changed"
            elif key[2] != last_key[2]:
                why = "OBS connected" if key[2] else "OBS disconnected"
            else:
                why = ""
            if why:
                self.apply_sources(why)
            last_key, was_live = key, live
            self.stop.wait(10)

    # ---------------------------------------------------------------- time
    def now_T(self) -> float:
        """'Now' on the clip timeline (stream time in youtube mode, wall clock in obs mode)."""
        if self.cap and self.cap.latest:
            return self.cap.latest
        return time.time()

    def wall_to_T(self, wall: float, you_pressed=False) -> float:
        """Chat/buttons happen in wall-clock time. In youtube mode the stream reaches this PC late:
        something YOU do shows up `latency_seconds` later; chat already watches the late stream."""
        if not self.cap:
            return wall
        lat = CFG["youtube_capture"]["latency_seconds"] if you_pressed else 0
        return self.cap.to_stream(wall + lat)

    # ================================================================ which game (decided once per stream)
    def _game_video(self):
        return self.chat.video_id or (self.cap and getattr(self.cap, "video_id", None)) or None

    def _game_scene(self):
        if self.mode != "obs" or not self.obs.connected:
            return None
        try:
            sc = self.obs.call("get_current_program_scene")
            return getattr(sc, "current_program_scene_name", None) or getattr(sc, "scene_name", None)
        except Exception:  # noqa: BLE001
            return None

    def _game_frames(self) -> list[bytes]:
        """3 frames from the stream right now."""
        if self.cap:
            segs = self.cap.segments()[-7:-1]            # skip the piece still being written
            if len(segs) < 3:
                return []
            pick = [segs[0], segs[len(segs) // 2], segs[-1]]
            out = []
            for p, a, b in pick:
                out += vision.jpeg_frames(p, 0, max(0.5, b - a), n=1)
            return out
        if self.obs.connected:
            import base64
            scene = self._game_scene()
            out = []
            for _ in range(3):
                r = self.obs.call("get_source_screenshot", scene, "jpg", 640, -1, 75)
                out.append(base64.b64decode(r.image_data.split(",", 1)[1]))
                self.stop.wait(4)
            return out
        return []

    # ================================================================ start
    def start(self):
        stay_awake(True)
        from . import copywriter
        threads = [("ai", self._ai_worker), ("listen", self._listen_worker), ("render", self._render_worker),
                   ("copy", lambda: copywriter.worker(self.stop)),
                   ("cleanup", lambda: __import__("clipper.deletion", fromlist=["worker"]).worker(self.stop)),
                   ("upload", self._upload_worker), ("house", self._housekeeping),
                   ("analytics", self._analytics), ("trends", self._trends)]
        if self.live:
            threads += [("saver", self._saver), ("chat", self.chat.run), ("after-stream", self._after_stream),
                        ("game", lambda: __import__("clipper.game", fromlist=["x"]).watch(
                            self.stop, self._game_video, self._game_scene, self._game_frames))]
            if self.mode == "youtube":
                from .livecap import pc_hotkey
                threads += [("recorder", self.cap.run),
                            ("hotkey", lambda: pc_hotkey(CFG["youtube_capture"]["pc_hotkey"], self._pc_hotkey, self.stop))]
            else:
                threads += [("obs", self.obs.watchdog)]
        if self.live:
            threads += [("sources", self._sources_watch), ("game-mode", lambda: gamemode.worker(self.stop))]
        if self.live and self.cap:                      # YouTube mode: also listen to WHAT is said, live
            from . import highlights
            self.talk = highlights.LiveTalk(self.cap, self._fire, self.stop)
            threads += [("talk", self.talk.run)]
        for name, fn in threads:
            threading.Thread(target=self._guard(fn, name), daemon=True, name=name).start()
        # clips that were half-done when the PC/app stopped
        from . import countdown
        countdown.recover()
        for j in jobs.all_jobs():
            if j.get("upload_state") == "uploading" and not j.get("youtube_id"):   # app stopped mid-upload
                back = "queued_auto" if j.get("upload_reason", "auto") == "auto" else "queued"   # keep the original reason
                jobs.update(j["id"], upload_state=back, upload_msg="Upload was interrupted - trying again")
                log.info("Upload of %s was interrupted - queued again (%s)", j["id"], j.get("upload_reason", "auto"))
            if j["state"] == "saving" and time.time() - j.get("created", 0) > 120:
                jobs.update(j["id"], state="failed", status="App was closed before the replay was saved")
        STATE.set_doing("Watching. Waiting for a moment...")

    def _guard(self, fn, name):
        def run():
            while not self.stop.is_set():
                try:
                    fn()
                    return
                except Exception as e:  # noqa: BLE001
                    log.error("%s part crashed: %s\n%s", name, e, traceback.format_exc())
                    time.sleep(5)
        return run

    def shutdown(self):
        self.stop.set()
        self.chat.stop.set()
        if self.cap:
            self.cap.shutdown()
        self.obs.disconnect()
        stay_awake(False)

    # ================================================================ WATCH
    def _fire(self, kind, moment_ts, numbers):
        if self.cap:
            if kind.startswith("chat"):
                moment_ts = self.wall_to_T(moment_ts)        # chat times are wall clock
            elif kind == "shout" and CFG["youtube_capture"]["voice_check"]:
                # stream sound = voice + game mixed: only a real voice counts, never a bang alone
                threading.Thread(target=self._check_voice, args=(moment_ts, numbers), daemon=True).start()
                return
        self.moments.fire(kind, moment_ts, numbers)

    def _check_voice(self, T, numbers):
        r = self.cap.voice_ratio(T - 1.5, T + 0.5)
        numbers["voice_share"] = None if r is None else round(r, 2)
        if r is not None and r < CFG["youtube_capture"]["min_voice_share"]:
            from .core import log_trigger
            log_trigger("shout_ignored_no_voice", **numbers)
            return
        self.moments.fire("shout", T, numbers)

    def _pc_hotkey(self):
        """F9 on this PC (youtube mode): clip the last 50 s, no questions."""
        T = self.wall_to_T(time.time(), you_pressed=True)
        self.moments.fire("hotkey", T, {"key": CFG["youtube_capture"]["pc_hotkey"]}, hotkey_end=T)

    def _hotkey(self, path):
        """You pressed Save Replay in OBS: clip the last 50 s, no questions."""
        now = time.time()
        self.moments.fire("hotkey", now, {"file": Path(path).name}, file=path, saved_ts=now)

    def clip_now(self):
        """Button: best moment still inside the replay buffer (loudest voice second of the last ~50 s)."""
        from .core import gen_stopped
        if gen_stopped():
            raise ValueError("Clip generation is stopped - press Resume clip generation first")
        if self.cap and not self.cap.latest:
            raise ValueError("Not recording yet - go live on YouTube first")
        now = self.now_T()
        reach = 180 if self.cap else 50        # youtube buffer keeps 5 min, OBS buffer 90 s
        hist = [(t, v) for t, v in self.shout.history if now - t <= reach]
        if hist:
            t, v = max(hist, key=lambda x: x[1])
            ts = t + 0.5
        else:
            ts, v = self.wall_to_T(time.time(), you_pressed=True) - 10, None
        return self.moments.fire("manual", ts, {"loudest_db": v and round(v, 1)})

    def mark(self, which):
        now = self.wall_to_T(time.time(), you_pressed=True)
        if which == "start":
            self.mark_start_ts = now
            STATE.event("Marked start")
            return None
        if not self.mark_start_ts:
            raise ValueError("Press 'Mark start' first")
        start = max(self.mark_start_ts, now - (170 if self.cap else 85))
        self.mark_start_ts = None
        job = jobs.create("live", start, [{"type": "mark", "ts": start, "numbers": {"seconds": round(now - start)}}],
                          save_at=now, fixed_range=[start, now])
        STATE.event("Marked end - saving that part")
        return job["id"]

    def _new_moment(self, kind, moment_ts, trig, file=None, saved_ts=None, hotkey_end=None):
        extra = {}
        save_at = moment_ts + CFG["moment"]["wait_after_seconds"]
        if hotkey_end is not None:      # youtube mode F9: last 50 s up to the press
            extra["fixed_range"] = [hotkey_end - CFG["hotkey"]["clip_seconds"], hotkey_end]
            save_at = hotkey_end + 1
        if self.chat.stream_start and self.chat.video_id:
            lat = CFG["youtube_capture"]["latency_seconds"] if self.cap else 0
            extra["vod_at"] = round(moment_ts - lat - self.chat.stream_start, 1)
            extra["video_id"] = self.chat.video_id
        job = jobs.create("live", moment_ts, [trig], save_at=save_at, mode=self.mode,
                          stream_url=STATE.stream_url, shout_ts=[moment_ts] if kind == "shout" else [], **extra)
        if file:
            threading.Thread(target=self._take_file, args=(job, file, saved_ts, True), daemon=True).start()
        return job["id"]

    def _merge(self, jid, trig, file=None, saved_ts=None, hotkey_end=None):
        job = jobs.load(jid)
        if not job:
            return
        job["triggers"].append(trig)
        job["score_bonus"] = min(2.0, job.get("score_bonus", 0) + 0.75)
        if trig["type"] == "shout":
            job.setdefault("shout_ts", []).append(trig["ts"])
        jobs.save(job)
        STATE.event(f"Merged {trig['type']} into one moment (score up)")
        if file and job["state"] == "saving":
            jobs.update(jid, state="copying")
            threading.Thread(target=self._take_file, args=(job, file, saved_ts, False), daemon=True).start()

    # ================================================================ REMEMBER
    def _saver(self):
        while not self.stop.is_set():
            now = self.now_T()
            due = [j for j in jobs.all_jobs() if j["state"] == "saving" and j.get("save_at", 0) <= now
                   and j["source"] == "live"]
            for j in sorted(due, key=lambda j: j["save_at"]):
                if self.cap:
                    self._take_from_stream(j)
                    continue
                if not self.obs.connected:
                    jobs.update(j["id"], status="Waiting for OBS...")
                    continue
                try:
                    STATE.set_doing("Saving the replay from OBS...")
                    t = time.time()
                    path = self.obs.save_replay()
                    if not path:
                        raise RuntimeError("OBS did not give a replay file. Is the Replay Buffer ON?")
                    self._take_file(j, path, t, hotkey=False)
                except Exception as e:  # noqa: BLE001
                    log.error("Replay save failed: %s", e)
                    jobs.update(j["id"], state="failed", status=f"Replay save failed: {e}")
            self.stop.wait(0.25)

    def _take_from_stream(self, job):
        """youtube mode: cut the clip (plus a few seconds extra for pause-snapping) out of the rolling buffer."""
        try:
            STATE.set_doing("Cutting the moment out of the stream buffer...")
            if job.get("fixed_range"):
                a, b = job["fixed_range"]
            else:
                m = job["moment_ts"]
                a, b = m - CFG["moment"]["before_seconds"], m + CFG["moment"]["after_seconds"]
            dst = RAW / f"{job['id']}.mkv"
            T0 = self.cap.cut(a - 4, b + 4, dst)
            info = listen.probe(dst)
            start, end = max(0.0, a - T0), min(info["duration"], b - T0)
            jobs.update(job["id"], raw=str(dst), info=info, window={"start": round(start, 2), "end": round(end, 2)},
                        shout_times=[round(t - T0, 2) for t in job.get("shout_ts", [])], facecam=None,
                        state="listening", status="Got the footage. Listening...", stream_url=STATE.stream_url)
            log.info("Cut %s from stream buffer (%.0f s). Clip %.1f-%.1f", dst.name, info["duration"], start, end)
            STATE.event(f"Got the moment from the stream ({end - start:.0f} s) - now listening", "processing")
            self.wake.set()
        except Exception as e:  # noqa: BLE001
            log.error("Could not cut from the stream buffer: %s", e)
            jobs.update(job["id"], state="failed", status=f"Could not cut from the stream: {e}")

    def _take_file(self, job, path, saved_ts, hotkey):
        wait_file_ready(path)
        ext = Path(path).suffix or ".mkv"
        dst = RAW / f"{job['id']}{ext}"
        shutil.copy2(path, dst)
        if CFG["obs"]["delete_obs_copy"]:
            try:
                os.remove(path)
            except Exception:
                pass
        info = listen.probe(dst)
        dur = info["duration"]
        lag = saved_ts - job["moment_ts"]
        if job.get("fixed_range"):
            a, b = job["fixed_range"]
            start, end = dur - (saved_ts - a), dur - (saved_ts - b)
        elif hotkey:
            start, end = dur - CFG["hotkey"]["clip_seconds"], dur
        else:
            mpos = dur - lag
            start, end = mpos - CFG["moment"]["before_seconds"], mpos + CFG["moment"]["after_seconds"]
        start, end = max(0.0, start), min(dur, end)
        shout_times = [round(dur - (saved_ts - t), 2) for t in job.get("shout_ts", [])]
        jobs.update(job["id"], raw=str(dst), info=info, window={"start": round(start, 2), "end": round(end, 2)},
                    shout_times=shout_times, state="listening", status="Got the footage. Listening...",
                    facecam=self.obs.facecam_rect() if self.obs.connected else None)
        log.info("Raw file %s (%.0f s). Clip %.1f-%.1f", dst.name, dur, start, end)
        STATE.event(f"Saved replay ({dur:.0f} s) - now listening", "processing")
        self.wake.set()

    # ================================================================ LISTEN
    def _next(self, state):
        js = [j for j in jobs.all_jobs() if j["state"] == state]
        js.sort(key=lambda j: j.get("created", 0))
        return js

    def _listen_worker(self):
        while not self.stop.is_set():
            for j in self._next("listening"):
                if gamemode.why():
                    break                            # you play: the footage is safe, this goes on afterwards
                self.process_listen(j)
            self.wake.wait(1)
            self.wake.clear()

    def process_listen(self, j):
        jid = j["id"]
        try:
            STATE.set_doing("Listening to what you said (Whisper)...")
            STATE.prog(jid, "Listening (Whisper speech-to-text)")
            info = j.get("info") or listen.probe(j["raw"])
            total = info["duration"]
            start, end = j["window"]["start"], j["window"]["end"]
            pad = 3.0
            a, b = max(0.0, start - pad), min(total, end + pad)
            t0 = time.time()
            track = listen.voice_track(info)
            words, heard = listen.exact_words(j["raw"], a, b - a, track, language=j.get("lang"))
            words_abs = [dict(w, s=round(w["s"] + a, 2), e=round(w["e"] + a, 2)) for w in words]
            ns, ne = listen.snap_to_pauses(words_abs, start, end, total)
            pic = vision.analyse(j["raw"], ns, ne - ns)
            ns2 = vision.avoid_cut_at_start(ns, pic["cuts"])
            if ns2 != ns and not any(w["s"] < ns2 < w["e"] for w in words_abs):
                ns = ns2
            jobs.update(jid, words=listen.words_in(words_abs, ns, ne), window={"start": ns, "end": ne},
                        window_first={"start": start, "end": end}, picture=pic, heard_lang=heard, voice_track=track + 1,
                        state="thinking", status="Asking Gemini...", listen_seconds=round(time.time() - t0, 1))
            log.info("Listened %s: %d words in %.1f s (track %d). Window %.2f-%.2f", jid, len(words),
                     time.time() - t0, track + 1, ns, ne)
        except Exception as e:  # noqa: BLE001
            log.error("Listen failed for %s: %s\n%s", jid, e, traceback.format_exc())
            jobs.update(jid, state="failed", status=f"Listening failed: {e}")
        finally:
            STATE.prog(jid)

    # ================================================================ UNDERSTAND
    def _ai_worker(self):
        """Gemini analysis: up to [moments] max_tasks clips at the same time (rendering stays one at a time)."""
        from concurrent.futures import ThreadPoolExecutor
        busy: set[str] = set()
        lock = threading.Lock()
        pool = ThreadPoolExecutor(4, thread_name_prefix="ai")

        def run(j):
            try:
                self.process_ai(j)
            finally:
                with lock:
                    busy.discard(j["id"])
        while not self.stop.is_set():
            now = time.time()
            limit = moments.cfg()["max_tasks"]
            for j in [] if gamemode.why() else self._next("thinking") + [x for x in self._next("waiting_ai") if x.get("next_try", 0) <= now]:
                with lock:
                    if j["id"] in busy or len(busy) >= limit:
                        continue
                    busy.add(j["id"])
                pool.submit(run, j)
            self.stop.wait(1)
        pool.shutdown(wait=False)

    def process_ai(self, j):
        jid = j["id"]
        retry = CFG["ai"]["retry_minutes"]
        try:
            STATE.set_doing("Gemini is watching the clip (captions, title, score)...")
            STATE.prog(jid, "AI is watching the clip (score, title, captions, moments)")
            start, end = j["window"]["start"], j["window"]["end"]
            dur = round(end - start, 2)
            mp3 = listen.run([FFMPEG, "-v", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", j["raw"],
                              "-map", "0:a:0", "-ac", "1", "-ar", "24000", "-b:a", "64k", "-f", "mp3", "-"], 120).stdout
            frames = vision.jpeg_frames(j["raw"], start, dur, n=4)
            from . import quality
            lo, hi = quality.lengths_for(j)
            from . import providers
            jobs.update(jid, ai_provider_now="chatgpt" if providers.use_chatgpt_now() else "gemini")
            if not j.get("heard_lang"):              # heard before the language was recognised by itself: listen again
                words, heard = listen.exact_words(j["raw"], start, dur, listen.voice_track(j.get("info") or {}), language=j.get("lang"))
                j["words"], j["heard_lang"] = words, heard
                jobs.update(jid, words=words, heard_lang=heard)
            data = understand.ask(mp3, frames, j.get("words", []), dur, j["triggers"], j.get("game"), lengths=(lo, hi))
            jobs.update(jid, ai_provider_now=data.get("_provider") or "gemini")
            from . import learning
            learning.remember_try(jid, data.get("_trial"))
            if (data.get("hashtags") is not None) and j.get("game"):           # the game's own tags always first
                own = j["game"]["hashtags"][:2]
                data["hashtags"] = own + [h for h in data["hashtags"] if h.lower() not in {o.lower() for o in own}]
            caps = understand.captions_for(j.get("words") or [], data, dur)
            window = j["window"]
            m = CFG["moment"]
            bs, be = data.get("best_start"), data.get("best_end")
            # whole-video highlights already have a window WITH context (picked from the transcript): no second cut
            if m.get("tight_cut") and not j.get("ai_window") and isinstance(bs, (int, float)) and isinstance(be, (int, float)):
                bs, be = max(0.0, float(bs)), min(dur, float(be))
                if be > bs:                          # context: setup + reaction in, never cut a sentence
                    bs, be = moments.bounds(bs, be, caps, dur, hi)
                if lo - 2 <= be - bs <= hi + 5 and be - bs < dur - 3:
                    # keep the captions' times relative to the new start
                    caps = [dict(w, s=round(w["s"] - bs, 2), e=round(w["e"] - bs, 2)) for w in caps
                            if w["e"] > bs and w["s"] < be]
                    caps = [dict(w, s=max(0.0, w["s"]), e=min(be - bs, w["e"])) for w in caps]
                    window = {"start": round(start + bs, 2), "end": round(start + be, 2)}
                    log.info("Tight cut %s: %.1f s -> %.1f s", jid, dur, be - bs)
            pic = j.get("picture") or {}
            mom = moments.from_answer(data, j.get("triggers"), window["start"], window["end"], data.get("title"))
            if mom["overall"] is not None:            # weighted 5-factor score (Moment Detection)
                score = mom["overall"]
            else:                                    # an answer without factors: the old score
                score = float(data.get("score", 1)) + j.get("score_bonus", 0)
                if pic.get("grey_seconds", 0) >= 1.0 and data.get("game_event", "none") != "none":
                    score += 0.5                     # WASTED/BUSTED style screen + reaction
            if pic.get("boring"):
                score = min(score, 2)                # nothing moves: menu / loading / BRB
            score = round(max(1, min(10, score)), 1)
            # ---- each workflow its own rules: length limits, then the quality gate - BEFORE anything is rendered
            user = quality.is_user_clip(j)
            if (j.get("source") == "live" and not user) or j.get("gen_prefs"):
                focus = (float(bs), float(be)) if (window is j["window"] and isinstance(bs, (int, float))
                                                   and isinstance(be, (int, float)) and be > bs) else None
                window, caps = quality.clamp_window(window, caps, lo, hi, (j.get("info") or {}).get("duration"), focus)
            mom.update(start=window["start"], end=window["end"], duration=round(window["end"] - window["start"], 1))
            ok, why, below = True, "passed", None
            if not user and not j.get("force_render"):   # Moment Detection: category on, score, Strict, same event
                if j.get("source") == "live":
                    lp = quality.live_prefs()
                    ok, why = moments.check(dict(mom, overall=score), lp["min_score"], lp["strict"])
                else:
                    fp = quality.finished_prefs()
                    ms = float((j.get("gen_prefs") or {}).get("min_score", fp["min_score"]))
                    ok, why = moments.check(dict(mom, overall=score), ms, fp["strict"])
                    if not ok and (j.get("gen_prefs") or {}).get("make_weak"):      # made anyway and marked; you reject it
                        ok, w2 = moments.check(dict(mom, overall=score), 0, False)
                        below, why = (why, "passed") if ok else (None, w2)
                dup_on = (quality.live_prefs() if j.get("source") == "live" else quality.finished_prefs())["avoid_duplicates"]
                if ok and dup_on:
                    t, others = moments_time(j), []
                    for o in jobs.all_jobs():
                        if (o["id"] != jid and o.get("moment") and o.get("gate") in ("passed", "candidate")
                                and o.get("state") not in ("cancelled", "skipped") and same_source(o, j)):
                            others.append((o["id"], o["moment"], moments_time(o)))
                    d = moments.duplicate_of(mom, t, others)
                    if d:
                        ok, why = False, f"same event as a moment already found ({d})"
            if not ok:
                pass
            elif j.get("source") == "live":
                ok, why = quality.live_gate(j, score, jobs.all_jobs())
            elif j.get("gen_prefs") and not j.get("force_render"):
                ms = float(j["gen_prefs"].get("min_score", 0))
                if score < ms and not below:
                    ok, why = False, f"score {score:g} is under your minimum {ms:g}/10"
            if ok and not below:                     # low-score rule: set aside (skipped, can be made anyway), never deleted
                from . import deletion
                applies, dwhy = deletion.low_score_applies(dict(j, score=score, ai=data, state="scored"))
                if applies:
                    ok, why = False, dwhy
            if ok and not user and not j.get("force_render") and moments.mode_for(j) == "manual":
                jobs.update(jid, ai=data, captions=caps, score=score, state="candidate", window=window, moment=mom,
                            window_full=j["window"], gate="candidate", gate_reason="waiting for your approval", ai_attempts=0,
                            status="Moment found - waiting for your approval (Moments review)")
                log.info("Candidate %s: %s %.1f/10 '%s' - waiting for approval", jid, mom.get("category"), score, data.get("title"))
                STATE.event(f"Moment found ({score:g}/10) - waiting for your approval", "clip_ready")
                return
            if not ok:
                jobs.update(jid, ai=data, captions=caps, score=score, state="skipped", window=window, moment=mom,
                            window_full=j["window"], gate="skipped", gate_reason=why, ai_attempts=0,
                            status=f"Not rendered - {why}. (Queue > Make it anyway)")
                log.info("Skipped %s (%s): %s - '%s'", jid, j.get("source"), why, data.get("title"))
                STATE.event(f"Candidate skipped: {why}", "processing")
                return
            from . import copywriter
            wr = copywriter.needed()                 # the text (title, hook, captions...) by your providers, in its own worker
            data.pop("gemini_text", None)
            from . import aicaps                     # the second caption version (the editor shows / hides each one)
            STATE.prog(jid, "Gemini is writing its captions")
            jobs.update(jid, captions_ai=aicaps.try_make(dict(j, window_full=j["window"]), window),
                        cap_tracks=(CFG.get("captions") or {}).get("tracks", "built"))
            jobs.update(jid, ai=data, captions=caps, score=score, state="rendering", window=window, gate="passed", moment=mom, below_min=below,
                        window_full=j["window"], ai_attempts=0, copy=None, captions_gemini=None,
                        writing=wr, writing_until=time.time() + copywriter.WAIT_S,
                        status="Writing the title and captions..." if wr else "Rendering the Short...")
            log.info("Gemini %s: score %s '%s' (%s, %ss)", jid, score, data.get("title"), data.get("_model"), data.get("_seconds"))
        except understand.AIKeyProblem as e:
            jobs.update(jid, state="waiting_ai", next_try=time.time() + 180, status=str(e))
        except understand.AIBusy as e:
            n = j.get("ai_attempts", 0)
            if n >= len(retry):
                jobs.update(jid, state="ai_failed", status="Gemini stayed busy for an hour. Press 'Try Gemini again'.")
                STATE.event("Gemini stayed busy for an hour - a clip is waiting", "ai_error")
                return
            wait = retry[n]
            jobs.update(jid, state="waiting_ai", ai_attempts=n + 1, next_try=time.time() + wait * 60,
                        status=f"Gemini busy / over limit. Trying again in {wait} min"
                               + (" (FREE TIER daily limit?)" if understand.FREE_TIER_HINT else ""))
            log.warning("Gemini busy for %s, retry in %s min: %s", jid, wait, str(e)[:200])
        except Exception as e:  # noqa: BLE001
            log.error("Gemini step failed for %s: %s\n%s", jid, e, traceback.format_exc())
            n = j.get("ai_attempts", 0)
            if n >= len(retry):
                jobs.update(jid, state="ai_failed", status=f"Gemini failed: {str(e)[:200]}")
                STATE.event(f"Gemini failed: {str(e)[:80]}", "ai_error")
            else:
                jobs.update(jid, state="waiting_ai", ai_attempts=n + 1, next_try=time.time() + retry[n] * 60,
                            status=f"Gemini error, trying again in {retry[n]} min: {str(e)[:120]}")

    # ================================================================ CUT
    def _render_worker(self):
        while not self.stop.is_set():
            for j in self._next("rendering"):
                if gamemode.why():
                    break
                if j.get("writing") and time.time() < float(j.get("writing_until") or 0):
                    continue                         # its text is still being written (other clips render meanwhile)
                if time.time() < float(j.get("render_after") or 0):
                    continue                         # the PC was out of memory: tried again in a moment
                if j.get("writing"):
                    jobs.update(j["id"], writing=False)
                    log.info("Text for %s took too long - rendering with Gemini's text", j["id"])
                self.process_render(j)
            self.stop.wait(1)

    def process_render(self, j):
        jid = j["id"]
        try:
            STATE.set_doing("Cutting the 9:16 Short...")
            STATE.prog(jid, "Rendering: getting ready")
            t0 = time.time()
            info = j.get("info") or listen.probe(j["raw"])
            from . import understand
            try:
                new = understand.relisten(j)             # older clips: the really spoken words instead of AI-written lines
                if new:
                    j = jobs.update(jid, **new) or j
            except Exception as e:  # noqa: BLE001
                log.warning("Captions of %s not checked: %s", jid, str(e)[:160])
            cut.render(j, jobs.folder(jid), info)
            secs = round(time.time() - t0, 1)
            jobs.update(jid, state="ready", status="Ready", render_retries=0, render_after=0, look=j["look"], layout=j.get("layout"),
                        render_seconds=secs, rendered_at=time.time(),
                        crop_info=j.get("crop_info"), cap_place=j.get("cap_place"), facecam_found=j.get("facecam_found"), sfx_used=j.get("sfx_used"), music_used=j.get("music_used"),
                        sfx_decision=j.get("sfx_decision"), music_decision=j.get("music_decision"))          # (never uploads by itself: only your Upload / Schedule button does)
            STATE.event(f"Your edited video is ready: {j['edits'].get('title', '')[:50]}" if j["source"] == "upload" else
                        f"Clip ready: score {j.get('score')}  {(j.get('ai') or {}).get('title', '')[:50]}", "clip_ready")
            log.info("Rendered %s in %.1f s (look %s, layout %s)", jid, secs, j["look"], j.get("layout"))
            STATE.set_doing("Watching. Waiting for a moment...")
        except Exception as e:  # noqa: BLE001
            memory = any(x in str(e) for x in ("malloc of size", "Cannot allocate memory", "inflateInit error -4", "MemoryError"))
            if memory and int(j.get("render_retries") or 0) < 3:         # passes by itself: the footage is kept, the clip waits
                n = int(j.get("render_retries") or 0) + 1
                log.warning("Render of %s: the PC is out of memory, try %d of 3 in %d min", jid, n, n)
                jobs.update(jid, render_retries=n, render_after=time.time() + 60 * n,
                            status=f"The PC was out of memory. Trying again in {n} min (close a game or browser if you can)")
                return
            log.error("Render failed for %s: %s", jid, e)
            jobs.update(jid, state="failed", status=f"Render failed: {str(e)[:300]}")
            STATE.event(f"Clip render failed: {str(e)[:80]}", "ai_error")
        finally:
            STATE.prog(jid)

    # ================================================================ POST
    def _upload_worker(self):
        while not self.stop.is_set():
            for j in self._next("ready"):
                us = j.get("upload_state")
                if us not in ("queued_auto", "queued"):
                    continue
                if us == "queued_auto" or j.get("approved") is False:      # only uploads you started yourself
                    jobs.update(j["id"], upload_state=None)
                    continue
                if not post.secret("YOUTUBE_TOKEN"):
                    jobs.update(j["id"], upload_msg="Not logged in to YouTube yet (Phase 8)")
                    continue
                try:
                    jobs.update(j["id"], upload_state="uploading", upload_started=time.time())
                    STATE.prog(j["id"], "Uploading to YouTube", pct=0.0)
                    try:
                        vid = post.upload(j, jobs.folder(j["id"]) / "clip.mp4", False)
                    finally:
                        STATE.prog(j["id"])
                    pv = post.privacy_for(j, False).upper()
                    jobs.update(j["id"], upload_state="done", youtube_id=vid, upload_msg=f"Uploaded as {pv}")
                    STATE.lamp("youtube", "green", "Uploads working")
                except post.LoginExpired as e:
                    jobs.update(j["id"], upload_state=us, upload_msg=str(e))
                    STATE.event("YouTube login expired - Settings > YouTube > Connect", "upload_failed")
                    self.stop.wait(300)
                except Exception as e:  # noqa: BLE001
                    log.error("Upload failed for %s: %s", j["id"], e)
                    jobs.update(j["id"], upload_state="failed", upload_msg=f"Upload failed: {str(e)[:200]}")
                    STATE.event(f"Upload failed: {str(e)[:80]}", "upload_failed")
                STATE.set_doing("Watching. Waiting for a moment...")
            self.stop.wait(3)

    def _analytics(self):
        from . import analytics
        analytics.watch(self.stop)            # read-only YouTube numbers every 2 h

    def _trends(self):
        from . import trends
        trends.engine = self
        trends.watch(self.stop)               # research, only after 10 idle minutes; never uploads or changes a clip

    # ================================================================ housekeeping
    def _housekeeping(self):
        while not self.stop.is_set():
            jobs.cleanup_raw()
            try:
                from . import deletion
                deletion.free_uploaded()
            except Exception as e:  # noqa: BLE001
                log.warning("Space not freed this time: %s", str(e)[:160])
            st, txt = post.check()
            STATE.lamp("youtube", st, txt)
            if understand.secret("GEMINI_API_KEY"):
                if STATE.lamps["ai"][0] == "off":
                    STATE.lamp("ai", "green", "Key set")
                try:
                    understand.trends()
                except Exception:
                    pass
            else:
                STATE.lamp("ai", "red", "No Gemini key in .env")
            from .settings import DISK_WARN
            du = shutil.disk_usage(RAW)
            full, free = du.used / du.total >= DISK_WARN, du.free / 1e9
            if full and not getattr(self, "_disk_warned", False):           # once, again only after it was under 80%
                STATE.event(f"Storage is {100 * du.used / du.total:.0f}% full ({free:.0f} GB free). Settings > Storage shows what will be deleted and when", "storage")
            self._disk_warned = full
            if free < 15:
                STATE.event(f"Low disk space: {free:.0f} GB free", "storage")
            self.stop.wait(1800)

    # ================================================================ edits from the page
    def rerender(self, jid, **edits):
        j = jobs.load(jid)
        for k, v in edits.items():
            if k == "look":
                j["look"] = v
            elif v is not None:
                j["edits"][k] = v
        j["state"] = "rendering"
        j["state_at"] = time.time()
        j["status"] = "Re-rendering..."
        jobs.save(j)

    # ================================================================ after the stream
    SCANS = Path(__file__).resolve().parent.parent / "data" / "scans.json"

    def _scans(self) -> dict:
        import json
        return json.loads(self.SCANS.read_text(encoding="utf-8")) if self.SCANS.exists() else {}

    def _save_scans(self, d):
        import json
        self.SCANS.write_text(json.dumps(d, indent=1), encoding="utf-8")

    def _after_stream(self):
        """When a stream ends: wait for YouTube to have the recording, download it, scan the whole
        thing and clip the best moments the live clipper missed."""
        from . import offline
        c = CFG["after_stream"]
        live_vid, gone = None, 0
        while not self.stop.is_set():
            vid = self.chat.video_id or (self.cap.video_id if self.cap and self.cap.recording else None)
            if vid:
                live_vid, gone = vid, 0
            elif live_vid:
                gone += 1
                if gone >= 3:                       # not live for ~3 minutes = stream ended
                    if c["enabled"]:
                        d = self._scans()
                        d.setdefault(live_vid, {"ended": time.time(), "state": "waiting", "tries": 0})
                        self._save_scans(d)
                        STATE.event("Stream ended - will scan the full recording when YouTube has it")
                    live_vid, gone = None, 0
                    if self.cap:
                        self.cap.forced_video = None
                    self.chat.forced_video = None
            # work on waiting scans
            from .core import gen_stopped
            d = {} if gen_stopped() else self._scans()
            for v, s in d.items():
                if s["state"] != "waiting" or time.time() < s.get("next", 0):
                    continue
                if time.time() - s["ended"] > c["wait_for_vod_minutes"] * 60:
                    s["state"] = "gave_up"
                    log.warning("Gave up scanning %s: YouTube never made the recording available", v)
                    continue
                s["tries"] += 1
                try:
                    skip = [j["vod_at"] for j in jobs.all_jobs() if j.get("video_id") == v and j.get("vod_at") is not None]
                    ids = offline.run(f"https://www.youtube.com/watch?v={v}", c["max_clips"], skip_times=skip, source_kind="scan")
                    s["state"], s["clips"] = "done", len(ids)
                    STATE.event(f"Full-stream scan: {len(ids)} more moments found")
                except Exception as e:  # noqa: BLE001
                    s["next"] = time.time() + 600
                    log.info("Recording of %s not ready yet (%s) - trying again in 10 min", v, str(e)[:150])
                self._save_scans(d)
                break
            self.stop.wait(60)

    def live_link(self, url: str) -> bool:
        """If the pasted link is a stream that is live right now, watch that one."""
        import yt_dlp
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True,
                               "ignore_no_formats_error": True, "noplaylist": True}) as y:
            info = y.extract_info(url, download=False)
        if info.get("live_status") != "is_live":
            return False
        self.chat.forced_video = info["id"]
        if self.cap:
            self.cap.forced_video = info["id"]
        STATE.event(f"Watching the live stream you pasted ({info['id']})")
        log.info("Using pasted live stream %s", info["id"])
        return True

    def retry_ai(self, jid):
        # you asked for it: a clip that was already made is never thrown out afterwards as "same moment" or for its score
        made = (jobs.folder(jid) / "clip.mp4").exists()
        jobs.update(jid, state="thinking", ai_attempts=0, status="Asking Gemini again...", **({"force_render": True} if made else {}))
