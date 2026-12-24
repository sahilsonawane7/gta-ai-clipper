"""Smart Crop: decides where the vertical camera looks.

1. Look:   a few frames per second (GPU) -> people + vehicles (torchvision Faster R-CNN, COCO), faces (OpenCV YuNet),
           movement inside every box, camera cuts. Saved per clip (smartcrop.json) so re-renders are instant.
2. Decide: who matters (NOT simply the biggest person): faces turned to the camera, movement, talking (Whisper
           times), the AI's "main action" hint, the chosen priority. The over-the-shoulder player gets less weight.
3. Frame:  per scene (between camera cuts) one framing:
             fill  = 9:16 crop that follows the subject(s)
             wide  = a wider crop (zoomed out) over a blurred copy, when the subjects don't fit in 9:16
             fit   = the whole 16:9 picture over a blurred copy, when even that is not enough
           Never stretched. Faces are never cut in half. Bottom strip (game subtitles / button prompts) and the
           minimap are kept out when possible.
4. Move:   dead zone + zero-phase smoothing (looks ahead = anticipates movement) + a speed limit -> no jumps/jitter.
Camera modes: auto, action, multi, cinematic. Manual: x / y offset, zoom, tracking sensitivity, subject priority.
"""
from __future__ import annotations

import base64
import io
import json
import threading
import time
from pathlib import Path

import numpy as np

from .core import CFG, FFMPEG, ROOT, log
from .listen import run

VERSION = 1
DW, DH = 640, 360                       # detection frame size
VEH = {2, 3, 4, 5, 6, 7, 8, 9}          # COCO: bicycle car motorcycle airplane bus train truck boat
MODES = ["auto", "action", "face", "multi", "cinematic", "manual"]   # manual = you place the frame (mx, my = its centre)
# face = Face Track: the action camera on the most important FACE (YuNet face detector, faces weighted 3x)
PRIORITIES = ["auto", "player", "others", "faces", "vehicles"]
MODELS = ROOT / "assets" / "models"
MAX_SPREAD = 0.62                       # a group wider than half the screen is not framed together
_lock = threading.Lock()
_det = None
_det_used = 0.0
_face = None


def cfg() -> dict:
    return CFG.get("crop", {})


def settings_for(job: dict, override: dict | None = None) -> dict:
    c = cfg()
    s = {"mode": c.get("mode", "auto"), "sensitivity": int(c.get("sensitivity", 50)),
         "priority": c.get("priority", "auto"), "x": 0.0, "y": 0.0, "zoom": 1.0, "mx": 0.5, "my": 0.45,
         # Edit > Camera / crop: free box (ratio unlocked), rotation, smart controls, keyframes
         "lock": True, "bw": None, "bh": None, "rot": 0.0, "smooth": True, "safe": False, "smart": False,
         "stab": False, "keys": []}
    s.update({k: v for k, v in ((job.get("edits") or {}).get("crop") or {}).items() if k in s})
    s.update({k: v for k, v in (override or {}).items() if k in s})
    return clean(s)


def clean(s: dict) -> dict:
    """Validated manual crop settings (used by the API too)."""
    out = {}
    out["mode"] = s.get("mode") if s.get("mode") in MODES else "auto"
    out["priority"] = s.get("priority") if s.get("priority") in PRIORITIES else "auto"
    out["sensitivity"] = int(max(0, min(100, float(s.get("sensitivity", 50)))))
    out["x"] = round(max(-0.4, min(0.4, float(s.get("x", 0)))), 3)
    out["y"] = round(max(-0.3, min(0.3, float(s.get("y", 0)))), 3)
    out["zoom"] = round(max(0.6, min(3.0, float(s.get("zoom", 1)))), 3)     # 3x = the smallest manual box
    out["mx"] = round(max(0.0, min(1.0, float(s.get("mx", 0.5)))), 4)
    out["my"] = round(max(0.0, min(1.0, float(s.get("my", 0.45)))), 4)
    out["lock"] = s.get("lock", True) is not False
    bw, bh = s.get("bw"), s.get("bh")
    if not out["lock"] and bw is not None and bh is not None:      # your own box shape (fractions of the picture)
        out["bw"] = round(max(0.05, min(1.0, float(bw))), 4)
        out["bh"] = round(max(0.05, min(1.0, float(bh))), 4)
    else:
        out["lock"], out["bw"], out["bh"] = True, None, None
    out["rot"] = round(max(-15.0, min(15.0, float(s.get("rot") or 0))), 1)
    for k, d in (("smooth", True), ("safe", False), ("smart", False), ("stab", False)):
        out[k] = bool(s.get(k, d))
    keys = []
    for kf in (s.get("keys") or [])[:60]:                 # camera keyframes (clip seconds), manual camera only
        try:
            keys.append({"t": round(max(0.0, float(kf["t"])), 3), "mx": round(max(0.0, min(1.0, float(kf["mx"]))), 4),
                         "my": round(max(0.0, min(1.0, float(kf["my"]))), 4),
                         "zoom": round(max(0.6, min(3.0, float(kf.get("zoom", 1)))), 3)})
        except (KeyError, TypeError, ValueError):
            continue
    keys.sort(key=lambda k: k["t"])
    out["keys"] = [k for i, k in enumerate(keys) if i == 0 or k["t"] - keys[i - 1]["t"] >= 0.05]
    return out


def box_size(zoom: float, vw: int, vh: int, aspect: float) -> tuple[float, float]:
    """Manual frame size (source pixels, not rounded) for a zoom: same rule as the browser (camRect)."""
    keep = float(cfg().get("keep_height", 0.9))
    ch = min(vh, vh * keep / zoom)
    cw = ch * aspect
    if cw > vw:
        cw = vw
        ch = cw / aspect
    return cw, ch


def ease(a: float) -> float:
    """Keyframe easing (smoothstep): starts and stops gently. The browser uses the same."""
    a = max(0.0, min(1.0, a))
    return a * a * (3 - 2 * a)


def key_at(keys: list[dict], t: float) -> dict:
    """The camera (mx, my, zoom) at clip time t between keyframes."""
    if t <= keys[0]["t"]:
        return dict(keys[0])
    for a, b in zip(keys, keys[1:]):
        if t <= b["t"]:
            e = ease((t - a["t"]) / max(1e-6, b["t"] - a["t"]))
            return {k: a[k] + (b[k] - a[k]) * e for k in ("mx", "my", "zoom")} | {"t": t}
    return dict(keys[-1])


def manual_box(s: dict, vw: int, vh: int, aspect: float) -> tuple[int, int, int, int]:
    """Manual camera: the fixed frame (x, y, w, h in source pixels) centred on mx / my, kept inside the picture."""
    keep = float(cfg().get("keep_height", 0.9))
    if not s.get("lock", True) and s.get("bw"):        # ratio unlocked: your own box (shown inside the Short)
        cw, ch = int(s["bw"] * vw) // 2 * 2, int(s["bh"] * vh) // 2 * 2
    else:
        ch = min(vh, int(vh * keep / s["zoom"])) // 2 * 2
        cw = int(ch * aspect) // 2 * 2
        if cw > vw:
            cw = vw // 2 * 2
            ch = int(cw / aspect) // 2 * 2
    x = int(max(0, min(vw - cw, s["mx"] * vw - cw / 2))) // 2 * 2
    y = int(max(0, min(vh - ch, s["my"] * vh - ch / 2))) // 2 * 2
    return x, y, cw, ch


# ------------------------------------------------------------------ models (loaded once, GPU when there is one)
def _detector():
    global _det
    if _det is None:
        import torch
        from torchvision.models.detection import FasterRCNN_ResNet50_FPN_V2_Weights, fasterrcnn_resnet50_fpn_v2
        torch.hub.set_dir(str(MODELS / "torch"))
        torch.set_num_threads(2)                       # never hog the CPU (live capture runs next to it)
        dev = "cuda" if torch.cuda.is_available() else "cpu"
        m = fasterrcnn_resnet50_fpn_v2(weights=FasterRCNN_ResNet50_FPN_V2_Weights.DEFAULT, box_score_thresh=0.45)
        m.transform.min_size = (540,)                  # enough detail at 640x360, ~2x faster than the default 800
        _det = (m.eval().to(dev), dev)
        log.info("Smart crop: detector loaded on %s", dev.upper())
    return _det


def unload(idle: float) -> bool:
    """Nobody used the detector for this long: it leaves the graphics card (loads again by itself)."""
    global _det
    if _det is None or not _lock.acquire(blocking=False):
        return False
    try:
        if time.time() - _det_used < idle:
            return False
        _det = None
    finally:
        _lock.release()
    import gc

    import torch
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    return True


def _faces_model():
    global _face
    if _face is None:
        import cv2
        p = MODELS / "face_detection_yunet_2023mar.onnx"
        _face = cv2.FaceDetectorYN.create(str(p), "", (DW, DH), 0.6, 0.3, 50) if p.exists() else False
    return _face


# ------------------------------------------------------------------ 1. look
def _grab(raw, start, dur, fps, w, h, gray=False) -> np.ndarray:
    ch = 1 if gray else 3
    r = run([FFMPEG, "-v", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(raw), "-an", "-sn",
             "-vf", f"fps={fps},scale={w}:{h}", "-pix_fmt", "gray" if gray else "rgb24", "-f", "rawvideo", "-"], 300)
    n = len(r.stdout) // (w * h * ch)
    a = np.frombuffer(r.stdout[: n * w * h * ch], dtype=np.uint8)
    return a.reshape(n, h, w) if gray else a.reshape(n, h, w, 3)


def _cuts(raw, start, dur) -> list[float]:
    g = _grab(raw, start, dur, 10, 64, 36, gray=True).astype(np.float32)
    if len(g) < 3:
        return []
    d = np.abs(np.diff(g, axis=0)).mean(axis=(1, 2))
    med = float(np.median(d)) + 1e-3
    out = []
    for i, v in enumerate(d):
        t = round((i + 1) / 10, 2)
        if v > max(28.0, med * 5) and 0.8 < t < dur - 0.8 and (not out or t - out[-1] > 1.5):
            out.append(t)
    return out


def _detect(frames: np.ndarray) -> list[list[dict]]:
    import torch
    m, dev = _detector()
    out = []
    with torch.inference_mode():
        for i in range(0, len(frames), 8):
            b = torch.from_numpy(np.ascontiguousarray(frames[i:i + 8])).to(dev).permute(0, 3, 1, 2).float() / 255
            for r in m(list(b)):
                L = []
                for box, lab, sc in zip(r["boxes"].cpu().numpy(), r["labels"].cpu().numpy(), r["scores"].cpu().numpy()):
                    lab, sc = int(lab), float(sc)
                    if lab == 1 and sc >= 0.55:
                        k = "person"
                    elif lab in VEH and sc >= 0.5:
                        k = "vehicle"
                    else:
                        continue
                    x0, y0, x1, y1 = (float(box[0]) / DW, float(box[1]) / DH, float(box[2]) / DW, float(box[3]) / DH)
                    if y1 - y0 < 0.08 or (x1 - x0) * (y1 - y0) < 0.004:      # far background people
                        continue
                    L.append({"k": k, "b": [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)], "s": round(sc, 3)})
                out.append(L)
    return out


def _detect_faces(frames: np.ndarray) -> list[list[list[float]]]:
    fm = _faces_model()
    if not fm:
        return [[] for _ in frames]
    out = []
    for f in frames:
        _, res = fm.detect(np.ascontiguousarray(f[:, :, ::-1]))
        L = []
        for r in (res if res is not None else []):
            x, y, w, h = (float(v) for v in r[:4])
            L.append([round(x / DW, 4), round(y / DH, 4), round((x + w) / DW, 4), round((y + h) / DH, 4)])
        out.append(L)
    return out


def _iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    i = ix * iy
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
    return i / u if u > 0 else 0


def look(raw, start: float, dur: float, folder: Path) -> dict:
    """Detections for the clip, cached in folder/smartcrop.json (same raw + window = no new work)."""
    key = f"{Path(raw).name}|{start:.2f}|{dur:.2f}|v{VERSION}|{cfg().get('detect_fps', 3)}"
    cache = folder / "smartcrop.json"
    if cache.exists():
        try:
            d = json.loads(cache.read_text(encoding="utf-8"))
            if d.get("key") == key:
                return d
        except Exception:  # noqa: BLE001
            pass
    t0 = time.time()
    fps = float(cfg().get("detect_fps", 3))
    frames = _grab(raw, start, dur, fps, DW, DH)
    with _lock:                                        # one clip at a time on the GPU
        dets = _detect(frames)
        global _det_used
        _det_used = time.time()
    faces = _detect_faces(frames)
    g = frames.astype(np.float32).mean(axis=3)
    diff = np.abs(np.diff(g, axis=0)) if len(g) > 1 else np.zeros((0, DH, DW))
    gm = [float(x.mean()) + 1e-3 for x in diff]
    tid = 0
    prev: list[dict] = []
    for i, L in enumerate(dets):
        for d in L:
            b = d["b"]
            # face that belongs to this person: centre inside the upper half of the box
            fx = [f for f in faces[i] if b[0] <= (f[0] + f[2]) / 2 <= b[2] and b[1] - 0.02 <= (f[1] + f[3]) / 2 <= b[1] + (b[3] - b[1]) * 0.5]
            if fx and d["k"] == "person":
                d["face"] = max(fx, key=lambda f: (f[2] - f[0]) * (f[3] - f[1]))
            if 0 < i <= len(diff):
                x0, y0, x1, y1 = int(b[0] * DW), int(b[1] * DH), max(int(b[2] * DW), int(b[0] * DW) + 1), max(int(b[3] * DH), int(b[1] * DH) + 1)
                d["m"] = round(float(diff[i - 1][y0:y1, x0:x1].mean()) / gm[i - 1], 3)
            best = max(prev, key=lambda p: _iou(p["b"], b), default=None)       # simple IoU tracking
            if best is not None and best["k"] == d["k"] and _iou(best["b"], b) > 0.3 and "used" not in best:
                d["id"] = best["id"]
                best["used"] = 1
            else:
                d["id"] = tid = tid + 1
        for p in prev:
            p.pop("used", None)
        prev = L
    for L in dets:
        for d in L:
            d.pop("used", None)
    # a few small pictures for the live preview on the clip page (1 per second)
    pv = folder / "cropframes"
    pv.mkdir(exist_ok=True)
    for f in pv.glob("*.jpg"):
        f.unlink(missing_ok=True)
    from PIL import Image
    step = max(1, int(round(fps)))
    for i in range(0, len(frames), step):
        Image.fromarray(frames[i]).save(pv / f"{i}.jpg", quality=72)
    d = {"key": key, "fps": fps, "n": len(frames), "dets": dets, "faces": faces, "cuts": _cuts(raw, start, dur),
         "seconds": round(time.time() - t0, 2)}
    cache.write_text(json.dumps(d), encoding="utf-8")
    log.info("Smart crop looked at %d frames in %.1f s (%d with people/vehicles, cuts %s)", len(frames), d["seconds"],
             sum(1 for L in dets if L), d["cuts"])
    return d


# ------------------------------------------------------------------ 2. decide
def _near(d) -> bool:
    """Over-the-shoulder player: huge, touching the bottom of the screen."""
    b = d["b"]
    return d["k"] == "person" and (b[3] - b[1]) > 0.6 and b[3] > 0.93


def _player_vehicle(d) -> bool:
    b = d["b"]
    return d["k"] == "vehicle" and b[3] > 0.8 and 0.2 < (b[0] + b[2]) / 2 < 0.8 and b[2] - b[0] > 0.22


def _weights(look_d, words, focus, prio):
    fps = look_d["fps"]
    tracks: dict[int, list[float]] = {}
    for i, L in enumerate(look_d["dets"]):
        t = i / fps
        talking = any(w["s"] - 0.3 <= t <= w["e"] + 0.3 for w in words)
        for d in L:
            b = d["b"]
            h = b[3] - b[1]
            w = d["s"] * min(h, 0.7)                   # small background people matter less
            near, pveh = _near(d), _player_vehicle(d)
            if near:
                w *= 0.55                               # NOT the biggest person by default
            if d.get("face"):
                w *= 1.7 * (1.25 if talking else 1)    # facing the camera (and talking)
            m = d.get("m", 1)
            w *= (0.6 + 0.4 * min(1.0, m)) * (1 + 0.6 * min(1.0, max(0.0, m - 1)))   # still = less, moving = more
            if d["k"] == "vehicle":
                w *= 1.3 if pveh else 0.7
            for f in focus:                             # the AI said "the main action is here"
                if abs(f["t"] - t) < f["win"] and b[0] - 0.05 <= f["x"] <= b[2] + 0.05:
                    w *= 1.8
            if prio == "player" and (near or pveh or (d["k"] == "person" and abs((b[0] + b[2]) / 2 - 0.5) < 0.12 and h > 0.4)):
                w *= 3
            elif prio == "others" and d["k"] == "person" and not near:
                w *= 2.2
            elif prio == "faces" and d.get("face"):
                w *= 3
            elif prio == "vehicles" and d["k"] == "vehicle":
                w *= 3
            d["w"] = w
            tracks.setdefault(d["id"], []).append(w)
    med = {k: float(np.median(v)) * min(1.0, 0.5 + len(v) / (2 * fps)) for k, v in tracks.items()}
    for L in look_d["dets"]:
        for d in L:
            d["w"] = 0.5 * d["w"] + 0.5 * med[d["id"]]       # whole-track importance keeps it stable


def _range(d) -> tuple[float, float]:
    """The part of a subject that must stay in the picture (x, 0..1)."""
    b = d["b"]
    lo, hi = b[0], b[2]
    if _near(d):                                       # over-the-shoulder: keep the head/shoulders, not the whole body
        c, w = (lo + hi) / 2, (hi - lo)
        lo, hi = c - 0.3 * w, c + 0.3 * w
    if d.get("face"):
        lo, hi = min(lo, d["face"][0] - 0.01), max(hi, d["face"][2] + 0.01)
    return max(0.0, lo), min(1.0, hi)


def _important(L, mode):
    if not L:
        return []
    L = sorted(L, key=lambda d: -d["w"])
    if mode == "action":
        return L[:1]
    top = L[0]["w"]
    # the over-the-shoulder player belongs in the picture when someone else is the focus (they interact)
    cand = [d for d in L if d["w"] >= 0.5 * top or (_near(d) and d is not L[0] and d["w"] >= 0.12 * top)][:4]
    group = [cand[0]]                                  # only a group that can be framed together (interacting)
    for d in cand[1:]:
        rs = [_range(x) for x in group + [d]]
        if max(r[1] for r in rs) - min(r[0] for r in rs) <= MAX_SPREAD:
            group.append(d)
    return group


def _auto_mode(look_d) -> str:
    dets = look_d["dets"]
    n = max(1, len(dets))
    empty = sum(1 for L in dets if not L) / n
    def interacting(L):
        g = _important(L, "multi")
        return len(g) >= 2 and any(d.get("face") or _near(d) for d in g)
    multi = sum(1 for L in dets if interacting(L)) / n
    if empty > 0.6:
        return "cinematic"
    if multi >= 0.4:
        return "multi"
    return "action"


# ------------------------------------------------------------------ 3 + 4. frame and move
def _smooth(xs: np.ndarray, fps: float, tau: float) -> np.ndarray:
    if len(xs) < 2:
        return xs
    a = 1 - np.exp(-1 / (fps * max(0.05, tau)))
    f = xs.copy()
    for i in range(1, len(f)):
        f[i] = f[i - 1] + a * (f[i] - f[i - 1])
    for i in range(len(f) - 2, -1, -1):               # backwards too: zero lag, looks ahead (anticipates)
        f[i] = f[i + 1] + a * (f[i] - f[i + 1])
    return f


def plan(job: dict, folder: Path, raw, start: float, dur: float, info: dict, words: list[dict],
         aspect: float, override: dict | None = None, look_d: dict | None = None) -> dict:
    t_start = time.time()
    s = settings_for(job, override)
    vw, vh = info["width"], info["height"]
    from . import countdown
    if s["mode"] == "manual":                          # you placed the frame (+ keyframes / smart reframe)
        return _manual_plan(job, folder, raw, start, dur, s, vw, vh, aspect, words, look_d, t_start)
    look_d = look_d or look(raw, start, dur, folder)
    fps = look_d["fps"]
    n = look_d["n"]
    shift = (job.get("edits") or {}).get("start", job["window"]["start"]) - job["window"]["start"]
    wdur = job["window"]["end"] - job["window"]["start"]
    focus = []                                         # the AI's hint: pictures were taken at wdur*(k-0.5)/4
    for f in (job.get("ai") or {}).get("focus") or []:
        try:
            k, x = int(f["frame"]), float(f["x"])
        except (KeyError, TypeError, ValueError):
            continue
        if 1 <= k <= 4 and 0 <= x <= 1:
            focus.append({"t": wdur * (k - 0.5) / 4 - shift, "x": x, "win": max(1.5, wdur / 8)})
    face_track = s["mode"] == "face"                   # Face Track = the action camera, faces count 3x
    _weights(look_d, words, focus, "faces" if face_track else s["priority"])
    mode = _auto_mode(look_d) if s["mode"] == "auto" else "action" if face_track else s["mode"]
    u = s["sensitivity"] / 100
    keep = float(cfg().get("keep_height", 0.9))        # bottom strip (game subtitles, prompts) is cut
    ch = min(vh, int(vh * keep / s["zoom"])) // 2 * 2
    cw_fill = int(ch * aspect) // 2 * 2
    if cw_fill > vw:                                    # very wide canvas: limit by width
        cw_fill = vw // 2 * 2
        ch = int(cw_fill / aspect) // 2 * 2
    mm = float(cfg().get("minimap_right", 0.17)) if cfg().get("avoid_minimap", True) else 0.0

    centers, needs, imps = [], [], []
    for i in range(n):
        L = look_d["dets"][i] if i < len(look_d["dets"]) else []
        imp = _important(L, "multi" if mode == "cinematic" else mode)
        imps.append(imp)
        if not imp:
            centers.append(None)
            needs.append(0.0)
            continue
        rs = [_range(d) for d in imp]
        lo, hi = min(r[0] for r in rs), max(r[1] for r in rs)
        if mode == "action":
            d = imp[0]
            c = (d["face"][0] + d["face"][2]) / 2 if d.get("face") else (lo + hi) / 2
        else:
            c = (lo + hi) / 2
        centers.append(c)
        needs.append(hi - lo + 0.07)

    def desired(nd):
        px = nd * vw
        if mode == "action":
            px = px if px <= cw_fill * 1.5 else cw_fill          # one subject: zoom out a little at most
        elif mode == "cinematic":
            px = max(px, vh * 0.95)
        return max(cw_fill, min(vw, px / min(1.0, s["zoom"])))

    cuts = [c for c in look_d["cuts"] if 0 < c < dur]
    joins = countdown.part_bounds(job, start, dur)     # ranking video: every part has its own camera
    cuts = sorted([c for c in cuts if all(abs(c - x) > 0.4 for x in joins)] + joins)
    bounds = [0.0] + cuts + [dur]
    segs = []
    for a, b in zip(bounds, bounds[1:]):
        idx = [i for i in range(n) if a <= i / fps < b] or [min(n - 1, int(a * fps))]
        want = [desired(needs[i]) for i in idx if centers[i] is not None]
        if want:
            cw = float(np.percentile(want, 60))
        else:
            cw = vh * 0.95 if mode == "cinematic" else cw_fill
        if cw <= cw_fill * 1.18:               # only a little wider: thin bars look worse than a tight crop
            layout, cw, sch = "fill", cw_fill, ch
        elif cw >= vw * 0.82:
            layout, cw, sch = "fit", vw, vh
        else:
            layout, cw, sch = "wide", int(cw) // 2 * 2, ch
        cw = int(cw) // 2 * 2
        # vertical: keep the top (heads) and lose the bottom strip; zoomed-in follows the heads
        if sch >= vh:
            y = 0
        else:
            heads = [d["b"][1] + 0.12 * (d["b"][3] - d["b"][1]) for i in idx for d in imps[i]]
            hy = float(np.median(heads)) * vh if heads else vh * 0.35
            y = int(min(vh - sch, max(0, hy - 0.3 * sch if s["zoom"] > 1.05 else 0)))
            y = int(min(vh - sch, max(0, y + s["y"] * vh))) // 2 * 2
        if layout == "fit":
            segs.append({"t0": round(a, 3), "t1": round(b, 3), "layout": "fit", "cw": vw, "ch": vh, "y": 0, "pts": [[0.0, 0]]})
            continue
        # x path
        cs, last = [], None
        for i in idx:
            c = centers[i]
            if c is None:
                c = last if last is not None else 0.5
            last = c
            cs.append(c * vw + s["x"] * vw)
        xs = _move(np.array(cs, dtype=float), cw, fps, u, vw, s["smooth"])
        lo_x = mm * vw if (mm and y + sch > vh * 0.7) else 0.0
        out = []
        for k, i in enumerate(idx):
            x = xs[k]
            # minimap: stay right of it unless the subject is over there
            if lo_x and x < lo_x and all(_range(d)[0] * vw >= lo_x for d in imps[i]):
                x = lo_x
            if s["safe"]:                                  # Keep in Safe Area: subjects not right at the edges
                x = _safe_x(x, cw, [_range(d) for d in imps[i]], vw)
            # never cut an important face in half: move just enough to include it (or to leave it out)
            for d in imps[i]:
                if not d.get("face"):
                    continue
                f0, f1 = d["face"][0] * vw, d["face"][2] * vw
                if f0 < x < f1:
                    x = f0 - 4
                elif f0 < x + cw < f1:
                    x = f1 + 4 - cw
            out.append(x)
        xs = _smooth(np.array(out), fps, 0.25)
        xs = np.clip(xs, 0, vw - cw)
        pts, step = [], max(1, int(round(fps / 2)))       # 2 points per second is plenty after smoothing
        for k in list(range(0, len(idx), step)) + [len(idx) - 1]:
            t = round(idx[k] / fps - a, 2)
            if not pts or t > pts[-1][0]:
                pts.append([max(0.0, t), int(xs[k]) // 2 * 2])
        segs.append({"t0": round(a, 3), "t1": round(b, 3), "layout": layout, "cw": cw, "ch": sch, "y": y, "pts": pts})
    if s["mode"] == "auto":                            # ranking video: a clip you framed by hand keeps your frame in its part
        for a, b, crop, into in countdown.own_framing(job, start, dur):
            ks = crop.get("keys") or []                # keyframes: where they are at the start of this part, then the later ones
            ks = [dict(key_at(ks, into), t=0.0)] + [dict(k, t=k["t"] - into) for k in ks if k["t"] > into + 0.05] if ks else []
            c = clean(dict(crop, smart=False, stab=False, keys=ks))
            part = _manual_plan(job, folder, raw, start, b - a, c, vw, vh, aspect, words, look_d, t_start)["segments"][0]
            segs = sorted([x for x in segs if not (x["t0"] > a - 0.06 and x["t1"] < b + 0.06)] + [dict(part, t0=round(a, 3), t1=round(b, 3))], key=lambda x: x["t0"])
    return {"version": VERSION, "mode": "face" if face_track else mode, "mode_wanted": s["mode"], "settings": s, "segments": segs,
            "look_seconds": look_d.get("seconds", 0), "plan_seconds": round(time.time() - t_start, 2), "vw": vw, "vh": vh,
            "stab": s["stab"]}


def _move(cs: np.ndarray, cw: float, fps: float, u: float, vw: int, smooth: bool = True) -> np.ndarray:
    """Where the camera's left edge goes for these wanted centres: dead zone + zero-lag smoothing + a speed limit.
    Smooth Movement off = a smaller dead zone, quicker and faster camera."""
    dz = cw * (0.16 - 0.12 * u) * (1 if smooth else 0.4)   # dead zone: small moves don't move the camera
    held = cs.copy()
    cur = cs[0]
    for k in range(len(cs)):
        if cs[k] - cur > dz:
            cur = cs[k] - dz
        elif cur - cs[k] > dz:
            cur = cs[k] + dz
        held[k] = cur
    sm = _smooth(held, fps, (1.1 - 0.85 * u) * (1 if smooth else 0.35))
    vmax = vw * (0.22 + 0.38 * u) / fps * (1 if smooth else 2.0)   # px per detection frame
    for k in range(1, len(sm)):
        sm[k] = sm[k - 1] + max(-vmax, min(vmax, sm[k] - sm[k - 1]))
    return sm - cw / 2


def _safe_x(x: float, cw: float, ranges, vw: int, margin: float = 0.07) -> float:
    """Move the frame just enough that the subjects keep a margin from its sides (when they fit at all)."""
    if not ranges:
        return x
    lo, hi = min(r[0] for r in ranges) * vw, max(r[1] for r in ranges) * vw
    m = margin * cw
    if hi - lo > cw - 2 * m:
        return x
    if lo - m < x:
        x = lo - m
    elif hi + m > x + cw:
        x = hi + m - cw
    return x


def zoom_floor(vw: int, vh: int, aspect: float) -> float:
    """Keyframes zoom from here up (below it the frame would not get any bigger)."""
    keep = float(cfg().get("keep_height", 0.9))
    return max(0.6, keep, keep * vh * aspect / vw)


def _manual_plan(job, folder, raw, start, dur, s, vw, vh, aspect, words, look_d, t_start) -> dict:
    """Manual camera: a still frame, or keyframes (eased moves / zooms), or Smart Reframe (your frame, moved just
    enough to keep the action in)."""
    out = {"version": VERSION, "mode": "manual", "mode_wanted": "manual", "settings": s, "look_seconds": 0,
           "vw": vw, "vh": vh, "stab": s["stab"]}
    x, y, cw, ch = manual_box(s, vw, vh, aspect)
    seg = {"t0": 0.0, "t1": round(dur, 3), "layout": "fill" if s["lock"] else "box", "cw": cw, "ch": ch, "y": y,
           "pts": [[0.0, x]], "rot": s["rot"]}
    if s["keys"] and s["lock"]:
        zf = zoom_floor(vw, vh, aspect)
        keys = [dict(k, zoom=max(zf, k["zoom"])) for k in s["keys"]]
        at = [key_at(keys, 0.0)]
        seg["kf"] = {"t": [k["t"] for k in keys], "mx": [k["mx"] for k in keys], "my": [k["my"] for k in keys],
                     "z": [round(k["zoom"], 4) for k in keys], "zmin": round(min(k["zoom"] for k in keys), 4), "ease": True}
        cw0, ch0 = box_size(seg["kf"]["zmin"], vw, vh, aspect)
        seg["cw"], seg["ch"] = int(cw0) // 2 * 2, int(ch0) // 2 * 2
        k0 = at[0]
        c0w, c0h = box_size(k0["zoom"], vw, vh, aspect)
        seg["y"] = int(max(0, min(vh - c0h, k0["my"] * vh - c0h / 2)))
        seg["pts"] = [[0.0, int(max(0, min(vw - c0w, k0["mx"] * vw - c0w / 2)))]]
    elif s["smart"] and s["lock"]:                     # Smart Reframe: your frame, nudged to keep the action inside
        look_d = look_d or look(raw, start, dur, folder)
        fps, n = look_d["fps"], look_d["n"]
        _weights(look_d, words, [], s["priority"])
        u = s["sensitivity"] / 100
        cs = []
        for i in range(n):
            L = look_d["dets"][i] if i < len(look_d["dets"]) else []
            imp = _important(L, "multi")
            want = _safe_x(x, cw, [_range(d) for d in imp], vw, 0.07 if s["safe"] else 0.015) if imp else x
            cs.append(want + cw / 2)
        if cs:
            xs = np.clip(_smooth(_move(np.array(cs, dtype=float), cw, fps, u, vw, s["smooth"]), fps, 0.25), 0, vw - cw)
            pts = []
            for k in list(range(0, n, max(1, int(round(fps / 2))))) + [n - 1]:
                t = round(k / fps, 2)
                if not pts or t > pts[-1][0]:
                    pts.append([max(0.0, t), int(xs[k]) // 2 * 2])
            seg["pts"] = pts
        out["look_seconds"] = look_d.get("seconds", 0)
    out["segments"] = [seg]
    out["plan_seconds"] = round(time.time() - t_start, 2)
    return out


def x_at(seg: dict, t: float) -> float:
    pts = seg["pts"]
    t = t - seg["t0"]
    if t <= pts[0][0]:
        return pts[0][1]
    for (t0, x0), (t1, x1) in zip(pts, pts[1:]):
        if t <= t1:
            return x0 + (x1 - x0) * (t - t0) / max(0.01, t1 - t0)
    return pts[-1][1]


def seg_at(p: dict, t: float) -> dict:
    for s in p["segments"]:
        if s["t0"] <= t < s["t1"]:
            return s
    return p["segments"][-1]


# ------------------------------------------------------------------ ffmpeg graph
def _xexpr(pts) -> str:
    if len(pts) == 1:
        return str(pts[0][1])
    return _pexpr([t for t, _ in pts], [x for _, x in pts])      # flat: no deep if() nesting


def _pexpr(ts, vals) -> str:
    """A flat piecewise-linear expression of t (no deep nesting, any length)."""
    pts = [(t, v) for i, (t, v) in enumerate(zip(ts, vals))
           if i in (0, len(ts) - 1) or not (abs(vals[i - 1] - v) < 1e-6 and abs(vals[i + 1] - v) < 1e-6)]
    if len(pts) == 1 or all(abs(v - pts[0][1]) < 1e-6 for _, v in pts):
        return f"{pts[0][1]}"
    e = [f"lt(t,{pts[0][0]})*{pts[0][1]}"]
    for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
        e.append(f"gte(t,{t0})*lt(t,{t1})*({v0}+({round(v1 - v0, 6)})*(t-{t0})/{round(max(1e-3, t1 - t0), 4)})")
    e.append(f"gte(t,{pts[-1][0]})*{pts[-1][1]}")
    while len(e) > 1:                     # balanced (a+b)+(c+d): ffmpeg's parser gives up on ~100 terms in a row
        e = [f"({e[i]}+{e[i + 1]})" if i + 1 < len(e) else e[i] for i in range(0, len(e), 2)]
    return e[0]


def _eexpr(ts, vals) -> str:
    """Keyframes as an expression of t: hold before the first / after the last, smoothstep between (= ease / key_at).
    One term per keyframe, so it stays short however long the clip is."""
    if len(ts) == 1 or all(abs(v - vals[0]) < 1e-6 for v in vals):
        return f"{vals[0]}"
    e = [f"lt(t,{ts[0]})*{vals[0]}"]
    for t0, v0, t1, v1 in zip(ts, vals, ts[1:], vals[1:]):
        d = round(max(1e-3, t1 - t0), 4)
        if abs(v1 - v0) < 1e-6:
            e.append(f"gte(t,{t0})*lt(t,{t1})*{v0}")
        else:
            u = f"((t-{t0})/{d})"
            e.append(f"gte(t,{t0})*lt(t,{t1})*({v0}+({round(v1 - v0, 6)})*{u}*{u}*(3-2*{u}))")
    e.append(f"gte(t,{ts[-1]})*{vals[-1]}")
    return "+".join(e)


def _crop(s: dict, vw: int, vh: int) -> str:
    """The crop (+ rotation, + keyframed zoom) for a segment."""
    pre = f"rotate={round(s['rot'] * np.pi / 180, 6)}:c=black," if s.get("rot") else ""
    kf = s.get("kf")
    if not kf:
        return f"{pre}crop={s['cw']}:{s['ch']}:'{_xexpr(s['pts'])}':{s['y']}"
    cw, ch = s["cw"], s["ch"]
    ex = _eexpr if kf.get("ease") else _pexpr
    mx, my = ex(kf["t"], kf["mx"]), ex(kf["t"], kf["my"])
    if max(kf["z"]) - min(kf["z"]) > 1e-3:              # zoom changes: scale the picture so the frame has one size
        z = ex(kf["t"], kf["z"])
        pre += (f"scale=w='trunc({vw}*({z})/{kf['zmin']}/2)*2':h='trunc({vh}*({z})/{kf['zmin']}/2)*2'"
                f":eval=frame:flags=bicubic,")
    return f"{pre}crop={cw}:{ch}:'clip(({mx})*iw-{cw / 2},0,iw-{cw})':'clip(({my})*ih-{ch / 2},0,ih-{ch})'"


def _fit(cw: int, ch: int, W: int, H: int, centre: bool) -> tuple[int, int, int, int]:
    """Size + place of a cw x ch picture shown whole inside W x H."""
    if cw / ch >= W / H:
        fw, fh = W, int(W * ch / cw) // 2 * 2
    else:
        fw, fh = int(H * cw / ch) // 2 * 2, H
    xx = (W - fw) // 2
    yy = (H - fh) // 2 if centre else max(0, (H - fh) // 2 - int(H * 0.04))
    return fw, fh, xx, yy


def graph(p: dict, W: int, H: int, fps: int, tail: str) -> str:
    """Video graph for the plan. `tail` = what follows (scale + subtitles), ends in [v]."""
    segs = p["segments"]
    n = len(segs)
    vw, vh = p.get("vw", 1920), p.get("vh", 1080)
    stab = "deshake=rx=32:ry=32," if p.get("stab") else ""      # Stabilize: ffmpeg's one-pass deshake
    g = f"[0:v]fps={fps},{stab}setsar=1" + (f",split={n}" + "".join(f"[i{k}]" for k in range(n)) if n > 1 else "[i0]") + ";"
    for k, s in enumerate(segs):
        tr = f"trim=start={s['t0']}" + (f":end={s['t1']}" if k < n - 1 else "") + ",setpts=PTS-STARTPTS"
        crop = _crop(s, vw, vh)
        if s["layout"] == "fill":
            g += f"[i{k}]{tr},{crop},scale={W}:{H}:flags=lanczos,setsar=1[s{k}];"
        else:                                           # wide / fit / box: the picture whole, over a blurred copy
            fw, fh, xx, yy = _fit(s["cw"], s["ch"], W, H, False)   # a bit above centre, like wide / fit
            g += (f"[i{k}]{tr},split=2[b{k}][f{k}];"
                  f"[b{k}]scale={W // 4}:{H // 4}:force_original_aspect_ratio=increase,crop={W // 4}:{H // 4},"
                  f"boxblur=10:2,eq=brightness=-0.14:saturation=1.1,scale={W}:{H}[bg{k}];"
                  f"[f{k}]{crop},scale={fw}:{fh}:flags=lanczos[fg{k}];"
                  f"[bg{k}][fg{k}]overlay={xx}:{yy},setsar=1[s{k}];")
    if n > 1:
        g += "".join(f"[s{k}]" for k in range(n)) + f"concat=n={n}:v=1:a=0[v0];"
    else:
        g = g.replace("[s0];", "[v0];")
    return g + "[v0]" + tail


# ------------------------------------------------------------------ live preview (no ffmpeg, from the saved frames)
def preview(job: dict, folder: Path, override: dict, aspect: float, count: int = 5) -> dict:
    from PIL import Image, ImageDraw, ImageFilter
    start = job["edits"].get("start", job["window"]["start"])
    end = job["edits"].get("end", job["window"]["end"])
    dur = round(end - start, 2)
    base = job["window"]["start"]
    words = [dict(w, s=w["s"] + base - start, e=w["e"] + base - start) for w in job["edits"].get("captions", job.get("captions", []))]
    p = plan(job, folder, Path(job["raw"]).resolve(), start, dur, job["info"], words, aspect, override)
    if count <= 0:                                     # only the camera path (the page draws the pictures itself)
        return {"mode": p["mode"], "settings": p["settings"], "frames": [], "layouts": [s["layout"] for s in p["segments"]],
                "seconds": p["plan_seconds"], "plan": {"segments": p["segments"], "vw": p["vw"], "vh": p["vh"], "mode": p["mode"]}}
    look_d = look(Path(job["raw"]).resolve(), start, dur, folder)
    fps = look_d["fps"]
    have = sorted(int(f.stem) for f in (folder / "cropframes").glob("*.jpg"))
    ow, oh = (216, int(216 / aspect)) if aspect < 1 else (384, int(384 / aspect))
    vw, vh = p["vw"], p["vh"]
    sx, sy = DW / vw, DH / vh
    frames = []
    for k in range(max(0, count)):
        t = dur * (k + 0.5) / count
        i = min(have, key=lambda j: abs(j / fps - t)) if have else None
        if i is None:
            break
        t = i / fps
        im = Image.open(folder / "cropframes" / f"{i}.jpg").convert("RGB")
        sg = seg_at(p, t)
        x = x_at(sg, t)
        box = (x * sx, sg["y"] * sy, (x + sg["cw"]) * sx, (sg["y"] + sg["ch"]) * sy)
        crop = im.crop(tuple(int(v) for v in box))
        if sg["layout"] == "fill":
            out = crop.resize((ow, oh), Image.LANCZOS)
        else:
            sc = max(ow / DW, oh / DH)
            bg = im.resize((int(DW * sc) + 1, int(DH * sc) + 1)).filter(ImageFilter.GaussianBlur(8))
            bg = bg.crop(((bg.width - ow) // 2, (bg.height - oh) // 2, (bg.width - ow) // 2 + ow, (bg.height - oh) // 2 + oh))
            bg = Image.eval(bg, lambda v: int(v * 0.8))
            fh = int(ow * crop.height / max(1, crop.width))
            bg.paste(crop.resize((ow, max(1, fh)), Image.LANCZOS), (0, max(0, (oh - fh) // 2 - int(oh * 0.04))))
            out = bg
        src = im.copy()
        dr = ImageDraw.Draw(src)
        for d in (look_d["dets"][i] if i < len(look_d["dets"]) else []):
            b = d["b"]
            dr.rectangle((b[0] * DW, b[1] * DH, b[2] * DW, b[3] * DH), outline=(140, 140, 140), width=1)
        dr.rectangle(box, outline=(214, 168, 79), width=3)
        frames.append({"t": round(t, 1), "layout": sg["layout"], "src": _jpg(src.resize((320, 180))), "out": _jpg(out)})
    return {"mode": p["mode"], "settings": p["settings"], "frames": frames,
            "layouts": [s["layout"] for s in p["segments"]], "seconds": p["plan_seconds"],
            # the whole camera path: the page draws the Short live from it while the footage plays
            "plan": {"segments": p["segments"], "vw": vw, "vh": vh, "mode": p["mode"]}}


def _jpg(im) -> str:
    b = io.BytesIO()
    im.save(b, "JPEG", quality=78)
    return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()


# ------------------------------------------------------------------ check (used by the test): who stays visible
def coverage(look_d: dict, path_fn, vw: int) -> dict:
    """path_fn(t) -> (x, cw). Counts how often the important subjects / faces are fully inside the crop."""
    fps = look_d["fps"]
    tot = vis = faces = faces_cut = 0
    for i, L in enumerate(look_d["dets"]):
        imp = [d for d in L if "w" in d and d["w"] >= 0.45 * max(x["w"] for x in L)] if L else []
        x, cw = path_fn(i / fps)
        for d in imp:
            lo, hi = _range(d)
            tot += 1
            vis += lo * vw >= x - 2 and hi * vw <= x + cw + 2
        for d in L:
            if d.get("face"):
                faces += 1
                f0, f1 = d["face"][0] * vw, d["face"][2] * vw
                faces_cut += (f0 < x < f1) or (f0 < x + cw < f1)
    return {"subjects_fully_visible": round(vis / max(1, tot), 3), "subjects": tot, "faces": faces, "faces_cut": faces_cut}
