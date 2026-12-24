"""Where the spoken captions go, per clip, and where the facecam is.

Captions: every kind of video has its usual height, learned from Shorts the app studied (only "kind -> height"
is kept, nothing about the video). For each clip the free heights are compared with what is in the picture:
faces and the main person stay visible. Your own position (editor or style) always wins.
Facecam: a real face that stays in one place near the edge while the game around it changes.
"""
from __future__ import annotations

import json
import statistics
import threading
import time
from pathlib import Path

import numpy as np

from .core import CFG, DATA, log

FILE = DATA / "caption_places.json"
KINDS = {"dialogue": "Story / talking", "action": "Action gameplay", "facecam": "Facecam + gameplay", "ranking": "Ranking / list",
         "meme": "Meme / edit", "tutorial": "Guide"}
USUAL = {"dialogue": 0.66, "action": 0.62, "facecam": 0.47, "ranking": 0.62, "meme": 0.36, "tutorial": 0.66}   # until enough was studied
LOW, HIGH = 0.24, 0.78                                    # under the title box ... above YouTube's own text
_lock = threading.Lock()


# ------------------------------------------------------------------ learned from studied Shorts
def seen() -> list[dict]:
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, list) else []
    except Exception:  # noqa: BLE001
        return []


def learn(kind: str, y, words=None) -> bool:
    """One studied Short: its kind and how high its spoken captions sit (0 = top, 100 = bottom)."""
    try:
        y = float(y)
    except (TypeError, ValueError):
        return False
    if y > 100:                                            # some answers use a 0-1000 scale
        y /= 10
    if kind not in KINDS or not 3 <= y <= 97:             # 0 / -1 = it has no captions
        return False
    with _lock:
        d = (seen() + [{"kind": kind, "y": round(y / 100, 3), "words": words if isinstance(words, int) else None, "at": int(time.time())}])[-300:]
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        tmp.replace(FILE)
    return True


def yours(skip: str = "") -> list[float]:
    """The heights you dragged captions to in the editor (gameplay clips, newest 20)."""
    from . import jobs
    out = []
    for j in jobs.all_jobs():
        e = j.get("edits") or {}
        y = ((e.get("text") or {}).get("cap") or {}).get("y")
        if isinstance(y, (int, float)) and j["id"] != skip and j.get("source") not in ("zztest", "upload") and (e.get("facecam") or {}).get("pos") in (None, "off"):
            out.append(min(HIGH, max(LOW, float(y))))
    return out[:20]


def usual(kind: str, own: list[float] | None = None) -> tuple[float, int]:
    """(height, how many studied Shorts it is based on). Your own placements count most, except for the facecam split."""
    ys = [x["y"] for x in seen() if x.get("kind") == kind]
    base = USUAL.get(kind, 0.62)
    n = len(ys)
    if n >= 2:                                             # a few examples only move the start value a little
        base = (statistics.median(ys) * n + base * 2) / (n + 2)
    if own and len(own) >= 3 and kind != "facecam":        # halfway between your habit and this kind of video
        base = (base + statistics.median(own)) / 2
    return round(min(HIGH, max(LOW, base)), 3), n


# ------------------------------------------------------------------ this clip
def kind_of(job: dict, words: list[dict], dur: float, split: bool) -> str:
    if split:
        return "facecam"
    if job.get("source") == "ranking":
        return "ranking"
    ai, m = job.get("ai") or {}, job.get("moment") or {}
    cat = str(m.get("category") or "").lower()
    if "tutorial" in cat or "guide" in cat:
        return "tutorial"
    spoken = [w for w in words if not str(w.get("w", "")).startswith("*")]
    if len(spoken) / max(dur, 1) >= 1.3 or cat in ("story", "conversation", "dialogue"):
        return "dialogue"
    return "meme" if (cat == "funny" or ai.get("mood") == "funny") and len(spoken) < 8 else "action"


def _seg(plan: dict, t: float) -> dict:
    from . import smartcrop
    return smartcrop.seg_at(plan, t)


def _boxes(plan: dict, look_d: dict, info: dict, W: int, H: int) -> list[list[tuple[float, float, float]]]:
    """Per looked-at picture: (top, bottom, weight) of faces / people in the finished vertical video."""
    from . import smartcrop
    vw, vh, out = info["width"], info["height"], []
    for i in range(look_d["n"]):
        t = i / look_d["fps"]
        s = _seg(plan, t)
        cw, ch, y0 = float(s.get("cw") or vw), float(s.get("ch") or vh), float(s.get("y") or 0)
        try:
            x0 = float(smartcrop.x_at(s, t))
        except Exception:  # noqa: BLE001
            x0 = 0.0
        k = min(W / cw, H / ch)
        top = (H - ch * k) / 2
        rows = []

        def add(b, weight):
            bx0, bx1 = b[0] * vw - x0, b[2] * vw - x0
            if bx1 < cw * 0.12 or bx0 > cw * 0.88:        # outside the middle, where the text is
                return
            a, z = top + (b[1] * vh - y0) * k, top + (b[3] * vh - y0) * k
            if z > 0 and a < H:
                rows.append((a / H, z / H, weight))
        for f in (look_d["faces"][i] if i < len(look_d.get("faces") or []) else []):
            add(f, 4.0)
        for d in (look_d["dets"][i] if i < len(look_d["dets"]) else []):
            b = d["b"]
            if d["k"] == "person":
                add([b[0], b[1], b[2], b[1] + (b[3] - b[1]) * 0.28], 2.2)      # the head
                add(b, 0.35)
            else:
                add(b, 0.3)
        out.append(rows)
    return out


def caption_y(job: dict, words: list[dict], dur: float, plan: dict | None, look_d: dict | None, info: dict,
              W: int, H: int, size: float, split: bool = False) -> dict:
    """-> {"y": 0..1, "kind", "why"}"""
    kind = kind_of(job, words, dur, split)
    own = yours(job.get("id") or "")
    want, n = usual(kind, own)
    why = f"usual height for {KINDS[kind].lower()}" + (f", from {n} studied Shorts" if n >= 2 else "") + (" and your own edits" if own and len(own) >= 3 and kind != "facecam" else "")
    if split or not plan or not look_d or not plan.get("segments") or not words:
        return {"y": round(want, 3), "kind": kind, "why": why}
    rows = _boxes(plan, look_d, info, W, H)
    when = [i for i in range(len(rows)) if any(w["s"] - 0.3 <= i / look_d["fps"] <= w["e"] + 0.3 for w in words)] or range(len(rows))
    half = size * 0.75 / H

    def cost(y):
        hit = 0.0
        for i in when:
            hit += max([w * max(0.0, min(y + half, z) - max(y - half, a)) / (2 * half) for a, z, w in rows[i]] or [0.0])
        return hit / max(1, len(when)) + abs(y - want) * 2.2
    ys = [round(float(v), 3) for v in np.arange(LOW, HIGH + 0.001, 0.02)]
    best = min(ys, key=cost)
    if cost(round(want, 3)) - cost(best) < 0.08:          # no real gain: the usual place
        best = want
    else:
        why += ", moved so faces stay visible"
    return {"y": round(best, 3), "kind": kind, "why": why}


# ------------------------------------------------------------------ facecam
def find_facecam(raw, total: float, info: dict, at: float = 0.0, span: float = 60.0) -> dict | None:
    """{x, y, w, h (0..1), sure} of a webcam picture inside the video, or None. Looks at 24 moments."""
    from . import smartcrop as S
    if info["width"] <= info["height"]:
        return None
    a = max(0.0, min(at, total - span))
    span = min(span, total - a)
    if span < 6:
        return None
    n = 24
    frames = S._grab(raw, a, span, n / span, S.DW, S.DH)
    if len(frames) < 8:
        return None
    with S._lock:
        faces = S._detect_faces(frames)
    groups: list[list[tuple[int, list[float]]]] = []
    for i, L in enumerate(faces):
        for f in L:
            c, w = ((f[0] + f[2]) / 2, (f[1] + f[3]) / 2), f[2] - f[0]
            g = next((g for g in groups if abs(np.median([(b[0] + b[2]) / 2 for _, b in g]) - c[0]) < max(0.035, w * 0.7)
                      and abs(np.median([(b[1] + b[3]) / 2 for _, b in g]) - c[1]) < max(0.05, w * 1.1)), None)
            g.append((i, f)) if g is not None else groups.append([(i, f)])
    best = None
    gray = frames.astype(np.float32).mean(axis=3)
    for g in groups:
        hits = len({i for i, _ in g})
        if hits < 0.6 * len(frames):                       # game characters come and go, a streamer stays
            continue
        f = np.median(np.array([b for _, b in g]), axis=0)
        fw, fh, cx, cy = f[2] - f[0], f[3] - f[1], (f[0] + f[2]) / 2, (f[1] + f[3]) / 2
        if not 0.015 <= fw <= 0.2 or (0.3 < cx < 0.7 and 0.3 < cy < 0.75):      # the middle belongs to the game
            continue
        bw, bh = min(0.42, fw * 3.4), min(0.6, fh * 2.7)
        x, y = cx - bw / 2, cy - bh * 0.45
        # the webcam picture has straight borders that stay in place over its whole side: use them when they are there
        ver = np.median(np.abs(np.diff(gray, axis=2)), axis=0) > 9             # steady edges between columns
        hor = np.median(np.abs(np.diff(gray, axis=1)), axis=0) > 9             # ... and between rows

        def snap(line, lo, hi, guess, size):
            lo, hi = int(max(1, lo * size)), int(min(size - 2, hi * size))
            if hi - lo >= 2:
                k = lo + int(np.argmax(line[lo:hi]))
                if line[k] >= 0.55:
                    return (k + 1) / size, True
            return (0.0 if guess < 0.09 else 1.0 if guess > 0.91 else guess), False
        rows = slice(int(max(0, (cy - fh * 0.8) * S.DH)), int(min(S.DH, (cy + fh * 0.8) * S.DH)))
        cols = slice(int(max(0, (cx - fw * 0.9) * S.DW)), int(min(S.DW, (cx + fw * 0.9) * S.DW)))
        vline, hline = ver[rows].mean(axis=0), hor[:, cols].mean(axis=1)
        L, e1 = snap(vline, cx - fw * 4, cx - fw * 0.75, x, S.DW)
        R, e2 = snap(vline, cx + fw * 0.75, cx + fw * 4, x + bw, S.DW)
        Tp, e3 = snap(hline, cy - fh * 2, cy - fh * 0.6, y, S.DH)
        B, e4 = snap(hline, cy + fh * 0.6, cy + fh * 2.4, y + bh, S.DH)
        L, Tp, R, B = (float(v) for v in (L, Tp, R, B))
        most = (R - L) * info["width"] * 0.77 / info["height"]                  # webcams are 4:3 or wider, never taller
        if B - Tp > most and not (e3 and e4):
            if e3 or Tp == 0:
                B = Tp + most
            elif e4 or B == 1:
                Tp = B - most
            else:
                Tp = max(0.0, cy - most * 0.48)
                B = Tp + most
        out = np.ones((S.DH, S.DW), bool)
        out[int(Tp * S.DH):int(B * S.DH), int(L * S.DW):int(R * S.DW)] = False
        ch = np.abs(np.diff(gray, axis=0)).mean(axis=0)
        moves = float(ch[out].mean())
        near_edge = min(L, 1 - R) < 0.04 or min(Tp, 1 - B) < 0.05
        edges = sum((e1, e2, e3, e4))
        sure = hits / len(frames) * 0.6 + (0.2 if near_edge else 0) + 0.05 * edges
        if moves < 4 or not (near_edge or edges >= 3) or sure < 0.7:
            continue
        if best is None or sure > best["sure"]:
            best = {"x": round(L, 4), "y": round(Tp, 4), "w": round(R - L, 4), "h": round(B - Tp, 4), "sure": round(float(sure), 2)}
    if best:
        log.info("Facecam found in %s: %s", Path(raw).name, best)
    return best


def auto_facecam() -> bool:
    return (CFG.get("render") or {}).get("find_facecam", True) is not False
