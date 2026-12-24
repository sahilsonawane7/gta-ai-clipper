"""Settings page: one list of every REAL setting (where it lives in config.toml, its default, its limits).
Saving writes config.toml (comments kept) and updates the running app. Secrets go to .env only and
are never sent back to the page (only "saved: yes/no")."""
from __future__ import annotations

import os
import re
import shutil
import threading
from pathlib import Path

from .core import CFG, DATA, ROOT, STATE, log, secret, set_config_value, set_secret, has_nvidia

APP_VERSION = "2.3"
STARTUP_LNK = Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs\Startup\GTA6 AI Clipper.lnk"

FONTS = [("Impact", "impact.ttf"), ("Arial Black", "ariblk.ttf"), ("Bahnschrift", "bahnschrift.ttf"),
         ("Segoe UI Black", "seguibl.ttf"), ("Segoe UI Bold", "segoeuib.ttf"), ("Verdana Bold", "verdanab.ttf"),
         ("Trebuchet MS Bold", "trebucbd.ttf"), ("Arial Bold", "arialbd.ttf"), ("Georgia Bold", "georgiab.ttf"),
         ("Comic Sans MS Bold", "comicbd.ttf"), ("Nirmala UI", "Nirmala.ttc")]
TIMEZONES = ["Asia/Kolkata", "Asia/Dubai", "Asia/Karachi", "Asia/Dhaka", "Asia/Kathmandu", "Asia/Singapore",
             "Asia/Tokyo", "Europe/London", "Europe/Berlin", "America/New_York", "America/Chicago",
             "America/Los_Angeles", "Australia/Sydney", "UTC"]
SENS = {"low": (7.0, 2.0, 15.0), "medium": (5.0, 3.0, 13.0), "high": (3.5, 5.0, 10.0)}   # game dB, top %, shout dB
PLACEHOLDERS = {"title", "hashtags", "game", "handle", "channel", "stream_link", "date", "description"}
DEFAULT_DESC = "{title}\n\n{hashtags}\n\nFull stream: {stream_link}\n\n{handle} - {channel}"

T = "︎"      # draw symbols as plain (gold) text, never as colour emoji
CATEGORIES = [
    ("general", "General", "⚙" + T), ("account", "Account", "◉"), ("ai", "AI Configuration", "✦"), ("aiproviders", "AI Providers", "◇"),
    ("capture", "Capture & Replay", "◎"), ("finished", "Clip Generation Settings", "▦"),
    ("recording", "Recording Recovery & Quality", "◉"), ("livefilter", "Live Clip Quality Filter", "★" + T), ("moments", "Moment Detection Settings", "◎"), ("clips", "Clip Style & Detection", "✂" + T), ("video", "Video Quality", "▣"),
    ("captions", "Captions & Subtitles", "T"), ("youtube", "YouTube Integration", "▶" + T),
    ("schedule", "Upload Scheduling", "◷"), ("storage", "Storage", "▤"), ("notify", "Notifications", "◈"),
    ("cleanup", "Clip Deletion", "✕"), ("privacy", "Privacy & Security", "⬢"), ("about", "About", "ⓘ"),
]


def F(cat, id, label, type, default=None, help="", **kw):
    return dict(cat=cat, id=id, label=label, type=type, default=default, help=help, **kw)


def opts(*pairs):
    return [{"value": v, "label": l} for v, l in pairs]


FIELDS = [
    # ---------------------------------------------------------------- General
    F("general", "ui.theme", "Theme", "select", "graphite", "Colours of every page.",
      options=opts(("graphite", "Minimal Graphite"), ("ocean", "Ocean Blue"), ("gold", "Premium Gold (old)"))),
    F("general", "_lang", "Page language", "info", help="English. (Other page languages are not available yet. "
      "The language you SPEAK on stream is under Captions & Subtitles.)"),
    F("general", "app.start_with_windows", "Start the clipper when Windows starts", "bool", True,
      "Adds / removes the shortcut in your Windows Startup folder."),
    F("general", "performance.game_mode", "Game mode: clips wait while I play or record on this PC", "bool", True,
      "On while a full-screen game is in front or OBS records on this PC. Making clips then waits and goes on by itself when you stop, "
      "so the graphics card belongs to your game. Streams are still recorded and moments are still found."),
    F("general", "trends.when_closed", "Keep researching while the app is closed", "bool", False,
      "A small Windows task checks every 4 hours for a minute or two: popular videos for your game and your own view numbers. "
      "Between checks nothing runs. It never uses the graphics card and does nothing while the app or OBS is open. The PC must be on."),
    F("general", "app.open_browser", "Open the review page when the clipper starts", "bool", True, restart=True),
    F("general", "ui.default_tab", "Default clips view", "select", "best",
      options=opts(("best", "Best first"), ("new", "Newest"), ("todo", "To review"), ("scheduled", "Scheduled"))),

    # ---------------------------------------------------------------- Account
    F("account", "streamer.handle", "Channel handle", "text", "@YourChannel", "Shown in descriptions.", pattern=r"^@[\w.\-]{2,40}$"),
    F("account", "streamer.channel_url", "Channel link", "text", "https://www.youtube.com/@YourChannel",
      "Used to find your live stream and your own Shorts.", pattern=r"^https://(www\.)?youtube\.com/.+", restart=True),
    F("account", "_yt", "YouTube account", "status", source="youtube"),
    F("account", "_gem", "Gemini AI", "status", source="gemini"),

    # ---------------------------------------------------------------- AI
    F("aiproviders", "_chatgpt", "ChatGPT", "chatgpt"),
    F("aiproviders", "_geminicard", "Gemini", "geminicard"),
    F("aiproviders", "ai_providers.chatgpt_enabled", "Use ChatGPT", "bool", True,
      "Off = no ChatGPT request at all (you stay signed in). Its tasks then keep Gemini's text."),
    F("aiproviders", "ai_providers.chatgpt_model", "ChatGPT model", "select", "",
      "Only models your ChatGPT plan lists for this app.", options_from="chatgpt_models"),
    F("aiproviders", "ai_providers.gemini_enabled", "Use Gemini", "bool", True,
      "Off = no Gemini request. Clip analysis needs Gemini (it hears the audio), so new clips WAIT until it is on again."),
    F("aiproviders", "_route", "Which AI does each task", "info",
      help="ChatGPT and Gemini work at the same time on different clips: Gemini analyses the next clip while ChatGPT writes "
           "the text of the last one and FFmpeg renders. Only text goes to ChatGPT (transcript + Gemini's scene notes), never the video."),
    F("aiproviders", "ai_providers.dual_captions", "Dual AI captions (Gemini + ChatGPT)", "bool", True,
      "Title, hook, hashtags, YouTube description, Instagram and TikTok captions: Gemini and ChatGPT each write 8 options "
      "in different styles, both judge all options blind, and captions too close to recent ones are "
      "filtered out. Uses your ChatGPT plan only - never a paid API. Off = the per-task choices below."),
    F("aiproviders", "ai_providers.title", "Video title", "select", "chatgpt", options=opts(("chatgpt", "ChatGPT (your plan)"), ("gemini", "Gemini"))),
    F("aiproviders", "ai_providers.description", "YouTube description", "select", "chatgpt",
      "Goes on top of your description template (or where you put {description}).", options=opts(("chatgpt", "ChatGPT (your plan)"), ("gemini", "Gemini"))),
    F("aiproviders", "ai_providers.instagram", "Instagram caption", "select", "chatgpt", "Shown in the clip, ready to copy.", options=opts(("chatgpt", "ChatGPT (your plan)"), ("gemini", "Gemini"))),
    F("aiproviders", "ai_providers.hashtags", "Hashtags", "select", "chatgpt", "The game's own tags always come first.", options=opts(("chatgpt", "ChatGPT (your plan)"), ("gemini", "Gemini"))),
    F("aiproviders", "ai_providers.hook", "Hook text", "select", "chatgpt", "The 2-3 words in the first second.", options=opts(("chatgpt", "ChatGPT (your plan)"), ("gemini", "Gemini"))),
    F("aiproviders", "ai_providers.caption_fix", "Caption correction", "select", "chatgpt",
      "Fixes clear speech-to-text mistakes in Gemini's captions (same words, same timing).", options=opts(("chatgpt", "ChatGPT (your plan)"), ("gemini", "Gemini"))),
    F("aiproviders", "ai_providers.thumb_ideas", "Thumbnail concepts", "select", "chatgpt", "3 ideas in words (no picture).", options=opts(("chatgpt", "ChatGPT (your plan)"), ("gemini", "Gemini"))),
    F("aiproviders", "ai_providers.highlights", "Highlight detection in finished videos", "select", "gemini",
      "Reads the transcript of a finished stream / long video and picks the best moments.", options=opts(("gemini", "Gemini"), ("chatgpt", "ChatGPT (your plan)"))),
    F("aiproviders", "ai_providers.live_check", "Funny-moment check while live", "select", "gemini",
      "One short text question about the last ~2.5 minutes of talk, every ~2 minutes.", options=opts(("gemini", "Gemini"), ("chatgpt", "ChatGPT (your plan)"))),
    F("aiproviders", "_gemonly", "Gemini first", "info",
      help="Gameplay analysis, clip quality score and scene understanding (it hears the audio and looks at frames), the clip check "
           "before upload and game detection from the picture use Gemini. Only while Gemini is unavailable does ChatGPT take over "
           "(below) - it sees the pictures and reads the transcript, but cannot hear the clip."),
    F("aiproviders", "ai_providers.failover", "Automatic ChatGPT back-up when Gemini is unavailable", "bool", True,
      "Only with your ChatGPT sign-in and authorised plan usage - never a paid API key. If plan usage can't be verified, "
      "AI work pauses safely and continues when Gemini is back."),
    F("aiproviders", "ai_providers.fail_threshold", "Failed Gemini requests before switching", "int", 2,
      "in a row (each request already tries every Gemini model). A wrong / blocked key or a used-up daily quota switches at once.",
      min=1, max=5),
    F("aiproviders", "ai_providers.when_unavailable", "When ChatGPT can't answer", "select", "wait",
      "Usage limit reached, busy, signed out or turned off. Title, hashtags, hook and captions then stay as Gemini already wrote "
      "them (no new request).", options=opts(("wait", "Wait for ChatGPT - try again later by itself"),
                                              ("gemini", "Ask Gemini instead (one extra Gemini request)"))),
    F("aiproviders", "ai_providers.use_ai_description", "Put the written description in uploads", "bool", True,
      "On top of your YouTube description template (Settings -> YouTube). Off = only your template."),
    F("aiproviders", "_images", "Image generation", "info",
      help="ChatGPT: not available - OpenAI's ChatGPT plan usage for apps does not support image generation, and DrekQuel never "
           "uses the paid Images API. ComfyUI (local): not set up in DrekQuel yet - nothing is installed or connected."),
    F("aiproviders", "_billing", "Separate API billing", "info",
      help="Off - not used. DrekQuel has no OpenAI API key, never pays per request and never buys credits. ChatGPT tasks use only "
           "your ChatGPT plan and stop when its allowance is used up."),
    F("ai", "_gem2", "Gemini connection", "status", source="gemini"),
    F("ai", "GEMINI_API_KEY", "Gemini API key", "secret", help="Get one at aistudio.google.com/apikey. Saved in .env, never shown again."),
    F("ai", "ai.model", "Model", "select", "", "Only models your key can really use are listed.", options_from="models"),
    F("ai", "ai.sensitivity", "Highlight detection sensitivity", "select", "medium",
      "How easily a loud game moment (or your shout) makes a clip. Higher = more clips.",
      options=opts(("low", "Low - only big moments"), ("medium", "Medium"), ("high", "High - more clips"), ("custom", "Custom (numbers below)"))),
    F("ai", "game_trigger.over_normal_db", "Game moment: dB above normal", "float", 5.0, "Lower = more clips.", min=1, max=20, step=0.5, advanced=True),
    F("ai", "game_trigger.top_percent", "Game moment: loudest % of the last 3 min", "float", 3.0, "Higher = more clips.", min=0.5, max=15, step=0.5, advanced=True),
    F("ai", "shout.over_normal_db", "Shout: dB above your normal voice", "float", 13.0, "Only used with a mic.", min=4, max=25, step=0.5, advanced=True),
    F("ai", "ui.hide_below_score", "Minimum highlight score shown", "float", 5.0,
      "Clips under this score are hidden on the clips page (Show low scores still shows them).", min=0, max=10, step=0.5),
    F("ai", "moment.tight_cut", "AI picks the tightest part of each moment", "bool", True),
    F("ai", "game_trigger.wasted_screen", "Count WASTED / BUSTED screens as moments", "bool", True),
    F("ai", "game_trigger.cooldown_seconds", "At most one game-moment clip every", "int", 60, "seconds", min=10, max=600),
    F("ai", "after_stream.enabled", "Scan the whole stream after it ends", "bool", True),
    F("ai", "after_stream.max_clips", "Clips from the after-stream scan", "int", 10, min=1, max=40),
    F("ai", "ai.trends_refresh_hours", "Refresh trending Shorts every", "int", 6, "hours (used for the score)", min=1, max=72),

    # ---------------------------------------------------------------- Capture
    F("capture", "capture.mode", "Capture source", "select", "youtube", restart=True,
      options=opts(("youtube", "YouTube live stream (PS5 streams straight to YouTube)"), ("obs", "OBS Replay Buffer (capture card)"))),
    F("capture", "_rq", "Recording quality (YouTube mode)", "info",
      help="Set under Recording Recovery & Quality: highest quality (480p / 720p / 1080p) and automatic quality adaptation."),
    F("capture", "_fps", "Capture frame rate", "info", help="Recorded at the stream's own frame rate (what the PS5 sends). The clip frame rate is under Video Quality."),
    F("capture", "youtube_capture.keep_seconds", "Replay buffer duration (YouTube mode)", "int", 300,
      "seconds kept on disk. In OBS mode the buffer is set in OBS.", min=60, max=1200, step=30),
    F("capture", "youtube_capture.latency_seconds", "Stream delay", "int", 10, "How far YouTube is behind your TV (for F9 / Clip it now).", min=0, max=90),
    F("capture", "youtube_capture.pc_hotkey", "Clip hotkey on this PC", "select", "F9", restart=True,
      options=opts(*[(f"F{i}", f"F{i}") for i in range(1, 13)])),
    F("capture", "capture.facecam_mode", "Facecam", "select", "auto",
      "Auto = a camera source visible in your OBS scene -> face on top, gameplay below. Checked at the start of every stream.",
      options=opts(("auto", "Auto (from OBS)"), ("on", "Always on"), ("off", "Always off"))),
    F("capture", "capture.mic_mode", "Microphone", "select", "auto",
      "Auto = a mic in OBS that is not muted -> shout trigger + your voice as captions. In YouTube mode Auto uses the switch below.",
      options=opts(("auto", "Auto (from OBS)"), ("on", "Always on"), ("off", "Always off"))),
    F("capture", "streamer.has_mic", "I use a microphone (YouTube mode)", "bool", False,
      "Off = gameplay only: big game moments make clips and the AI writes story tags.", restart=True),
    F("capture", "obs.game_input", "Game audio source (OBS mode)", "select", "", options_from="obs_inputs", restart=True),
    F("capture", "obs.mic_input", "Microphone source (OBS mode)", "select", "", options_from="obs_inputs", restart=True),
    F("capture", "_fmt", "Recording format", "info", help="YouTube mode: 4-second .ts pieces (fixed). OBS mode: set in OBS (mkv)."),
    F("capture", "_obs", "OBS settings (read only)", "status", source="obs",
      help="The clipper only READS OBS. It never changes your OBS stream or output settings - if something is off it tells you what to change in OBS."),

    # ---------------------------------------------------------------- Clip Generation Settings (finished videos ONLY)
    F("finished", "_fin", "Applies to", "info", help="ONLY 'Clip a Finished Video': pasted links and uploaded files "
      "(finished livestreams, long-form videos). Live clipping has its own rules under Live Clip Quality Filter."),
    F("finished", "finished.quantity", "Number of clips to generate", "select", "auto",
      "Auto = the AI makes as many as the video really has. A number = UP TO that many: if only 6 moments are good "
      "enough you get 6, and the next best ones only with 'Make weaker clips too'.",
      options=opts(("auto", "Auto (AI decides)"), ("3", "3 clips"), ("5", "5 clips"), ("10", "10 clips"),
                   ("15", "15 clips"), ("20", "20 clips"), ("custom", "Custom"))),
    F("finished", "finished.custom_count", "Custom clip quantity", "int", 8, "clips (1-50)", min=1, max=50,
      show_if={"finished.quantity": "custom"}),
    F("finished", "finished.min_seconds", "Minimum clip duration", "int", 18, "seconds", min=8, max=120),
    F("finished", "finished.max_seconds", "Maximum clip duration", "int", 75, "seconds (YouTube Shorts: up to 180)", min=12, max=180),
    F("finished", "finished.avoid_duplicates", "Avoid duplicate moments", "bool", True,
      "Never two clips of the same or a heavily overlapping moment - also not from an earlier run of the same video."),
    F("finished", "finished.min_score", "Minimum clip quality score", "int", 6,
      "1-10, given by the same Gemini check as always. Moments under it are only made with 'Make weaker clips too'.", min=3, max=10),
    F("finished", "finished.make_weak", "Make weaker clips too", "bool", True,
      "On = when too few moments reach your minimum score, the next best ones are made as well, marked 'Below your minimum', "
      "so you always get clips to look at. Reject the ones you don't want; nothing is deleted before you say so."),
    F("finished", "finished.strict", "Strict Mode", "bool", False,
      "On = also reject moments that are not complete in the clip, that the AI is unsure about, or that are only loud."),

    # ---------------------------------------------------------------- Live Clip Quality Filter (live ONLY)
    F("livefilter", "_lf", "Applies to", "info", help="ONLY clips the app makes by itself WHILE you stream. "
      "Clips you ask for (F9, Clip It Now, Mark start / end) are always made. Finished videos use Clip Generation Settings."),
    F("livefilter", "live_filter.min_score", "Minimum clip score", "select", 9,
      "Gemini scores every candidate 1-10 before anything is rendered. The score is a consistent filter, not a promise of views.",
      options=opts((5, "5/10"), (6, "6/10"), (7, "7/10"), (8, "8/10"), (9, "9/10"), (10, "10/10"))),
    F("livefilter", "live_filter.strict", "Strict Mode", "bool", True,
      "On = only candidates at or above the minimum score are rendered. Off = every scored candidate is rendered (the old way)."),
    F("livefilter", "live_filter.cooldown_seconds", "Cooldown between clips", "int", 120,
      "seconds of stream time between two live clips (0 = off). Stops continuous clipping.", min=0, max=1800, step=10),
    F("livefilter", "live_filter.max_clips", "Live Clip Generation Limit", "select", "unlimited",
      "Most clips the app makes BY ITSELF per live stream (only finished clips count; rejected / skipped ones do not). "
      "When reached, recording and watching continue, new moments are not rendered. Clips you ask for (F9, Clip It Now, Mark) "
      "are always made. Change it any time - it applies at once. Finished videos use Clip Generation Settings.",
      options=opts(("5", "5 clips"), ("10", "10 clips"), ("15", "15 clips"), ("20", "20 clips"), ("30", "30 clips"),
                   ("50", "50 clips"), ("custom", "Custom"), ("unlimited", "Unlimited"))),
    F("livefilter", "live_filter.custom_max_clips", "Custom live clip limit", "int", 25, "clips per stream (1-500)",
      min=1, max=500, show_if={"live_filter.max_clips": "custom"}),
    F("livefilter", "live_filter.avoid_duplicates", "Duplicate detection", "bool", True,
      "A candidate from a moment that is already a clip is skipped."),
    F("livefilter", "moment.tight_min_seconds", "Minimum clip duration", "int", 12, "seconds", min=5, max=60),
    F("livefilter", "moment.tight_max_seconds", "Maximum clip duration", "int", 30, "seconds", min=8, max=90),
    F("livefilter", "highlights.live_min_score", "Talk candidates: lowest first score", "int", 7,
      "The small 'something funny was said' check every 2 minutes. Under this it is not even a candidate. "
      "The full check above still decides.", min=4, max=10, advanced=True),

    # ---------------------------------------------------------------- Clips
    F("clips", "hotkey.clip_seconds", "Default clip duration (F9 / Clip it now)", "int", 50, "seconds grabbed before the AI trims", min=15, max=120),
    F("clips", "render.aspect", "Aspect ratio", "select", "9:16", "16:9 uploads as a normal video. 9:16 and 1:1 become Shorts on YouTube when they are 3 minutes or shorter.",
      options=opts(("9:16", "9:16 (vertical / Shorts)"), ("16:9", "16:9 (wide)"), ("1:1", "1:1 (square)"))),
    F("clips", "render.find_facecam", "Find the facecam by itself", "bool", True,
      "Looks for a real face that stays in one corner and then makes the facecam split. You can change the box in the editor."),
    F("clips", "render.facecam_position", "Facecam layout", "select", "top",
      "Only when a facecam is on.", options=opts(("top", "Face on top (44%), gameplay below - like the reference style"),
                                                   ("bottom", "Gameplay on top, face below (half / half)"))),
    F("clips", "render.no_facecam_layout", "Automatic cropping", "select", "smart",
      options=opts(("smart", "Smart Crop - follows the important people and action (AI)"),
                   ("fill", "Simple - crop follows the movement"), ("blur", "Off - whole picture over a blurred copy"))),
    F("clips", "crop.mode", "Camera mode", "select", "auto",
      "Auto picks per clip. Change it per clip on the clip page (Camera) and press Save + re-render.",
      options=opts(("auto", "Auto - picks the best mode per clip"), ("action", "Action focus - the main action, tight"),
                   ("multi", "Multi-subject - keeps everyone who interacts in the picture"),
                   ("cinematic", "Cinematic - more of the scene, less cropping"))),
    F("clips", "crop.priority", "Subject priority", "select", "auto",
      options=opts(("auto", "Auto - who the moment is about"), ("player", "My character"), ("others", "Other characters"),
                   ("faces", "Faces / who is talking"), ("vehicles", "Vehicles"))),
    F("clips", "crop.sensitivity", "Camera tracking", "int", 50, "Low = calm camera, moves only when needed. High = follows closely.",
      min=0, max=100, slider=True, unit=""),
    F("clips", "crop.avoid_minimap", "Keep the minimap out", "bool", True, "Bottom-left corner of the game screen."),
    F("clips", "crop.keep_height", "Picture height used", "float", 0.9,
      "0.9 = the bottom 10% (game subtitles, button prompts) is cut. Your own captions show the words.", min=0.75, max=1.0, step=0.01, advanced=True),
    F("clips", "crop.detect_fps", "Smart Crop looks per second", "int", 3, "frames per second (GPU). More = slower.", min=1, max=6, advanced=True),
    F("clips", "_face", "Face tracking", "info", help="Not available: you have no facecam. In OBS mode a facecam box set in OBS is kept out of the gameplay crop."),
    F("clips", "game_trigger.enabled", "Automatic highlight detection (game sound)", "bool", True, restart=True),
    F("clips", "chat.enabled", "Automatic highlight detection (chat explodes)", "bool", True, restart=True),
    F("clips", "render.look", "Caption look", "select", "reference", options_from="looks"),
    F("clips", "render.show_title", "Title heading in the video", "bool", True),
    F("clips", "render.show_hook", "Big hook in the first second", "bool", False),
    F("clips", "render.show_watermark", "Watermark", "bool", True),
    F("clips", "render.watermark_text", "Watermark text", "text", "@YourChannel", max=40),
    F("clips", "render.watermark_y", "Watermark height", "int", 80, "% from the top. When captions are in the way it moves just below them.", min=10, max=88, slider=True, unit="%"),
    F("clips", "sfx.enabled", "Meme sounds", "bool", True,
      "A quiet sound on REAL moments only (fail, shock, funny line). Copyright-free. A new sound every clip."),
    F("clips", "sfx.volume", "Meme sound volume", "int", 60,
      "100 = just under the clip's own sound. Always quieter than your voice / the game, and quieter still while someone talks.",
      min=0, max=100, slider=True, unit="%"),
    F("clips", "sfx.max_per_clip", "Meme sounds per clip (max)", "int", 2,
      "Usually 1. A 2nd one only when both moments are huge.", min=1, max=3),
    F("clips", "sfx.share", "Meme sounds on how many clips (max)", "int", 40,
      "% of clips. A huge moment (crash, WASTED, big shock) always gets its sound.", min=0, max=100),
    F("clips", "sfx.min_strength", "Which moments get a sound", "select", 2, "",
      options=opts((2, "Clear + huge moments"), (3, "Only huge moments"), (1, "Any real moment"))),
    F("clips", "sfx.stickers", "Emoji pop-ups", "bool", True, "A small emoji on the same moments (Noto Emoji, free licence)."),
    F("clips", "sfx.use_generated", "Use the app's own sounds", "bool", True,
      "Made by the clipper itself (boom, whoosh, ding, fail horn, scratch, bonk, riser...). 100% copyright-free."),
    F("clips", "sfx.use_sounds_folder", "Also use my CC0 sounds", "bool", True,
      "Sounds you put in the 'sounds' folder AND list in sounds/licenses.csv as CC0 or Pixabay. Others are ignored."),
    F("clips", "highlights.read_whole_video", "Finished videos: read the whole video with the AI", "bool", True,
      "Writes down everything that is said (Whisper, on this PC) and lets Gemini pick the best moments - "
      "also for podcasts / talk. Off = only loud moments, chat and WASTED screens."),
    F("clips", "highlights.live", "Live: also clip funny / exciting things that are SAID", "bool", True,
      "While you stream, the last minutes are written down and Gemini (lite model, about 1 small question every 2 "
      "minutes) says if something clip-worthy just happened. Uses the same Gemini key."),
    F("clips", "highlights.smart_download", "Links: download only the parts that become clips", "bool", True,
      "Analyses the audio-only stream + a tiny 144p picture stream, then fetches only the chosen parts in full "
      "quality. Off = download the whole video first (slow)."),
    F("clips", "highlights.scan_frames", "Links: scan video frames", "bool", True,
      "Looks at the tiny 144p stream for WASTED screens and big action. About 40 MB per hour of video."),
    F("clips", "highlights.frame_interval_seconds", "Links: one frame every", "int", 2, "seconds", min=1, max=10, advanced=True),
    F("clips", "highlights.handle_seconds", "Links: extra seconds fetched around each clip", "int", 15,
      "so speech and reactions are never cut off (and you can widen the clip in the editor)", min=5, max=60, advanced=True),
    F("clips", "highlights.close_look", "Links: AI takes a closer look at the best candidates", "bool", True,
      "Gemini hears + sees the best ~20 candidates before any video is fetched. Uses the same key.", advanced=True),
    F("clips", "music.enabled", "Background music (YouTube Audio Library)", "bool", True,
      "Songs you downloaded from YouTube Studio > Audio Library and put in sounds\\youtube-library\\music\\<mood>. "
      "A song that fits the clip's mood plays quietly underneath. No songs in the folder = no music."),
    F("clips", "music.share", "Music on how many clips (max)", "int", 30,
      "% of clips. Music only goes on clips where the AI says it really helps (chase, build-up, montage) - "
      "never on clips that are mostly talking. This is the upper limit.", min=0, max=100),
    F("clips", "music.volume", "Music volume", "int", 25, "0-100. Always far under the game sound and your voice.", min=0, max=100),
    F("clips", "music.duck", "Music gets quieter during talking / loud moments", "bool", True, ""),
    F("clips", "music.use_effects", "Also use Audio Library sound effects", "bool", True,
      "Effects you put in sounds\\youtube-library\\effects\\<kind> join the meme sounds (same quiet rules)."),
    F("clips", "music.avoid_repeat", "Don't repeat a song for", "int", 8, "clips (as long as you have enough songs)", min=1, max=50, advanced=True),
    F("clips", "music.below_clip_db", "How far under the clip sound", "float", 16.0, "dB under the clip's own loudness", min=8, max=30, advanced=True),
    F("clips", "sfx.below_voice_db", "How far under the clip sound", "float", 6.0, "dB under the clip's own loudness", min=3, max=20, advanced=True),

    # ---------------------------------------------------------------- Video
    F("video", "render.resolution", "Export resolution", "select", 1080, "Short side of the video (1080p vertical = 1080x1920).",
      options=opts((720, "720p"), (1080, "1080p"), (1440, "1440p"), (2160, "4K"))),
    F("video", "render.fps", "Frame rate", "select", 30, options=opts((24, "24 fps"), (30, "30 fps"), (60, "60 fps"))),
    F("video", "render.bitrate", "Bitrate", "select", "auto", "Auto = constant quality (recommended).",
      options=opts(("auto", "Auto (quality)"), (6, "6 Mbps"), (10, "10 Mbps"), (16, "16 Mbps"), (25, "25 Mbps"), (40, "40 Mbps"))),
    F("video", "render.codec", "Encoding format", "select", "h264", "H.264 plays everywhere. HEVC = smaller files.",
      options=opts(("h264", "H.264"), ("hevc", "HEVC (H.265)"))),
    F("video", "render.encoder", "Hardware acceleration", "select", "auto", options_from="encoders"),
    F("video", "render.loudness_lufs", "Loudness", "int", -14, "LUFS. YouTube plays at -14.", min=-24, max=-8),
    F("video", "_out", "Output format", "info", help="MP4 (video + AAC sound). The only format: it is what YouTube wants."),

    # ---------------------------------------------------------------- Captions
    F("captions", "render.show_captions", "Automatic captions", "bool", False, "New clips get captions / story tags burned in."),
    F("captions", "captions.auto_position", "Choose the caption height for each video", "bool", True,
      "Uses the height you drag captions to most, or what studied Shorts do, and keeps faces visible. Off = the fixed position below or of the look."),
    F("captions", "captions.title_background", "Title background colour", "color", "#FFFFFF", "The box behind the title on new videos. Each clip can have its own colour in the editor."),
    F("captions", "captions.words", "What captions show", "select", "spoken",
      "Words that are said = exactly what you hear, at that moment. Story tags = short texts the AI writes, like *POLICE AA GAYI*.",
      options=opts(("spoken", "Only words that are said"), ("auto", "Words that are said, AI tags when nobody talks"), ("tags", "Only story tags"))),
    F("captions", "captions.tracks", "Captions shown on new clips", "select", "built",
      "Both versions are always made. Built-in = the words the app hears. Gemini = written by Gemini, with short story lines where nobody talks. "
      "In a clip's editor you can hide or show each one.",
      options=opts(("built", "Built-in captions"), ("gemini", "Gemini captions"), ("both", "Both, one above the other"))),
    F("captions", "streamer.whisper_language", "Language you speak", "select", "hi",
      options=opts(("hi", "Hindi"), ("en", "English"), ("ur", "Urdu"), ("bn", "Bengali"), ("ta", "Tamil"), ("te", "Telugu"), ("mr", "Marathi"))),
    F("captions", "streamer.caption_script", "Caption letters", "select", "roman",
      options=opts(("roman", "Roman (bhai ye kya hua)"), ("devanagari", "Devanagari (भाई ये क्या हुआ)"))),
    F("captions", "render.words_per_caption", "Words at a time", "select", 1, options=opts((1, "1 big word"), (2, "2 words"), (3, "3 words"))),
    F("captions", "captions.override", "Use my caption style below (instead of the look)", "bool", False),
    F("captions", "captions.font", "Caption font", "select", "Impact", options_from="fonts"),
    F("captions", "captions.font_size", "Font size", "int", 96, min=40, max=180),
    F("captions", "captions.text_color", "Text colour", "color", "#FFFFFF"),
    F("captions", "captions.highlight_color", "Highlight colour", "color", "#F2D18A"),
    F("captions", "captions.position", "Caption position", "select", "lower",
      options=opts(("upper", "Upper third"), ("middle", "Middle"), ("lower", "Lower third"))),
    F("captions", "captions.background_opacity", "Background box opacity", "int", 0, "% (0 = no box, outline only)", min=0, max=100, step=5),
    F("captions", "_preview", "Preview", "preview"),

    # ---------------------------------------------------------------- YouTube
    F("youtube", "_yt2", "Connection", "status", source="youtube"),
    F("youtube", "upload.privacy", "Default upload privacy", "select", "private",
      "For clips you upload. The page asks 'Are you sure?' before a Public or Unlisted upload.",
      options=opts(("private", "Private"), ("unlisted", "Unlisted"), ("public", "Public"))),
    F("youtube", "upload.title_template", "Title template", "text", "{title}", "Use {title} {game} {handle}. Max 100 letters on YouTube."),
    F("youtube", "upload.description_template", "Description template", "textarea", DEFAULT_DESC,
      "Use {title} {hashtags} {game} {handle} {channel} {stream_link} {date} {description} (the written description, AI Providers). A line with {stream_link} is left out when there is no link."),
    F("youtube", "_manual", "Uploads are manual", "info", help="Nothing uploads by itself, whatever the score. A clip goes to YouTube only when you press Upload or Schedule."),
    F("youtube", "upload.full_stream_link", "Put the full-stream link in the description", "bool", True),
    F("youtube", "upload.max_mbps", "Upload speed limit", "int", 6, "Mbps, so your stream never loses internet", min=1, max=100),
    F("youtube", "_ynote", "Upload notifications", "info", help="Switch them on/off under Notifications."),

    # ---------------------------------------------------------------- Schedule
    F("schedule", "schedule.enabled", "Scheduling", "bool", True, "Shows the Schedule buttons on clips."),
    F("schedule", "schedule.timezone", "Default timezone", "select", "Asia/Kolkata", options=opts(*[(t, t) for t in TIMEZONES])),
    F("schedule", "schedule.slots", "Preferred upload times", "slots", ["12:00 PM", "6:00 PM", "9:00 PM"],
      "Used by Auto-fill slots (only when you press it). Comma separated, e.g. 12:00 PM, 6:00 PM"),
    F("schedule", "upload.max_auto_per_24h", "Daily upload limit (automatic)", "int", 70, min=1, max=100),
    F("schedule", "schedule.days_ahead", "Auto-fill looks ahead", "int", 14, "days", min=1, max=60),
    F("schedule", "schedule.min_minutes_ahead", "Earliest schedule", "int", 5, "minutes from now", min=2, max=240),
    F("schedule", "_spriv", "Privacy until the time", "info", help="Scheduled videos stay Private until their time (YouTube requires that), then go Public."),

    # ---------------------------------------------------------------- Storage
    F("storage", "_usage", "Disk use", "storage"),
    F("storage", "storage.export_dir", "Export destination", "text", "exports", "Folder for 'Export file'. A full path, or a folder name inside the clipper folder."),
    F("storage", "storage.free_scheduled", "Free space after a scheduled upload", "bool", True,
      "When YouTube has fully received a clip you scheduled, its video files on this PC are deleted. The YouTube video, the title, the picture and the numbers stay. That clip can't be edited here any more."),
    F("storage", "storage.auto_clean_footage", "Delete old raw footage automatically", "bool", False,
      "Off = raw footage stays until you press Clear cache yourself. On = it is deleted after the days below."),
    F("storage", "moment.keep_raw_days", "Keep raw footage for", "int", 7, "days (needed to re-render a clip). Never less than 7. Original recordings and footage of active projects are never deleted.", min=7, max=90),

    # ---------------------------------------------------------------- Notifications
    F("notify", "notifications.desktop", "Windows pop-ups", "bool", True, "Shown by your browser while the review page is open (also in the background)."),
    F("notify", "notifications.clip_ready", "Clip generation completed", "bool", True),
    F("notify", "notifications.upload_done", "Upload completed", "bool", True),
    F("notify", "notifications.upload_failed", "Upload failed", "bool", True),
    F("notify", "notifications.ai_error", "AI processing errors", "bool", True),
    F("notify", "notifications.capture_lost", "Capture disconnected", "bool", True),
    F("notify", "notifications.storage", "Storage 80% full", "bool", True),
    F("notify", "notifications.recording", "Recording recovery (stalled, behind live, quality changed)", "bool", True),
    F("notify", "notifications.processing", "Clip processing steps (moment found, candidate skipped)", "bool", False,
      "Can be many during a stream - off by default. Always listed under the bell."),

    # ---------------------------------------------------------------- Privacy
    F("privacy", "GEMINI_API_KEY", "Gemini API key", "secret"),
    F("privacy", "OBS_PASSWORD", "OBS WebSocket password", "secret", help="Only needed in OBS mode."),
    F("privacy", "_yt3", "YouTube account", "status", source="youtube", actions=["youtube_login", "youtube_logout"]),
    F("privacy", "security.encrypt_secrets", "Encrypt saved keys with Windows", "bool", False,
      "Keys in .env are locked to your Windows account on this PC (DPAPI). Copying the file to another PC won't work."),
    F("privacy", "_logs", "Logs", "info", help="Keys and YouTube tokens are always replaced by <hidden> in the log."),

    # ---------------------------------------------------------------- About
    F("about", "_about", "About", "about"),
]


def _again(fid, **kw):
    """The SAME setting shown again in Moment Detection Settings (one value, one place in config.toml)."""
    return dict(next(f for f in FIELDS if f["id"] == fid), cat="moments", **kw)


def _moment_fields():
    from .moments import CATEGORIES
    return [
        F("moments", "_mi", "How it works", "info",
          help="The detectors you already have (voice, game sound, WASTED screen, chat, live talk check, finished-video transcript) "
               "find candidates. The same Gemini check rates each one: a category and 5 factors -> one score out of 10 "
               "(entertainment 25%, intensity / reaction 20%, context 20%, uniqueness 15%, short-form potential 20%). "
               "A moment becomes a clip only if its category is on and it passes your minimum score (and Strict). "
               "Clips you ask for (F9, Clip It Now, Mark) are always made."),
        F("moments", "moments.categories", "Categories", "cats", list(CATEGORIES),
          "A moment whose category is off is not made into a clip.",
          options=[{"value": k, "label": v[0], "help": v[1]} for k, v in CATEGORIES.items()]),
        F("moments", "moments.live_mode", "Live streams: clip generation", "select", "auto",
          "Automatic = make the clip at once. Manual = wait in Moments review until you approve it.",
          options=opts(("auto", "Automatic"), ("manual", "Manual - I approve each moment"))),
        F("moments", "moments.finished_mode", "Finished videos: clip generation", "select", "auto",
          "Same, for pasted links / uploaded files. The best moments are still ranked and chosen first.",
          options=opts(("auto", "Automatic"), ("manual", "Manual - I approve each moment"))),
        _again("live_filter.min_score", label="Live: minimum moment score"),
        _again("live_filter.strict", label="Live: Strict Mode",
               help="On = also reject moments that are not complete in the clip, that the AI is unsure about, or that are only loud."),
        _again("finished.min_score", label="Finished videos: minimum moment score", min=5),
        _again("finished.strict", label="Finished videos: Strict Mode"),
        F("moments", "moments.pre_roll", "Pre-roll (context before)", "float", 1.5,
          "seconds added before the AI's start for the setup - then moved back to the start of the sentence", min=0, max=8, step=0.5),
        F("moments", "moments.post_roll", "Post-roll (reaction after)", "float", 2.0,
          "seconds added after the AI's end for the reaction - then moved on to the end of the sentence", min=0, max=10, step=0.5),
        _again("moment.tight_min_seconds", label="Live: minimum clip duration"),
        _again("moment.tight_max_seconds", label="Live: maximum clip duration"),
        _again("finished.min_seconds", label="Finished videos: minimum clip duration"),
        _again("finished.max_seconds", label="Finished videos: maximum clip duration"),
        _again("live_filter.avoid_duplicates", label="Live: duplicate prevention"),
        _again("finished.avoid_duplicates", label="Finished videos: duplicate prevention"),
        F("moments", "moments.max_tasks", "Maximum simultaneous analysis tasks", "int", 2,
          "Gemini questions at the same time (1-4). Rendering always runs one at a time to keep the GPU free.", min=1, max=4),
        _again("ai.sensitivity", label="Detection sensitivity"),
    ]


FIELDS += _moment_fields()
FIELDS += [
    # ---------------------------------------------------------------- Recording Recovery & Quality (YouTube mode)
    F("recording", "_ri", "How it works", "info",
      help="The app records your YouTube live stream. A watchdog checks every 5 s that new video arrives and how far the recording "
           "is behind live. Stalled (no new video) -> the recorder alone is restarted, at the live point. Falling behind -> it jumps "
           "back to live; if the download is too slow (e.g. Wi-Fi while the PS5 streams) it records one step lower "
           "(1080p -> 720p -> 480p). After a stable while it tries one step higher again; if that fails soon, it waits an hour "
           "before trying again. Pieces recorded before a restart can still be clipped. Clips are never upscaled to fake detail."),
    F("recording", "youtube_capture.max_height", "Highest recording quality", "select", 1080,
      "The best quality the app records at (automatic quality only goes lower, never above this).",
      options=opts((480, "480p"), (720, "720p"), (1080, "1080p"))),
    F("recording", "youtube_capture.auto_quality", "Automatic quality adaptation", "bool", True,
      "On = switch to a lower quality by itself when the download can't keep up (and back up when it is stable). "
      "Off = keep the quality and only warn you."),
    F("recording", "youtube_capture.max_lag_seconds", "Jump back to live after", "int", 45,
      "seconds behind live (it shows 'Delayed' from 20 s)", min=20, max=300, step=5),
    F("recording", "youtube_capture.stall_seconds", "Restart the recorder when no video arrives for", "int", 20,
      "seconds", min=10, max=120, step=5),
    F("recording", "youtube_capture.upgrade_after_minutes", "Try a higher quality again after", "int", 20,
      "minutes of stable recording", min=5, max=120, step=5),

    # ---------------------------------------------------------------- Clip Deletion
    F("cleanup", "_ci", "Safety", "info",
      help="Deletion is permanent. Never deleted: your original stream recordings, the live buffer, downloaded or uploaded "
           "source videos, footage another clip uses, clips still being made or uploading. Every deletion is written to "
           "data/deletions.jsonl."),
    F("cleanup", "cleanup.auto_delete_low", "Set low-scoring clips aside", "bool", False,
      "Only NEW clips the app makes by itself from the moment you switch this on. Never clips you asked for or approved, "
      "never existing clips, never a clip without a final score. They are not rendered and NOT deleted: find them under "
      "Moments > filtered and press Generate Clip to make one anyway."),
    F("cleanup", "cleanup.auto_delete_below", "Set aside clips scoring under", "select", 8,
      "out of 10 (8 = 8.0 is made, 7.9 is set aside)", options=opts(*[(n, f"{n}/10") for n in range(1, 11)]),
      show_if={"cleanup.auto_delete_low": True}),
    F("cleanup", "cleanup.auto_delete_live", "Apply to live clips", "bool", True, show_if={"cleanup.auto_delete_low": True}),
    F("cleanup", "cleanup.auto_delete_finished", "Apply to finished-video clips", "bool", True, show_if={"cleanup.auto_delete_low": True}),
    F("cleanup", "cleanup.reject_auto_delete", "Automatically delete rejected clips + moments", "bool", False,
      "Off = a rejected clip stays under Rejected until YOU delete it. On = a clip or moment you Reject is deleted for good after the time below (also if the app was closed then) - only its own files, "
      "never the original recording or footage other clips use. Restore cancels it. A new time also applies to the ones already rejected."),
    F("cleanup", "cleanup.reject_retention_hours", "Keep rejected clips + moments for", "select", "24",
      options=opts(("24", "24 hours"), ("48", "48 hours"), ("72", "72 hours"), ("168", "7 days"), ("custom", "Custom")),
      show_if={"cleanup.reject_auto_delete": True}),
    F("cleanup", "cleanup.reject_custom_hours", "Custom time", "int", 12, "hours (1-720)", min=1, max=720,
      show_if={"cleanup.reject_retention_hours": "custom"}),
]
BY_ID = {f["id"]: f for f in FIELDS}


# ------------------------------------------------------------------ read
def _path(fid):
    sec, key = fid.split(".", 1)
    return sec, key


def get(fid):
    f = BY_ID[fid]
    if fid == "app.start_with_windows":
        return STARTUP_LNK.exists()
    if fid == "ai.sensitivity":
        g, t, sh = CFG["game_trigger"]["over_normal_db"], CFG["game_trigger"]["top_percent"], CFG["shout"]["over_normal_db"]
        for k, v in SENS.items():
            if (g, t, sh) == v:
                return k
        return "custom"
    sec, key = _path(fid)
    return CFG.get(sec, {}).get(key, f["default"])


def options(src):
    if src == "models":
        out = [{"value": "", "label": "Automatic - newest that works"}]
        try:
            from . import understand
            out += [{"value": m, "label": m} for m in understand.pick_models()]
        except Exception as e:  # noqa: BLE001
            log.info("model list: %s", e)
        return out
    if src == "chatgpt_models":
        out = [{"value": "", "label": "Automatic - the first model ChatGPT lists"}]
        try:
            from . import chatgpt
            if chatgpt.usable():
                out += [{"value": m["slug"], "label": m["name"]} for m in chatgpt.models()]
        except Exception as e:  # noqa: BLE001
            log.info("chatgpt model list: %s", type(e).__name__)
        cur = CFG.get("ai_providers", {}).get("chatgpt_model", "")
        if cur and not any(o["value"] == cur for o in out):
            out.append({"value": cur, "label": cur + " (saved)"})
        return out
    if src == "looks":
        from . import cut
        return [{"value": "random", "label": "Random (a different look each clip)"}] + \
            [{"value": k, "label": v.get("name", k)} for k, v in cut.looks().items()]
    if src == "fonts":
        return [{"value": n, "label": n} for n, file in FONTS if (Path("C:/Windows/Fonts") / file).exists()]
    if src == "encoders":
        o = [("auto", "Auto (NVIDIA GPU if it works, else CPU)"), ("cpu", "CPU only")]
        if has_nvidia():
            o.insert(1, ("nvenc", "NVIDIA GPU (NVENC)"))
        return opts(*o)
    if src == "obs_inputs":
        out = [{"value": "", "label": "(not set)"}]
        try:
            from . import server
            eng = server.ENGINE
            if eng and eng.obs.connected:
                out += [{"value": i["inputName"], "label": i["inputName"]} for i in eng.obs.inputs()]
        except Exception:  # noqa: BLE001
            pass
        return out
    return []


def snapshot() -> dict:
    out = []
    for f in FIELDS:
        d = {k: v for k, v in f.items() if k != "options_from"}
        if f["type"] == "secret":
            d["saved"] = bool(secret(f["id"]))
        elif f["type"] not in ("info", "status", "preview", "storage", "about", "chatgpt", "geminicard"):
            d["value"] = get(f["id"])
        if "options_from" in f:
            d["options"] = options(f["options_from"])
            cur = d.get("value")
            if cur not in [o["value"] for o in d["options"]]:            # keep a value that is not in the list
                d["options"].append({"value": cur, "label": f"{cur or '(empty)'} (current)"})
        out.append(d)
    return {"categories": [{"id": c, "label": l, "icon": i} for c, l, i in CATEGORIES], "fields": out}


# ------------------------------------------------------------------ validate + save
class Invalid(ValueError):
    pass


def _parse_slot(txt):
    m = re.match(r"^\s*(\d{1,2})(?::(\d{2}))?\s*([AaPp][Mm])?\s*$", txt or "")
    if not m:
        raise Invalid(f"'{txt}' is not a time like 6:00 PM")
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").upper()
    if (ap and not 1 <= h <= 12) or h > 23 or mi > 59:
        raise Invalid(f"'{txt}' is not a real time")
    if ap == "PM" and h != 12:
        h += 12
    if ap == "AM" and h == 12:
        h = 0
    return f"{(h % 12) or 12}:{mi:02d} {'AM' if h < 12 else 'PM'}"


def validate(fid, v):
    f = BY_ID.get(fid)
    if not f or f["type"] in ("info", "status", "preview", "storage", "about", "secret", "chatgpt", "geminicard"):
        raise Invalid("This setting can't be changed here")
    t = f["type"]
    if t == "bool":
        if not isinstance(v, bool):
            raise Invalid("Must be on or off")
    elif t in ("int", "float"):
        try:
            v = int(v) if t == "int" else round(float(v), 2)
        except (TypeError, ValueError):
            raise Invalid("Must be a number")
        if "min" in f and v < f["min"] or "max" in f and v > f["max"]:
            raise Invalid(f"Must be between {f['min']} and {f['max']}")
    elif t == "cats":
        allowed = [o["value"] for o in f["options"]]
        if not isinstance(v, list) or any(x not in allowed for x in v):
            raise Invalid("Pick from the list")
        v = [x for x in allowed if x in v]
    elif t == "select":
        allowed = [o["value"] for o in (f.get("options") or options(f["options_from"]))]
        if v not in allowed:
            if isinstance(v, str) and v.isdigit() and int(v) in allowed:
                v = int(v)
            elif fid == "ai.model" and isinstance(v, str) and re.match(r"^gemini-[\w.\-]+$", v):
                pass
            else:
                raise Invalid("Pick one of the options")
    elif t in ("text", "textarea"):
        if not isinstance(v, str):
            raise Invalid("Must be text")
        v = v.strip() if t == "text" else v.strip("\n")
        if len(v) > f.get("max", 2000):
            raise Invalid(f"At most {f.get('max', 2000)} letters")
        if f.get("pattern") and not re.match(f["pattern"], v):
            raise Invalid("That doesn't look right")
        if fid in ("upload.title_template", "upload.description_template"):
            bad = set(re.findall(r"\{(\w*)\}", v)) - PLACEHOLDERS
            if bad:
                raise Invalid("Unknown: " + ", ".join("{" + b + "}" for b in bad))
            if "{title}" not in v and fid == "upload.title_template":
                raise Invalid("The title template must contain {title}")
        if fid == "storage.export_dir":
            p = Path(v) if Path(v).is_absolute() else ROOT / v
            try:
                p.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                raise Invalid(f"Can't use that folder: {e.strerror}")
        if fid == "render.watermark_text" and not v:
            raise Invalid("Write the watermark text (or switch the watermark off)")
    elif t == "color":
        if not (isinstance(v, str) and re.match(r"^#[0-9A-Fa-f]{6}$", v)):
            raise Invalid("Must be a colour like #F2D18A")
        v = v.upper()
    elif t == "slots":
        if isinstance(v, str):
            v = [x for x in v.split(",") if x.strip()]
        if not v:
            raise Invalid("Add at least one time")
        v = sorted({_parse_slot(x) for x in v}, key=lambda s: (s.endswith("PM"), int(s.split(":")[0]) % 12, s))
    return v


def save(changes: dict) -> dict:
    """Checks everything first; saves only if all values are fine."""
    errors, clean = {}, {}
    for fid, v in changes.items():
        try:
            clean[fid] = validate(fid, v)
        except Invalid as e:
            errors[fid] = str(e)
        except KeyError:
            errors[fid] = "Unknown setting"
    lo = clean.get("moment.tight_min_seconds", get("moment.tight_min_seconds"))
    hi = clean.get("moment.tight_max_seconds", get("moment.tight_max_seconds"))
    if lo >= hi:
        errors["moment.tight_max_seconds"] = "Maximum must be longer than minimum"
    lo = clean.get("finished.min_seconds", get("finished.min_seconds"))
    hi = clean.get("finished.max_seconds", get("finished.max_seconds"))
    if lo + 4 > hi:
        errors["finished.max_seconds"] = "Maximum must be at least 4 seconds longer than minimum"
    if clean.get("schedule.timezone"):
        try:
            from zoneinfo import ZoneInfo
            ZoneInfo(clean["schedule.timezone"])
        except Exception:  # noqa: BLE001
            errors["schedule.timezone"] = "Unknown timezone"
    if errors:
        return {"ok": False, "errors": errors}
    restart = []
    for fid, v in clean.items():
        if get(fid) == v:
            continue
        try:
            _apply(fid, v)
        except RuntimeError as e:
            return {"ok": False, "errors": {fid: str(e)}}
        if BY_ID[fid].get("restart"):
            restart.append(BY_ID[fid]["label"])
    if clean:
        log.info("Settings saved: %s", ", ".join(f"{k}={'(text)' if BY_ID[k]['type'] == 'textarea' else clean[k]}" for k in clean))
    return {"ok": True, "restart": restart}


def _apply(fid, v):
    if fid == "app.start_with_windows":
        return _startup(v)
    if fid == "ai.sensitivity":
        if v in SENS:
            g, t, sh = SENS[v]
            set_config_value("game_trigger", "over_normal_db", g)
            set_config_value("game_trigger", "top_percent", t)
            set_config_value("shout", "over_normal_db", sh)
        return
    if fid == "trends.when_closed":
        from . import scout
        scout.task_set(v)                                              # an error here: the switch stays as it was
    sec, key = _path(fid)
    set_config_value(sec, key, v)
    if fid == "cleanup.auto_delete_low" and v:          # only clips made from NOW on
        import time as _t
        set_config_value("cleanup", "auto_delete_since", round(_t.time()))
    if fid == "ai.model":
        from . import understand
        understand._models_cache = None
    if fid == "security.encrypt_secrets":
        from .core import reencrypt_secrets
        n = reencrypt_secrets()
        log.info("Secrets re-saved (%d) - encrypted: %s", n, v)


def _startup(on: bool):
    if on and not STARTUP_LNK.exists():
        import subprocess
        bat = ROOT / "start-clipper.bat"
        ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{STARTUP_LNK}');"
              f"$s.TargetPath='{bat}';$s.WorkingDirectory='{ROOT}';$s.WindowStyle=7;$s.Save()")
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=30, creationflags=0x08000000)
    elif not on and STARTUP_LNK.exists():
        STARTUP_LNK.unlink()
    log.info("Start with Windows: %s", STARTUP_LNK.exists())


def reset(cat: str | None) -> dict:
    ch = {f["id"]: f["default"] for f in FIELDS
          if (cat is None or f["cat"] == cat) and f["type"] not in ("info", "status", "preview", "storage", "about", "secret", "chatgpt", "geminicard")
          and f["id"] != "security.encrypt_secrets"}           # never flip key encryption by a reset
    if "ai.sensitivity" in ch:
        for k in ("game_trigger.over_normal_db", "game_trigger.top_percent", "shout.over_normal_db"):
            ch.pop(k, None)
    return save(ch)


# ------------------------------------------------------------------ status, storage, actions
def status(which: str) -> dict:
    if which == "gemini":
        if not secret("GEMINI_API_KEY"):
            return {"color": "off", "text": "No key saved"}
        try:
            from . import understand
            understand._models_cache = None
            m = understand.pick_models()
            return {"color": "green", "text": f"Connected - {len(m)} models (first: {m[0] if m else '-'})"}
        except Exception as e:  # noqa: BLE001
            return {"color": "red", "text": f"Not working: {str(e)[:120]}"}
    if which == "youtube":
        from . import post
        if not post.CLIENT_FILE.exists():
            return {"color": "off", "text": "youtube_client.json is missing"}
        if not secret("YOUTUBE_TOKEN"):
            return {"color": "off", "text": "Not connected"}
        try:
            r = post.service().channels().list(part="snippet,statistics", mine=True).execute()
            it = (r.get("items") or [{}])[0]
            sn, stt = it.get("snippet", {}), it.get("statistics", {})
            return {"color": "green", "text": "Connected", "channel": sn.get("title"), "custom_url": sn.get("customUrl"),
                    "subscribers": stt.get("subscriberCount"), "videos": stt.get("videoCount"),
                    "can_schedule": post.can_schedule()}
        except Exception as e:  # noqa: BLE001
            return {"color": "red", "text": "Login expired - press Connect again" if "invalid_grant" in str(e) else f"Error: {str(e)[:120]}"}
    if which == "chatgpt":
        from . import chatgpt
        return chatgpt.status()
    if which == "obs":
        return obs_info()
    raise Invalid("unknown")


def _size(p: Path) -> int:
    if not p.exists():
        return 0
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def export_dir() -> Path:
    v = CFG.get("storage", {}).get("export_dir", "exports")
    return Path(v) if Path(v).is_absolute() else ROOT / v


DISK_WARN = 0.80    # storage warning (Settings > Storage, sidebar, notification)


def storage() -> dict:
    du = shutil.disk_usage(ROOT)
    places = [("clips", "Finished clips (never deleted by Clear cache)", DATA / "clips"),
              ("raw", "Raw footage (for re-rendering)", DATA / "raw"),
              ("live", "Live replay buffer (temporary)", DATA / "live"),
              ("offline", "Downloaded old streams", DATA / "offline"),
              ("exports", "Exported files", export_dir()), ("logs", "Logs", DATA / "logs")]
    c = clear_cache(dry_run=True)
    from . import jobs
    fo = jobs.footage()
    plan = sorted((x for x in fo if x["delete_at"]), key=lambda x: x["delete_at"])
    kept = {}
    for x in fo:
        if x["keep"]:
            k = kept.setdefault(x["keep"], {"why": x["keep"], "count": 0, "bytes": 0})
            k["count"] += 1
            k["bytes"] += x["bytes"]
    return {"free": du.free, "total": du.total, "drive": str(ROOT.anchor), "keep_days": CFG["moment"]["keep_raw_days"],
            "auto_clean": bool(CFG.get("storage", {}).get("auto_clean_footage", False)), "warn": du.used / du.total >= DISK_WARN, "warn_at": DISK_WARN, "kept": list(kept.values()),
            "scheduled": [{k: x[k] for k in ("name", "what", "title", "bytes", "delete_at")} for x in plan],
            "cache_bytes": c["bytes"], "cache_count": c["count"], "cache_kinds": c["kinds"],
            "places": [{"id": i, "label": l, "path": str(p), "bytes": _size(p)} for i, l, p in places]}


def cache_items() -> list[tuple[Path, int, str]]:
    """What 'Clear cache' may delete: footage past your 'Keep raw footage for' time (jobs.footage(): never original
    recordings or footage of active projects), old live-buffer runs, the trends cache and left-over preview files. Never data/clips."""
    import tempfile
    import time
    from . import jobs
    now = time.time()
    out = [(x["path"], x["bytes"], x["what"]) for x in jobs.footage() if x["delete_at"] and x["delete_at"] < now]
    live = DATA / "live"
    runs = sorted(live.glob("run-*")) if live.exists() else []
    for d in runs[:-1]:                                     # every buffer run except the newest
        out.append((d, _size(d), "old live buffer"))
    for f in DATA.glob("trends-*.json"):
        out.append((f, f.stat().st_size, "trends cache (made again by itself)"))
    for d in Path(tempfile.gettempdir()).glob("capprev-*"):
        out.append((d, _size(d), "caption preview left-over"))
    return out


def clear_cache(dry_run: bool) -> dict:
    items = cache_items()
    total = sum(n for _, n, _ in items)
    kinds = {}
    for _, n, why in items:
        kinds[why] = kinds.get(why, 0) + n
    if not dry_run:
        for f, _, _ in items:
            shutil.rmtree(f, ignore_errors=True) if f.is_dir() else f.unlink(missing_ok=True)
        log.info("Clear cache: %d items, %.1f MB freed", len(items), total / 1e6)
    return {"ok": True, "count": len(items), "bytes": total,
            "kinds": [{"what": k, "bytes": v} for k, v in kinds.items()]}


def obs_info() -> dict:
    """READ-ONLY look at OBS (never changes OBS). Says what to change in OBS if something is off."""
    from .obs import OBS
    from . import server
    eng = server.ENGINE
    o, temp = (eng.obs, False) if eng and eng.obs.connected else (OBS(), True)
    lamp_before = STATE.lamps.get("obs")              # a quick read must not change the Capture lamp
    try:
        return _obs_read(o, temp)
    finally:
        if temp:
            o.disconnect()
            if lamp_before:
                STATE.lamp("obs", *lamp_before)


def _obs_read(o, temp) -> dict:
    if temp and not o.connect():
        return {"color": "off", "text": f"OBS not reachable ({o.last_error or 'is OBS open?'})" +
                ("" if CFG["capture"]["mode"] == "obs" else " - only needed in OBS mode")}
    try:
        v = o.call("get_video_settings")
        mode = o.call("get_profile_parameter", "Output", "Mode").parameter_value or "Simple"
        cat = "AdvOut" if mode == "Advanced" else "SimpleOutput"
        def par(name, c=cat):
            try:
                return o.call("get_profile_parameter", c, name).parameter_value
            except Exception:  # noqa: BLE001
                return None
        rb = par("RecRBTime")
        fmt = par("RecFormat2") or par("RecFormat")
        tracks = par("RecTracks", "AdvOut") if mode == "Advanced" else None
        try:
            active = o.call("get_replay_buffer_status").output_active
        except Exception:  # noqa: BLE001
            active = None
        fps = round(v.fps_numerator / max(1, v.fps_denominator), 2)
        info = {"Canvas": f"{v.base_width}x{v.base_height}", "Output": f"{v.output_width}x{v.output_height}",
                "FPS": fps, "Output mode": mode, "Replay time": f"{rb} s" if rb else "?",
                "Recording format": fmt or "?", "Replay Buffer": {True: "running", False: "OFF", None: "?"}[active]}
        if tracks:
            t = int(tracks)
            info["Audio tracks"] = ", ".join(str(i + 1) for i in range(6) if t >> i & 1) or "none"
        fix = []
        if rb and int(rb) < 60:
            fix.append(f"Replay time is {rb} s - set 90 s: OBS > Settings > Output > Replay Buffer > Maximum Replay Time")
        if fmt and fmt not in ("mkv", "hybrid_mp4", "mp4"):
            fix.append(f"Recording format is {fmt} - set mkv: OBS > Settings > Output > Recording > Recording Format")
        if v.output_height < 720:
            fix.append(f"Output is {v.output_height}p - set 1080p: OBS > Settings > Video > Output (Scaled) Resolution")
        if CFG["streamer"]["has_mic"] and tracks and not (int(tracks) >> 1 & 1):
            fix.append("Mic needs its own track 2: OBS > Settings > Output > Recording > Audio Track 2 on")
        if active is False:
            fix.append("Replay Buffer is OFF: OBS > Controls > Start Replay Buffer")
        if CFG["capture"]["mode"] != "obs":           # YouTube mode doesn't use OBS: show it, but don't nag
            return {"color": "green", "text": "OBS read OK (nothing was changed) - not used now (YouTube mode)",
                    "info": info, "fix": [], "later": fix}
        return {"color": "yellow" if fix else "green", "text": "OBS read OK (nothing was changed)", "info": info, "fix": fix}
    except Exception as e:  # noqa: BLE001
        return {"color": "red", "text": f"Could not read OBS: {str(e)[:120]}"}


def youtube_logout() -> dict:
    import json
    import urllib.parse
    import urllib.request
    raw = secret("YOUTUBE_TOKEN")
    revoked = False
    if raw:
        tok = json.loads(raw).get("refresh_token") or json.loads(raw).get("token")
        try:
            req = urllib.request.Request("https://oauth2.googleapis.com/revoke",
                                         data=urllib.parse.urlencode({"token": tok}).encode(), method="POST",
                                         headers={"Content-Type": "application/x-www-form-urlencoded"})
            urllib.request.urlopen(req, timeout=20)
            revoked = True
        except Exception as e:  # noqa: BLE001
            log.info("Google revoke: %s", str(e)[:120])
    set_secret("YOUTUBE_TOKEN", None)
    STATE.lamp("youtube", "off", "Not logged in - Settings > YouTube > Connect")
    log.info("YouTube signed out (revoked at Google: %s)", revoked)
    return {"ok": True, "message": "Signed out of YouTube" + ("" if revoked else " (removed from this PC)")}


_login_busy = threading.Lock()


def youtube_login() -> dict:
    if not _login_busy.acquire(blocking=False):
        return {"ok": True, "message": "The Google login is already open in your browser"}

    def go():
        try:
            from . import post
            name = post.login()
            STATE.lamp("youtube", "green", f"Logged in: {name}")
            STATE.event(f"YouTube connected: {name}")
        except Exception as e:  # noqa: BLE001
            log.warning("YouTube login: %s", e)
            STATE.event("YouTube login did not finish", "upload_failed")
        finally:
            _login_busy.release()
    threading.Thread(target=go, daemon=True).start()
    return {"ok": True, "message": "A Google page opened in your browser - pick your channel and press Allow"}


def about() -> dict:
    import platform
    import subprocess
    from .core import FFMPEG
    try:
        ff = subprocess.run([FFMPEG, "-version"], capture_output=True, text=True, timeout=10,
                            creationflags=0x08000000).stdout.split("\n")[0][:60]
    except Exception:  # noqa: BLE001
        ff = "?"
    gpu = "?"
    try:
        gpu = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], capture_output=True,
                             text=True, timeout=10, creationflags=0x08000000).stdout.strip() or "none"
    except Exception:  # noqa: BLE001
        gpu = "none"
    return {"version": APP_VERSION, "python": platform.python_version(), "ffmpeg": ff, "gpu": gpu,
            "folder": str(ROOT), "config": str(ROOT / "config.toml")}
