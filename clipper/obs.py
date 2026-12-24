"""Talks to OBS over WebSocket. Only listens, and asks OBS to save a replay.
It never changes your scene, stream or encoder settings."""
from __future__ import annotations

import math
import threading
import time
from pathlib import Path

import obsws_python as obsws

from .core import CFG, STATE, log, secret

VIDEO_KINDS = ("dshow_input", "av_capture_input", "v4l2_input", "macos-avcapture")


def _subs_all_low() -> int:
    s = obsws.Subs
    flags = 0
    for n in ("GENERAL", "CONFIG", "SCENES", "INPUTS", "TRANSITIONS", "FILTERS", "OUTPUTS",
              "SCENEITEMS", "MEDIAINPUTS", "VENDORS", "UI"):
        flags |= getattr(s, n, 0)
    return flags


def db(mul: float) -> float:
    return -100.0 if mul <= 1e-5 else 20 * math.log10(mul)


class OBS:
    def __init__(self):
        self.req = None
        self.ev = None
        self.lock = threading.RLock()
        self.connected = False
        self.last_error = ""
        self.on_mic_level = None        # callback(t, db)
        self.on_game_level = None
        self.on_hotkey_save = None      # callback(path)
        self._expect_self_save_until = 0.0
        self._self_save_paths: list[str] = []
        self._stop = threading.Event()

    # ------------------------------------------------------------ connect
    def connect(self) -> bool:
        pw = secret("OBS_PASSWORD")
        host, port = CFG["obs"]["host"], CFG["obs"]["port"]
        try:
            with self.lock:
                self.req = obsws.ReqClient(host=host, port=port, password=pw, timeout=5)
                self.ev = obsws.EventClient(host=host, port=port, password=pw,
                                            subs=_subs_all_low() | obsws.Subs.INPUTVOLUMEMETERS)
                self.ev.callback.register([self.on_input_volume_meters, self.on_replay_buffer_saved,
                                           self.on_replay_buffer_state_changed])
                self.connected = True
                self.last_error = ""
            v = self.req.get_version()
            STATE.lamp("obs", "green", f"Connected (OBS {v.obs_version})")
            log.info("Connected to OBS %s at %s:%s", v.obs_version, host, port)
            return True
        except Exception as e:  # noqa: BLE001
            self.connected = False
            msg = str(e)
            if "refused" in msg.lower() or "10061" in msg:
                msg = "OBS is closed, or its WebSocket server is off (Tools > WebSocket Server Settings)."
            elif "auth" in msg.lower() or "4009" in msg:
                msg = "OBS password is wrong. Fix OBS_PASSWORD in the .env file."
            self.last_error = msg
            STATE.lamp("obs", "red", msg)
            return False

    def disconnect(self):
        self._stop.set()
        for c in (self.ev, self.req):
            try:
                c and c.disconnect()
            except Exception:
                pass
        self.connected = False

    def call(self, name: str, *a, **kw):
        with self.lock:
            if not self.req:
                raise RuntimeError("OBS not connected")
            return getattr(self.req, name)(*a, **kw)

    # ------------------------------------------------------------ events
    def on_input_volume_meters(self, data):
        now = time.time()
        mic, game = (getattr(self, "mic_name", None) or CFG["obs"]["mic_input"]), CFG["obs"]["game_input"]
        for inp in data.inputs:
            name = inp.get("inputName")
            levels = inp.get("inputLevelsMul") or []
            if not levels:
                continue
            peak = max((ch[1] for ch in levels if len(ch) > 1), default=0.0)
            if name == mic and self.on_mic_level:
                self.on_mic_level(now, db(peak))
            elif name == game and self.on_game_level:
                self.on_game_level(now, db(peak))

    def on_replay_buffer_saved(self, data):
        path = data.saved_replay_path
        if time.time() < self._expect_self_save_until:
            self._self_save_paths.append(path)
            self._expect_self_save_until = 0
            return
        # nobody here asked for it -> YOU pressed the Save Replay hotkey
        if self.on_hotkey_save:
            self.on_hotkey_save(path)

    def on_replay_buffer_state_changed(self, data):
        active = getattr(data, "output_active", None)
        if active:
            STATE.lamp("replay", "green", "Replay Buffer ON")
        else:
            STATE.lamp("replay", "red", "Replay Buffer OFF")
            log.warning("Replay Buffer stopped (state %s)", getattr(data, "output_state", "?"))

    # ------------------------------------------------------------ actions
    def save_replay(self, timeout=20.0) -> str | None:
        """Ask OBS to save the replay buffer and return the new file path."""
        self._self_save_paths.clear()
        self._expect_self_save_until = time.time() + timeout
        t0 = time.time()
        self.call("save_replay_buffer")
        while time.time() - t0 < timeout:
            if self._self_save_paths:
                return self._self_save_paths.pop(0)
            time.sleep(0.1)
        try:  # event missed -> ask OBS directly
            return self.call("get_last_replay_buffer_replay").saved_replay_path
        except Exception:
            return None

    def replay_active(self) -> bool:
        return bool(self.call("get_replay_buffer_status").output_active)

    def inputs(self) -> list[dict]:
        return self.call("get_input_list").inputs

    def record_dir(self) -> str:
        return self.call("get_record_directory").record_directory

    def facecam_rect(self) -> dict | None:
        """Where the facecam sits on air, in OBS canvas pixels: {x,y,w,h,canvas_w,canvas_h}."""
        name = getattr(self, "facecam_name", None)          # set by Engine.apply_sources (auto / override)
        if name is None:
            name = CFG["obs"]["facecam_source"]
        if not name:
            return None
        try:
            scene = self.call("get_current_program_scene")
            scene_name = getattr(scene, "current_program_scene_name", None) or scene.scene_name
            vs = self.call("get_video_settings")
            item = self._find_item(scene_name, name, 0)
            if not item:
                return None
            tr = item["sceneItemTransform"]
            w = tr.get("width") or 0
            h = tr.get("height") or 0
            if tr.get("boundsType", "OBS_BOUNDS_NONE") != "OBS_BOUNDS_NONE":
                w, h = tr.get("boundsWidth", w), tr.get("boundsHeight", h)
            x, y = tr.get("positionX", 0), tr.get("positionY", 0)
            align = tr.get("alignment", 5)  # 5 = top-left; 0 = centre
            if align == 0:
                x, y = x - w / 2, y - h / 2
            if not item.get("sceneItemEnabled", True) or w < 10 or h < 10:
                return None
            return {"x": x, "y": y, "w": w, "h": h, "canvas_w": vs.base_width, "canvas_h": vs.base_height}
        except Exception as e:  # noqa: BLE001
            log.warning("Could not read facecam position: %s", e)
            return None

    CAM_KINDS = ("dshow_input", "av_capture_input", "av_capture_input_v2", "v4l2_input", "macos-avcapture")
    MIC_KINDS = ("wasapi_input_capture", "coreaudio_input_capture", "pulse_input_capture", "alsa_input_capture")

    def detect_sources(self) -> dict:
        """READ ONLY: which facecam is visible in the program scene and which mic is not muted, right now."""
        ins = self.inputs()
        names = {i["inputName"]: i.get("inputKind", "") for i in ins}
        scene = self.call("get_current_program_scene")
        scene_name = getattr(scene, "current_program_scene_name", None) or scene.scene_name
        cams = ([CFG["obs"]["facecam_source"]] if CFG["obs"]["facecam_source"] in names else []) + \
               [n for n, k in names.items() if k in self.CAM_KINDS]
        cam = None
        for n in dict.fromkeys(cams):
            it = self._find_item(scene_name, n, 0)
            if it and it.get("sceneItemEnabled", True):
                cam = n
                break
        mics = ([CFG["obs"]["mic_input"]] if CFG["obs"]["mic_input"] in names else []) + \
               [n for n, k in names.items() if k in self.MIC_KINDS]
        mic = None
        for n in dict.fromkeys(mics):
            try:
                muted = self.call("get_input_mute", n).input_muted
            except Exception:  # noqa: BLE001
                muted = False
            if not muted:
                mic = n
                break
        return {"facecam": cam, "mic": mic, "scene": scene_name}

    def streaming(self) -> bool:
        try:
            return bool(self.call("get_stream_status").output_active)
        except Exception:  # noqa: BLE001
            return False

    def _find_item(self, scene_name, source_name, depth):
        if depth > 3:
            return None
        items = self.call("get_scene_item_list", scene_name).scene_items
        for it in items:
            if it.get("sourceName") == source_name:
                tr = self.call("get_scene_item_transform", scene_name, it["sceneItemId"]).scene_item_transform
                it["sceneItemTransform"] = tr
                return it
        for it in items:  # look inside nested scenes (not groups' offsets: keep simple)
            if it.get("inputKind") is None and it.get("sourceType") == "OBS_SOURCE_TYPE_SCENE":
                hit = self._find_item(it["sourceName"], source_name, depth + 1)
                if hit:
                    return hit
        return None

    # ------------------------------------------------------------ watchdog
    def watchdog(self):
        """Keeps the connection alive and the Replay Buffer ON."""
        while not self._stop.is_set():
            if not self.connected:
                if self.connect():
                    STATE.event("Connected to OBS")
            if self.connected:
                try:
                    if self.replay_active():
                        STATE.lamp("replay", "green", "Replay Buffer ON")
                    else:
                        STATE.lamp("replay", "red", "Replay Buffer OFF")
                        if CFG["obs"]["keep_replay_buffer_on"]:
                            try:
                                self.call("start_replay_buffer")
                                log.warning("Replay Buffer was OFF - switched it back ON")
                                STATE.event("Replay Buffer was off - switched it back on")
                            except Exception as e:  # noqa: BLE001
                                log.error("Could not start Replay Buffer: %s (enable it in Settings > Output)", e)
                    if getattr(self, "mic_lamp", None):          # set by Engine.apply_sources
                        STATE.lamp("mic", *self.mic_lamp)
                    else:
                        mic = CFG["obs"]["mic_input"]
                        names = [i["inputName"] for i in self.inputs()]
                        if mic and mic in names:
                            STATE.lamp("mic", "green", mic)
                        else:
                            STATE.lamp("mic", "red", "Mic not set / not found in OBS")
                except Exception as e:  # noqa: BLE001
                    log.warning("Lost OBS connection: %s", e)
                    self.connected = False
                    STATE.lamp("obs", "red", "Lost connection - retrying")
                    STATE.event("OBS connection lost - retrying", "capture_lost")
            self._stop.wait(5)


def wait_file_ready(path: str | Path, timeout=30.0) -> bool:
    """Wait until OBS has finished writing the file (size stops changing)."""
    p = Path(path)
    last, stable, t0 = -1, 0, time.time()
    while time.time() - t0 < timeout:
        if p.exists():
            s = p.stat().st_size
            if s == last and s > 0:
                stable += 1
                if stable >= 3:
                    return True
            else:
                stable = 0
            last = s
        time.sleep(0.25)
    return p.exists()
