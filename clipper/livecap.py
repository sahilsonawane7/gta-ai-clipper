"""Option 2 - no capture card: the PS5 streams straight to YouTube, and this PC records that
live stream into a rolling buffer (last few minutes), like OBS's Replay Buffer.

One ffmpeg process reads the live stream and gives us:
  * 4-second video pieces on disk (kept ~5 minutes) -> clips are cut from these
  * the sound as raw audio -> the shout detector listens to it

"Stream time" T: wall-clock time at which that bit of the stream reached this PC.
Chat, F9 and buttons happen in wall-clock time; to_stream() converts."""
from __future__ import annotations

import bisect
import collections
import csv
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

from .core import CFG, DATA, FFMPEG, STATE, log

LIVE = DATA / "live"
SR = 16000
NO_WINDOW = 0x08000000


class YouTubeCapture:
    def __init__(self, find_live, current_video):
        self.find_live = find_live            # -> (video_id, start_ts)
        self.current_video = current_video    # -> video id the chat reader found (or None)
        self.on_audio = None                  # callback(T, dB) every 50 ms
        self.on_wasted = None                 # callback(T, numbers) when the grey WASTED/BUSTED screen shows
        self.stop = threading.Event()
        self.proc = None
        self.run_dir: Path | None = None
        self.wall0 = None
        self.samples = 0
        self.anchor = collections.deque(maxlen=20000)   # (wall, T) of each audio read
        self.audio = collections.deque(maxlen=int(SR * 30 / 800) + 2)  # (T_start, int16 block) last ~30 s
        self.video_id = None
        self.recording = False
        self.forced_video = None
        self.lock = threading.Lock()
        # ---- health (Recording status on the dashboard; recovery; adaptive quality)
        self.runs = collections.deque(maxlen=4)        # (run_dir, wall0) of earlier runs: their pieces stay usable
        self.last_data = None                          # wall time the last bit of sound arrived
        self.run_started = None
        self.height = None                             # quality being recorded now
        self.got_height = None                         # quality YouTube actually gave
        self.state = "disconnected"                    # active / delayed / disconnected / recovering
        self.state_text = "Not recording"
        self.restart_reason = None
        self.recoveries = collections.deque(maxlen=20) # (wall, text)
        self._delayed_since = None
        self._good_since = None
        self._last_change = 0.0
        self._upgrade_block_until = 0.0
        self._upgrade_at = None                        # when we last went UP (to undo it quickly if it fails)

    # ------------------------------------------------------------ time mapping
    @property
    def latest(self) -> float | None:
        return self.anchor[-1][1] if self.anchor else None

    def to_stream(self, wall: float) -> float:
        """Which stream time had reached this PC at wall-clock time `wall`."""
        if not self.anchor:
            return wall
        walls = [a[0] for a in self.anchor]
        i = bisect.bisect_right(walls, wall) - 1
        if i < 0:
            w, t = self.anchor[0]
            return t - (w - wall)
        w, t = self.anchor[i]
        return t + (wall - w) if i == len(self.anchor) - 1 else t

    def buffered_seconds(self) -> float:
        segs = self.segments()
        return round(segs[-1][2] - segs[0][1], 0) if segs else 0

    # ------------------------------------------------------------ main loop
    def run(self):
        LIVE.mkdir(parents=True, exist_ok=True)
        for old in LIVE.glob("run-*"):
            shutil.rmtree(old, ignore_errors=True)
        threading.Thread(target=self._cleanup_loop, daemon=True, name="live-clean").start()
        threading.Thread(target=self._picture_loop, daemon=True, name="live-picture").start()
        threading.Thread(target=self._health_loop, daemon=True, name="live-health").start()
        while not self.stop.is_set():
            vid = self.current_video() or getattr(self, "forced_video", None)
            if not vid:
                vid, _ = self.find_live()
            if not vid:
                STATE.lamp("obs", "grey", "Waiting for you to go live on YouTube (PS5)")
                STATE.lamp("replay", "grey", "Buffer starts when you go live")
                self.stop.wait(20)
                continue
            if vid != self.video_id:              # a new stream: nothing from the old one is reused
                self.runs.clear()
                with self.lock:
                    self.anchor.clear()
                self.height = None
            self.video_id = vid
            if self.height is None:
                self.height = self.max_height()
            try:
                urls = self._hls_urls(vid)
                self._record(urls)
            except Exception as e:  # noqa: BLE001
                log.warning("Live recorder stopped: %s", str(e)[:300])
            self.recording = False
            if self.restart_reason:                 # WE restarted it (stalled / behind / quality change)
                self.state, self.state_text = "recovering", self.restart_reason
                STATE.lamp("obs", "yellow", "Recovering: " + self.restart_reason)
                self.restart_reason = None
                self.stop.wait(1)
            else:
                self.state, self.state_text = "recovering", "Connection lost - reconnecting"
                STATE.lamp("obs", "yellow", "Stream recorder reconnecting...")
                STATE.event("Capture stopped (stream ended or connection lost) - reconnecting", "capture_lost")
                self.stop.wait(5)

    def _hls_urls(self, vid) -> list[str]:
        """YouTube live gives video and sound as separate HLS streams (sometimes one muxed stream)."""
        import yt_dlp
        h = self.height or self.max_height()
        opts = {"quiet": True, "no_warnings": True, "skip_download": True,
                "format": f"bv*[height<={h}][protocol*=m3u8]+ba[protocol*=m3u8]/b[height<={h}][protocol*=m3u8]/b"}
        with yt_dlp.YoutubeDL(opts) as y:
            info = y.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False)
        fmts = info.get("requested_formats") or [info]
        log.info("Recording live stream %s at %sp (%d stream(s))", vid, info.get("height"), len(fmts))
        self.got_height = info.get("height")
        return [f["url"] for f in fmts]

    def _record(self, urls):
        run_dir = LIVE / f"run-{int(time.time())}"
        run_dir.mkdir(parents=True)
        seg = CFG["youtube_capture"]["segment_seconds"]
        inputs = []
        for u in urls:
            inputs += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5",
                       "-live_start_index", "-1", "-i", u]
        a_in = len(urls) - 1          # sound is the last input (or the only one)
        cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", *inputs,
               "-map", "0:v:0", "-map", f"{a_in}:a:0", "-c", "copy", "-f", "segment", "-segment_time", str(seg),
               "-reset_timestamps", "1", "-segment_list", str(run_dir / "list.csv"), "-segment_list_type", "csv",
               "-segment_list_flags", "+live", str(run_dir / "seg%06d.ts"),
               "-map", f"{a_in}:a:0", "-af", "highpass=f=150,lowpass=f=4000", "-ac", "1", "-ar", str(SR),
               "-f", "s16le", "pipe:1"]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     creationflags=NO_WINDOW | 0x00000020)      # normal priority: your stream is never recorded late
        threading.Thread(target=self._stderr, args=(self.proc,), daemon=True).start()
        with self.lock:
            if self.run_dir is not None and self.wall0 is not None:
                self.runs.append((self.run_dir, self.wall0))       # its pieces can still be cut
            self.run_dir, self.wall0, self.samples = run_dir, None, 0
            self.audio.clear()
        self.recording = True
        self.run_started, self.last_data = time.time(), None
        self._delayed_since = None
        self.state, self.state_text = "active", f"Recording at {self.got_height or self.height}p"
        STATE.lamp("obs", "green", "Recording your YouTube live stream")
        STATE.event(f"Recording your live stream at {self.got_height or self.height}p (rolling buffer)")
        block = SR // 20 * 2   # 50 ms of 16-bit audio
        while not self.stop.is_set():
            data = self.proc.stdout.read(block)
            if not data or len(data) < block:
                break
            now = time.time()
            self.last_data = now
            if self.wall0 is None:
                self.wall0 = now
            T = self.wall0 + self.samples / SR
            self.samples += len(data) // 2
            a = np.frombuffer(data, dtype=np.int16)
            with self.lock:
                self.anchor.append((now, self.wall0 + self.samples / SR))
                self.audio.append((T, a))
            rms = float(np.sqrt(np.mean((a.astype(np.float32) / 32768) ** 2)))
            db = -100.0 if rms < 1e-5 else 20 * np.log10(rms)          # average loudness of these 50 ms
            if self.on_audio:
                self.on_audio(T, float(db))
            STATE.lamp("replay", "green", f"Buffer: last {self.buffered_seconds():.0f} s kept")
        self.recording = False
        try:
            self.proc.kill()
        except Exception:
            pass

    def _stderr(self, proc):
        for line in proc.stderr:
            t = line.decode("utf-8", "replace").strip()
            if t:
                log.info("recorder: %s", t[:300])

    # ------------------------------------------------------------ pieces on disk
    def segments(self, current_only: bool = False) -> list[tuple[Path, float, float]]:
        """(file, T_start, T_end) for every piece still on disk - also from earlier runs of this stream
        (after a reconnect / recovery the last minutes can still be clipped)."""
        runs = ([] if current_only else list(self.runs)) + [(self.run_dir, self.wall0)]
        out = []
        for rd, w0 in runs:
            if not rd or w0 is None or not (rd / "list.csv").exists():
                continue
            try:
                with open(rd / "list.csv", newline="") as f:
                    for row in csv.reader(f):
                        if len(row) >= 3:
                            p = rd / row[0]
                            if p.exists():
                                out.append((p, w0 + float(row[1]), w0 + float(row[2])))
            except OSError:
                continue
        out.sort(key=lambda x: x[1])
        return out

    def _picture_loop(self):
        """Looks at every finished 4 s piece (tiny 192x108 frames, cheap) for the grey death screen."""
        from .vision import analyse
        seen, last_fire = set(), 0.0
        while not self.stop.is_set():
            segs = self.segments(current_only=True)[:-1]   # the newest piece is still being written
            for p, s, e in segs[-3:]:
                if p in seen:
                    continue
                seen.add(p)
                if not (self.on_wasted and CFG["game_trigger"]["wasted_screen"]):
                    continue
                try:
                    pic = analyse(p, 0, e - s, fps=4)
                except Exception:
                    continue
                if pic["grey_seconds"] >= 1.0 and pic["grey_at"] is not None and s - last_fire > 20:
                    last_fire = s
                    self.on_wasted(s + pic["grey_at"], {"grey_seconds": pic["grey_seconds"], "motion": pic["motion"]})
            self.stop.wait(2)

    def _cleanup_loop(self):
        keep = CFG["youtube_capture"]["keep_seconds"]
        while not self.stop.is_set():
            segs = self.segments()
            if segs:
                newest = max(e for _, _, e in segs)
                for p, s, e in segs:
                    if e < newest - keep:
                        try:
                            p.unlink()
                        except Exception:
                            pass
            for rd, w0 in list(self.runs):
                if rd != self.run_dir and not any(rd.glob("seg*.ts")):
                    shutil.rmtree(rd, ignore_errors=True)
                    try:
                        self.runs.remove((rd, w0))
                    except ValueError:
                        pass
            self.stop.wait(10)

    def cut(self, a: float, b: float, dst: Path) -> float:
        """Join the pieces that cover stream time a..b into dst. Returns the T of dst's first frame."""
        segs = [s for s in self.segments() if s[2] > a and s[1] < b]
        if not segs:
            raise RuntimeError("That part of the stream is not in the buffer (any more)")
        by_run: dict = {}
        for sg in segs:
            by_run.setdefault(sg[0].parent, []).append(sg)
        if len(by_run) > 1:     # the moment spans a recorder restart: use the run that covers the most of it
            segs = max(by_run.values(), key=lambda g: sum(min(e, b) - max(s0, a) for _, s0, e in g))
        lst = dst.with_suffix(".txt")
        lst.write_text("".join(f"file '{p.as_posix()}'\n" for p, _, _ in segs), encoding="utf-8")
        r = subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                            "-map", "0", "-c", "copy", str(dst)], capture_output=True, creationflags=NO_WINDOW, timeout=120)
        lst.unlink(missing_ok=True)
        if r.returncode != 0:
            raise RuntimeError("Could not join the stream pieces: " + r.stderr.decode("utf-8", "replace")[-300:])
        return segs[0][1]

    # ------------------------------------------------------------ is it really a voice?
    def voice_ratio(self, a: float, b: float, context: float = 4.0) -> float | None:
        """Share of a..b where a human voice is speaking (Silero VAD). It listens to a few seconds
        around it (the detector needs context) but only scores a..b. Game bangs alone score ~0."""
        with self.lock:
            blocks = [(t, x) for t, x in self.audio if a - context <= t <= b]
        if not blocks:
            return None
        t0 = blocks[0][0]
        audio = np.concatenate([x for _, x in blocks]).astype(np.float32) / 32768
        try:
            from faster_whisper.vad import VadOptions, get_speech_timestamps
            ts = get_speech_timestamps(audio, VadOptions(threshold=0.5, min_speech_duration_ms=150,
                                                         min_silence_duration_ms=100, speech_pad_ms=30))
            n0 = max(0, int((a - t0) * SR))
            n1 = min(len(audio), int((b - t0) * SR))
            if n1 <= n0:
                return None
            speech = sum(max(0, min(t["end"], n1) - max(t["start"], n0)) for t in ts)
            return speech / (n1 - n0)
        except Exception as e:  # noqa: BLE001
            log.warning("Voice check failed (%s) - accepting the shout", e)
            return None

    # ------------------------------------------------------------ health, recovery, adaptive quality
    LEVELS = (1080, 720, 480)

    def max_height(self) -> int:
        return int(CFG["youtube_capture"].get("max_height", 1080))

    def lag(self, now: float | None = None) -> float | None:
        """Seconds the recording has fallen behind real time since this run started (0 = keeping up)."""
        if not self.recording or self.wall0 is None:
            return None
        return max(0.0, (now or time.time()) - (self.wall0 + self.samples / SR))

    def speed(self, window: float = 90.0) -> float | None:
        """Stream seconds written per real second over the last `window` s (1.0 = keeping up)."""
        with self.lock:
            a = list(self.anchor)
        if len(a) < 2 or self.run_started is None:
            return None
        now = a[-1][0]
        start = max(now - window, self.run_started + 5)          # skip the first seconds of a run
        old = next(((w, t) for w, t in a if w >= start), None)
        if not old or now - old[0] < 30:
            return None
        return (a[-1][1] - old[1]) / (now - old[0])

    def health(self) -> dict:
        lag, sp = self.lag(), self.speed()
        return {"state": self.state, "text": self.state_text, "lag_seconds": None if lag is None else round(lag, 1),
                "speed": None if sp is None else round(sp, 2), "height": self.got_height if self.recording else None,
                "target_height": self.height, "max_height": self.max_height(), "auto_quality": self._auto(),
                "last_data": self.last_data, "recording": self.recording,
                "recoveries": [{"t": t, "text": x} for t, x in list(self.recoveries)[-5:]]}

    def _auto(self) -> bool:
        return bool(CFG["youtube_capture"].get("auto_quality", True))

    def _note(self, text: str, kind: str = "recording"):
        self.recoveries.append((time.time(), text))
        STATE.event(text, kind)
        log.warning("Recorder: %s", text)

    def restart(self, reason: str, height: int | None = None):
        """Stop this ffmpeg; the main loop starts a new one AT THE LIVE POINT (fresh stream links too).
        Earlier pieces stay on disk and can still be cut."""
        if height:
            self.height = height
        self.restart_reason = reason
        self.state, self.state_text = "recovering", reason
        self._last_change = time.time()
        try:
            self.proc and self.proc.kill()
        except Exception:
            pass

    def _health_loop(self):
        while not self.stop.wait(5):
            try:
                self._health_tick()
            except Exception as e:  # noqa: BLE001 - the watchdog itself must never die
                log.warning("Recorder health check failed: %s", e)

    def _health_tick(self, now: float | None = None):
        c = CFG["youtube_capture"]
        for _ in (0,):
            if not self.recording or self.run_started is None:
                continue
            now = now or time.time()
            stall = float(c.get("stall_seconds", 20))
            if self.last_data is None:
                if now - self.run_started > max(45, stall * 2):
                    self._note("Recording stalled: no video arrived after starting - reconnecting")
                    self.restart("No video arriving - reconnecting")
                continue
            if now - self.last_data > stall:
                self.state, self.state_text = "disconnected", f"No new video for {now - self.last_data:.0f} s"
                self._note(f"Recording stalled (no new video for {now - self.last_data:.0f} s) - reconnecting")
                self.restart("Stalled - reconnecting")
                continue
            lag, sp = self.lag(now) or 0.0, self.speed()
            warn, max_lag = float(c.get("lag_warn_seconds", 20)), float(c.get("max_lag_seconds", 45))
            if lag >= warn:
                self._delayed_since = self._delayed_since or now
                slow = sp is not None and sp < 0.95
                self.state = "delayed"
                self.state_text = f"{lag:.0f} s behind live" + (f" (writing at {sp:.0%} speed)" if slow else "")
                STATE.lamp("obs", "yellow", f"Recording {lag:.0f} s behind live")
                if lag >= max_lag and now - self._delayed_since >= 20:
                    lower = self._lower()
                    if slow and lower and self._auto():
                        self._upgrade_block_until = now + 60 * float(c.get("upgrade_hold_minutes", 60)) \
                            if self._upgrade_at and now - self._upgrade_at < 600 else self._upgrade_block_until
                        self._upgrade_at = None
                        self._note(f"Recording fell {lag:.0f} s behind (download at {sp:.0%} speed): switched to {lower}p "
                                   f"and jumped back to live", "info")
                        self.restart(f"Switching to {lower}p (download too slow)", lower)
                    else:
                        why = (f" - the download is too slow ({sp:.0%}); lower Recording quality in Settings"
                               if slow and not self._auto() and lower else "")
                        self._note(f"Recording fell {lag:.0f} s behind - jumped back to live{why}", "recording")
                        self.restart("Jumping back to live")
                    self._good_since = None
                continue
            # keeping up
            self._delayed_since = None
            self.state, self.state_text = "active", f"Recording at {self.got_height or self.height}p, {lag:.0f} s behind live"
            STATE.lamp("obs", "green", "Recording your YouTube live stream")
            self._good_since = self._good_since or now
            higher = self._higher()
            stable = 60 * float(c.get("upgrade_after_minutes", 20))
            if (higher and self._auto() and now - self._good_since >= stable and now >= self._upgrade_block_until
                    and now - self._last_change >= stable and sp is not None and sp >= 0.99):
                self._upgrade_at = now
                self._note(f"Network stable for {stable / 60:.0f} min: trying {higher}p again", "recording")
                self.restart(f"Trying {higher}p again", higher)
                self._good_since = None

    def _lower(self):
        lv = [h for h in self.LEVELS if h <= self.max_height()]
        cur = self.height or self.max_height()
        return next((h for h in lv if h < cur), None)

    def _higher(self):
        lv = [h for h in self.LEVELS if h <= self.max_height()]
        cur = self.height or self.max_height()
        up = [h for h in lv if h > cur]
        return min(up) if up else None

    def shutdown(self):
        self.stop.set()
        try:
            self.proc and self.proc.kill()
        except Exception:
            pass


# ================================================================ PC hotkey (F9)
VK = {f"F{i}": 0x6F + i for i in range(1, 25)}


def pc_hotkey(key: str, on_press, stop: threading.Event):
    """Global hotkey on this PC (works even when another window is in front)."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    vk = VK.get(key.upper())
    if not vk:
        log.warning("Unknown hotkey %s (use F1..F24)", key)
        return
    MOD_NOREPEAT = 0x4000
    if not user32.RegisterHotKey(None, 1, MOD_NOREPEAT, vk):
        log.warning("Could not use %s as the clip key - another app (maybe OBS) already uses it. "
                    "Close that app or pick another key in config.toml [youtube_capture] pc_hotkey", key)
        STATE.event(f"{key} is taken by another app - clip key not active")
        return
    log.info("Clip key %s is active", key)
    msg = wintypes.MSG()
    try:
        while not stop.is_set():
            if user32.PeekMessageW(ctypes.byref(msg), None, 0x0312, 0x0312, 1):  # WM_HOTKEY
                on_press()
            time.sleep(0.05)
    finally:
        user32.UnregisterHotKey(None, 1)
