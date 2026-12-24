"""Text animation, timing and measured layout for the manual text styles (edits.text).

The SAME rules run in the browser (web/texteditor.js: animAt / wrapText / layoutOf), so the live preview and
the burned-in text match:
  * animations: pop, fade in / out, slide up / down, bounce, typewriter (duration + start delay, ms)
  * timing: title / hook appear + disappear (s), captions shift / stay longer (s)
  * layout mode (line spacing, max lines, padded / rounded boxes, word-by-word box): the text is measured with the
    real font, wrapped like the browser does, every line is placed by itself and the box is drawn as a shape.
Sizes are ASS script pixels (the output size); design values (1080x1920) are scaled with fk by the caller.
"""
from __future__ import annotations

import glob
import os
from functools import lru_cache
from pathlib import Path

ANIMS = ("none", "pop", "fade_in", "fade_out", "slide_up", "slide_down", "bounce", "typewriter")
BG_STYLES = ("none", "solid", "transparent", "rounded", "highlight", "word")
APP_FONTS = Path(__file__).resolve().parent.parent / "assets" / "fonts"


# ------------------------------------------------------------------ animations (same maths as animAt() in the browser)
def anim(v: dict, L: int, X: int, Y: int, H: int, box: bool = False) -> tuple[str, str, tuple[int, int] | None]:
    """(position tag, extra tags, typewriter (delay, duration) or None) for one event of L ms at (X, Y).
    box = the drawn background shape (it is not scaled: it fades in instead)."""
    a = v.get("anim") or "none"
    D, d0 = int(v.get("anim_ms") or 300), int(v.get("anim_delay") or 0)
    pos, tags, tw = f"\\pos({X},{Y})", "", None
    if a == "pop":
        m = d0 + int(0.55 * D)
        tags = (f"\\fade(255,0,0,{d0},{m},{L},{L})" if box else
                f"\\fscx60\\fscy60\\t({d0},{m},\\fscx115\\fscy115)\\t({m},{d0 + D},\\fscx100\\fscy100)")
    elif a == "fade_in":
        tags = f"\\fade(255,0,0,{d0},{d0 + D},{L},{L})"
    elif a == "fade_out":
        e2 = max(0, L - d0)
        tags = f"\\fade(0,0,255,0,0,{max(0, e2 - D)},{e2})"
    elif a in ("slide_up", "slide_down"):
        dy = int(0.05 * H) * (1 if a == "slide_up" else -1)
        pos = f"\\move({X},{Y + dy},{X},{Y},{d0},{d0 + D})"
        tags = f"\\fade(255,0,0,{d0},{d0 + min(D, 200)},{L},{L})"
    elif a == "bounce":
        dy, m, m2 = int(0.06 * H), d0 + int(0.6 * D), d0 + int(0.8 * D)
        pos = f"\\move({X},{Y - dy},{X},{Y},{d0},{m})"
        tags = f"\\fade(255,0,0,{d0},{d0 + int(0.25 * D)},{L},{L})" + \
            ("" if box else f"\\t({m},{m2},\\fscx110\\fscy88)\\t({m2},{d0 + D},\\fscx100\\fscy100)")
    elif a == "typewriter":
        if box:
            tags = f"\\fade(255,0,0,{d0},{d0 + 1},{L},{L})"
        else:
            tw = (d0, D)
    return pos, tags, tw


def typewrite(segments: list[tuple[str, str]], d0: int, D: int) -> str:
    """Letters appear one by one over D ms (after d0). segments = [(override tags, text)]."""
    n = sum(len(t.replace(" ", "")) for _, t in segments) or 1
    out, j = [], 0
    for tags, text in segments:
        if tags:
            out.append("{" + tags + "}")
        for ch in text:
            if ch == " ":
                out.append(" ")
                continue
            t = d0 + int(D * j / n)
            j += 1
            out.append(f"{{\\alpha&HFF&\\t({t},{t + 1},\\alpha&H00&)}}{ch}")
    return "".join(out)


# ------------------------------------------------------------------ fonts + measuring (the browser measures the same font)
@lru_cache(maxsize=1)
def _font_files() -> dict:
    from PIL import ImageFont
    out = {}
    for p in sorted(glob.glob(str(APP_FONTS / "*.ttf"))) + sorted(glob.glob(os.path.expandvars(r"%WINDIR%\Fonts\*.tt[fc]"))) + \
            sorted(glob.glob(os.path.expandvars(r"%WINDIR%\Fonts\*.otf"))):
        try:
            fam, sty = ImageFont.truetype(p, 20).getname()
        except Exception:  # noqa: BLE001
            continue
        out.setdefault((fam, sty), p)
    return out


def font_file(family: str, bold: bool) -> str | None:
    f = _font_files()
    tries = [(family, "Bold"), (family, "Regular")] if bold else [(family, "Regular")]
    if " " in family:                                   # "Arial Black" = family Arial, style Black
        fam, sty = family.rsplit(" ", 1)
        tries.append((fam, sty))
    tries.append((family, "Regular"))
    for k in tries:
        if k in f:
            return f[k]
    return next((p for (fam, _), p in f.items() if fam == family), None)


def _win_k(path: str) -> float | None:
    """units-per-em / (usWinAscent + usWinDescent): libass makes THAT height equal to the ASS font size."""
    import struct
    try:
        with open(path, "rb") as fh:
            data = fh.read(1 << 20)
        off = 0
        if data[:4] == b"ttcf":                         # a collection: its first font (like PIL's default)
            off = struct.unpack(">I", data[12:16])[0]
        n = struct.unpack(">H", data[off + 4:off + 6])[0]
        tabs = {}
        for i in range(n):
            rec = data[off + 12 + 16 * i: off + 28 + 16 * i]
            tabs[rec[:4]] = struct.unpack(">I", rec[8:12])[0]
        upem = struct.unpack(">H", data[tabs[b"head"] + 18:tabs[b"head"] + 20])[0]
        o = tabs[b"OS/2"]
        wa, wd = struct.unpack(">hh", data[o + 74:o + 78])
        return upem / (wa + wd) if wa + wd > 0 else None
    except Exception:  # noqa: BLE001
        return None


@lru_cache(maxsize=64)
def _font(family: str, bold: bool):
    from PIL import ImageFont
    p = font_file(family, bold) or font_file("Arial", bold)
    f = ImageFont.truetype(p, 1000)
    k = _win_k(p)
    if not k:
        a, d = f.getmetrics()
        k = 1000 / (a + d)
    return f, k                                         # k: ASS size -> em size (libass: win ascent + descent = size)


def font_k(family: str, bold: bool = True) -> float:
    """For the browser preview: CSS font-size = ASS size * this."""
    return round(_font(family, bold)[1], 5)


def measure(text: str, family: str, bold: bool, size: float, spacing: float = 0.0) -> float:
    """Width in ASS pixels of text at ASS size `size` (+ letter spacing after every letter, like \\fsp)."""
    f, k = _font(family, bold)
    return f.getlength(text) * size * k / 1000 + spacing * len(text)


def _greedy(widths: list[float], space: float, max_w: float) -> list[list[int]]:
    lines, cur, cw = [], [], 0.0
    for i, w in enumerate(widths):
        if cur and cw + space + w > max_w:
            lines.append(cur)
            cur, cw = [], 0.0
        cw = cw + space + w if cur else w
        cur.append(i)
    if cur:
        lines.append(cur)
    return lines


def wrap(words: list[str], family: str, bold: bool, size: float, spacing: float, max_w: float) -> list[list[int]]:
    """Balanced lines (like text-wrap: balance): the fewest lines, then the narrowest width that keeps that many."""
    widths = [measure(w, family, bold, size, spacing) for w in words]
    space = measure(" ", family, bold, size, spacing)
    lines = _greedy(widths, space, max_w)
    if len(lines) > 1:
        lo, hi = max(widths), max_w
        for _ in range(24):
            mid = (lo + hi) / 2
            if len(_greedy(widths, space, mid)) <= len(lines):
                hi = mid
            else:
                lo = mid
        lines = _greedy(widths, space, hi)
    return lines


def layout(words: list[str], v: dict, size: float, fk: float, max_w: float) -> dict:
    """Lines (+ every word's left offset) at the final size. max_lines: the size shrinks until it fits."""
    fam, bold = v["font"], v.get("weight") != "normal"
    sp = float(v.get("spacing") or 0) * fk
    ml = int(v.get("max_lines") or 0)
    scale = 1.0
    while True:
        s = size * scale
        lines = wrap(words, fam, bold, s, sp, max_w)
        if not ml or len(lines) <= ml or scale < 0.4:
            break
        scale *= 0.9
    space = measure(" ", fam, bold, s, sp)
    out = []
    for ln in lines:
        offs, x = [], 0.0
        for i in ln:
            offs.append(x)
            x += measure(words[i], fam, bold, s, sp) + space
        out.append({"idx": ln, "offs": offs, "w": x - space, "text": " ".join(words[i] for i in ln)})
    return {"size": s, "lines": out, "lh": s, "w": max(ln["w"] for ln in out) if out else 0.0}


def rounded_rect(w: float, h: float, r: float) -> str:
    """ASS drawing (\\p1) of a w x h rectangle with corner radius r, top-left at 0,0."""
    w, h = int(round(w)), int(round(h))
    r = int(max(0, min(r, w / 2, h / 2)))
    if r <= 0:
        return f"m 0 0 l {w} 0 l {w} {h} l 0 {h}"
    c = int(round(r * 0.4477))                          # 1 - 0.5523: the bezier control point from the corner
    return (f"m {r} 0 l {w - r} 0 b {w - c} 0 {w} {c} {w} {r} l {w} {h - r} b {w} {h - c} {w - c} {h} {w - r} {h} "
            f"l {r} {h} b {c} {h} 0 {h - c} 0 {h - r} l 0 {r} b 0 {c} {c} 0 {r} 0")


def bg_visible(v: dict) -> bool:
    """A background box is drawn: Show Background on, a style other than None, opacity above 0.
    Switching it off keeps every background value (colour, opacity, padding, size ...)."""
    return v.get("bg_show", True) is not False and v.get("bg_style") != "none" and float(v.get("bg_op") or 0) > 0


def layout_mode(v: dict) -> bool:
    """These settings need the measured layout (else libass places the text by itself, like before).
    Any visible background ALWAYS uses it: the box then has your own padding / size / corners and never
    grows or shrinks with libass's glyph box when only the font size changes."""
    return bool(bg_visible(v) or (v.get("bg_style") not in (None, "none")) or float(v.get("line_h") or 1) != 1
                or v.get("max_lines") or any(v.get(k) is not None for k in ("pad", "pad_x", "pad_y", "radius", "border_w"))
                or v.get("bg_fit") is False or v.get("_line"))
