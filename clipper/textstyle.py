"""Manual text position + style for captions, title and hook (per clip, or a default for new clips).

Positions are fractions of the video (0..1), so they are right for any output size.
  cap / hook: (x, y) = the middle of the text line (left / right aligned: its left / right edge)
  title:      (x, y) = the TOP of the title box
Sizes are in pixels of a 1080x1920 Short. Every value is optional: missing = the look's own value.
"""
from __future__ import annotations

import json
import re

from .core import DATA

ELEMENTS = ("cap", "title", "hook")
ANIMS = ("none", "pop", "fade_in", "fade_out", "slide_up", "slide_down", "bounce", "typewriter")
BG_STYLES = ("none", "solid", "transparent", "rounded", "highlight", "word")
STYLES_FILE = DATA / "text_styles.json"
# what a style preset sets (never the position, size or timing: those stay yours)
STYLE_KEYS = ("font", "weight", "color", "hl", "bg", "bg_op", "outline", "outline_color", "shadow", "spacing", "line_h",
              "rot", "max_w", "max_lines", "bg_style", "pad", "radius", "anim", "anim_ms", "anim_delay",
              "bg_show", "pad_x", "pad_y", "bg_fit", "bg_w", "bg_h", "bg_dx", "bg_dy", "border_w", "border_color")
# a caption PRESET carries everything of an element except single-line settings (position, size, look, timing)
PRESET_KEYS = STYLE_KEYS + ("x", "y", "size", "align", "t_shift", "t_extend", "t_in", "t_out")
LINE_ID = re.compile(r"^([cg]\d{1,9}|\d{1,4}|own[a-z0-9]{4,14})$")      # built-in, Gemini, old number, added by you
# built-in reusable styles (Text > Style)
BUILTIN_STYLES = {
    "Gaming Bold": {
        "cap": {"font": "Anton", "weight": "bold", "color": "#FFFFFF", "hl": "#39FF88", "outline": 7, "outline_color": "#000000",
                "shadow": 3, "bg_style": "none", "bg_op": 0, "anim": "pop", "anim_ms": 260, "anim_delay": 0},
        "title": {"font": "Anton", "weight": "bold", "color": "#101010", "bg": "#FFD400", "bg_op": 100, "bg_style": "highlight",
                  "pad": 18, "radius": 12, "outline": 0, "shadow": 0, "anim": "slide_down", "anim_ms": 450, "anim_delay": 0},
        "hook": {"font": "Anton", "weight": "bold", "color": "#FFD400", "outline": 8, "outline_color": "#000000", "shadow": 3,
                 "bg_style": "none", "bg_op": 0, "anim": "bounce", "anim_ms": 550, "anim_delay": 0}},
    "Meme Captions": {
        "cap": {"font": "Impact", "weight": "bold", "color": "#FFFFFF", "hl": "#FFE600", "outline": 9, "outline_color": "#000000",
                "shadow": 0, "bg_style": "none", "bg_op": 0, "anim": "pop", "anim_ms": 200, "anim_delay": 0},
        "title": {"font": "Impact", "weight": "bold", "color": "#000000", "bg": "#FFFFFF", "bg_op": 100, "bg_style": "solid",
                  "pad": 16, "radius": 0, "outline": 0, "shadow": 0, "anim": "pop", "anim_ms": 300, "anim_delay": 0},
        "hook": {"font": "Impact", "weight": "bold", "color": "#FFFFFF", "outline": 10, "outline_color": "#000000", "shadow": 0,
                 "bg_style": "none", "bg_op": 0, "anim": "pop", "anim_ms": 260, "anim_delay": 0}},
    "Clean Subtitles": {
        "cap": {"font": "Segoe UI", "weight": "bold", "color": "#FFFFFF", "hl": "#8FAECC", "outline": 0, "shadow": 0,
                "bg": "#000000", "bg_op": 60, "bg_style": "transparent", "pad": 14, "radius": 10, "anim": "fade_in",
                "anim_ms": 150, "anim_delay": 0},
        "title": {"font": "Segoe UI", "weight": "bold", "color": "#FFFFFF", "bg": "#000000", "bg_op": 60, "bg_style": "rounded",
                  "pad": 18, "radius": 16, "outline": 0, "shadow": 0, "anim": "fade_in", "anim_ms": 300, "anim_delay": 0},
        "hook": {"font": "Segoe UI", "weight": "bold", "color": "#FFFFFF", "outline": 0, "shadow": 0, "bg": "#000000",
                 "bg_op": 60, "bg_style": "rounded", "pad": 16, "radius": 14, "anim": "fade_in", "anim_ms": 250, "anim_delay": 0}},
    "Cinematic": {
        "cap": {"font": "Georgia", "weight": "normal", "color": "#F2F2F2", "hl": "#E8D9B0", "outline": 0, "shadow": 3,
                "spacing": 4, "bg_style": "none", "bg_op": 0, "anim": "fade_in", "anim_ms": 500, "anim_delay": 0},
        "title": {"font": "Georgia", "weight": "normal", "color": "#FFFFFF", "outline": 0, "shadow": 4, "spacing": 8,
                  "bg_style": "none", "bg_op": 0, "anim": "fade_in", "anim_ms": 900, "anim_delay": 0},
        "hook": {"font": "Georgia", "weight": "normal", "color": "#FFFFFF", "outline": 0, "shadow": 4, "spacing": 6,
                 "bg_style": "none", "bg_op": 0, "anim": "fade_in", "anim_ms": 700, "anim_delay": 0}},
    "Minimal": {
        "cap": {"font": "Bahnschrift", "weight": "normal", "color": "#FFFFFF", "hl": "#8FAECC", "outline": 2,
                "outline_color": "#000000", "shadow": 0, "bg_style": "none", "bg_op": 0, "anim": "none"},
        "title": {"font": "Bahnschrift", "weight": "normal", "color": "#FFFFFF", "outline": 2, "outline_color": "#000000",
                  "shadow": 0, "bg_style": "none", "bg_op": 0, "anim": "none"},
        "hook": {"font": "Bahnschrift", "weight": "normal", "color": "#FFFFFF", "outline": 2, "outline_color": "#000000",
                 "shadow": 0, "bg_style": "none", "bg_op": 0, "anim": "none"}},
}
DEFAULT_FILE = DATA / "text_default.json"
# Shorts screen areas that YouTube covers (buttons right, title / channel bottom) - fractions of the video
SAFE = {"left": 90 / 1080, "right": 1 - 170 / 1080, "top": 0.05, "bottom": 0.80}
PRESETS = {"top": 0.12, "upper": 0.30, "centre": 0.50, "lower": 0.66, "bottom": 0.78}
FONTS = ["Anton", "Arial Black", "Impact", "Bahnschrift", "Segoe UI Black", "Segoe UI", "Arial", "Verdana",
         "Trebuchet MS", "Georgia", "Comic Sans MS", "Nirmala UI"]
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _num(v, lo, hi):
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return None


def clean_el(d: dict, name: str) -> dict:
    """Only known keys, valid values, positions inside the safe area."""
    if not isinstance(d, dict):
        return {}
    out = {}
    for k in ("x", "y"):
        if d.get(k) is not None:
            v = _num(d[k], 0, 1)
            if v is not None:
                out[k] = round(v, 4)
    for k, lo, hi in (("size", 16, 320), ("outline", 0, 30), ("shadow", 0, 30), ("bg_op", 0, 100)):
        if d.get(k) is not None:
            v = _num(d[k], lo, hi)
            if v is not None:
                out[k] = round(v, 1)
    for k in ("color", "hl", "bg", "outline_color", "border_color"):
        if isinstance(d.get(k), str) and _HEX.match(d[k]):
            out[k] = d[k].upper()
    if d.get("font") in FONTS:
        out["font"] = d["font"]
    if d.get("weight") in ("bold", "normal"):
        out["weight"] = d["weight"]
    if d.get("align") in ("left", "center", "right"):
        out["align"] = d["align"]
    # typography, background shape, animation + timing (rules in textfx.py and texteditor.js)
    for k, lo, hi, nd in (("spacing", -5, 40, 1), ("line_h", 0.7, 2.5, 2), ("rot", -45, 45, 1), ("max_w", 0.2, 1.0, 3),
                          ("max_lines", 0, 6, 0), ("pad", 0, 80, 1), ("radius", 0, 80, 1),
                          ("anim_ms", 50, 3000, 0), ("anim_delay", 0, 5000, 0),
                          ("pad_x", 0, 120, 1), ("pad_y", 0, 120, 1), ("bg_w", 20, 1080, 0), ("bg_h", 10, 1920, 0),
                          ("bg_dx", -540, 540, 0), ("bg_dy", -960, 960, 0), ("border_w", 0, 20, 1)):
        if d.get(k) is not None:
            v = _num(d[k], lo, hi)
            if v is not None:
                out[k] = int(v) if nd == 0 else round(v, nd)
    for k in ("bg_show", "bg_fit"):                    # switches: off keeps every other value
        if isinstance(d.get(k), bool):
            out[k] = d[k]
    if d.get("anim") in ANIMS:
        out["anim"] = d["anim"]
    if d.get("bg_style") in BG_STYLES:
        out["bg_style"] = d["bg_style"]
    if name in ("title", "hook"):                      # appears / disappears (seconds of the clip)
        for k in ("t_in", "t_out"):
            if d.get(k) is not None:
                v = _num(d[k], 0, 3600)
                if v is not None:
                    out[k] = round(v, 2)
        if out.get("t_out") is not None and out["t_out"] < out.get("t_in", 0) + 0.2:
            out["t_out"] = round(out.get("t_in", 0) + 0.2, 2)
    if name == "cap":                                  # caption timing: earlier / later, stay longer
        for k, lo, hi in (("t_shift", -1.5, 1.5), ("t_extend", 0, 2)):
            if d.get(k) is not None:
                v = _num(d[k], lo, hi)
                if v is not None:
                    out[k] = round(v, 2)
    if name == "cap" and isinstance(d.get("lines"), dict):          # ONE caption line: its own settings (by its id)
        lines = {}
        for lid, p in list(d["lines"].items())[:600]:
            if not (LINE_ID.match(str(lid)) and isinstance(p, dict)):
                continue
            o = clean_el({k: x for k, x in p.items() if k not in ("lines", "t_in", "t_out", "t_shift", "t_extend")}, "line")
            if p.get("hidden") is True:
                o["hidden"] = True
            for k in ("s", "e"):                        # its own start / end (seconds of the clip window)
                v = _num(p.get(k), 0, 36000)
                if v is not None:
                    o[k] = round(v, 2)
            if o.get("s") is not None and o.get("e") is not None and o["e"] < o["s"] + 0.1:
                o["e"] = round(o["s"] + 0.1, 2)
            if ("x" in o) != ("y" in o):                # a position is always both
                o.pop("x", None), o.pop("y", None)
            if o:
                lines[str(lid)] = o
        if lines:
            out["lines"] = lines
    return out


def clean(t) -> dict:
    if not isinstance(t, dict):
        return {}
    return {k: c for k in ELEMENTS if (c := clean_el(t.get(k) or {}, k))}


def default() -> dict:
    try:
        return clean(json.loads(DEFAULT_FILE.read_text(encoding="utf-8")))
    except Exception:  # noqa: BLE001
        return {}


def save_default(t: dict):
    t = clean(t)
    for el in t.values():
        el.pop("lines", None)                       # single-line positions belong to one clip only
    DEFAULT_FILE.write_text(json.dumps(t, indent=1), encoding="utf-8")
    return t


def for_job(job: dict) -> dict:
    """The clip's own text settings over the default for new clips."""
    base = default()
    own = clean((job.get("edits") or {}).get("text") or {})
    out = {}
    for k in ELEMENTS:
        m = dict(base.get(k) or {}, **(own.get(k) or {}))
        if m:
            out[k] = m
    return out


def clamp_point(x: float, y: float, W: int, H: int, align: str = "center", top_anchor: bool = False) -> tuple[int, int]:
    """Keep the text anchor inside the safe area (never under the Shorts buttons / out of the frame)."""
    lo_x, hi_x = SAFE["left"] * W, SAFE["right"] * W
    if align == "left":
        hi_x -= 0.15 * W
    elif align == "right":
        lo_x += 0.15 * W
    lo_y, hi_y = SAFE["top"] * H, SAFE["bottom"] * H - (0.04 * H if top_anchor else 0)
    return int(max(lo_x, min(hi_x, x * W))), int(max(lo_y, min(hi_y, y * H)))


# ------------------------------------------------------------------ your own reusable styles (Text > Style > Save)
def style_only(t: dict) -> dict:
    """What a caption preset carries: typography, position, size, appearance, background, animation, timing
    (+ which texts are shown, key 'show'). Never the settings of single caption lines."""
    show = t.get("show") if isinstance(t, dict) and isinstance(t.get("show"), dict) else None
    t = clean(t)
    out = {k: {a: b for a, b in el.items() if a in PRESET_KEYS} for k, el in t.items() if any(a in PRESET_KEYS for a in el)}
    if show:
        out["show"] = {k: bool(v) for k, v in show.items() if k in ELEMENTS}
    return out


def my_styles() -> list[dict]:
    try:
        d = json.loads(STYLES_FILE.read_text(encoding="utf-8"))
        return [{"name": str(x["name"])[:40], "text": style_only(x.get("text") or {})} for x in d if x.get("name")][:50]
    except Exception:  # noqa: BLE001
        return []


def save_style(name: str, t: dict, replace: bool = False) -> list[dict]:
    """Save your own preset. An existing one with the same name is only replaced when you said so (replace=True)."""
    name = " ".join(str(name or "").split())[:40]
    if not name:
        raise ValueError("Give the style a name")
    if name in BUILTIN_STYLES or name in ("Custom", "Gaming", "Bold Meme"):
        raise ValueError(f"'{name}' is a built-in style - pick another name")
    if not replace and any(x["name"] == name for x in my_styles()):
        raise ValueError(f"You already have a preset called '{name}' - confirm to replace it, or pick another name")
    lst = [x for x in my_styles() if x["name"] != name]
    lst.append({"name": name, "text": style_only(t)})
    STYLES_FILE.write_text(json.dumps(lst[-50:], indent=1), encoding="utf-8")
    return lst


def delete_style(name: str) -> list[dict]:
    lst = [x for x in my_styles() if x["name"] != name]
    STYLES_FILE.write_text(json.dumps(lst, indent=1), encoding="utf-8")
    return lst
