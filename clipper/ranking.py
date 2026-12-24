"""RANKING: one deterministic order for clips / candidates, used by the rank selector (finished videos, before
anything is rendered) and by the gallery download (save the MP4s of chosen ranks).

Rank != score. Rank 1 = the highest score of that list. Ties are broken the same way every time:
higher score -> higher AI confidence -> earlier in the video / created earlier -> clip id.
"""
from __future__ import annotations

import re


def key(j: dict) -> tuple:
    m = j.get("moment") or {}
    when = j.get("at") if j.get("at") is not None else (j.get("moment_ts") or j.get("created") or 0)
    return (-(j.get("score") if isinstance(j.get("score"), (int, float)) else -1),
            -(m.get("confidence") or 0), float(when), j["id"])


def rank(items: list[dict]) -> list[dict]:
    """Sorted copy with 'rank' (1 = best)."""
    out = sorted(items, key=key)
    return [dict(j, rank=i + 1) for i, j in enumerate(out)]


def group_of(j: dict) -> str:
    """Which finished video / stream a clip belongs to (ranks are counted per video)."""
    return j.get("source_ref") or j.get("source_name") or j.get("stream_url") or j.get("raw") or j.get("source") or ""


def parse(text: str, total: int) -> list[int]:
    """'1-5, 8, 10' -> [1,2,3,4,5,8,10]. 'all' -> every rank. Raises ValueError with a plain message."""
    t = (text or "").strip().lower()
    if not t:
        raise ValueError("Type ranks, e.g. 1-5, 8")
    if t in ("all", "*"):
        return list(range(1, total + 1))
    got: list[int] = []
    for part in re.split(r"[,\s]+", t):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)\s*-\s*(\d+)|(\d+)", part)
        if not m:
            raise ValueError(f"'{part}' is not a rank or a range (use e.g. 1-5, 8)")
        a, b = (int(m.group(1)), int(m.group(2))) if m.group(1) else (int(m.group(3)), int(m.group(3)))
        if a > b:
            a, b = b, a
        if a < 1 or b > total:
            raise ValueError(f"Rank {part} is outside 1-{total}")
        got.extend(range(a, b + 1))
    return sorted(set(got))


def safe_name(rank_no: int, title: str, width: int = 2) -> str:
    t = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", title or "clip")
    t = re.sub(r"[^\w\s\-!'#.,()&]", "", t).strip()[:60] or "clip"
    return f"{rank_no:0{width}d} - {t}.mp4"
