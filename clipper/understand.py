"""UNDERSTAND: Gemini hears the clip AUDIO (plus a few frames and the Whisper word times) and
returns clean captions, speaker per line, title, hashtags, mood, hook and a 1-10 score."""
from __future__ import annotations

import html
import json
import re
import time
from pathlib import Path

from .core import CFG, DATA, STATE, log, secret

_client = None
_models_cache: list[str] = []
FREE_TIER_HINT = False


class AIBusy(Exception):
    """Gemini is busy / over its limit -> try later."""


class AIKeyProblem(Exception):
    pass


def client():
    global _client
    if CFG.get("ai_providers", {}).get("gemini_enabled", True) is False:
        raise AIKeyProblem("Gemini is turned off in Settings -> AI Providers (clips wait until it is on again)")
    key = secret("GEMINI_API_KEY")
    if not key:
        raise AIKeyProblem("No Gemini key. Paste it after GEMINI_API_KEY= in the .env file.")
    if _client is None:
        from google import genai
        from google.genai import types
        # never wait forever: after 2 minutes try the back-up model / try again later
        _client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=120_000))
    return _client


def _version(name: str) -> tuple:
    m = re.search(r"gemini-(\d+)(?:\.(\d+))?", name)
    major, minor = (int(m.group(1)), int(m.group(2) or 0)) if m else (0, 0)
    stable = 0 if re.search(r"preview|exp|latest", name) else 1
    return (major, minor, stable)


def pick_models(force=False) -> list[str]:
    """List the models this key can use; keep current Flash models that accept audio, newest first."""
    global _models_cache
    if _models_cache and not force:
        return _models_cache
    want = CFG["ai"]["model"]
    names = []
    for m in client().models.list():
        n = m.name.replace("models/", "")
        acts = getattr(m, "supported_actions", None) or []
        if acts and "generateContent" not in acts:
            continue
        if "flash" not in n or any(b in n for b in ("image", "tts", "live", "native-audio", "embedding", "8b", "thinking")):
            continue
        if _version(n)[0] < 3:          # old models are switched off for new keys
            continue
        names.append(n)
    # newest full Flash models first, then the "lite" ones as last back-ups
    names.sort(key=lambda n: (0 if "lite" in n else 1, _version(n)), reverse=True)
    if want:
        names = [want] + [n for n in names if n != want]
    full = [n for n in names if "lite" not in n][:4]
    lite = [n for n in names if "lite" in n][:2]
    _models_cache = full + lite         # newest first, the rest are back-ups
    log.info("Gemini models to use (in order): %s", ", ".join(_models_cache))
    return _models_cache


# ------------------------------------------------------------------ trends (for the score)
TRENDS = DATA / "trends.json"


def _trend_file(game_name: str):
    return DATA / f"trends-{re.sub(r'[^a-z0-9]+', '', game_name.lower())}.json"


def cached_trends(game_name: str) -> dict:
    """What was saved last (no network). Other channels' titles older than 30 days are not used (YouTube's rule)."""
    try:
        t = json.loads(_trend_file(game_name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"fetched": 0, "mine": [], "top_48h": []}
    if time.time() - t.get("found", t.get("fetched", 0)) > 30 * 86400:
        t["top_48h"] = []
    return t


def trends(refresh=False, game_name: str | None = None) -> dict:
    """Your latest public Shorts (numbers the app already has) + titles of popular videos of the last 48 hours about the locked game:
    YouTube's official search, at most once per trends_refresh_hours. Titles only: no view numbers of other channels are read or kept."""
    from . import game as _game
    game_name = game_name or _game.current()["name"]
    old = cached_trends(game_name)
    out = {"fetched": old["fetched"], "found": old.get("found", old["fetched"]), "mine": [], "top_48h": old["top_48h"]}
    try:
        from . import trends as _research
        mine = sorted((v for v in _research.my_videos() if v["kind"] == "short"), key=lambda v: -v["at"])[:25]
        out["mine"] = [{"title": v["title"], "views": v["views"]} for v in mine]
    except Exception as e:  # noqa: BLE001
        log.warning("Your Shorts could not be read for the score (%s)", str(e)[:120])
    every = CFG["ai"]["trends_refresh_hours"] * 3600
    if not refresh and time.time() - out["fetched"] < every:
        return out
    try:
        from . import post
        yt, since = post.service(), time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 48 * 3600))
        top = {}
        for q in (f"{game_name} {CFG['streamer']['language']}", game_name):
            r = yt.search().list(part="snippet", type="video", q=q, videoDuration="short", order="viewCount", maxResults=20,
                                 publishedAfter=since).execute(num_retries=2)
            for i in r.get("items") or []:
                top.setdefault(i["id"]["videoId"], {"title": html.unescape(i["snippet"]["title"])})
            if len(top) >= 10:
                break
        out["top_48h"], out["fetched"], out["found"] = list(top.values())[:20], time.time(), time.time()
        log.info("Trends updated: %d of your Shorts, %d popular %s videos of the last 48 hours", len(out["mine"]), len(top), game_name)
    except Exception as e:  # noqa: BLE001
        out["fetched"] = time.time() - every + 3600                       # tried again in an hour, not with every clip
        log.warning("Popular videos could not be read (%s). Clips are judged without them, next try in an hour", str(e)[:160])
    try:
        tmp = _trend_file(game_name).with_suffix(".tmp")
        tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(_trend_file(game_name))
    except OSError as e:
        log.warning("Trends not saved (%s)", e)
    return out


# ------------------------------------------------------------------ the request
SCHEMA = {
    "type": "object",
    "properties": {
        "score": {"type": "integer", "description": "1-10: will this work as a YouTube Short today"},
        "score_reason": {"type": "string"},
        "mood": {"type": "string", "enum": ["funny", "hype", "fail", "shock", "wholesome"]},
        "title": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
        "hook": {"type": "string", "description": "2-3 word opening label, CAPS"},
        "game_event": {"type": "string", "description": "e.g. wasted, busted, crash, chase, none"},
        "best_start": {"type": "number", "description": "seconds: where the tight Short should start"},
        "best_end": {"type": "number", "description": "seconds: where the tight Short should end"},
        "lines": {"type": "array", "items": {"type": "object", "properties": {
            "speaker": {"type": "string", "enum": ["streamer", "friend", "game"]},
            "words": {"type": "array", "items": {"type": "object", "properties": {
                "text": {"type": "string"}, "start": {"type": "number"}, "end": {"type": "number"}},
                "required": ["text", "start", "end"]}}},
            "required": ["speaker", "words"]}},
        "moments": {"type": "array", "description": "0-2 REAL fail / shock / funny beats (for a quiet meme sound). Empty is normal.",
                    "items": {"type": "object", "properties": {
                        "t": {"type": "number", "description": "seconds from clip start, the exact beat"},
                        "kind": {"type": "string", "enum": ["fail", "shock", "funny"]},
                        "emoji": {"type": "string", "description": "one emoji that fits"},
                        "strength": {"type": "integer", "description": "1 = small, 2 = clear, 3 = huge / everyone reacts"},
                        "why": {"type": "string"}},
                        "required": ["t", "kind", "emoji", "why"]}},
        "music": {"type": "object", "description": "would quiet background music make THIS clip better?",
                  "properties": {"fit": {"type": "boolean"},
                                 "mood": {"type": "string", "enum": ["funny", "happy", "dramatic", "dark", "action", "chill"]},
                                 "why": {"type": "string"}},
                  "required": ["fit", "mood", "why"]},
        "focus": {"type": "array", "description": "for each picture: where the main action is (for the vertical crop)",
                  "items": {"type": "object", "properties": {
                      "frame": {"type": "integer", "description": "picture number 1-4"},
                      "x": {"type": "number", "description": "0 = left edge, 1 = right edge: centre of the main action"},
                      "what": {"type": "string"}},
                      "required": ["frame", "x", "what"]}},
    },
    "required": ["score", "score_reason", "mood", "title", "hashtags", "hook", "lines", "game_event",
                 "best_start", "best_end"],
}
from . import moments as _moments                        # category + 5 factors + confidence: same request, no extra call
SCHEMA["properties"].update(_moments.SCHEMA_PROPS)
SCHEMA["required"] += _moments.REQUIRED


def build_prompt(words, dur, triggers, tr, game: dict | None = None, lengths=None) -> str:
    from . import game as _game
    g = game or _game.current()          # the game is LOCKED per stream - never guessed per clip
    s = dict(CFG["streamer"], game=g["name"], game_hashtags=g["hashtags"] or ["#" + re.sub(r"\W", "", g["name"])])
    m = dict(CFG["moment"])
    if lengths:                          # the clip's own workflow decides its length (live / finished video)
        m["tight_min_seconds"], m["tight_max_seconds"] = int(lengths[0]), int(lengths[1])
    script = ("ROMAN letters (Hinglish style, e.g. 'bhai ye kya ho gaya'). Never Devanagari."
              if s["caption_script"] == "roman" else "Devanagari script (e.g. 'भाई ये क्या हो गया').")
    mine = "\n".join(f"- {e['title']} ({e.get('views') or '?'} views)" for e in tr.get("mine", [])[:15]) or "- (none found)"
    trig = ", ".join(f"{t['type']} {json.dumps(t.get('numbers', {}), ensure_ascii=False)}" for t in triggers)
    wl = "\n".join(f"{w['s']:.2f}-{w['e']:.2f} {w['w']}" for w in words) or "(no speech found)"
    if exact_captions(words):
        captions = """1. Captions: they are made from the rough words below, you do not write them. "lines": only tell which
   parts are spoken by a game character (NPC, radio, cutscene): speaker "game", ONE item in "words" with the start/end
   of that part. Otherwise an empty list."""
        who = ("The streamer talks on the mic." if s.get("has_mic", True) else
               "The streamer has NO mic: the voices are game characters. Judge the GAMEPLAY and what they say (chaos, fails, chases, funny lines).")
    elif s.get("has_mic", True):
        captions = f"""1. Captions: every word the streamer (or a friend) says, in {s['language']} written in {script}
   Swear words: write them normally, we star them out ourselves.
   Use the rough word times as anchors so each word's start/end matches the audio (seconds from clip start,
   between 0 and {dur:.1f}, in order). Split into lines of a few words. For each line say who speaks:
   "streamer" (the main voice, loudest mic), "friend" (another real person on voice chat) or "game"
   (a game character, NPC, radio, cutscene). Game lines will be dropped."""
        who = "The streamer talks on the mic."
    else:
        captions = f"""1. Captions: the streamer has NO MIC - there is only game sound. Do NOT caption game characters.
   Instead write 6-12 short ACTION / STORY tags that tell what happens, like a funny editor would, in
   {s['language']} written in {script} CAPS, 1-3 words each (mostly 1-2), many inside asterisks, e.g.
   "*POLICE AA GAYI*", "BHAAG", "*CRASH*", "BAS 2 SECOND...", "*WASTED* 💀", "YE KYA THA 😭".
   Each tag is one line with speaker "streamer" and ONE item in "words" (the whole tag as text) with the
   start/end (seconds from clip start, in order, 0.6-2.5 s each) of the moment it describes."""
        who = "The streamer has NO mic: judge the GAMEPLAY itself (chaos, fails, chases, crashes, funny NPCs, wasted/busted)."
    return f"""You are the editor of a {s['language']} gaming YouTube Shorts channel ({s['handle']}).
The streamer plays {s['game']} live. The game is ALWAYS called "{s['game']}" - never guess another name from the picture.
{who}
You get the AUDIO of a {dur:.1f} s clip, a few frames from it, what triggered the clip, and rough speech-to-text
words with times (seconds from clip start). The rough words may be wrong; trust your ears.

TASKS
{captions}
2. title: make a stranger stop scrolling. Open a question that only watching answers, or name the single oddest REAL
   detail: who did what to whom, the one mistake, the line somebody said, the price, the plan that broke. Write it like a
   person telling a friend, in simple English. 4-10 words, max 60 characters, 0-1 emoji, no hashtags.
   Never use the pattern "<something> In {s['game']}!" and never "Gone Wrong", "Epic", "Ultimate", "Insane", "Crazy".
   Never promise something the clip does not show.
3. hashtags: 4-6, always include {' '.join(s['game_hashtags'][:2])}.
4. mood: funny, hype, fail, shock or wholesome.
5. hook: 2-3 word CAPS opener shown for the first second (e.g. "BHAI KYA!", "WASTED", "ESCAPE?").
6. game_event: what happens in the game (wasted, busted, crash, chase, fight, none...).
7. best_start / best_end: the tightest part that still tells the whole moment, {m.get('tight_min_seconds', 12)}-{m.get('tight_max_seconds', 30)} s long.
   Start right before the action (no slow build-up), end right after the payoff/reaction. Seconds from clip start.
   Caption times stay relative to the FULL clip (we shift them).
8. score 1-10 = "will this work on YouTube Shorts TODAY". Compare with what works on this channel (below). Be strict:
   normal driving, menus, loading, nothing happening = 1-3. A real funny/shocking/hype moment that a stranger
   understands in 2 seconds without context = 7-10.
   Judge: excitement / intensity, funny moments and reactions, unexpected events, important gameplay moments,
   strong emotional reactions, interesting conversation, chat going wild (if chat numbers are given), and above
   all: does it work ALONE as a short video (setup + payoff inside the clip, the reaction not cut off)?
   Use the same scale every time: 7 = good, 8 = very good, 9 = standout (most people would watch it to the end
   and share it), 10 = exceptional (one of the best moments of the whole stream). 9 and 10 are rare.
9. moments: 0-2 exact beats where a meme sound would land: a real FAIL (crash, death, WASTED), a real SHOCK
   (sudden surprise) or a really FUNNY line. Seconds from clip start. strength: 1 small, 2 clear, 3 huge.
   Be strict: most clips have NO such beat, so an empty list is normal. Never invent one. A sound on a weak
   moment makes the Short worse.
11. music: fit = true ONLY when quiet background music would clearly make this clip better: a chase / fast
   driving / action montage, a dramatic build-up, a calm scenic moment, a silly scene with little talking.
   fit = false when the clip is mostly talking or a conversation, when the game already plays music or radio,
   when it is one quick joke, or when the sounds of the game ARE the moment. About 2 of 3 clips should be false.
   mood = the kind of music that would fit.
12. {_moments.prompt_part(s['game'])}
   best_start / best_end: include the SETUP before the event, the WHOLE punchline / action, and the REACTION
   after it; never start or end in the middle of a sentence; never remove context that changes what was meant.
10. focus: for each of the pictures (in order, 1-4): x = where the MAIN action / the most important character is,
   0 = left edge, 1 = right edge. Not simply the biggest person: who the moment is about.

THE CHANNEL'S SHORTS:
{mine}

TRIGGERS: {trig}

ROUGH WORDS (start-end word):
{wl}
"""


CHATGPT_NOTE = """
IMPORTANT - YOU CANNOT HEAR THIS CLIP (no sound was sent). Judge it from the pictures and the rough words only.
Captions: use the rough words as they are (same times); fix only obvious speech-to-text mistakes; never invent speech.
If nobody speaks, write the action / story tags instead. Be careful with "intensity": you cannot hear how loud it is."""


def ask(*a, **k) -> dict:
    """Clip analysis (_ask) + which of your data was used as background for this clip."""
    from . import game as _game, learning
    t = learning._now.t = learning.assign()                                # one tip is tried on every second clip
    try:
        d = _ask(*a, **k)
    finally:
        learning._now.t = None
    d["_trial"] = t
    g = k.get("game") or (a[5] if len(a) > 5 else None) or _game.current()
    d["_learned"] = learning.used(g["name"])
    return d


def _ask(audio_mp3: bytes, frames_jpg: list[bytes], words, dur, triggers, game: dict | None = None, lengths=None) -> dict:
    """Clip analysis. Gemini (hears + sees the clip); while Gemini is unavailable and the ChatGPT back-up is on,
    ChatGPT (sees the pictures + reads the rough words - it cannot hear). Raises AIBusy when neither can."""
    from . import providers
    if providers.use_chatgpt_now():
        return _chatgpt_ask(frames_jpg, words, dur, triggers, game, lengths)
    if not providers.gemini_available():          # down, no back-up: wait (pending work is kept), don't hammer it
        raise AIBusy("Gemini unavailable (" + providers.GEMINI.reason[:120] + ") - waiting; it is checked again by itself")
    providers.gemini_started()
    try:
        d = _gemini_ask(audio_mp3, frames_jpg, words, dur, triggers, game, lengths)
        providers.gemini_ok()
        return d
    except (AIBusy, AIKeyProblem) as e:
        providers.gemini_failed(e)
        if providers.use_chatgpt_now():
            return _chatgpt_ask(frames_jpg, words, dur, triggers, game, lengths)
        raise
    finally:
        providers.gemini_finished()


def _chatgpt_ask(frames_jpg, words, dur, triggers, game=None, lengths=None) -> dict:
    from . import chatgpt, providers
    from . import game as _game
    game = game or _game.current()
    prompt = build_prompt(words, dur, triggers, trends(game_name=game["name"]), game, lengths) + CHATGPT_NOTE
    providers.chatgpt_started(fallback=True)
    try:
        d = chatgpt.ask_json(prompt, SCHEMA, task="clip_analysis", images=frames_jpg)
        providers.chatgpt_finished(True)
        d["_provider"], d["_no_audio"] = "chatgpt", True
        return d
    except chatgpt.ChatGPTError as e:
        providers.chatgpt_finished(False, e)
        raise AIBusy(f"Gemini unavailable and ChatGPT could not answer ({e}) - the clip waits") from e


_last_model = None
_rest: dict[str, float] = {}                             # model -> until when its DAILY quota is taken as used up


def _awake(models: list[str]) -> list[str]:
    """Models worth asking: one whose daily limit was just reached is left out for 20 minutes instead of being
    asked with every clip (it was 87 useless questions per model on one day). All resting = ask them all."""
    now = time.time()
    return [m for m in models if _rest.get(m, 0) < now] or models


def _note_limit(model: str, msg: str) -> None:
    if "perday" in msg.lower().replace(" ", "").replace("_", ""):
        _rest[model] = time.time() + 1200


def _model_notice(model: str):
    """Clip analysis never changes model silently: one notification at every change."""
    global _last_model
    best = pick_models()[0]
    if model != (_last_model or best):
        text = (f"Clip analysis is back on the main Gemini model ({model})." if model == best else
                f"Gemini's main model is over its limit or busy. Clips are now analysed by {model}"
                + (" (a much weaker model: check scores before you post)." if "lite" in model else "."))
        STATE.event(text, "ai_error")
        log.warning("AI model changed: %s", text)
    _last_model = model


def _gemini_ask(audio_mp3: bytes, frames_jpg: list[bytes], words, dur, triggers, game: dict | None = None, lengths=None) -> dict:
    from google.genai import types, errors
    from . import game as _game
    global FREE_TIER_HINT
    game = game or _game.current()
    prompt = build_prompt(words, dur, triggers, trends(game_name=game["name"]), game, lengths)
    parts = [types.Part.from_bytes(data=audio_mp3, mime_type="audio/mp3")]
    parts += [types.Part.from_bytes(data=f, mime_type="image/jpeg") for f in frames_jpg]
    parts.append(types.Part.from_text(text=prompt))
    cfg = types.GenerateContentConfig(response_mime_type="application/json", response_schema=SCHEMA,
                                      temperature=0.4)
    last = None
    for model in _awake(pick_models()):
        try:
            t0 = time.time()
            r = client().models.generate_content(model=model, contents=[types.Content(role="user", parts=parts)], config=cfg)
            data = json.loads(r.text)
            data["_model"] = model
            data["_seconds"] = round(time.time() - t0, 1)
            weak = model != pick_models()[0]
            STATE.lamp("ai", "yellow" if FREE_TIER_HINT or weak else "green",
                       (f"Back-up model: {model}" if weak else model) + (" - FREE TIER (may run out mid-stream)" if FREE_TIER_HINT else ""))
            _model_notice(model)
            return data
        except errors.APIError as e:
            msg = str(e)
            last = e
            if "free_tier" in msg.lower():
                FREE_TIER_HINT = True
            if e.code in (401, 403) or "API_KEY_INVALID" in msg:
                STATE.lamp("ai", "red", "Gemini key is wrong or blocked")
                raise AIKeyProblem("Gemini key is wrong or blocked. Make a new one at aistudio.google.com/apikey") from e
            if e.code in (404,):
                continue                                   # model gone -> next one
            if e.code in (429, 500, 503, 504) or "RESOURCE_EXHAUSTED" in msg or "UNAVAILABLE" in msg:
                log.warning("Gemini %s busy/limit (%s) - trying next model", model, e.code)
                _note_limit(model, msg)
                continue
            raise
        except json.JSONDecodeError as e:
            last = e
            continue
        except Exception as e:  # noqa: BLE001  - timeouts / network: try the next model
            if "timed out" in str(e).lower() or "timeout" in type(e).__name__.lower() or "connect" in str(e).lower():
                log.warning("Gemini %s did not answer in time - trying next model", model)
                last = e
                continue
            raise
    STATE.lamp("ai", "yellow", "Gemini busy / over limit" + (" (FREE TIER limit)" if FREE_TIER_HINT else ""))
    raise AIBusy(str(last))


def ask_json(prompt: str, schema: dict, temperature: float = 0.3, lite_first: bool = False,
             audio_mp3: bytes | None = None, images: list[bytes] | None = None) -> dict:
    """A JSON question for Gemini (optionally with sound + pictures). While Gemini is unavailable and the ChatGPT
    back-up is on, ChatGPT answers instead (pictures yes, sound no)."""
    from . import providers
    if providers.use_chatgpt_now():
        return _chatgpt_json(prompt, schema, audio_mp3, images)
    if not providers.gemini_available():          # down, no back-up: wait (pending work is kept), don't hammer it
        raise AIBusy("Gemini unavailable (" + providers.GEMINI.reason[:120] + ") - waiting; it is checked again by itself")
    providers.gemini_started()
    try:
        d = _gemini_json(prompt, schema, temperature, lite_first, audio_mp3, images)
        providers.gemini_ok()
        return d
    except (AIBusy, AIKeyProblem) as e:
        providers.gemini_failed(e)
        if providers.use_chatgpt_now():
            return _chatgpt_json(prompt, schema, audio_mp3, images)
        raise
    finally:
        providers.gemini_finished()


def _chatgpt_json(prompt, schema, audio_mp3=None, images=None) -> dict:
    from . import chatgpt, providers
    if audio_mp3:
        prompt += "\n\n(You cannot hear the sound of this part - judge from the text and pictures only.)"
    providers.chatgpt_started(fallback=True)
    try:
        d = chatgpt.ask_json(prompt, schema, task="gemini_fallback", images=images)
        providers.chatgpt_finished(True)
        return d
    except chatgpt.ChatGPTError as e:
        providers.chatgpt_finished(False, e)
        raise AIBusy(f"Gemini unavailable and ChatGPT could not answer ({e})") from e


def _gemini_json(prompt: str, schema: dict, temperature: float = 0.3, lite_first: bool = False,
                 audio_mp3: bytes | None = None, images: list[bytes] | None = None, lite_only: bool = False) -> dict:
    """Question to the SAME Gemini key + model list (no extra AI service), optionally with a sound clip and
    pictures. Returns the JSON answer."""
    from google.genai import types, errors
    cfg = types.GenerateContentConfig(response_mime_type="application/json", response_schema=schema, temperature=temperature)
    if audio_mp3 or images:
        parts = ([types.Part.from_bytes(data=audio_mp3, mime_type="audio/mp3")] if audio_mp3 else [])
        parts += [types.Part.from_bytes(data=f, mime_type="image/jpeg") for f in images or []]
        parts.append(types.Part.from_text(text=prompt))
        prompt = [types.Content(role="user", parts=parts)]
    models = pick_models()
    if lite_first:                                    # small, frequent questions: cheapest model first
        models = sorted(models, key=lambda m: 0 if "lite" in m else 1)
    if lite_only:                                     # side work: never spends the main models' quota
        models = [m for m in models if "lite" in m]
    last = None
    for model in _awake(models):
        try:
            r = client().models.generate_content(model=model, contents=prompt, config=cfg)
            d = json.loads(r.text)
            d["_model"] = model
            return d
        except errors.APIError as e:
            last = e
            if e.code in (401, 403) or "API_KEY_INVALID" in str(e):
                raise AIKeyProblem("Gemini key is wrong or blocked") from e
            if e.code in (404, 429, 500, 503, 504) or "RESOURCE_EXHAUSTED" in str(e) or "UNAVAILABLE" in str(e):
                _note_limit(model, str(e))
                continue
            raise
        except json.JSONDecodeError as e:
            last = e
            continue
        except Exception as e:  # noqa: BLE001
            if "timed out" in str(e).lower() or "timeout" in type(e).__name__.lower() or "connect" in str(e).lower():
                last = e
                continue
            raise
    raise AIBusy(str(last))


def side_json(prompt: str, schema: dict, temperature: float = 0.3, images: list[bytes] | None = None) -> dict:
    """Side work (caption options, research): only the lite models, so the main models' quota stays for clip analysis.
    A failure here never counts against Gemini's health, so it can't switch live clip analysis to the back-up."""
    return _gemini_json(prompt, schema, temperature, images=images, lite_only=True)


TEXT_TASKS = {"highlights": "Finding highlights in finished videos (transcript)",
              "live_check": "Live stream talk check (every ~2 min)"}


def provider(task: str) -> str:
    """Which AI the user picked for a text task: "chatgpt" or "gemini" (Settings -> AI Providers)."""
    return "chatgpt" if CFG.get("ai_providers", {}).get(task, "gemini") == "chatgpt" else "gemini"


def ask_text(task: str, prompt: str, schema: dict, temperature: float = 0.3, lite_first: bool = False) -> dict:
    """Text-only question for one of TEXT_TASKS. ChatGPT (your plan) if picked + connected, else Gemini.
    When ChatGPT can't answer (usage limit, busy, signed out), [ai_providers] when_unavailable decides:
    "gemini" = ask Gemini instead (your existing key), "skip" = skip this question.
    There is no OpenAI API-key / API-billing path at all."""
    if provider(task) == "chatgpt":
        from . import chatgpt
        if chatgpt.usable():
            try:
                return chatgpt.ask_json(prompt, schema, task=task)
            except chatgpt.ChatGPTError as e:
                if CFG.get("ai_providers", {}).get("when_unavailable", "wait") != "gemini":
                    raise AIBusy(f"ChatGPT: {e} (not switching to Gemini - your setting)") from e
                log.info("ChatGPT could not answer (%s) - asking Gemini for this %s", e, task)
        elif chatgpt.connected() and chatgpt.enabled() and CFG.get("ai_providers", {}).get("when_unavailable", "wait") != "gemini":
            raise AIBusy("ChatGPT not available right now (not switching to Gemini - your setting)")
    return ask_json(prompt, schema, temperature=temperature, lite_first=lite_first)


# ------------------------------------------------------------------ clean up the answer
SWEARS_FILE = Path(__file__).resolve().parent.parent / "swears.txt"


def _swears() -> list[str]:
    if SWEARS_FILE.exists():
        return [w.strip().lower() for w in SWEARS_FILE.read_text(encoding="utf-8").splitlines()
                if w.strip() and not w.startswith("#")]
    return []


def star(word: str, swears: list[str]) -> str:
    core = re.sub(r"[^\w]", "", word.lower())
    for s in swears:
        if core == s or (len(s) >= 5 and core.startswith(s)):
            if len(word) <= 2:
                return word[0] + "*"
            return word[0] + "*" * (len(word) - 2) + word[-1]
    return word


_DEVA = re.compile("[\u0900-\u097F]")


def caption_mode() -> str:
    m = (CFG.get("captions") or {}).get("words", "spoken")
    return m if m in ("auto", "spoken", "tags") else "spoken"


def relisten(j: dict) -> dict | None:
    """A clip from before 11 Dec 2026: its captions were written by the AI, or heard in one fixed language (English game speech
    came out as Hindi nonsense). They are replaced by the really spoken words the next time it is rendered.
    Lines you changed yourself stay. -> what to save, or None."""
    from . import listen
    if caption_mode() == "tags" or j.get("heard_lang") or "captions" in (j.get("edits") or {}) or not j.get("captions") or j.get("captions_checked"):
        return None
    if j.get("source") in ("ranking", "upload"):           # (made from its clips' own captions)
        return None
    w = j["window"]
    a, b = min(j["edits"].get("start", w["start"]), w["start"]), max(j["edits"].get("end", w["end"]), w["end"])
    words, lang = listen.exact_words(j["raw"], a, b - a, listen.voice_track(j.get("info") or {}), language=j.get("lang"))
    caps = spoken_captions(words, b - a) if words else []
    if caps is None:
        return None                                        # Roman letters did not work right now: next time
    if len(words) < 3 and caption_mode() == "auto":
        return {"captions_checked": True}
    return {"captions_before": j["captions"], "heard_lang": lang, "captions_checked": True,
            "captions": [dict(c, s=round(c["s"] + a - w["start"], 2), e=round(c["e"] + a - w["start"], 2)) for c in caps]}


def exact_captions(words) -> bool:
    """True = the captions are the really spoken words; False = the AI writes them (story tags when nobody talks)."""
    m = caption_mode()
    return m == "spoken" or (m == "auto" and len(words or []) >= 3)


def romanise(words: list[dict]) -> list[dict] | None:
    """Hindi words in Roman letters, same words, same times. None = it did not work."""
    if CFG["streamer"].get("caption_script") != "roman" or not any(_DEVA.search(w["w"]) for w in words):
        return words
    try:
        d = side_json("Write each Hindi / Hinglish word in easy Roman letters the way people type it (bhai, kya, nahi); English "
                      "words in normal English spelling. Same number of words, same order, nothing added.\n"
                      + json.dumps([w["w"] for w in words], ensure_ascii=False),
                      {"type": "object", "properties": {"words": {"type": "array", "items": {"type": "string"}}}, "required": ["words"]},
                      temperature=0.1)
        out = d.get("words") or []
        if len(out) == len(words) and all(str(x).strip() and not _DEVA.search(str(x)) for x in out):
            return [dict(w, w=str(x).strip()) for w, x in zip(words, out)]
        log.warning("Roman captions: %d words came back for %d", len(out), len(words))
    except Exception as e:  # noqa: BLE001
        log.warning("Roman captions failed: %s", str(e)[:160])
    return None


def spoken_captions(words: list[dict], dur: float, data: dict | None = None) -> list[dict] | None:
    """Captions = what is really said, at the time it is said. With a mic, parts of game characters are left out."""
    sw = _swears()
    ws = [w for w in words if 0 <= w["s"] < dur and w.get("p", 1) >= 0.2]
    if CFG["streamer"].get("has_mic"):
        game = [(float(x.get("start", 0)), float(x.get("end", 0))) for ln in (data or {}).get("lines") or []
                if ln.get("speaker") == "game" for x in ln.get("words") or []]
        ws = [w for w in ws if not any(a <= (w["s"] + w["e"]) / 2 <= b for a, b in game)]
    ws = romanise(ws) if ws else ws
    if ws is None:
        return None
    out: list[dict] = []
    for w in ws:
        t, e = star(w["w"], sw), round(min(w["e"], dur), 2)
        if out and w["s"] - out[-1]["s"] < 0.17 and len(out[-1]["w"]) + len(t) <= 12:     # too fast to read alone: "where you"
            out[-1].update(w=out[-1]["w"] + " " + t, e=e)
        else:
            if out and out[-1]["e"] > w["s"]:
                out[-1]["e"] = w["s"]
            out.append({"w": t, "s": w["s"], "e": e, "spk": "streamer"})
    return out


def captions_for(words: list[dict], data: dict, dur: float) -> list[dict]:
    if exact_captions(words):
        c = spoken_captions(words, dur, data)
        if c is not None:
            return c
        return []                                          # no text is better than wrong text
    return [] if caption_mode() == "spoken" else clean_captions(data, dur)


def clean_captions(data: dict, dur: float) -> list[dict]:
    """Drop game lines, keep word times in order and inside the clip, star out swears."""
    sw = _swears()
    out, last_end = [], 0.0
    for line in data.get("lines", []):
        if line.get("speaker") == "game":
            continue
        for w in line.get("words", []):
            t = (w.get("text") or "").strip()
            if not t:
                continue
            s = max(float(w.get("start", 0)), last_end)
            e = max(float(w.get("end", s + 0.2)), s + 0.08)
            if s >= dur:
                break
            e = min(e, dur)
            out.append({"w": star(t, sw), "s": round(s, 2), "e": round(e, 2), "spk": line.get("speaker")})
            last_end = e
    return out
