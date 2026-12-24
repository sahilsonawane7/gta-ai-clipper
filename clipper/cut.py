"""CUT: 9:16 (or 16:9 / 1:1 from Settings), 30 fps, H.264/HEVC + AAC, -14 LUFS, word-by-word captions.
No facecam  -> zoomed gameplay over a blurred copy of the game.
Facecam     -> gameplay on top (never showing the facecam box), face on the bottom."""
from __future__ import annotations

import random
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

from .core import CFG, FFMPEG, LOOKS, ROOT, STATE, has_nvidia, log
from .listen import run

W, H = 1080, 1920               # design canvas; set per render from [render] aspect
SAFE_L, SAFE_R = 90, 170        # Shorts buttons sit on the right
EXPORTS = ROOT / "exports"
_nvenc_ok: dict = {}
import threading as _th
_canvas_lock = _th.RLock()      # W/H are shared: one render / preview at a time
CANVAS = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080), "4:5": (1080, 1350)}
_force_short = None             # a video from the Upload page keeps its own size (4K stays 4K)
_force_aspect = None            # one clip's own output shape (Edit > Camera / crop > Aspect ratio) while it renders


def canvas_size(aspect: str | None) -> tuple[int, int]:
    """'9:16' / '16:9' / '1:1' / '4:5' / 'c:<w>:<h>' (your own ratio) -> design size (short side 1080)."""
    a = str(aspect or "")
    if a in CANVAS:
        return CANVAS[a]
    if a.startswith("c:"):
        try:
            _, x, y = a.split(":")
            r = max(0.4, min(2.5, float(x) / float(y)))
            return (1080, int(round(1080 / r / 2)) * 2) if r < 1 else (int(round(1080 * r / 2)) * 2, 1080)
        except (ValueError, ZeroDivisionError):
            pass
    return CANVAS.get(CFG["render"].get("aspect", "9:16"), (1080, 1920))


def clean_aspect(a) -> str | None:
    """A valid per-clip aspect string or None (= the setting in Settings)."""
    a = str(a or "")
    if a in CANVAS:
        return a
    if a.startswith("c:"):
        try:
            _, x, y = a.split(":")
            x, y = float(x), float(y)
            if x > 0 and y > 0 and 0.4 <= x / y <= 2.5:
                return f"c:{x:g}:{y:g}"
        except ValueError:
            pass
    return None


def job_aspect(job: dict | None) -> str:
    return clean_aspect(((job or {}).get("edits") or {}).get("aspect")) or CFG["render"].get("aspect", "9:16")


def set_canvas(aspect: str | None = None):
    """Design size from the aspect setting (all text positions are worked out for this size)."""
    global W, H, SAFE_L, SAFE_R
    W, H = canvas_size(aspect or _force_aspect or CFG["render"].get("aspect", "9:16"))
    k = W / 1080 if H > W else H / 1080
    SAFE_L, SAFE_R = int(90 * k), int((170 if H > W else 90) * k)


class canvas_for:
    """with canvas_for(job_or_aspect): every set_canvas() inside uses that clip's output shape."""
    def __init__(self, job_or_aspect):
        self.short = job_or_aspect.get("out_short") if isinstance(job_or_aspect, dict) else None
        self.a = job_or_aspect if isinstance(job_or_aspect, str) or job_or_aspect is None else job_aspect(job_or_aspect)

    def __enter__(self):
        global _force_aspect, _force_short
        _canvas_lock.acquire()
        self.old, self.old_short = _force_aspect, _force_short
        _force_short = self.short
        _force_aspect = clean_aspect(self.a) or CFG["render"].get("aspect", "9:16")
        set_canvas()
        return self

    def __exit__(self, *exc):
        global _force_aspect, _force_short
        _force_aspect, _force_short = self.old, self.old_short
        set_canvas()
        _canvas_lock.release()


def out_size() -> tuple[int, int]:
    """Final video size: the short side = the export resolution (1080p vertical = 1080x1920)."""
    p = int(_force_short or CFG["render"].get("resolution", 1080))
    short = min(W, H)
    ow, oh = int(W * p / short) // 2 * 2, int(H * p / short) // 2 * 2
    return ow, oh


def export_dir() -> Path:
    v = CFG.get("storage", {}).get("export_dir", "exports")
    return Path(v) if Path(v).is_absolute() else ROOT / v


# ------------------------------------------------------------------ looks
def looks() -> dict[str, dict]:
    out = {}
    for f in sorted(LOOKS.glob("*.toml")):
        with open(f, "rb") as fh:
            d = tomllib.load(fh)
        d["id"] = f.stem
        out[f.stem] = d
    return out


def pick_look(wanted: str | None = None) -> str:
    all_ = looks()
    w = wanted or CFG["render"]["look"]
    if w in all_:
        return w
    return random.choice(list(all_))


def title_bg() -> str:
    """The box behind titles: Settings > Captions (white unless you change it). One clip can have its own colour."""
    import re as _re
    c = str((CFG.get("captions") or {}).get("title_background") or "#FFFFFF")
    return c if _re.fullmatch(r"#[0-9A-Fa-f]{6}", c) else "#FFFFFF"


def ass_color(hex_rgb: str, alpha: int = 0) -> str:
    h = hex_rgb.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def ass_time(t: float) -> str:
    t = max(0.0, t)
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]+")


def esc(t: str) -> str:
    """Safe for the caption file. Emojis are dropped (the caption renderer can't draw them in colour)."""
    t = _EMOJI.sub("", t)
    return " ".join(t.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ").split())


# ------------------------------------------------------------------ captions file
def flag_default(job: dict, name: str):
    """show_title / show_hook when the clip has no own choice: the look decides first, then Settings."""
    lk = looks().get(job.get("look") or CFG["render"].get("look", ""), {})
    return lk.get(name, CFG["render"].get(name, name in ("show_hook", "show_captions")))


def _el_styles(name: str, T: dict, d: dict, fk: float) -> tuple[list[str], int]:
    """ASS styles for one element you changed by hand: the text style (+ a box style under it when it has a
    background). d = the look's values. Returns (style lines, \\an alignment code)."""
    v = dict(d, **{k: x for k, x in T.items() if k not in ("x", "y", "lines")})
    top = name == "Title"
    an = {"left": 7, "center": 8, "right": 9}[v.get("align", "center")] if top else \
        {"left": 4, "center": 5, "right": 6}[v.get("align", "center")]
    bold = 0 if v.get("weight") == "normal" else -1
    size = int(float(v["size"]) * fk)
    col, oc = ass_color(v["color"]), ass_color(v.get("outline_color", "#000000"))
    o_w, sh = int(round(float(v.get("outline", 0)) * fk)), int(round(float(v.get("shadow", 0)) * fk))
    lines = [f"Style: {name}E,{v['font']},{size},{col},{col},{oc},&H80000000,{bold},0,0,0,100,100,1,0,1,{o_w},{sh},{an},{SAFE_L},{SAFE_R},0,1"]
    op = float(v.get("bg_op", 0))
    if op > 0:
        bg = ass_color(v.get("bg", "#000000"), int(255 * (1 - op / 100)))
        lines.append(f"Style: {name}B,{v['font']},{size},&HFF000000,&HFF000000,{bg},&H00000000,{bold},0,0,0,100,100,1,0,3,"
                     f"{max(4, int(14 * fk))},0,{an},{SAFE_L},{SAFE_R},0,1")
    return lines, an


def text_defaults(look: dict, layout: str, auto_y: float | None = None) -> dict:
    """What captions / title / hook look like without manual changes (for the editor). Fractions of the video."""
    with _canvas_lock:
        set_canvas()
        sy, fk = H / 1920, min(W / 1080, H / 1920)
        cc = CFG.get("captions", {})
        if cc.get("override"):
            look = dict(look, font=cc.get("font", look["font"]).removesuffix(" Bold"), font_size=cc.get("font_size", look["font_size"]),
                        text_color=cc.get("text_color", look["text_color"]), highlight_color=cc.get("highlight_color", look["highlight_color"]))
        font = "Nirmala UI" if CFG["streamer"]["caption_script"] == "devanagari" else look["font"]
        if cc.get("override"):
            cap_y = {"upper": 0.30, "middle": 0.50, "lower": 0.693}.get(cc.get("position", "lower"), 0.693)
        elif layout == "split":
            cap_y = (split_parts()[1] / H) if split_parts()[0] == "top" else 0.5
        elif look.get("cap_y"):
            cap_y = float(look["cap_y"])
        else:
            cap_y = 1330 / 1920
        if auto_y:                                      # chosen for this video (place.py)
            cap_y = float(auto_y)
        cx = (W + SAFE_L - SAFE_R) / 2 / W
        n1 = max(1, min(3, CFG["render"]["words_per_caption"])) == 1
        return {"safe": {"left": SAFE_L / W, "right": 1 - SAFE_R / W, "top": 0.05, "bottom": 0.80}, "aspect": W / H,
                "cap": {"x": cx, "y": cap_y, "size": look["font_size"], "font": font, "weight": "bold", "align": "center",
                        "color": look["text_color"], "hl": look["highlight_color"], "outline": look["outline"],
                        "outline_color": look["outline_color"], "shadow": look["shadow"], "bg": "#000000",
                        "bg_op": int(cc.get("background_opacity", 0)) if cc.get("override") else 0,
                        "uppercase": bool(look.get("uppercase")), "one_word": n1,
                        "accent": look.get("accent_color", "#39FF88"), "keyed": look.get("color_mode") == "key"},
                "title": {"x": cx, "y": (170 if layout == "full" else 150) * sy / H, "size": look.get("title_size", 66),
                          "font": font, "weight": "bold", "align": "center", "color": "#101010", "outline": 0,
                          "outline_color": "#000000", "shadow": 0,
                          "bg": title_bg(), "bg_op": 100},
                "hook": {"x": cx, "y": (300 if layout == "split" else 400) * sy / H, "size": int(look["font_size"] * 1.25),
                         "font": font, "weight": "bold", "align": "center",
                         "color": look.get("hook_color", look["highlight_color"]), "outline": look["outline"] + 2,
                         "outline_color": look["outline_color"], "shadow": look["shadow"], "bg": "#000000", "bg_op": 0}}


def clean_captions(caps) -> list[dict]:
    """Captions from the editor: only known fields, sensible times, in order. own = a caption you added yourself."""
    out = []
    for c in (caps if isinstance(caps, list) else [])[:3000]:
        try:
            s, e = round(max(0.0, float(c["s"])), 3), round(float(c["e"]), 3)
            w = " ".join(str(c["w"]).split())[:200]
        except (KeyError, TypeError, ValueError):
            continue
        if not w or not s < e < 36000:                  # (also leaves out nan)
            continue
        d = {k: c[k] for k in ("spk", "key", "p", "l") if isinstance(c.get(k), (str, int, float, bool))}
        if c.get("id"):
            d["id"] = re.sub(r"[^\w-]", "", str(c["id"]))[:40]
        if c.get("own"):
            d["own"] = True
        out.append(dict(d, w=w, s=s, e=e))
    return sorted(out, key=lambda x: x["s"])


def under_own(words: list[dict]) -> list[dict]:
    """While a caption you added is on the screen, the spoken words wait (the same rule as in texteditor.js)."""
    own = [w for w in words if w.get("own")]
    return [w for w in words if w.get("own") or not any(o["s"] - 0.01 <= w["s"] < o["e"] - 0.01 for o in own)] if own else words


def track_flags(job: dict) -> tuple[bool, bool]:
    """(built-in captions shown, Gemini captions shown): chosen in the editor, else as it was set when the clip was made."""
    ed, mode = job.get("edits") or {}, job.get("cap_tracks") or "built"
    ai = bool(ed.get("captions_ai", job.get("captions_ai")))
    if not ai and "show_cap_ai" not in ed:
        mode = "built"                                  # Gemini wrote none: never a clip without its captions because of that
    return bool(ed.get("show_cap_built", mode != "gemini")), bool(ed.get("show_cap_ai", mode != "built"))


def caption_tracks(job: dict, start: float) -> tuple[list[dict], list[dict]]:
    """What is drawn, in clip seconds: (main captions, second captions). The second list is only used when both versions are
    shown: Gemini's lines then get their own height. Captions you added yourself always show. Same rule: texteditor.js tracks()."""
    ed, base = job.get("edits") or {}, job["window"]["start"]
    built, ai = [[dict(w, id=caption_id(w), s=round(w["s"] + base - start, 2), e=round(w["e"] + base - start, 2))
                  for w in ed.get(k, job.get(k)) or []] for k in ("captions", "captions_ai")]
    sb, sa = track_flags(job)
    said = [[w for w in t if not w.get("own")] for t in (built, ai)]
    main = [w for w in built + ai if w.get("own")] + (said[0] if sb else said[1] if sa else [])
    return sorted(main, key=lambda w: w["s"]), said[1] if sb and sa else []


def second_y(y: float, size: float) -> float:
    """The height of Gemini's captions when both versions are shown: above the built-in ones (below them near the top)."""
    d = max(0.09, min(0.25, size * 1.2 / 1000))         # same numbers in texteditor.js secondY()
    return round(y - d if y - d >= 0.2 else y + d, 4)


def make_ass2(path: Path, words: list[dict], second: list[dict], dur: float, look: dict, layout: str, *a, text: dict | None = None,
              toff: float = 0.0, auto_y: float | None = None):
    """make_ass + the second caption version (if any) as its own lines, in the same look."""
    make_ass(path, words, dur, look, layout, *a, text=text, toff=toff, auto_y=auto_y)
    if not second:
        return
    cap = dict((text or {}).get("cap") or {})
    d = text_defaults(look, layout, auto_y)["cap"]
    cap["y"] = second_y(float(cap.get("y", d["y"])), float(cap.get("size", d["size"])))
    p2 = path.with_name("captions2.ass")
    make_ass(p2, second, dur, look, layout, "", "", "", "", None, text={"cap": cap}, toff=toff, auto_y=auto_y)
    styles, ev = [], []
    for ln in p2.read_text(encoding="utf-8").splitlines():
        if ln.startswith("Style: Cap"):
            styles.append("Style: Second" + ln[len("Style: "):])
        elif ln.startswith("Dialogue:"):
            f = ln.split(",", 4)
            if f[3].startswith("Cap"):
                f[3] = "Second" + f[3]
                ev.append(",".join(f))
    s = path.read_text(encoding="utf-8")
    path.write_text(s.replace("\n[Events]", "\n" + "\n".join(styles) + "\n\n[Events]", 1).rstrip("\n") + "\n" + "\n".join(ev) + "\n", encoding="utf-8")
    p2.unlink(missing_ok=True)


def caption_id(w: dict) -> str:
    """Stable id of a caption line = its first word's start in the ORIGINAL clip window (ms). It does not change
    when you trim (times are stored relative to the window) - per-line settings stay with their line."""
    import math
    return str(w.get("id") or f"c{int(math.floor(float(w['s']) * 1000 + 0.5))}")   # same as captionId() in texteditor.js


def make_ass(path: Path, words: list[dict], dur: float, look: dict, layout: str, hook: str, game: str, handle: str,
             title: str = "", key_times: list[float] | None = None, text: dict | None = None, toff: float = 0.0, auto_y: float | None = None):
    """toff = trim start - window start (per-line start / end times are stored relative to the window)."""
    rc = CFG["render"]
    sy, fk = H / 1920, min(W / 1080, H / 1920)          # everything below was designed on 1080x1920
    cc = CFG.get("captions", {})
    box = 0
    if cc.get("override"):                              # Settings > Captions: my own style instead of the look
        look = dict(look, font=cc.get("font", look["font"]).removesuffix(" Bold"),
                    font_size=cc.get("font_size", look["font_size"]),
                    text_color=cc.get("text_color", look["text_color"]),
                    highlight_color=cc.get("highlight_color", look["highlight_color"]))
        box = int(cc.get("background_opacity", 0))
    font = look["font"]
    if CFG["streamer"]["caption_script"] == "devanagari":
        font = "Nirmala UI"
    size = int(look["font_size"] * fk)
    if cc.get("override"):
        cap_y = int({"upper": 0.30, "middle": 0.50, "lower": 0.693}.get(cc.get("position", "lower"), 0.693) * H)
    elif layout == "split":
        cap_y = split_parts()[1] if split_parts()[0] == "top" else int(960 * sy)    # on the seam
    elif look.get("cap_y"):
        cap_y = int(float(look["cap_y"]) * H)
    else:
        cap_y = int(1330 * sy)
    if auto_y:                                          # chosen for this video (place.py)
        cap_y = int(float(auto_y) * H)
    tc, hc, oc = ass_color(look["text_color"]), ass_color(look["highlight_color"]), ass_color(look["outline_color"])
    o_w, sh = max(1, int(look["outline"] * fk)), int(look["shadow"] * fk)
    cap_border = (f"3,{max(4, int(14 * fk))},0" if box else f"1,{o_w},{sh}")
    cap_oc = ass_color("#000000", int(255 * (1 - box / 100))) if box else oc
    hookc = ass_color(look.get("hook_color", look["highlight_color"]))
    T = text or {}
    D = text_defaults(look, layout, auto_y) if T else {}
    extra_styles, AN = [], {}
    for k, nm in (("cap", "Cap"), ("title", "Title"), ("hook", "Hook")):
        if T.get(k):
            st, AN[k] = _el_styles(nm, T[k], D[k], fk)
            extra_styles += st
    capT = T.get("cap") or {}
    if capT:                                            # captions changed by hand: their own colours
        tc = ass_color(capT.get("color", D["cap"]["color"]))
        hc = ass_color(capT.get("hl", D["cap"]["hl"]))
    from .textstyle import clamp_point

    gids: list[str] = []                               # caption line ids (filled when the lines are grouped)

    def line_of(gi: int) -> dict:
        """Your settings for ONE caption line (by its id; old clips: by its number)."""
        L = capT.get("lines") or {}
        return L.get(gids[gi] if gi < len(gids) else "") or L.get(str(gi)) or {}

    def cap_at(gi: int) -> tuple[int, int, str]:
        """Where caption line gi goes (\\pos + style). Unchanged = exactly the old place."""
        if not capT:
            return (W + SAFE_L - SAFE_R) // 2, cap_y, "Cap"
        lo = line_of(gi)
        p = lo if lo.get("x") is not None and lo.get("y") is not None else capT
        x = p.get("x", D["cap"]["x"])
        y = p.get("y", D["cap"]["y"])
        X, Y = clamp_point(x, y, W, H, capT.get("align", "center"))
        return X, Y, "CapE"

    from . import textfx
    V = {k: dict(D[k], **{a: b for a, b in T[k].items() if a != "lines"}) for k in ("cap", "title", "hook") if T.get(k)}

    def fx_tags(v, X, Y):                               # letter spacing + rotation (round the text's anchor)
        t = f"\\fsp{round(float(v['spacing']) * fk, 1)}" if v.get("spacing") else ""
        if v.get("rot"):
            t += f"\\org({X},{Y})\\frz{-float(v['rot']):g}"
        return t

    def margins(v):                                     # Max text width: libass wraps inside these margins
        if not v.get("max_w"):
            return "0,0"
        m = max(0, int((W - float(v["max_w"]) * W) / 2))
        return f"{m},{m}"

    def segs_text(segs):
        return "".join(("{" + tg + "}" if tg else "") + tx for tg, tx in segs)

    def manual_events(kind, st, v, X, Y, an, s, e, segs, words, active, size, layer, legacy_tags, pre=""):
        """One shown text (a caption line / the title / the hook) changed by hand: its events."""
        L = max(1, int(round((e - s) * 1000)))
        if textfx.layout_mode(v):
            return layout_events(kind, st, v, X, Y, s, e, words, active, size, layer, L, pre)
        if v.get("anim"):
            pos, at, tw = textfx.anim(v, L, X, Y, H)
        else:
            pos, at, tw = f"\\pos({X},{Y})", legacy_tags, None
        tag = f"\\an{an}{pos}{at}{fx_tags(v, X, Y)}{pre}"
        body = textfx.typewrite(segs, *tw) if tw else segs_text(segs)
        mg = margins(v)
        out = [f"Dialogue: {layer},{ass_time(s)},{ass_time(e)},{st}E,,{mg},0,,{{{tag}}}{body}"]
        if textfx.bg_visible(v) and not textfx.layout_mode(v):      # (never: a visible box uses the measured layout)
            out.insert(0, f"Dialogue: {max(0, layer - 1)},{ass_time(s)},{ass_time(e)},{st}B,,{mg},0,,{{{tag}}}{body}")
        return out

    def layout_events(kind, st, v, X, Y, s, e, words, active, size, layer, L, pre=""):
        """Measured layout: every line placed by itself (line spacing, max lines), the box drawn as a shape
        (padding, rounded corners) and the word-by-word box. Same numbers as layoutOf() in the browser."""
        max_w = float(v.get("max_w") or (W - SAFE_L - SAFE_R) / W) * W
        lay = textfx.layout(words, v, size, fk, max_w)
        if not lay["lines"]:
            return []
        lh, lsp, n = lay["lh"], float(v.get("line_h") or 1), len(lay["lines"])
        op = float(v.get("bg_op", 0) or 0) if textfx.bg_visible(v) else 0.0
        word_box = v.get("bg_style") == "word"
        if word_box and active is None and kind == "cap" and len(words) == 1:
            active = 0                                  # one word at a time: the box is behind that word
        m_col = re.search(r"\\c&H[0-9A-Fa-f]+&", pre)    # one-word captions: their turn-taking colour
        colour_tag = m_col.group(0) if m_col and not word_box else ""
        pad0 = float(v["pad"]) if v.get("pad") is not None else 14.0
        P = pad0 * fk                                   # word-by-word box padding
        boxed = op > 0 and not word_box
        Px = float(v["pad_x"] if v.get("pad_x") is not None else pad0) * fk if boxed else 0.0
        Py = float(v["pad_y"] if v.get("pad_y") is not None else pad0) * fk if boxed else 0.0
        tw_, th_ = lay["w"], lh * (1 + (n - 1) * lsp)
        if boxed and v.get("bg_fit") is False and v.get("bg_w") and v.get("bg_h"):
            bw, bh = float(v["bg_w"]) * fk, float(v["bg_h"]) * fk          # your own box size: the font never changes it
        else:
            bw, bh = tw_ + 2 * Px, th_ + 2 * Py                            # Auto Fit: around the text + your padding
        al = v.get("align", "center")
        left = X - bw / 2 if al == "center" else X if al == "left" else X - bw
        top = Y if kind == "title" else Y - bh / 2
        rad = float(v.get("radius") or 0) * fk
        rot = f"\\org({X},{Y})\\frz{-float(v['rot']):g}" if v.get("rot") else ""
        sp = f"\\fsp{round(float(v['spacing']) * fk, 1)}" if v.get("spacing") else ""
        t0, t1 = ass_time(s), ass_time(e)
        out = []

        def shape(x, y, w, h, colour, alpha, lyr, r=None):
            pos, at, _ = textfx.anim(v, L, int(round(x)), int(round(y)), H, box=True) if v.get("anim") else (f"\\pos({int(round(x))},{int(round(y))})", "", None)
            out.append(f"Dialogue: {lyr},{t0},{t1},{st}E,,0,0,0,,{{\\an7{pos}{at}{rot}\\bord0\\shad0\\1c{colour}\\1a&H{alpha:02X}&\\p1}}"
                       f"{textfx.rounded_rect(w, h, rad if r is None else r)}{{\\p0}}")
        alpha = int(255 * (1 - op / 100))
        if boxed:
            bx, by = left + float(v.get("bg_dx") or 0) * fk, top + float(v.get("bg_dy") or 0) * fk   # box moved, text stays
            bd = float(v.get("border_w") or 0) * fk
            if bd > 0:                                  # border = a bigger box behind it, in the border colour
                shape(bx - bd, by - bd, bw + 2 * bd, bh + 2 * bd, ass_color(v.get("border_color", "#FFFFFF")), alpha,
                      max(0, layer - 1), rad + bd if rad else 0)
            shape(bx, by, bw, bh, ass_color(v.get("bg", "#000000")), alpha, max(0, layer - 1))
        an = {"center": 5, "left": 4, "right": 6}[al]
        n_chars = sum(len(w) for w in words) or 1
        tw = textfx.anim(v, L, 0, 0, H)[2] if v.get("anim") else None
        j = 0
        hl = ass_color(v.get("hl", "#FFFF00"))
        tc = ass_color(v.get("color", "#FFFFFF"))
        line_tags = ""
        if v.get("_line"):                              # one caption line with its own look: everything as tags
            line_tags = (f"\\fn{v['font']}\\b{0 if v.get('weight') == 'normal' else 1}\\bord{round(float(v.get('outline') or 0) * fk, 1)}"
                         f"\\shad{round(float(v.get('shadow') or 0) * fk, 1)}\\3c{ass_color(v.get('outline_color', '#000000'))}\\c{tc}")
        for i, ln in enumerate(lay["lines"]):
            yc = top + (bh - th_) / 2 + lh / 2 + i * lh * lsp
            xa = left + bw / 2 if al == "center" else left + Px if al == "left" else left + bw - Px
            line_left = xa - ln["w"] / 2 if al == "center" else xa if al == "left" else xa - ln["w"]
            segs = []
            for q, wi in enumerate(ln["idx"]):
                txt = (" " if q else "") + words[wi]
                if active is not None and wi == active:
                    if word_box:
                        ww = textfx.measure(words[wi], v["font"], v.get("weight") != "normal", lay["size"], float(v.get("spacing") or 0) * fk)
                        shape(line_left + ln["offs"][q] - P, yc - lh / 2 - P / 2, ww + 2 * P, lh + P, hl, alpha if op > 0 else 0, max(0, layer - 1))
                        segs.append((f"\\c{tc}", txt))
                    else:
                        segs.append((f"\\c{hl}", txt))
                elif active is not None and q and ln["idx"][q - 1] == active:
                    segs.append((f"\\c{tc}", txt))
                else:
                    segs.append(("", txt))
            if tw:
                d0, Dm = tw
                body, k = [], j
                for tg, tx in segs:
                    if tg:
                        body.append("{" + tg + "}")
                    for ch in tx:
                        if ch == " ":
                            body.append(" ")
                            continue
                        tt = d0 + int(Dm * k / n_chars)
                        k += 1
                        body.append(f"{{\\alpha&HFF&\\t({tt},{tt + 1},\\alpha&H00&)}}{ch}")
                j = k
                body = "".join(body)
            else:
                body = segs_text(segs)
            pos, at, _ = textfx.anim(v, L, int(round(xa)), int(round(yc)), H) if v.get("anim") else (f"\\pos({int(round(xa))},{int(round(yc))})", "", None)
            out.append(f"Dialogue: {layer},{t0},{t1},{st}E,,0,0,0,,{{\\an{an}{pos}{at}{rot}{sp}{line_tags}{colour_tag}\\fs{int(round(lay['size']))}\\q2}}{body}")
        return out

    def cap_line(layer, s, e, gi, body, segs=None, words=None, active=None, fs=None, nxt=None, legacy="", off=0, last=True):
        X, Y, st = cap_at(gi)
        if not capT:
            tag = f"\\pos({X},{Y})"
            return [f"Dialogue: {layer},{ass_time(s)},{ass_time(e)},{st},,0,0,0,,{{{tag}{body[0]}}}{body[1]}"]
        lo = line_of(gi)
        if lo.get("hidden"):                            # this caption line switched off (its text + timing are kept)
            return []
        v = V["cap"]
        own_look = {a: b for a, b in lo.items() if a not in ("x", "y", "hidden", "s", "e")}
        if own_look:                                    # this line's own look over the captions' look
            if fs and own_look.get("size"):
                fs = int(fs * float(own_look["size"]) / float(v["size"]))
            if own_look.get("color"):
                body = (re.sub(r"\\c&H[0-9A-Fa-f]+&", "", body[0]), body[1])
            v = dict(v, **own_look, _line=True)
        if v.get("anim") and (off or not last):     # a caption line = one event per highlighted word: the animation
            v = dict(v, anim_delay=int(v.get("anim_delay") or 0) - off)   # runs once for the whole line,
            if v["anim"] == "fade_out" and not last:                     # the fade out only on its last word
                v["anim"] = "none"
        sh, ext = float(v.get("t_shift") or 0), float(v.get("t_extend") or 0)
        if ext and nxt is not None:
            e = max(e, min(e + ext, nxt))
        s, e = max(0.0, s + sh), max(0.05, e + sh)
        if lo.get("s") is not None:                     # this line's own start / end (window seconds -> clip seconds)
            S = float(lo["s"]) - toff
            s = S if not off else max(s, S)
        if lo.get("e") is not None:
            E = float(lo["e"]) - toff
            e = E if last else min(e, E)
        if e <= s:
            return []
        return manual_events("cap", "Cap", v, X, Y, AN["cap"], s, e, segs or [("", body[1])], words or body[1].split(" "),
                             active, fs or float(v["size"]) * fk, 1, legacy, pre=body[0])
    hdr = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font},{size},{tc},{tc},{cap_oc},&H80000000,-1,0,0,0,100,100,1,0,{cap_border},5,{SAFE_L},{SAFE_R},0,1
Style: Hook,{font},{int(size*1.25)},{hookc},{hookc},{oc},&H80000000,-1,0,0,0,100,100,2,0,1,{o_w + 2},{sh},5,{SAFE_L},{SAFE_R},0,1
Style: Tag,Arial Black,{int(40 * fk)},&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,3,{int(10 * fk)},0,7,0,0,0,1
Style: Title,{font},{int(look.get('title_size', 66) * fk)},&H00101010,&H00101010,{ass_color(title_bg())},&H00000000,-1,0,0,0,100,100,0,0,3,{int(16 * fk)},0,8,{SAFE_L},{SAFE_R},0,1
Style: Handle,Arial Black,{int(44 * fk)},&H30FFFFFF,&H30FFFFFF,&H70000000,&H00000000,-1,0,0,0,100,100,1,0,1,{max(1, int(3 * fk))},0,5,0,0,0,1
{chr(10).join(extra_styles)}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    up = (lambda s: s.upper()) if look.get("uppercase") else (lambda s: s)
    # group 2-3 words; also break on a pause or when the speaker changes
    n = max(1, min(3, rc["words_per_caption"]))
    groups, cur = [], []
    for w in under_own(words):
        if cur and (len(cur) >= n or w.get("own") or cur[-1].get("own") or w["s"] - cur[-1]["e"] > 0.6 or w.get("spk") != cur[-1].get("spk")):
            groups.append(cur)
            cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    gids[:] = [caption_id(g[0]) for g in groups]
    hs = look.get("highlight_scale", 110)
    cx = (W + SAFE_L - SAFE_R) // 2
    if n == 1:
        # one big word / tag at a time, colours take turns, a little pop (top GTA 6 Shorts style)
        cycle = [hc, tc, ass_color(look.get("accent_color", "#39FF88"))]
        keyed = look.get("color_mode") == "key"         # reference style: white, *action* on a real moment = green
        green = set()
        if keyed:                                      # for every real moment: the nearest *action* word (within 3 s)
            stars = [i for i, g in enumerate(groups) if g[0]["w"].lstrip().startswith("*")]
            for kt in key_times or []:
                near = [(min(abs(groups[i][0]["s"] - kt), abs(groups[i][0]["e"] - kt)), i) for i in stars]
                near = [x for x in near if x[0] <= 3.0]
                if near:
                    green.add(min(near)[1])
        k = 0
        for gi, g in enumerate(groups):
            w = g[0]
            t = esc(up(w["w"]))
            if not t:
                continue
            if keyed:
                col = hc if (gi in green or w.get("key")) else tc
            else:
                col = cycle[k % 3]
            e = groups[gi + 1][0]["s"] if gi + 1 < len(groups) else w["e"] + 0.3
            e = min(max(e, w["s"] + 0.15), w["e"] + 0.6)
            if w.get("own"):                          # your own caption: exactly the time you chose
                e = min(e, w["e"])
            big = int(size * 1.35)                    # one word at a time -> make it BIG
            fs = big if len(t) <= 10 else int(big * 0.75) if len(t) <= 18 else int(big * 0.6)
            if capT:
                fs = int(fs * float(capT.get("size", D["cap"]["size"])) / float(D["cap"]["size"]))
            pop = f"\\fscx80\\fscy80\\t(0,90,\\fscx{hs}\\fscy{hs})\\t(90,170,\\fscx100\\fscy100)"
            nxt = groups[gi + 1][0]["s"] if gi + 1 < len(groups) else None
            if capT:      # captions changed by hand: the colour + size here, the animation from the settings
                ev += cap_line(1, w["s"], e, gi, (f"\\c{col}\\fs{fs}", t), segs=[("", t)], words=[t], fs=fs, nxt=nxt,
                               legacy=pop)
            else:
                ev += cap_line(1, w["s"], e, gi, (f"\\c{col}\\fs{fs}" + pop, t))
            k += 1
        groups = []
    for gi, g in enumerate(groups):
        g_end = g[-1]["e"] + (0 if g[-1].get("own") else 0.25)
        if gi + 1 < len(groups):
            g_end = min(g_end, groups[gi + 1][0]["s"])
        for i, w in enumerate(g):
            s = w["s"]
            e = g[i + 1]["s"] if i + 1 < len(g) else g_end
            if e <= s:
                e = s + 0.05
            parts, segs = [], []
            for j, x in enumerate(g):
                t = esc(up(x["w"]))
                if j == i:
                    parts.append(f"{{\\c{hc}\\fscx{hs}\\fscy{hs}}}{t}{{\\c{tc}\\fscx100\\fscy100}}")
                    segs.append((f"\\c{hc}\\fscx{hs}\\fscy{hs}", (" " if j else "") + t))
                else:
                    parts.append(t)
                    segs.append((f"\\c{tc}\\fscx100\\fscy100" if j == i + 1 else "", (" " if j else "") + t))
            last = i + 1 == len(g)
            nxt = (groups[gi + 1][0]["s"] if gi + 1 < len(groups) else None) if last else None
            ev += cap_line(1, s, e, gi, ("", " ".join(parts)), segs=segs, words=[esc(up(x["w"])) for x in g], active=i, nxt=nxt,
                             off=int(round((s - g[0]["s"]) * 1000)), last=last)
    if title and T.get("title"):
        tt, v = T["title"], V["title"]
        X, Y = clamp_point(tt.get("x", D["title"]["x"]), tt.get("y", D["title"]["y"]), W, H, tt.get("align", "center"), top_anchor=True)
        s0 = max(0.0, min(dur, float(v.get("t_in") or 0)))
        e0 = min(dur, float(v["t_out"])) if v.get("t_out") is not None else dur
        if e0 > s0:
            txt = esc(title)
            ev += manual_events("title", "Title", v, X, Y, AN["title"], s0, e0, [("", txt)], txt.split(" "), None,
                                float(v["size"]) * fk, 5, "\\fad(200,0)", pre="\\q0")
    elif title:
        ty = int((170 if layout == "full" else 150) * sy)
        ev.append(f"Dialogue: 4,{ass_time(0)},{ass_time(dur)},Title,,0,0,0,,{{\\pos({(W + SAFE_L - SAFE_R)//2},{ty})\\q0\\fad(200,0)}}{esc(title)}")
    if hook and T.get("hook"):
        hk, v = T["hook"], V["hook"]
        X, Y = clamp_point(hk.get("x", D["hook"]["x"]), hk.get("y", D["hook"]["y"]), W, H, hk.get("align", "center"))
        s0 = max(0.0, min(dur, float(v.get("t_in") or 0)))
        e0 = min(dur, float(v["t_out"])) if v.get("t_out") is not None else min(dur, float(rc["hook_seconds"]))
        if e0 > s0:
            txt = esc(hook.upper())
            ev += manual_events("hook", "Hook", v, X, Y, AN["hook"], s0, e0, [("", txt)], txt.split(" "), None,
                                float(v["size"]) * fk, 3, "\\fad(0,200)\\t(0,180,\\fscx112\\fscy112)\\t(180,360,\\fscx100\\fscy100)")
    elif hook:
        hy = int((300 if layout == "split" else 400) * sy)
        ev.append(f"Dialogue: 2,{ass_time(0)},{ass_time(rc['hook_seconds'])},Hook,,0,0,0,,"
                  f"{{\\pos({(W + SAFE_L - SAFE_R)//2},{hy})\\fad(0,200)\\t(0,180,\\fscx112\\fscy112)\\t(180,360,\\fscx100\\fscy100)}}{esc(hook.upper())}")
    if game:
        ev.append(f"Dialogue: 3,{ass_time(0)},{ass_time(rc['game_tag_seconds'])},Tag,,0,0,0,,{{\\pos({int(70 * W / 1080)},{int(250 * sy)})\\fad(150,250)}}{esc(game.upper())}")
    if handle:
        hdl_y = int(float(rc.get("watermark_y", 80)) / 100 * H)
        cap_now = int(float(capT["y"]) * H) if capT.get("y") is not None else cap_y
        half = 0.55 * float(capT.get("size") or size / fk) * fk + 34 * fk            # half a caption line + half the handle + air
        if words and abs(cap_now - hdl_y) < half:       # never on the captions: just below them, or above when there is no room
            hdl_y = int(cap_now + half) if cap_now + half <= 0.885 * H else max(int(0.1 * H), int(cap_now - half))
        ev.append(f"Dialogue: 0,{ass_time(0)},{ass_time(dur)},Handle,,0,0,0,,{{\\pos({(W + SAFE_L - SAFE_R)//2},{hdl_y})}}{esc(handle)}")
    path.write_text(hdr + "\n".join(ev) + "\n", encoding="utf-8")


# ------------------------------------------------------------------ layouts
def face_in_video(face: dict, vw: int, vh: int) -> tuple[int, int, int, int]:
    sx, sy = vw / face["canvas_w"], vh / face["canvas_h"]
    x, y = max(0, face["x"] * sx), max(0, face["y"] * sy)
    w, h = min(vw - x, face["w"] * sx), min(vh - y, face["h"] * sy)
    return int(x), int(y), int(w), int(h)


def game_crop_avoiding(vw, vh, face, aspect) -> tuple[int, int, int, int]:
    """Biggest crop with this aspect that does NOT touch the facecam box, as central as possible."""
    fx, fy, fw, fh = face
    pad = 6
    best = None
    for k in range(100, 39, -5):
        ch = int(vh * k / 100) // 2 * 2
        cw = int(ch * aspect) // 2 * 2
        if cw > vw:
            cw = vw // 2 * 2
            ch = int(cw / aspect) // 2 * 2
        cands = []
        for y in sorted({0, (vh - ch) // 2, vh - ch}):
            for x in range(0, vw - cw + 1, 8):
                if x + cw <= fx - pad or x >= fx + fw + pad or y + ch <= fy - pad or y >= fy + fh + pad:
                    d = abs((x + cw / 2) - vw / 2) + abs((y + ch / 2) - vh / 2)
                    cands.append((d, x, y))
        if cands:
            _, x, y = min(cands)
            best = (x, y, cw, ch)
            break
    if not best:  # facecam covers everything?? fall back to centre
        ch = vh // 2 * 2
        cw = int(ch * aspect) // 2 * 2
        best = ((vw - cw) // 2, 0, cw, ch)
    return best


def face_crop(face, vw, vh, aspect) -> tuple[int, int, int, int]:
    x, y, w, h = face
    if w / h > aspect:
        nw = int(h * aspect)
        x += (w - nw) // 2
        w = nw
    else:
        nh = int(w / aspect)
        y += (h - nh) // 2
        h = nh
    return x // 2 * 2, y // 2 * 2, max(2, w // 2 * 2), max(2, h // 2 * 2)


def zoom_expr(shout_ranges: list[tuple[float, float]]) -> str:
    if not shout_ranges:
        return "1"
    conds = "+".join(f"between(in_time,{a:.2f},{b:.2f})" for a, b in shout_ranges[:6])
    return f"if(gt({conds},0),1.18,1)"


def action_path(raw, start: float, dur: float, vw: int, crop_w: int, step: float = 2.0) -> list[tuple[float, int]]:
    """Where is the action? Finds where the picture moves most (left/right) and returns smooth
    crop positions (time, x) every `step` seconds. Static HUD/minimap barely moves, so it's ignored."""
    import numpy as np
    from .vision import frames
    fps = 4
    f = frames(raw, start, dur, fps)
    max_x = vw - crop_w
    centre = max_x / 2
    if len(f) < 3:
        return [(0.0, int(centre))]
    g = f.astype(np.float32).mean(axis=3)
    diff = np.abs(np.diff(g, axis=0))                     # (n-1, H, W) movement
    diff[:, :, :6] = 0; diff[:, :, -6:] = 0               # ignore borders
    col = diff.sum(axis=1)                                # movement per column
    W_small = g.shape[2]
    xs = np.arange(W_small)
    pts = []
    n_steps = max(1, int(np.ceil(dur / step)))
    prev = centre
    for k in range(n_steps + 1):
        a, b = int(k * step * fps), int((k + 1) * step * fps)
        e = col[a:b].sum(axis=0) if a < len(col) else None
        if e is None or e.sum() < 50:
            cx = prev
        else:
            m = (e * xs).sum() / e.sum() / W_small            # 0..1 where the movement is
            cx = 0.7 * (m * vw - crop_w / 2) + 0.3 * centre   # lean to the action, keep a bit of centre
        cx = max(0.0, min(max_x, cx))
        limit = vw * 0.12 * step                              # pan slowly: max 12% of the width per second
        cx = prev + max(-limit, min(limit, cx - prev)) if k else cx
        pts.append((round(min(dur, k * step), 2), int(cx)))
        prev = cx
    return pts


def crop_x_expr(pts: list[tuple[float, int]]) -> str:
    """Smooth pan between the points: piecewise straight lines over time. Flat (a sum of terms, no
    nesting): ffmpeg refuses deeply nested if() chains on long clips."""
    if len(pts) == 1:
        return str(pts[0][1])
    from .smartcrop import _pexpr
    return _pexpr([t for t, _ in pts], [x for _, x in pts])


# our own fonts (Anton, OFL) + all Windows fonts (found through the system font provider)
FONTS_DIR = "fontsdir='" + str(Path(__file__).resolve().parent.parent / "assets" / "fonts").replace("\\", "/").replace(":", "\\:") + "'"


FACECAM_DEFAULT = ROOT / "data" / "facecam_default.json"


def facecam_default() -> dict | None:
    """Edit > Facecam > 'Use for new clips': where the webcam sits in the stream picture + face on top / bottom."""
    try:
        import json as _json
        d = _json.loads(FACECAM_DEFAULT.read_text(encoding="utf-8"))
        return d if d.get("pos") in ("top", "bottom") else None
    except Exception:  # noqa: BLE001
        return None


def split_parts(pos: str | None = None) -> tuple[str, int]:
    """Facecam split: ("top", face height) = face on top like the reference style, or ("bottom", H/2) = old layout.
    pos = this clip's own choice (Edit > Facecam), else Settings."""
    pos = pos or CFG["render"].get("facecam_position", "top")
    if pos == "top":
        return "top", int(H * float(CFG["render"].get("facecam_height", 0.44))) // 2 * 2
    return "bottom", H // 2


def fx_chain(look: dict, key_times: list[float]) -> str:
    """Look effects before the captions: colour grade, and a colour flash + RGB split on the real moments."""
    parts = []
    g = look.get("grade") or {}
    if g:
        parts.append(f"eq=saturation={g.get('saturation', 1)}:contrast={g.get('contrast', 1)}:brightness={g.get('brightness', 0)}")
    if look.get("flashes"):
        sh = max(4, int(14 * W / 1080))
        for k, t in enumerate(key_times[:3]):
            a, b = max(0.0, t - 0.05), t + 0.35
            tint = ("colorbalance=rs=0.45:gs=-0.05:bs=-0.4:rm=0.3:bm=-0.3" if k % 2 == 0
                    else "colorbalance=rs=-0.3:gs=0.4:bs=-0.3:gm=0.3:rm=-0.2")
            parts.append(f"{tint}:enable='between(t,{a:.2f},{b:.2f})'")
            parts.append(f"rgbashift=rh=-{sh}:bh={sh}:enable='between(t,{t:.2f},{t + 0.15:.2f})'")
    return ",".join(parts) + "," if parts else ""


def build_filter(info: dict, look: dict, face: dict | None, shout_ranges, raw=None, start=0.0, dur=0.0,
                 crop_plan: dict | None = None, fx: str = "", face_pos: str | None = None,
                 game_box: tuple | None = None) -> tuple[str, str]:
    vw, vh = info["width"], info["height"]
    fps = CFG["render"]["fps"]
    fonts = FONTS_DIR
    ow, oh = out_size()
    up = f"scale={ow}:{oh}:flags=lanczos," if (ow, oh) != (W, H) else ""     # text is drawn at the final size (sharp)
    up = fx + up                                       # look effects (grade, flashes) come before the captions
    if H <= W:
        face = None                                     # facecam split only makes sense in vertical video
    if face:
        f = face_in_video(face, vw, vh)
        pos, fh_out = split_parts(face_pos)            # face box height in the Short
        gh_out = H - fh_out
        gx, gy, gw, gh = game_box or game_crop_avoiding(vw, vh, f, W / gh_out)   # your box (Manual camera) or auto
        fx, fy, fw, fh = face_crop(f, vw, vh, W / fh_out)
        z = zoom_expr(shout_ranges)
        g = (f"[0:v]fps={fps},split=2[g][f];"
             f"[g]crop={gw}:{gh}:{gx}:{gy},scale={W}:{gh_out}:flags=lanczos,setsar=1[game];"
             f"[f]crop={fw}:{fh}:{fx}:{fy},scale={W}:{fh_out}:flags=lanczos,"
             f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={W}x{fh_out}:fps={fps},setsar=1[face];"
             + ("[face][game]" if pos == "top" else "[game][face]")
             + f"vstack=inputs=2[v0];[v0]{up}ass=captions.ass:{fonts}[v]")
        return g, "split"
    if crop_plan and crop_plan.get("segments"):          # Smart Crop (smartcrop.py)
        from . import smartcrop
        return smartcrop.graph(crop_plan, W, H, fps, f"{up}ass=captions.ass:{fonts}[v]"), "fill"
    if CFG["render"].get("no_facecam_layout", "fill") in ("fill", "smart") and raw is not None:
        # gameplay fills the whole 9:16 frame; the crop follows the action
        cw, ch = int(vh * W / H) // 2 * 2, vh
        if cw > vw:                                      # wider than the source: use the full width
            cw, ch = vw // 2 * 2, int(vw * H / W) // 2 * 2
        pts = action_path(raw, start, dur, vw, cw) if cw < vw - 8 else [(0.0, max(0, (vw - cw) // 2))]      # (same shape: nothing to follow)
        xe = crop_x_expr(pts)
        g = (f"[0:v]fps={fps},crop={cw}:{ch}:'{xe}':{(vh - ch) // 2},scale={W}:{H}:flags=lanczos,setsar=1[v0];"
             f"[v0]{up}ass=captions.ass:{fonts}[v]")
        return g, "fill"
    zoom = float(look.get("zoom", 1.25))
    fw = int(W * zoom) // 2 * 2
    fh = int(fw * vh / vw) // 2 * 2
    fh_c = min(fh, int(H * 0.573)) // 2 * 2
    y = max(int(150 * H / 1920), (H - fh_c) // 2 - int(120 * H / 1920))
    blur = int(look.get("blur", 22))
    g = (f"[0:v]fps={fps},split=2[a][b];"
         f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur={blur}:2,eq=brightness=-0.12:saturation=1.1[bg];"
         f"[b]scale={fw}:{fh}:flags=lanczos,crop={W}:{fh_c}[fg];"
         f"[bg][fg]overlay=0:{y}[v0];[v0]{up}ass=captions.ass:{fonts}[v]")
    return g, "full"


def _gpu_ok(codec: str) -> bool:
    if codec not in _nvenc_ok:
        enc = "hevc_nvenc" if codec == "hevc" else "h264_nvenc"
        _nvenc_ok[codec] = has_nvidia() and run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.2",
                                                 "-c:v", enc, "-f", "null", "-"], 60).returncode == 0
    return _nvenc_ok[codec]


def encoder_args() -> list[str]:
    """[render] encoder (auto/nvenc/cpu), codec (h264/hevc), bitrate ("auto" = constant quality, or Mbps)."""
    rc = CFG["render"]
    want, codec, br = rc.get("encoder", "auto"), rc.get("codec", "h264"), rc.get("bitrate", "auto")
    rate = [] if br == "auto" else ["-b:v", f"{br}M", "-maxrate", f"{int(br * 1.5)}M", "-bufsize", f"{int(br * 2)}M"]
    tag = ["-tag:v", "hvc1"] if codec == "hevc" else []          # so HEVC plays on Apple / in browsers
    if want != "cpu" and _gpu_ok(codec):
        enc = "hevc_nvenc" if codec == "hevc" else "h264_nvenc"
        prof = "main" if codec == "hevc" else "high"
        top = 16 if min(out_size()) <= 1080 else 32 if min(out_size()) <= 1440 else 60
        q = ["-rc", "vbr", "-cq", "21", "-b:v", "0", "-maxrate", f"{top}M", "-bufsize", f"{top * 2}M"] if br == "auto" else ["-rc", "vbr", *rate]
        return ["-c:v", enc, "-preset", "p5", "-tune", "hq", *q, "-profile:v", prof, "-pix_fmt", "yuv420p", *tag]
    if codec == "hevc":
        return ["-c:v", "libx265", "-preset", "medium", *(["-crf", "23"] if br == "auto" else rate), "-pix_fmt", "yuv420p", *tag]
    return ["-c:v", "libx264", "-preset", "medium", *(["-crf", "20"] if br == "auto" else rate),
            "-profile:v", "high", "-pix_fmt", "yuv420p"]


def render(job: dict, folder: Path, info: dict) -> Path:
    """Renders folder/clip.mp4 from the raw file, the edited window and the captions."""
    with canvas_for(job):
        return _render(job, folder, info)


def make_clean(job: dict, folder: Path) -> float:
    """Only the text editor's clean picture (clean.mp4) for a clip rendered before it existed: the SAME graph as
    the render (crop, camera, effects, trim parts), without the text layer. clip.mp4 is not touched."""
    import copy
    import time as _t
    t0 = _t.time()
    j = copy.deepcopy(job)
    info = j.get("info")
    if not info:
        from . import listen
        info = listen.probe(j["raw"])
    with canvas_for(j):
        try:
            _render(j, folder, info, clean_only=True)
        finally:
            STATE.prog(j["id"])                         # no 'rendering' line left in the Queue
    return round(_t.time() - t0, 1)


def _render(job: dict, folder: Path, info: dict, clean_only: bool = False) -> Path:
    look_id = job.get("look") or pick_look()
    job["look"] = look_id
    look = looks()[look_id]
    mine = job.get("source") == "upload"                # a video of yours from the Upload page: only what you add is added
    if mine:
        look = {k: v for k, v in look.items() if k not in ("grade", "flashes")} | {"game_tag": False}
    start, end = job["edits"].get("start", job["window"]["start"]), job["edits"].get("end", job["window"]["end"])
    dur = round(end - start, 2)
    # caption times are stored relative to the AI window start; shift if the user trimmed
    base = job["window"]["start"]
    words = [dict(w, id=caption_id(w), s=round(w["s"] + base - start, 2), e=round(w["e"] + base - start, 2))
             for w in job["edits"].get("captions", job.get("captions", []))]
    words = [w for w in words if w["e"] > 0 and w["s"] < dur]
    main, second = [[w for w in t if w["e"] > 0 and w["s"] < dur] for t in caption_tracks(job, start)]     # what is drawn
    from . import place
    face = job.get("facecam")
    face_pos = None
    fc = job["edits"].get("facecam", "unset")
    if fc == "unset":                                   # not chosen for this clip: the default you saved (if any)
        fc = facecam_default() if not face else "unset"
        if not fc and place.auto_facecam() and H > W and job.get("source") != "ranking":   # a webcam picture inside the video?
            try:
                if "facecam_found" not in job:
                    job["facecam_found"] = place.find_facecam(Path(job["raw"]).resolve(), float(info["duration"]), info, max(0.0, start - 15))
                if job["facecam_found"]:
                    fc = dict(job["facecam_found"], pos=split_parts()[0])
            except Exception as e:  # noqa: BLE001   never stops a clip
                log.warning("Facecam search failed for %s: %s", job["id"], e)
    if fc != "unset":
        face = ({"x": fc["x"], "y": fc["y"], "w": fc["w"], "h": fc["h"], "canvas_w": 1, "canvas_h": 1}
                if fc and fc.get("pos") in ("top", "bottom") else None)
        face_pos = fc.get("pos") if fc else None
    shout = [(t - start, t - start + 1.5) for t in job.get("shout_times", []) if 0 <= t - start <= dur]
    crop_plan = None
    try:
        from . import smartcrop as _sc
        _cs = _sc.settings_for(job)
        hand = _cs["mode"] == "manual" and (_cs["zoom"] > 1.0 or not _cs["lock"] or _cs["rot"] or _cs["keys"] or _cs["stab"])
    except Exception:  # noqa: BLE001
        hand = False
    if CFG["render"].get("no_facecam_layout", "smart") == "smart" and not (face and H > W) and             (info["width"] / info["height"] > W / H + 0.01 or hand):     # (your own framing works on any shape)
        try:
            from . import smartcrop
            STATE.prog(job["id"], "Rendering: Smart Crop is finding the people / action")
            crop_plan = smartcrop.plan(job, folder, Path(job["raw"]).resolve(), start, dur, info, words, W / H)
            job["crop_info"] = {"mode": crop_plan["mode"], "wanted": crop_plan["mode_wanted"],
                                "layouts": [s["layout"] for s in crop_plan["segments"]],
                                "seconds": round(crop_plan["look_seconds"] + crop_plan["plan_seconds"], 1)}
        except Exception as e:  # noqa: BLE001   smart crop must never stop a clip: old motion crop instead
            log.warning("Smart crop failed for %s, using the simple crop: %s", job["id"], e)
            job["crop_info"] = {"mode": "simple", "error": str(e)[:120]}
    try:                                               # the real moments (fail / shock / funny) for flashes + green words
        from . import sfx as _sfx
        key_times = [m["t"] for m in _sfx._clean_moments(job, dur, start - job["window"]["start"])]
    except Exception:  # noqa: BLE001
        key_times = []
    game_box = None                                    # facecam split + Manual camera: the gameplay part is your box
    if face and H > W:
        try:
            from . import smartcrop
            cs = smartcrop.settings_for(job)
            if cs["mode"] == "manual":
                game_box = smartcrop.manual_box(cs, info["width"], info["height"], W / (H - split_parts(face_pos)[1]))
        except Exception as e:  # noqa: BLE001
            log.warning("Manual gameplay box for %s not used: %s", job["id"], e)
    graph, layout = build_filter(info, look, face, shout, Path(job["raw"]).resolve(), start, dur, crop_plan,
                                 fx_chain(look, key_times), face_pos, game_box)
    ai = job.get("ai") or {}
    ed = job["edits"]
    rc = CFG["render"]
    show_caps = ed.get("show_captions", flag_default(job, "show_captions"))
    show_title = ed.get("show_title", flag_default(job, "show_title"))
    show_hook = ed.get("show_hook", flag_default(job, "show_hook"))
    hook = ed.get("hook", ai.get("hook", "")) if show_hook else ""
    title = ed.get("title", ai.get("title", "")) if show_title else ""
    from . import countdown
    in_clean = ""
    baked = job.get("source") == "ranking" and not countdown.clean(job)       # made before 11 Dec 2026, 13:30: its text is part of the picture
    if baked:
        show_caps, title, hook = False, "", ""
    if not show_caps:
        main, second = [], []
    game_tag = "" if (show_title or look.get("game_tag") is False) else \
        (job.get("game") or {}).get("name") or __import__("clipper.game", fromlist=["x"]).current()["name"]
    job["cap_place"] = None
    if (CFG.get("captions") or {}).get("auto_position", True) is not False and (main or words):
        try:
            ld = None
            if crop_plan:
                from . import smartcrop
                ld = smartcrop.look(Path(job["raw"]).resolve(), start, dur, folder)        # already there: from its cache
            job["cap_place"] = place.caption_y(job, main or words, dur, crop_plan, ld, info, W, H,
                                               float(look["font_size"]) * min(W / 1080, H / 1920) * 1.35, layout == "split")
        except Exception as e:  # noqa: BLE001
            log.warning("Caption place for %s not chosen: %s", job["id"], e)
    from . import textstyle
    make_ass2(folder / "captions.ass", main, second, dur, look, layout, hook, game_tag,
             (rc.get("watermark_text") or CFG["streamer"]["handle"]) if rc.get("show_watermark", True) and not baked and not mine else "", title,
             key_times, text=textstyle.for_job(job), toff=start - base, auto_y=(job.get("cap_place") or {}).get("y"))
    if job.get("source") == "ranking":
        countdown.add_list(folder / "captions.ass", job, start, dur, title)
        if countdown.clean(job):                       # the editor's copy shows the list too (it can't be dragged there)
            s = (folder / "captions.ass").read_text(encoding="utf-8").splitlines()
            (folder / "list.ass").write_text("\n".join(x for x in s if not x.startswith("Dialogue") or ",Row," in x) + "\n", encoding="utf-8")
            in_clean = f"ass=list.ass:{FONTS_DIR},"
    # the editor drags the text over a copy WITHOUT text (made in the same pass, small)
    ow_, oh_ = out_size()
    up_ = f"scale={ow_}:{oh_}:flags=lanczos," if (ow_, oh_) != (W, H) else ""
    tail = f"{up_}ass=captions.ass:{FONTS_DIR}[v]"
    clean_out = graph.count(tail) == 1
    if clean_out:
        graph = graph.replace(tail, f"split=2[pre][cl0];[cl0]{in_clean}scale=360:-2,setsar=1[clean];[pre]{tail}")
    out = folder / "clip.tmp.mp4"
    lufs = CFG["render"]["loudness_lufs"]
    raw = str(Path(job["raw"]).resolve())
    if clean_only:
        if not clean_out:
            raise RuntimeError("this clip's picture has no separate text layer")
        g = graph.replace(f"split=2[pre][cl0];[cl0]{in_clean}scale=360:-2,setsar=1[clean];[pre]{tail}", f"{in_clean}scale=360:-2,setsar=1[clean]")
        fps = str(CFG["render"]["fps"])
        import subprocess as _sp
        r = _sp.run([FFMPEG, "-y", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", raw, "-filter_complex", g,
                            "-map", "[clean]", "-an", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p",
                            "-r", fps, "-t", f"{dur:.3f}", "-movflags", "+faststart", "clean.tmp.mp4"],
                           cwd=folder, capture_output=True, timeout=max(900, int(dur * 3)), creationflags=0x08000000)
        if r.returncode != 0:
            raise RuntimeError("ffmpeg failed: " + r.stderr.decode("utf-8", "replace")[-400:])
        keep = trim_keep(job, start, dur)              # Trim: the same deleted parts out
        if len(keep) != 1 or keep[0][0] > 0.001 or keep[0][1] < dur - 0.001:
            parts = "".join(f"[0:v]trim=start={a:.4f}:end={b:.4f},setpts=PTS-STARTPTS[v{i}];" for i, (a, b) in enumerate(keep))
            parts += "".join(f"[v{i}]" for i in range(len(keep))) + f"concat=n={len(keep)}:v=1:a=0[vc]"
            r = _sp.run([FFMPEG, "-y", "-v", "error", "-i", "clean.tmp.mp4", "-filter_complex", parts, "-map", "[vc]",
                                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p", "-r", fps,
                                "-movflags", "+faststart", "clean.cut.mp4"], cwd=folder, capture_output=True, timeout=max(600, int(dur * 3)),
                               creationflags=0x08000000)
            if r.returncode != 0:
                raise RuntimeError("ffmpeg (trim parts) failed: " + r.stderr.decode("utf-8", "replace")[-400:])
            (folder / "clean.cut.mp4").replace(folder / "clean.tmp.mp4")
        (folder / "clean.tmp.mp4").replace(folder / "clean.mp4")
        return folder / "clean.mp4"
    STATE.prog(job["id"], "Rendering: captions, meme sounds, emojis")
    try:
        from . import sfx
        fx = sfx.plan(job, folder, dur, words)
    except Exception as e:  # noqa: BLE001   a meme sound must never stop a clip
        log.warning("Meme sounds skipped for %s: %s", job["id"], e)
        fx = {"sounds": [], "stickers": []}
    extra, k = [], 1
    ow, oh = out_size()
    if fx["stickers"]:
        graph = graph[:-3] + "[vb]" if graph.endswith("[v]") else graph
        last = "vb"
        sz = int(min(ow, oh) * 0.2) // 2 * 2
        for n, st in enumerate(fx["stickers"]):
            extra += ["-loop", "1", "-framerate", str(CFG["render"]["fps"]), "-t", f"{dur:.3f}", "-i", st["png"]]
            t0, t1 = st["t0"], st["t1"]
            x, y = int(st["x"] * ow - sz / 2), int(st["y"] * oh - sz / 2)
            nxt = "v" if n == len(fx["stickers"]) - 1 else f"vs{n}"
            graph += (f";[{k}:v]scale={sz}:{sz},format=rgba,fade=t=in:st={t0:.2f}:d=0.12:alpha=1,"
                      f"fade=t=out:st={max(t0, t1 - 0.25):.2f}:d=0.25:alpha=1[st{n}];"
                      f"[{last}][st{n}]overlay=x={x}:y={y}:enable='between(t,{t0:.2f},{t1:.2f})'[{nxt}]")
            last, k = nxt, k + 1
    amap = ["-map", "0:a:0", "-af", f"loudnorm=I={lufs}:TP=-1.5:LRA=11,aresample=48000"]
    mus = None
    try:
        from . import music
        mus = music.pick(job, dur)
    except Exception as e:  # noqa: BLE001
        log.warning("Music skipped for %s: %s", job["id"], e)
    if fx["sounds"] or mus:
        mix = "[0:a:0]aresample=48000,aformat=channel_layouts=stereo" + (",asplit=2[a0][duck]" if mus else "[a0]")
        labels = "[a0]"
        for n, sd in enumerate(fx["sounds"]):
            extra += ["-i", sd["file"]]
            g = sfx.gain_db(raw, start, dur, sd)
            sd["gain_db"] = g
            pitch = f"asetrate={int(48000 * sd['pitch'])},aresample=48000," if sd.get("pitch", 1) != 1 else ""
            ms = int(sd["t"] * 1000)
            mix += (f";[{k}:a]aresample=48000,{pitch}aformat=channel_layouts=stereo,volume={g}dB,"
                    f"adelay={ms}:all=1[x{n}]")
            labels += f"[x{n}]"
            k += 1
        if mus:
            extra += (["-stream_loop", "-1"] if mus["loop"] else []) + ["-ss", f"{mus['start']:.2f}", "-i", mus["file"]]
            mus["gain_db"] = music.gain_db(raw, start, dur, mus)
            f_mus, lab = music.mix_filters(k, dur, mus["gain_db"], mus, "[duck]")
            mix += ";" + f_mus
            labels += lab
            k += 1
            log.info("Clip %s music: %s from %.1fs at %s dB%s", job["id"], mus["rel"], mus["start"], mus["gain_db"],
                     " (credit added to description)" if mus["credit"] else "")
        mix += (f";{labels}amix=inputs={len(fx['sounds']) + 1 + (1 if mus else 0)}:normalize=0:duration=first:dropout_transition=0,"
                f"loudnorm=I={lufs}:TP=-1.5:LRA=11,aresample=48000[a]")
        graph += ";" + mix
        amap = ["-map", "[a]"]
        log.info("Clip %s meme sounds: %s", job["id"], ", ".join(f"{d['kind']} at {d['t']}s {d['gain_db']} dB" for d in fx["sounds"]))
    job["sfx_used"] = [{"t": d["t"], "kind": d["kind"], "file": Path(d["file"]).name} for d in fx["sounds"]]
    job["music_used"] = ({"rel": mus["rel"], "name": mus["name"], "start": mus["start"], "credit": mus["credit"],
                          "gain_db": mus.get("gain_db")} if mus else None)
    cmd = [FFMPEG, "-y", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", raw, *extra,
           "-filter_complex", graph, "-map", "[v]", *amap,
           *encoder_args(), "-r", str(CFG["render"]["fps"]), "-t", f"{dur:.3f}",
           "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", out.name]
    import subprocess
    prog_file = folder / "progress.txt"
    prog_file.unlink(missing_ok=True)
    cmd = cmd[:-1] + ["-progress", prog_file.name, "-stats_period", "0.5"] + cmd[-1:]
    if clean_out:
        cmd += ["-map", "[clean]", "-an", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p",
                "-r", str(CFG["render"]["fps"]), "-t", f"{dur:.3f}", "-movflags", "+faststart", "clean.tmp.mp4"]
    STATE.prog(job["id"], "Rendering: encoding the video", file=str(prog_file), dur=dur)
    r = subprocess.run(cmd, cwd=folder, capture_output=True, timeout=max(900, int(dur * 3)), creationflags=0x08000000)
    prog_file.unlink(missing_ok=True)
    if r.returncode != 0:
        err = r.stderr.decode("utf-8", "replace")[-1500:]
        if "nvenc" in err.lower() or "cuda" in err.lower():
            _nvenc_ok[CFG["render"].get("codec", "h264")] = False
            log.warning("GPU encoder failed, using CPU encoder: %s", err[-300:])
            return _render(job, folder, info)
        raise RuntimeError("ffmpeg failed: " + err)
    final = folder / "clip.mp4"
    if (folder / "clean.tmp.mp4").exists():
        try:
            (folder / "clean.tmp.mp4").replace(folder / "clean.mp4")
        except OSError:
            pass
    import time as _t
    for attempt in range(20):          # Windows (antivirus / preview) can lock a fresh file for a moment
        try:
            out.replace(final)
            break
        except PermissionError:
            if attempt == 19:
                raise
            _t.sleep(0.5)
    _trim_finish(job, folder, start, dur)
    run([FFMPEG, "-y", "-v", "error", "-ss", "1.2", "-i", str(final), "-frames:v", "1", "-vf", "scale=360:-2",
         str(folder / "thumb.jpg")], 60)
    job["look"] = look_id
    job["layout"] = layout
    return final


def trim_keep(job: dict, start: float, dur: float) -> list[tuple[float, float]]:
    """Edit > Trim: the parts of the clip that stay (clip seconds), after the deleted parts (edits.cuts, recording seconds)."""
    keep, t = [], 0.0
    for a, b in sorted(job["edits"].get("cuts") or []):
        a, b = max(0.0, a - start), min(dur, b - start)
        if b - a < 0.03:
            continue
        if a > t + 0.001:
            keep.append((t, a))
        t = max(t, b)
    if dur > t + 0.001:
        keep.append((t, dur))
    return keep


def _trim_finish(job: dict, folder: Path, start: float, dur: float) -> None:
    """Edit > Trim, after the normal render: take out the deleted parts (video + sound together, so they stay in sync)
    and add the fades. Captions, meme sounds and music were already burned in, so they go out with their part."""
    keep = trim_keep(job, start, dur)
    fade = job["edits"].get("fade") or {}
    cut_any = len(keep) != 1 or keep[0][0] > 0.001 or keep[0][1] < dur - 0.001
    if not cut_any and not any(fade.get(k) for k in ("vin", "vout", "ain", "aout")):
        return
    STATE.prog(job["id"], "Rendering: taking out the deleted parts + fades")
    length = sum(b - a for a, b in keep)
    fps = CFG["render"]["fps"]

    def parts(with_audio: bool) -> str:
        g = ""
        for i, (a, b) in enumerate(keep):
            g += f"[0:v]trim=start={a:.4f}:end={b:.4f},setpts=PTS-STARTPTS[v{i}];"
            if with_audio:
                g += f"[0:a]atrim=start={a:.4f}:end={b:.4f},asetpts=PTS-STARTPTS[a{i}];"
        ins = "".join(f"[v{i}]" + (f"[a{i}]" if with_audio else "") for i in range(len(keep)))
        return g + f"{ins}concat=n={len(keep)}:v=1:a={1 if with_audio else 0}" + ("[vc][ac]" if with_audio else "[vc]")

    vf, af = [], []
    vin, vout = min(fade.get("vin") or 0, length / 2), min(fade.get("vout") or 0, length / 2)
    ain, aout = min(fade.get("ain") or 0, length / 2), min(fade.get("aout") or 0, length / 2)
    if vin:
        vf.append(f"fade=t=in:st=0:d={vin:.2f}")
    if vout:
        vf.append(f"fade=t=out:st={length - vout:.3f}:d={vout:.2f}")
    if ain:
        af.append(f"afade=t=in:st=0:d={ain:.2f}")
    if aout:
        af.append(f"afade=t=out:st={length - aout:.3f}:d={aout:.2f}")
    graph = parts(True) + f";[vc]{','.join(vf) or 'null'}[v];[ac]{','.join(af) or 'anull'}[a]"
    final = folder / "clip.mp4"
    cmd = [FFMPEG, "-y", "-v", "error", "-i", final.name, "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
           *encoder_args(), "-r", str(fps), "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
           "-movflags", "+faststart", "clip.cut.mp4"]
    r = subprocess.run(cmd, cwd=folder, capture_output=True, timeout=max(900, int(dur * 3)), creationflags=0x08000000)
    if r.returncode != 0 and any(w in r.stderr.decode("utf-8", "replace").lower() for w in ("nvenc", "cuda")):
        _nvenc_ok[CFG["render"].get("codec", "h264")] = False      # GPU encoder failed: same pass on the CPU
        return _trim_finish(job, folder, start, dur)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg (trim cuts / fades) failed: " + r.stderr.decode("utf-8", "replace")[-800:])
    (folder / "clip.cut.mp4").replace(final)
    clean = folder / "clean.mp4"                       # the text editor's copy: same parts out (no fades needed)
    if cut_any and clean.exists():
        r = subprocess.run([FFMPEG, "-y", "-v", "error", "-i", clean.name, "-filter_complex", parts(False), "-map", "[vc]",
                            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p", "-r", str(fps),
                            "-movflags", "+faststart", "clean.cut.mp4"], cwd=folder, capture_output=True, timeout=max(600, int(dur * 3)),
                           creationflags=0x08000000)
        if r.returncode == 0:
            (folder / "clean.cut.mp4").replace(clean)
    log.info("Clip %s trim: %d part(s) kept, %.2fs long, fades %s", job["id"], len(keep), length, fade)


def export(job: dict, folder: Path) -> Path:
    EXPORTS = export_dir()
    EXPORTS.mkdir(parents=True, exist_ok=True)
    title = (job.get("ai") or {}).get("title") or job["id"]
    safe = "".join(c for c in title if c.isalnum() or c in " -_").strip()[:60] or job["id"]
    dst = EXPORTS / f"{safe} [{job['id'][-4:]}].mp4"
    shutil.copy2(folder / "clip.mp4", dst)
    return dst


def preview(values: dict | None = None) -> bytes:
    """A real still of the caption style (same renderer as the clips), with not-yet-saved values applied."""
    import tempfile
    values = values or {}
    saved = {}
    with _canvas_lock:
        try:
            for fid, v in values.items():                      # apply for this picture only
                sec, key = fid.split(".", 1)
                saved[(sec, key)] = CFG.setdefault(sec, {}).get(key, "__none__")
                CFG[sec][key] = v
            set_canvas()
            d = Path(tempfile.mkdtemp(prefix="capprev-"))
            from . import jobs
            bg = ["-f", "lavfi", "-i", f"color=c=0x1a1a1a:s={W}x{H}:d=3"]
            for j in sorted(jobs.all_jobs(), key=lambda j: -(j.get("score") or 0)):   # plain gameplay, no text on it
                raw = Path(j.get("raw") or "")
                if raw.is_file():
                    bg = ["-ss", f"{(j.get('window') or {}).get('start', 0) + 3:.2f}", "-t", "3", "-i", str(raw)]
                    break
            look = looks()[pick_look("classic" if CFG["render"]["look"] == "random" else None)]
            rc = CFG["render"]
            word = "BHAI KYA" if CFG["streamer"]["caption_script"] == "roman" else "भाई क्या"
            make_ass(d / "captions.ass", [{"w": word, "s": 0.0, "e": 3.0}], 3.0, look, "full", "",
                     "", (rc.get("watermark_text") or CFG["streamer"]["handle"]) if rc.get("show_watermark", True) else "",
                     "Doing The Craziest Heist In GTA 6!" if rc.get("show_title", True) else "")
            pw, ph = (360, int(360 * H / W)) if H >= W else (int(360 * W / H), 360)
            pw, ph = pw // 2 * 2, ph // 2 * 2
            fonts = FONTS_DIR
            vf = (f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,"
                  f"ass=captions.ass:{fonts},scale={pw}:{ph}")
            import subprocess
            r = subprocess.run([FFMPEG, "-v", "error", "-y", *bg, "-vf", vf, "-ss", "1.2", "-frames:v", "1", "-f", "image2pipe",
                                "-vcodec", "mjpeg", "-q:v", "3", "-"], capture_output=True, timeout=60, cwd=d,
                               creationflags=0x08000000)
            shutil.rmtree(d, ignore_errors=True)
            if r.returncode != 0 or not r.stdout:
                raise RuntimeError(r.stderr.decode("utf-8", "replace")[-300:])
            return r.stdout
        finally:
            for (sec, key), old in saved.items():
                if old == "__none__":
                    CFG[sec].pop(key, None)
                else:
                    CFG[sec][key] = old
            set_canvas()
