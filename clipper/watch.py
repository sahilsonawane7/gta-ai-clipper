"""WATCH: notice the moment. Shout (mic level), chat (YouTube live chat), hotkey (OBS)."""
from __future__ import annotations

import collections
import math
import re
import statistics
import threading
import time

from .core import CFG, STATE, log, log_trigger


# =================================================================== A. SHOUT
class ShoutDetector:
    """Learns your normal talking level (last 3 min, only seconds above -30 dB) and fires when
    whole seconds are 13 dB over it (and above -13 dB). Game sound is never a trigger."""

    def __init__(self, on_fire, section="shout", kind="shout"):
        """section = settings to use ("shout" for your voice, "game_trigger" for big game moments)."""
        self.on_fire = on_fire
        self.section, self.kind = section, kind
        self.last_fire = 0.0
        self.cur_sec = None
        self.samples: list[float] = []
        self.talk = collections.deque()          # (t, level) talking seconds only
        self.loud_run = 0
        self.game_levels = collections.deque(maxlen=40)  # per-second game level
        self._g_sec, self._g_samples = None, []
        self.default_normal = -26.0
        self.history = collections.deque(maxlen=600)    # (t, level) every second, for "clip it now"

    def feed(self, t: float, level_db: float):
        sec = int(t)
        if self.cur_sec is None:
            self.cur_sec = sec
        if sec != self.cur_sec:
            self._close_second(self.cur_sec, self.samples)
            self.cur_sec, self.samples = sec, []
        self.samples.append(level_db)

    def feed_game(self, t: float, level_db: float):
        sec = int(t)
        if self._g_sec != sec:
            if self._g_samples:
                self.game_levels.append((self._g_sec, statistics.median(self._g_samples)))
            self._g_sec, self._g_samples = sec, []
        self._g_samples.append(level_db)

    def normal(self) -> float:
        c = CFG[self.section]
        cutoff = time.time() - CFG["shout"]["learn_minutes"] * 60
        while self.talk and self.talk[0][0] < cutoff:
            self.talk.popleft()
        if len(self.talk) < 15:
            return self.default_normal
        return statistics.median(v for _, v in self.talk)

    def line(self) -> float:
        c = CFG[self.section]
        ln = max(self.normal() + c["over_normal_db"], c["floor_db"])
        if c.get("top_percent") and len(self.talk) >= 20:      # also louder than the top X% of the last 3 min
            vals = sorted(v for _, v in self.talk)
            ln = max(ln, vals[min(len(vals) - 1, int(len(vals) * (1 - c["top_percent"] / 100)))])
        return ln

    def _close_second(self, sec: int, samples: list[float]):
        if len(samples) < 5:
            return
        c = CFG[self.section]
        if self.kind == "shout":
            s = sorted(samples)
            level = s[int(len(s) * 0.6)]      # 40% of the second must be this loud -> no single spikes
        else:                                 # game: average loudness (energy) of the whole second
            level = 10 * math.log10(sum(10 ** (x / 10) for x in samples) / len(samples) + 1e-12)
        line = self.line()
        normal = self.normal()
        STATE.mic_db.append((sec, level))
        STATE.mic_db[:] = STATE.mic_db[-150:]
        STATE.clip_line_db = round(line, 1)
        self.history.append((sec, level))
        if level > c.get("talking_above_db", -50):        # game mode: every non-silent second counts
            self.talk.append((sec, level))
        warming = self.kind != "shout" and len(self.talk) < 60      # game mode: learn 1 minute first
        if level >= line and not warming:
            self.loud_run += 1
            cool = c.get("cooldown_seconds", 0)
            if self.loud_run == c["min_loud_seconds"] and sec - self.last_fire >= cool:
                self.last_fire = sec
                game = next((g for t, g in reversed(self.game_levels) if abs(t - sec) <= 1), None)
                self.on_fire(self.kind, sec + 0.5 - (c["min_loud_seconds"] - 1), {
                    "level_db": round(level, 1), "normal_db": round(normal, 1), "line_db": round(line, 1),
                    "over_by_db": round(level - normal, 1), "game_db": None if game is None else round(game, 1)})
        else:
            self.loud_run = 0


# =================================================================== B. CHAT
class _Quiet:
    def debug(self, m): pass
    def info(self, m): pass
    def warning(self, m): pass
    def error(self, m): pass


class ChatWatcher:
    """Finds your live stream by itself, reads its chat, fires on spikes and hype words."""

    def __init__(self, on_fire):
        self.on_fire = on_fire
        self.stop = threading.Event()
        self.video_id = None
        self.forced_video = None        # a live link pasted on the page (e.g. an unlisted test stream)
        self.stream_start = None
        self.buckets = collections.deque(maxlen=60)    # closed bucket counts
        self.cur_bucket_start = None
        self.cur_authors: collections.Counter = collections.Counter()
        self.recent = collections.deque()              # (t, is_hype) last 10 s
        words = CFG["chat"]["hype_words"]
        alpha = [w for w in words if re.match(r"^[\w ]+$", w)]
        emoji = [w for w in words if w not in alpha]
        self.hype_re = re.compile(r"\b(" + "|".join(re.escape(w) for w in sorted(alpha, key=len, reverse=True)) + r")\b", re.I)
        self.hype_emoji = emoji
        self.last_hype_fire = 0

    def is_hype(self, text: str) -> bool:
        return bool(self.hype_re.search(text)) or any(e in text for e in self.hype_emoji)

    # ---------------------------------------------------- find the live stream
    def find_live(self):
        import yt_dlp
        url = CFG["streamer"]["channel_url"].rstrip("/") + "/live"
        opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True, "logger": _Quiet(),
                "ignore_no_formats_error": True, "format": "bv*+ba/b"}
        try:
            with yt_dlp.YoutubeDL(opts) as y:
                info = y.extract_info(url, download=False)
            if info.get("_type") == "playlist":   # /live went to the channel page = not live
                return None, None
            if info.get("live_status") == "is_live" or info.get("is_live"):
                return info["id"], info.get("release_timestamp") or info.get("timestamp")
        except Exception as e:  # noqa: BLE001
            if "not currently live" not in str(e) and "will begin" not in str(e):
                log.debug("live check: %s", e)
        return None, None

    def run(self):
        if not CFG["chat"]["enabled"]:
            STATE.lamp("chat", "grey", "Chat trigger off in config")
            return
        threading.Thread(target=self._ticker, daemon=True, name="chat-tick").start()
        while not self.stop.is_set():
            vid, start = (self.forced_video, None) if self.forced_video else self.find_live()
            if not vid:
                STATE.lamp("chat", "grey", "You are not live on YouTube")
                self.stop.wait(45)
                continue
            self.video_id = vid
            self.stream_start = start or time.time()
            STATE.stream_url = f"https://www.youtube.com/watch?v={vid}"
            STATE.lamp("chat", "green", "Reading live chat")
            STATE.event("Found your live stream - reading chat")
            log.info("Live stream found: %s (started %s)", vid, time.strftime("%H:%M", time.localtime(self.stream_start)))
            try:
                self._read_chat(vid)
            except Exception as e:  # noqa: BLE001
                log.warning("Chat reader stopped: %s - trying again", e)
                STATE.lamp("chat", "yellow", "Chat reader reconnecting")
            self.video_id = None
            self.stop.wait(10)

    def _read_chat(self, vid):
        try:
            from chat_downloader import ChatDownloader
            chat = ChatDownloader().get_chat(f"https://www.youtube.com/watch?v={vid}", message_types=["text_message"])
            for msg in chat:
                if self.stop.is_set():
                    return
                self.add(time.time(), (msg.get("author") or {}).get("id", "?"), msg.get("message") or "")
        except ImportError:
            raise
        except Exception as e:  # noqa: BLE001
            log.info("chat-downloader failed (%s), trying pytchat", e)
            import pytchat
            chat = pytchat.create(video_id=vid, interruptable=False)
            while chat.is_alive() and not self.stop.is_set():
                for c in chat.get().sync_items():
                    self.add(time.time(), c.author.channelId, c.message)

    # ---------------------------------------------------- counting
    def add(self, t, author, text):
        with STATE.lock:
            if self.cur_bucket_start is None:
                self.cur_bucket_start = t
            self.cur_authors[author] += 1
            self.recent.append((t, self.is_hype(text)))

    def _ticker(self):
        """Closes a 10 s bucket on time (even if chat is silent) and checks hype words every second."""
        c = CFG["chat"]
        while not self.stop.is_set():
            time.sleep(1)
            now = time.time()
            if self.video_id is None:
                continue
            with STATE.lock:
                if self.cur_bucket_start is None:
                    self.cur_bucket_start = now
                while self.recent and now - self.recent[0][0] > c["bucket_seconds"]:
                    self.recent.popleft()
                hype = sum(1 for _, h in self.recent if h)
                total = len(self.recent)
                close = now - self.cur_bucket_start >= c["bucket_seconds"]
                if close:
                    cap = c["max_msgs_per_person"]
                    count = sum(min(n, cap) for n in self.cur_authors.values())
                    raw = sum(self.cur_authors.values())
                    people = len(self.cur_authors)
                    bstart = self.cur_bucket_start
                    self.cur_authors = collections.Counter()
                    self.cur_bucket_start = now
            warm = self.stream_start and now - self.stream_start < c["warmup_minutes"] * 60
            if hype >= c["hype_min_messages"] and total and hype / total >= c["hype_min_share"] \
                    and now - self.last_hype_fire > 20 and not warm:
                self.last_hype_fire = now
                self.on_fire("chat_hype", now - c["delay_seconds"] - 5,
                             {"hype_msgs": hype, "all_msgs": total, "share": round(hype / total, 2)})
            if not close:
                continue
            n_norm = int(c["normal_minutes"] * 60 / c["bucket_seconds"])
            hist = list(self.buckets)[-n_norm:]
            normal = statistics.median(hist) if len(hist) >= 6 else None
            self.buckets.append(count)
            STATE.chat_rate.append((now, raw))
            STATE.chat_rate[:] = STATE.chat_rate[-60:]
            if normal is not None:
                STATE.chat_line = round(max(normal * c["spike_times_normal"], c["spike_min_messages"]), 1)
            if warm or normal is None:
                continue
            if count >= c["spike_min_messages"] and count >= normal * c["spike_times_normal"]:
                self.on_fire("chat_spike", bstart + c["bucket_seconds"] / 2 - c["delay_seconds"], {
                    "messages": raw, "counted": count, "people": people, "normal": normal,
                    "times_normal": round(count / max(normal, 0.5), 1)})


# =================================================================== merge rule
BASE_SCORE = {"game_loud": 0.5, "game_wasted": 1.0, "shout": 1.0, "chat_spike": 1.0, "chat_hype": 1.0, "ai_highlight": 1.5, "ai_talk": 1.0, "hotkey": 1.5, "manual": 1.5, "mark": 1.5}


class Moments:
    """Two triggers within 40 s = one moment. Merge and raise the score."""

    def __init__(self, on_new_moment, on_merge):
        self.on_new = on_new_moment
        self.on_merge = on_merge
        self.recent: list[dict] = []   # {"ts", "job_id"}
        self.lock = threading.Lock()

    def fire(self, kind: str, moment_ts: float, numbers: dict, **extra):
        from .core import gen_stopped
        if gen_stopped():
            log.info("Trigger %s ignored: clip generation is stopped", kind)
            return None
        log_trigger(kind, moment=time.strftime("%H:%M:%S", time.localtime(moment_ts)), **numbers)
        STATE.event(f"Trigger: {kind.replace('_', ' ')}")
        win = CFG["moment"]["merge_seconds"]
        trig = {"type": kind, "ts": moment_ts, "numbers": numbers}
        with self.lock:
            self.recent = [m for m in self.recent if time.time() - m["ts"] < 600]
            for m in self.recent:
                if abs(m["ts"] - moment_ts) <= win:
                    self.on_merge(m["job_id"], trig, **extra)
                    log.info("Merged %s into moment %s", kind, m["job_id"])
                    return m["job_id"]
            jid = self.on_new(kind, moment_ts, trig, **extra)
            self.recent.append({"ts": moment_ts, "job_id": jid})
            return jid
