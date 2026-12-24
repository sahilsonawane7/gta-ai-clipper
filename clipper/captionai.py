"""CAPTION AI: the promotional text of a clip (title, hook, platform captions) written by BOTH AIs.

    1. Gemini (primary) and ChatGPT (secondary, your ChatGPT plan - never a paid API key) each write 8 caption
       options at the same time, one per style, from what really happens in the clip (Gemini's scene notes,
       the transcript, the moment category and 3 frames of the clip).
    2. Every option is checked against the caption history (data/caption_history.json): exact copies, near
       copies, the same opening words, the same ending and the same sentence shape as recent captions are
       filtered out. Shared game words alone ("car", "police", "GTA") never count as a copy.
    3. BOTH AIs score the options that are left, blind (mixed order, no names) on relevance, originality, curiosity,
       emotion, readability, platform fit and accuracy. Each judge's marks are put on the same scale and averaged, so
       one AI preferring its own writing can't decide alone. Nobody rewrites the winner. ChatGPT (Gemini when ChatGPT
       can't) also writes the YouTube Shorts / Instagram Reels / TikTok text for the clip.
    4. The final caption is checked again, then saved in the history with clip, game, category, date, style,
       the AI that wrote it and the AI that reviewed it.

Gemini's part only uses the lite models (understand.side_json): the main models' quota stays for clip analysis.
One AI unavailable -> the other does everything. Both unavailable -> the clip keeps the text Gemini already wrote
in its clip analysis (no new request). The spoken-word subtitles are never touched here.
Your own edits (edits.title / hook / description / instagram / tiktok) are never overwritten: this only writes
the AI layer underneath them.
"""
from __future__ import annotations

import json
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher

from .core import CFG, DATA, log

STYLES = {
    "curiosity": "Curiosity - make people need to know what happens, without giving the ending away",
    "funny": "Funny - point at the comedy or the unexpected thing that really happens",
    "suspense": "Suspense - build anticipation for the moment",
    "shock": "Shock - the genuinely surprising event (only if something really surprising happens)",
    "relatable": "Relatable - a feeling every gamer knows",
    "bold": "Bold - short, confident, memorable (2-6 words)",
    "story": "Storytelling - the moment as a tiny story",
    "viral": "Viral - a strong scroll-stopping hook that is still honest",
}
HIST = DATA / "caption_history.json"
KEEP = 400                       # captions kept in the history
RECENT = 60                      # compared with the last N captions (other clips)
_hlock = threading.Lock()

STOP = set("""a an the and or but of in on at to for with from by is are was were be been being it its it's this that
these those he she they his her their him them you your i me my we our us as so than then just really very not no
up down out into over off about what when why how who which there here all any can will would could should has have
had do does did get gets got gonna one two vs""".split())
# common game words: sharing them is normal and never makes two captions "the same"
GAME_WORDS = set("""gta vi 6 game gaming games car cars police cop cops supercar chase crash vice city mission heist npc
player players stream live short shorts""".split())


def cfg() -> dict:
    return CFG.get("ai_providers", {})


def enabled() -> bool:
    return cfg().get("dual_captions", True) is not False


# ------------------------------------------------------------------ text tools
_EMO = re.compile(r"[^\w\s'#@]", re.UNICODE)


def words(t: str) -> list[str]:
    t = (t or "").lower().replace("’", "'")
    return [w.strip("'") for w in _EMO.sub(" ", t).split() if w.strip("'")]


def _game_tokens(game: str) -> set[str]:
    return set(words(game))


def content(t: str, game: str = "") -> set[str]:
    g = _game_tokens(game)
    return {w for w in words(t) if w not in STOP and w not in GAME_WORDS and w not in g and len(w) > 1}


_PIC = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF]")


def emojis(t: str) -> list[str]:
    return _PIC.findall(t or "")


def opening(t: str, n: int = 2) -> str:
    return " ".join(words(t)[:n])


def ending(t: str, game: str = "", n: int = 3) -> str:
    return " ".join(words(t)[-n:])


def shape(t: str, game: str = "") -> str:
    """The sentence pattern: content words become X, small words stay ("when your X gets X in gta 6")."""
    g = _game_tokens(game)
    out = []
    for w in words(t):
        k = w if (w in STOP or w in g or w in ("gta", "vi")) else "X"
        if not (k == "X" and out and out[-1] == "X"):
            out.append(k)
    return " ".join(out)


# ------------------------------------------------------------------ quotes: only words that were really said
QUOTE = re.compile(r'["“”«»]([^"“”«»]+)["“”«»]|(?<!\w)[\'‘]([^\'‘’]+(?:[\'’]\w+[^\'‘’]*)*)[\'’](?!\w)')
SURE = 0.7                       # the speech recogniser must be this sure of every quoted word
HINGLISH = set("""bhai bhaag bhag gaadi gadi yaar kya kyun kaise hai hain tha thi nahi nahin mein mera meri tera teri tum aap hum ye
yeh wo woh kar karo karna raha rahi rahe gaya gayi gaye ho hua hui kuch bhi phir toh bhaiya arre abe chalo chal jab
tak sab koi acha accha matlab paisa paise maar diya dekho dekhiye seedha aisi waise ruk jao haath upar saala""".split())
_ENGLISH_TOO = {"hum", "ho", "tum", "wo", "ye", "bhi", "tak", "sab", "kar", "chal", "ruk", "maar"}


def _plain(t: str) -> list[str]:
    """Words without punctuation, in any script (Hindi vowel signs stay)."""
    import unicodedata
    t = unicodedata.normalize("NFC", (t or "").lower()).replace("’", "'")
    t = "".join(ch if ch == "'" or unicodedata.category(ch)[0] in "LMN" else " " for ch in t)
    return [w.strip("'") for w in t.split() if w.strip("'")]


def spoken(j: dict) -> list[tuple[str, float]]:
    """The real transcript inside the clip (speech recogniser), NOT the on-screen tags an AI wrote."""
    return [(p, float(w.get("p") or 0)) for w in j.get("words") or [] for p in _plain(w.get("w"))]


def quote_problem(text: str, said: list[tuple[str, float]]) -> str:
    """'' = fine. Quoted words must be in the transcript, in that order; outside quotes the caption is English."""
    for m in QUOTE.finditer(text or ""):
        q = _plain(m.group(1) or m.group(2))
        n = len(q)
        if q and not any([w for w, _ in said[i:i + n]] == q and min(p for _, p in said[i:i + n]) >= SURE
                         for i in range(len(said) - n + 1)):
            return f"quotes words that are not in the transcript (\"{' '.join(q)[:40]}\")"
    if language() == "English":
        rest = QUOTE.sub(" ", text or "")
        ws = [w for w in _plain(re.sub(r"[#@]\w+", " ", rest))]
        hin = [w for w in ws if w in HINGLISH]
        if re.search("[\u0900-\u097F]", rest) or any(w not in _ENGLISH_TOO for w in hin) or len(hin) >= 2:
            return "not in English outside a quote"
    return ""


def _keep_lines(text: str, said: list) -> str:
    """Platform text: lines with an invented quote or another language are left out."""
    return "\n".join(x for x in (text or "").split("\n") if not quote_problem(x, said)).strip()


# ------------------------------------------------------------------ history
def history() -> list[dict]:
    with _hlock:
        try:
            h = json.loads(HIST.read_text(encoding="utf-8"))
            if isinstance(h, list) and h:                       # empty = fill it from your clips
                return h
        except Exception:  # noqa: BLE001
            pass
    return _seed()


def _seed() -> list[dict]:
    """First run: start the history from the titles your clips already have (real data, newest last)."""
    from . import jobs
    out = []
    for j in sorted(jobs.all_jobs(), key=lambda j: j.get("created", 0)):
        if j.get("source") in ("zztest", "upload") or j.get("state") not in ("ready",):
            continue
        ai = j.get("ai") or {}
        t = (j.get("edits") or {}).get("title") or ai.get("title")
        if not t:
            continue
        by = ((j.get("copy") or {}).get("by") or {}).get("title") or {}
        out.append({"text": t, "clip": j["id"], "game": (j.get("game") or {}).get("name") or "",
                    "category": ((j.get("moment") or {}).get("category") or ai.get("mood") or ""),
                    "at": j.get("created") or 0, "provider": "you" if "title" in (j.get("edits") or {}) else by.get("p") or "gemini",
                    "style": None, "reviewer": None, "seeded": True})
    out = out[-KEEP:]
    with _hlock:
        try:
            HIST.write_text(json.dumps(out, ensure_ascii=False, indent=0), encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            log.warning("Caption history not saved: %s", e)
    return out


def record(entry: dict) -> None:
    h = [x for x in history() if not (x.get("clip") == entry.get("clip") and x.get("kind", "title") == entry.get("kind", "title"))]
    h.append(dict(entry, at=entry.get("at") or time.time()))
    with _hlock:
        HIST.write_text(json.dumps(h[-KEEP:], ensure_ascii=False, indent=0), encoding="utf-8")


def recent(jid: str = "", n: int = RECENT) -> list[dict]:
    return [x for x in history() if x.get("clip") != jid and x.get("kind", "title") == "title"][-n:]


def check(text: str, rec: list[dict], game: str = "") -> list[str]:
    """Why this caption is too close to recent ones ([] = fine). rec = recent captions, oldest first."""
    if not (text or "").strip():
        return ["empty"]
    probs = []
    w, c = words(text), content(text, game)
    for x in reversed(rec):
        o = x.get("text") or ""
        if words(o) == w:
            return [f"exact copy of a recent caption ({o[:60]})"]
        oc = content(o, game)
        shared = c & oc
        jac = len(shared) / max(1, len(c | oc))
        ratio = SequenceMatcher(None, " ".join(w), " ".join(words(o))).ratio()
        if (jac >= 0.6 and len(shared) >= 3) or ratio >= 0.86:
            probs.append(f"almost the same as \"{o[:60]}\"")
            break
    last15 = rec[-15:]
    op2 = opening(text)
    if len(w) >= 3 and op2:
        n = sum(1 for x in last15 if opening(x.get("text") or "") == op2)
        if n >= 2:
            probs.append(f"starts like {n} recent captions (\"{op2}...\")")
        elif any(opening(x.get("text") or "", 3) == opening(text, 3) for x in rec[-30:]):
            probs.append(f"same first words as a recent caption (\"{opening(text, 3)}...\")")
    if re.search(r"\bin gta ?(6|vi)\W*$", text.lower()) or re.search(r"\bgone (\w+ )?wrong\b|\b(epic|ultimate|insane|crazy)\b|^the exact moment|^that moment when", text.lower()):
        probs.append("worn-out title pattern")
    plain = re.sub(r"[^A-Za-z. ]", "", text)
    if re.fullmatch(r"\s*(\w+\.\s*){2,}", plain) or (len(w) >= 3 and plain.isupper()):
        probs.append("a word list or all capitals, not a sentence")
    w1 = opening(text, 1)
    if w1 and not any("starts like" in x or "first words" in x for x in probs):
        n = sum(1 for x in rec[-10:] if opening(x.get("text") or "", 1) == w1)
        if n >= 3:
            probs.append(f"{n} of the last 10 captions start with \"{w1}\"")
    en = ending(text, game)
    if len(w) >= 4 and en:
        n = sum(1 for x in last15 if ending(x.get("text") or "", game) == en)
        if n >= 2:
            probs.append(f"ends like {n} recent captions (\"...{en}\")")
    sh = shape(text, game)
    if len(sh.split()) >= 4:
        n = sum(1 for x in last15 if shape(x.get("text") or "", game) == sh)
        if n >= 2:
            probs.append(f"same sentence pattern as {n} recent captions")
    return probs


def repeated_patterns(rec: list[dict], game: str = "") -> dict:
    """What the recent captions over-use (told to the AIs so they avoid it)."""
    from collections import Counter
    last = rec[-25:]
    ops = Counter(opening(x.get("text") or "") for x in last if len(words(x.get("text") or "")) >= 3)
    ens = Counter(ending(x.get("text") or "", game) for x in last if len(words(x.get("text") or "")) >= 4)
    em = Counter(e for x in last[-10:] for e in set(emojis(x.get("text") or "")))
    return {"emoji": [k for k, v in em.most_common(5) if v >= 3],
            "openings": [k for k, v in ops.most_common(6) if v >= 2 and k],
            "endings": [k for k, v in ens.most_common(4) if v >= 2 and k]}


# ------------------------------------------------------------------ what the AIs get
def context(j: dict) -> dict:
    from . import copywriter
    c = copywriter._context(j)
    mom = j.get("moment") or {}
    c["category"] = mom.get("category_label") or mom.get("category") or (j.get("ai") or {}).get("mood") or ""
    c["moment_why"] = mom.get("why") or ""
    c["spoken"] = " ".join(w["w"] for w in j.get("words") or [] if (w.get("p") or 0) >= SURE)[:900]
    from . import learning, memory
    c["learned"] = learning.text("copy", c["game"])
    c["try"] = learning.try_text((j.get("ai") or {}).get("_trial"), ("title", "hook"))
    c["insights"] = [f["body"]["text"] for f in memory.insights(("title", "hook"), c["game"])]
    c["chat"] = [t.get("type") for t in j.get("triggers") or [] if t.get("type")][:4]
    return c


def frames(j: dict) -> list[bytes]:
    """3 small pictures from the clip (the AIs look at what really happens). Nothing if the footage is gone."""
    try:
        from . import vision
        w = j.get("window") or {}
        a, b = float(w.get("start", 0)), float(w.get("end", 0))
        if j.get("raw") and b > a:
            return vision.jpeg_frames(j["raw"], a, b - a, n=3, width=512)
    except Exception as e:  # noqa: BLE001
        log.info("Captions: no frames for %s (%s)", j.get("id"), str(e)[:80])
    return []


def language() -> str:
    """The language of titles, hooks and platform captions (not of the spoken-word subtitles)."""
    return cfg().get("caption_language") or "English"


def _facts(c: dict) -> str:
    s = CFG["streamer"]
    return f"""Channel: {s['handle']}, a gaming Shorts channel.
LANGUAGE: write everything in {language()}. The only exception: a short direct quote in "double quotes" of words from REALLY SAID
below, copied letter by letter (Hindi / Hinglish stays as it is). Never translate, respell, shorten or invent a quote, and never
change what the speaker meant. No quotation marks for anything else.
Game: {c['game']}. Clip length: {c['duration']} s. Moment type: {c.get('category') or '-'}.
What happens (from the AI that watched AND heard the clip): mood {c['mood']}, game event {c['event']}. {c['why'] or ''}
Why it was picked: {c.get('moment_why') or '-'}
Beats: {'; '.join(x for x in c['beats'] if x) or '-'}
REALLY SAID (speech recogniser; may contain mistakes, quote only what makes sense): {c.get('spoken') or '(nothing certain: do not quote)'}
On-screen tags an AI added (NOT spoken words, may be Hinglish: only to understand the clip, never quote or copy them):
{chr(10).join(c['lines']) or '(none)'}"""


CAND_SCHEMA = {"type": "object", "properties": {"options": {"type": "array", "items": {"type": "object", "properties": {
    "style": {"type": "string", "enum": list(STYLES)},
    "title": {"type": "string", "description": "the caption / Shorts title, max 70 characters"},
    "hook": {"type": "string", "description": "2-4 words in CAPS shown in the first second"},
    "based_on": {"type": "string", "description": "the exact thing in the clip this caption is about"}},
    "required": ["style", "title", "hook", "based_on"]}}}, "required": ["options"]}


def _cand_prompt(c: dict, rec: list[dict], pat: dict, avoid_extra: list[str] | None = None) -> str:
    last = "\n".join(f"- {x['text']}" for x in rec[-20:]) or "- (none yet)"
    tips = ("Style advice the creator approved from studied videos (use it only where it fits THIS clip; it is never a fact about the clip):\n"
            + "\n".join("- " + x for x in c["insights"]) + "\n\n") if c.get("insights") else ""
    tips += c["learned"] + "\n\n" if c.get("learned") else ""
    tips += c["try"] + "\n\n" if c.get("try") else ""
    styles = "\n".join(f"- {k}: {v}" for k, v in STYLES.items())
    bad = ""
    if pat["openings"]:
        bad += "\nDo NOT start with: " + ", ".join(f'"{x}"' for x in pat["openings"])
    if pat["endings"]:
        bad += "\nDo NOT end with: " + ", ".join(f'"{x}"' for x in pat["endings"])
    if pat.get("emoji"):
        bad += "\nOver-used emoji, do NOT use: " + " ".join(pat["emoji"])
    if avoid_extra:
        bad += "\nAlso too close to recent captions (do not reuse): " + " | ".join(avoid_extra[:10])
    return f"""You write the caption (the Shorts title) and the hook for ONE short gaming clip.
{_facts(c)}

Look at the pictures too. Work out first: what actually happens, the funniest or most surprising part, the strongest
reaction, the tone, and how it ends. Then write ONE option for EACH of these 8 styles (8 options, all different):
{styles}

Rules:
- Specific to THIS clip: name the real thing (the car, the place, the character, what goes wrong). No generic lines like
  "This Was Insane!", "You Won't Believe This!", "What Just Happened?".
- Never invent events, dialogue, reactions or outcomes that are not in the facts above. If there is no shock, the shock
  option is about the most surprising real detail.
- Every option starts differently and has a different sentence shape. Mentioning "{c['game']}" is optional - only where it
  reads naturally, never as the same "... In {c['game']}!" ending.
- Every title must give a stranger a reason to watch: an open question, an odd detail, a plan that breaks, a line somebody
  said, or stakes ("He did this to impress Lucia", "One wrong button. Whole bank on lockdown."). Never give the ending away.
- Banned: "Gone Wrong", "Epic", "Ultimate", "Insane", "Crazy", "The exact moment", "That moment when".
- A normal, complete thought the way a person says it to a friend. No word lists ("BAGS. ELEVATOR. POLICE."), no all-caps title.
- 4-10 words, max 60 characters, simple spoken English. 0-1 emoji. No hashtags in the title.
- hook: 2-4 words in CAPS, different from the title's first words.
- based_on: the real detail it is about (one short phrase).

{tips}Recent captions on the channel (yours must not look like these):
{last}{bad}"""


REVIEW_SCHEMA = {"type": "object", "properties": {
    "scores": {"type": "array", "items": {"type": "object", "properties": {
        "i": {"type": "integer"}, "relevance": {"type": "integer"}, "originality": {"type": "integer"},
        "curiosity": {"type": "integer"}, "emotion": {"type": "integer"}, "readability": {"type": "integer"},
        "platform": {"type": "integer"}, "accuracy": {"type": "integer"},
        "false_claim": {"type": "string", "description": "the exact words that contradict the facts or name something that is not there; empty if there are none"}},
        "required": ["i", "relevance", "originality", "curiosity", "emotion", "readability", "platform", "accuracy", "false_claim"]}},
    "youtube_description": {"type": "string", "description": "YouTube Shorts: 1-2 short lines about the moment, no hashtags, no links"},
    "youtube_hashtags": {"type": "array", "items": {"type": "string"}, "description": "3-5 relevant hashtags"},
    "instagram": {"type": "string", "description": "Instagram Reels: a hook line, 1-2 natural lines, a light question or call to comment; no hashtags here"},
    "instagram_hashtags": {"type": "array", "items": {"type": "string"}, "description": "5-8 relevant hashtags"},
    "tiktok": {"type": "string", "description": "TikTok: one punchy line (max 120 characters), no hashtags here"},
    "tiktok_hashtags": {"type": "array", "items": {"type": "string"}, "description": "3-5 relevant hashtags"}},
    "required": ["scores", "youtube_description", "youtube_hashtags", "instagram",
                 "instagram_hashtags", "tiktok", "tiktok_hashtags"]}


SCORE_SCHEMA = {"type": "object", "properties": {"scores": REVIEW_SCHEMA["properties"]["scores"]}, "required": ["scores"]}


def _review_prompt(c: dict, opts: list[dict], rec: list[dict], package: bool) -> str:
    lst = "\n".join(f"{i}. [{o['style']}] {o['title']}  | hook: {o['hook']}  | about: {o.get('based_on', '')}"
                    for i, o in enumerate(opts))
    last = "\n".join(f"- {x['text']}" for x in rec[-15:]) or "- (none yet)"
    tags = " ".join(c["game_tags"]) or "(none)"
    p = f"""You are a strict, neutral judge of captions for ONE short gaming clip.
{_facts(c)}

The options, in random order:
{lst}

Score EVERY option 1-10 on: relevance to the actual clip, originality, curiosity, emotional impact, readability,
platform suitability (YouTube Shorts / Reels / TikTok), accuracy. Use the whole scale. false_claim: copy the exact words
of the option that state something untrue about the clip (a wrong event, person, object or outcome). Normal wording, jokes,
opinions and exaggeration everybody understands are not false claims: then leave it empty. Prefer authentic, specific and interesting over exaggerated clickbait.
curiosity = would a stranger stop scrolling because they must know what happens? A flat description of the scene gets 1-4.
Recent captions on the channel (looking like these = low originality):
{last}"""
    if package:
        p += f"""

Also write the text around the clip (honest to the clip, no hashtag stuffing, no unrelated trending tags; the game's
tags {tags} fit everywhere):
- youtube_description + youtube_hashtags (3-5)
- instagram (hook line + 1-2 lines + a light question; hashtags separately, 5-8)
- tiktok (one punchy line; hashtags separately, 3-5)"""
    return p


# ------------------------------------------------------------------ the two AIs (the app's existing connections)
def _gemini_ok() -> bool:
    from . import providers
    return cfg().get("gemini_enabled", True) is not False and not providers.GEMINI.down


def _chatgpt_ok() -> bool:
    from . import chatgpt
    return chatgpt.enabled() and chatgpt.usable()


def _who(model: str, asked: str) -> dict:
    """Which AI and model answered."""
    m = model or asked
    p = "chatgpt" if m.startswith("chatgpt") else "gemini"
    return {"p": p, "m": m.split(":", 1)[1] if ":" in m else m}


def _ask(which: str, prompt: str, schema: dict, images: list[bytes] | None, temperature: float, task: str) -> tuple[dict, dict]:
    if which == "gemini":
        from . import understand
        d = understand.side_json(prompt, schema, temperature=temperature, images=images or None)
        return d, _who(d.pop("_model", "gemini"), "gemini")
    from . import chatgpt
    d = chatgpt.ask_json(prompt, schema, task=task, images=images or None)
    return d, _who(d.pop("_model", "chatgpt:?"), "chatgpt")


def _clean(o: dict) -> dict | None:
    t = re.sub(r"\s+", " ", str(o.get("title") or "")).strip().strip('"')
    t = re.sub(r"\s#\w+", "", t).strip()
    if not t:
        return None
    st = o.get("style") if o.get("style") in STYLES else "bold"
    return {"style": st, "title": t[:90], "hook": re.sub(r"\s+", " ", str(o.get("hook") or "")).strip().upper()[:40],
            "based_on": str(o.get("based_on") or "")[:140]}


def _tags(xs, game_tags) -> list[str]:
    own = list(game_tags or [])
    out = [("#" + re.sub(r"[^\w]", "", str(h).lstrip("#"))) for h in xs or [] if re.sub(r"[^\w]", "", str(h).lstrip("#"))]
    seen, res = set(), []
    for h in own + out:
        if h.lower() not in seen:
            seen.add(h.lower())
            res.append(h)
    return res


def _rank(pool: list[dict], votes: dict) -> None:
    """Both judges' marks -> one ranking. A judge may favour its own writing, so every mark is compared with the same
    writer's other options, and one writer only gets a lead over the other as far as BOTH judges see that lead."""
    def mean(x):
        return sum(x) / len(x) if x else 0.0
    z, gaps = {}, []
    for p, m in votes.items():
        by = {}
        for i, v in m.items():
            by.setdefault(pool[i]["p"], []).append(v[0])
        al = [v[0] for v in m.values()]
        sd = mean([(v - mean(al)) ** 2 for v in al]) ** 0.5 or 1.0
        z[p] = {i: (v[0] - mean(by[pool[i]["p"]])) / sd for i, v in m.items()}
        if by.get("chatgpt") and by.get("gemini"):
            gaps.append((mean(by["chatgpt"]) - mean(by["gemini"])) / sd)
    lead = min(gaps, key=abs) if len(gaps) == 2 and gaps[0] * gaps[1] > 0 else 0.0
    for i, o in enumerate(pool):
        raw = {p: round(m[i][0], 1) for p, m in votes.items() if i in m}
        if raw:
            o["judges"], o["score"] = raw, round(mean(list(raw.values())), 1)
            o["scores"] = next(m[i][2] for m in votes.values() if i in m)
            o["false_claim"] = {p: m[i][1] for p, m in votes.items() if i in m and m[i][1]}
            o["accurate"] = not o["false_claim"]
            o["rank"] = round(mean([z[p].get(i, -1.0) for p in votes]) + (lead / 2 if o["p"] == "chatgpt" else -lead / 2), 3)


# ------------------------------------------------------------------ run
def run(jid: str, j: dict | None = None) -> dict | None:
    """Writes the caption options, reviews them and returns the result (or None when no AI could answer).
    Does not save anything in the job - copywriter applies it (so your own edits stay on top)."""
    from . import jobs
    j = j or jobs.load(jid)
    if not j:
        return None
    t0 = time.time()
    c = context(j)
    game = c["game"]
    said = spoken(j)
    rec = recent(jid)
    pat = repeated_patterns(rec, game)
    pics = frames(j)
    gens = [p for p, ok in (("gemini", _gemini_ok()), ("chatgpt", _chatgpt_ok())) if ok]
    if not gens:
        log.info("Captions %s: no AI available - keeping Gemini's analysis text", jid)
        return None
    old = [o["title"] for o in ((j.get("copy") or {}).get("captions") or {}).get("options") or []]   # regenerate: new ideas
    prompt = _cand_prompt(c, rec, pat, old)
    opts, errors, by_gen = [], {}, {}

    def gen(p):
        d, who = _ask(p, prompt, CAND_SCHEMA, pics, 0.95, "captions")
        return p, d, who

    with ThreadPoolExecutor(max_workers=2) as ex:              # both AIs write at the same time
        futs = [ex.submit(gen, p) for p in gens]
        for f in futs:
            try:
                p, d, who = f.result(timeout=150)
                by_gen[p] = who
                for o in d.get("options") or []:
                    o = _clean(o)
                    if o:
                        opts.append(dict(o, p=who["p"], m=who["m"]))
            except Exception as e:  # noqa: BLE001
                errors[gens[futs.index(f)]] = str(e)[:160]
    if not opts:
        log.info("Captions %s: no options (%s)", jid, errors)
        return {"error": "; ".join(f"{k}: {v}" for k, v in errors.items()) or "no options"}
    # ---- duplicate filter + quote check (local, no AI)
    def probs(o):
        o["quote_problem"] = quote_problem(o["title"], said) or quote_problem(o["hook"].lower(), said)
        return ([o["quote_problem"]] if o["quote_problem"] else []) + check(o["title"], rec, game)
    for o in opts:
        o["problems"] = probs(o)
        if any(words(o["title"]) == words(t) for t in old):
            o["problems"].append("already suggested for this clip")
    seen = []
    for o in opts:                                              # the two AIs may write the same thing
        if any(words(o["title"]) == words(s) for s in seen):
            o["problems"] = o["problems"] + ["same as another option"]
        seen.append(o["title"])
    ok = [o for o in opts if not o["problems"]]
    if not ok:                                                  # all too close: one replacement round
        p = gens[0]
        try:
            d, who = _ask(p, _cand_prompt(c, rec, pat, [o["title"] for o in opts]), CAND_SCHEMA, pics, 1.0, "captions")
            for o in d.get("options") or []:
                o = _clean(o)
                if o:
                    o = dict(o, p=who["p"], m=who["m"], replacement=True)
                    o["problems"] = probs(o)
                    opts.append(o)
            ok = [o for o in opts if not o["problems"]]
        except Exception as e:  # noqa: BLE001
            errors["replacement"] = str(e)[:160]
    pool = ok or [o for o in opts if not o["quote_problem"]]    # never block a clip: worst case the least-bad one
    if not pool:                                                # only invented quotes: the analysis text stays
        return {"error": "every option quoted words nobody said or was not in English"}
    # ---- both AIs judge blind: own random order each, no names
    keys = ("relevance", "originality", "curiosity", "emotion", "readability", "platform", "accuracy")
    judges = [p for p, good in (("chatgpt", _chatgpt_ok()), ("gemini", _gemini_ok())) if good]
    packer = judges[0] if judges else None

    def judge(p, package):
        order = list(range(len(pool)))
        random.Random(f"{jid}{p}{t0}").shuffle(order)
        d, who = _ask(p, _review_prompt(c, [pool[i] for i in order], rec, package),
                      REVIEW_SCHEMA if package else SCORE_SCHEMA, pics[:1], 0.3, "caption_review")
        marks = {}
        for x in d.get("scores") or []:
            k = x.get("i")
            if isinstance(k, int) and 0 <= k < len(order):
                sc = {q: max(1, min(10, int(x.get(q) or 1))) for q in keys}
                claim = str(x.get("false_claim") or "").strip()
                real = bool(words(claim)) and " ".join(words(claim)) in " ".join(words(pool[order[k]]["title"]))   # must quote the option
                marks[order[k]] = ((sum(sc.values()) + 2 * sc["curiosity"]) / (len(keys) + 2), claim if real else "", sc)
        if len(marks) < len(pool) / 2:
            raise ValueError("the judge did not score the options")
        return d, who, marks

    rv, rwho, votes = None, None, {}
    with ThreadPoolExecutor(max_workers=2) as ex:
        for p, f in [(p, ex.submit(judge, p, p == packer)) for p in judges]:
            try:
                d, who, votes[p] = f.result(timeout=150)
                if p == packer:
                    rv, rwho = d, who
            except Exception as e:  # noqa: BLE001
                errors[f"review {p}"] = str(e)[:160]
    if votes and not rv:                                        # the one writing the platform text failed: ask the other
        p = next(iter(votes))
        try:
            rv, rwho, votes[p] = judge(p, True)
        except Exception as e:  # noqa: BLE001
            errors["platform text"] = str(e)[:160]
    _rank(pool, votes)
    if votes:
        final = dict(max([o for o in pool if o.get("accurate", True)] or pool, key=lambda o: o.get("rank", -9)))
        why = "highest marks from " + " + ".join({"chatgpt": "ChatGPT", "gemini": "Gemini"}[p] for p in votes) + ", judged blind"
    else:                                                       # nobody could judge: first option that passed
        final = dict(pool[0])
        why = "not reviewed (" + "; ".join(errors.values())[:120] + ")"
    final["problems"] = check(final["title"], rec, game)
    pkg = {}
    if rv:
        pkg = {"description": _keep_lines(str(rv.get("youtube_description") or ""), said),
               "hashtags": _tags(rv.get("youtube_hashtags"), c["game_tags"])[:7],
               "instagram": (_keep_lines(str(rv.get("instagram") or ""), said) + "\n\n" +
                             " ".join(_tags(rv.get("instagram_hashtags"), c["game_tags"])[:10])).strip(),
               "tiktok": (_keep_lines(str(rv.get("tiktok") or ""), said) + " " + " ".join(_tags(rv.get("tiktok_hashtags"), c["game_tags"])[:6])).strip()}
    res = {"insights": c.get("insights") or [], "final": final, "options": opts, "reviewer": rwho, "judges": list(votes), "why": why, "pkg": pkg, "errors": errors or None,
           "writers": by_gen, "frames": len(pics), "seconds": round(time.time() - t0, 1), "at": time.time(),
           "avoided": pat}
    log.info("Captions %s: %d options (%s), %d passed the repeat check, picked [%s] by %s, reviewed by %s, %.0f s: %s",
             jid, len(opts), ", ".join(f"{k} {sum(1 for o in opts if o['p'] == v['p'])}" for k, v in by_gen.items()),
             len(ok), final["style"], final["p"], " + ".join(votes) or "nobody", res["seconds"], final["title"])
    return res


def remember(jid: str, j: dict, res: dict) -> None:
    if (j.get("edits") or {}).get("title"):                     # your own title is what goes out: it stays in the history
        return
    f = res["final"]
    c = j.get("moment") or {}
    record({"text": f["title"], "clip": jid, "game": (j.get("game") or {}).get("name") or "",
            "category": c.get("category") or (j.get("ai") or {}).get("mood") or "", "provider": f["p"], "model": f.get("m"),
            "style": f["style"], "reviewer": "+".join(res.get("judges") or []) or None, "hook": f.get("hook"), "kind": "title"})


def remember_yours(jid: str, j: dict, title: str) -> None:
    """You picked / wrote the title yourself: the history follows what really goes out."""
    if not (title or "").strip():
        return
    c = j.get("moment") or {}
    record({"text": title.strip(), "clip": jid, "game": (j.get("game") or {}).get("name") or "",
            "category": c.get("category") or (j.get("ai") or {}).get("mood") or "", "provider": "you", "style": None,
            "reviewer": None, "kind": "title"})
