"""Cheap picture checks: boring footage (nothing moves), camera cuts, the grey
WASTED/BUSTED style death screen, and a few small frames for Gemini to look at."""
from __future__ import annotations

import io

import numpy as np

from .core import FFMPEG
from .listen import run

W, H = 192, 108


def frames(path, start, dur, fps=4) -> np.ndarray:
    r = run([FFMPEG, "-v", "error", "-ss", f"{start:.2f}", "-t", f"{dur:.2f}", "-i", str(path),
             "-vf", f"fps={fps},scale={W}:{H}", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], 300)
    n = len(r.stdout) // (W * H * 3)
    return np.frombuffer(r.stdout[: n * W * H * 3], dtype=np.uint8).reshape(n, H, W, 3)


def analyse(path, start, dur, fps=4) -> dict:
    f = frames(path, start, dur, fps)
    if len(f) < 3:
        return {"motion": None, "cuts": [], "grey_seconds": 0, "boring": False}
    g = f.astype(np.float32).mean(axis=3)
    diffs = np.abs(np.diff(g, axis=0)).mean(axis=(1, 2))           # per-frame change
    med = float(np.median(diffs))
    cuts = [round((i + 1) / fps, 2) for i, d in enumerate(diffs) if d > max(35.0, med * 6)]
    # saturation per frame: WASTED/BUSTED style screens go almost grey
    mx, mn = f.max(axis=3).astype(np.float32), f.min(axis=3).astype(np.float32)
    sat = ((mx - mn) / np.maximum(mx, 1)).mean(axis=(1, 2))
    bright = g.mean(axis=(1, 2))
    grey = (sat < 0.06) & (bright > 25)
    # longest grey run in seconds
    run_len = best = 0
    best_end = 0
    for i, x in enumerate(grey):
        run_len = run_len + 1 if x else 0
        if run_len > best:
            best, best_end = run_len, i
    grey_at = round((best_end - best + 1) / fps, 2) if best else None
    return {"motion": round(med, 2), "cuts": cuts, "grey_seconds": round(best / fps, 2), "grey_at": grey_at,
            "boring": med < 1.2}


def avoid_cut_at_start(start: float, cuts_rel: list[float], window=1.0) -> float:
    """If the picture jumps (camera cut) right after the clip starts, start after the jump."""
    for c in cuts_rel:
        if 0 < c <= window:
            return round(start + c + 0.05, 2)
    return start


def jpeg_frames(path, start, dur, n=4, width=640) -> list[bytes]:
    from PIL import Image
    out = []
    for i in range(n):
        t = start + dur * (i + 0.5) / n
        r = run([FFMPEG, "-v", "error", "-ss", f"{t:.2f}", "-i", str(path), "-frames:v", "1",
                 "-vf", f"scale={width}:-2", "-f", "image2pipe", "-vcodec", "png", "-"], 60)
        if r.stdout:
            im = Image.open(io.BytesIO(r.stdout)).convert("RGB")
            b = io.BytesIO()
            im.save(b, "JPEG", quality=70)
            out.append(b.getvalue())
    return out
