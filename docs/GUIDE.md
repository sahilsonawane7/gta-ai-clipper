# User guide

Makes finished vertical Shorts from your live stream **while you play**.
Everything runs on this PC. Review page: **http://127.0.0.1:8770**

## Start it
Double-click **`start-clipper.bat`**. Keep the black window open while you stream.
The review page opens by itself.

Something wrong? Double-click **`doctor.bat`**. It checks every part and tells you what to fix.

## How it works (the 6 jobs of an editor)
| Job | What it does |
|---|---|
| 1. WATCH | Notices the moment: you **shout** (a real voice, not just an explosion), **chat explodes** (2.5× normal, ≥5 msgs, or 4+ "clip / lol / 😂" messages), or you press **F9** |
| 2. REMEMBER | Gets the footage from before the moment (38 s before + 14 s after; F9 = last 50 s) |
| 3. LISTEN | Whisper large-v3 on the GPU: every word and its time; the clip starts and ends on a pause |
| 4. UNDERSTAND | Gemini hears the audio: Hindi captions in Roman letters, title, hashtags, mood, hook, score 1-10 |
| 5. CUT | 1080×1920, 30 fps, -14 LUFS, word-by-word captions, a random look from `looks/` |
| 6. POST | Score 6+ uploads to YouTube as **PRIVATE** by itself (max 70/day, 6 Mbps). You make it public in YouTube Studio |

## Two capture modes (`config.toml` → `[capture] mode`)
- **`youtube`** (now): PS5 streams straight to YouTube. This PC records your live stream and keeps the last 5 minutes.
  Clip key: **F9 on the PC keyboard**. Your voice comes mixed with the game, so captions are a bit less exact.
- **`obs`** (after you buy a capture card): PS5 → capture card → OBS → YouTube. OBS Replay Buffer (90 s),
  mic on its own track 2, and the OBS Save Replay hotkey. Best quality. Set `mode = "obs"`.

## Before every stream
- [ ] **In-game radio OFF** (licensed songs get Shorts copyright-claimed)
- [ ] PS5: *Settings → Captures and Broadcasts → Broadcasts → Audio*: **your mic is included in the broadcast**
- [ ] Start **`start-clipper.bat`** (with a capture card: open **OBS first**, then the clipper, and check **Start Replay Buffer is ON**)
- [ ] Review page lamps: **Capture**, **Chat**, **Gemini** green within a minute of going live
- [ ] Facecam position checked (only when you have one, in OBS mode)
- [ ] YouTube lamp green. If it says "Login expired", double-click **`youtube-login.bat`** (logins die every 7 days while the Google app is in Testing)
- [ ] At least **30 GB free** on C: (doctor checks it)

## Files
- `config.toml`: all settings, with comments (shout sensitivity, chat rules, clip length, upload rules)
- `.env`: secrets (OBS password, Gemini key, YouTube login). **Never share or screenshot it**
- `looks/*.toml`: caption styles. Copy one to make your own
- `swears.txt`: words that get starred out
- `data/clips/`: every clip (`clip.mp4` + `job.json`); `data/raw/`: raw footage, deleted after 7 days
- `data/logs/clipper.log`: what happened; `data/logs/triggers.jsonl`: every trigger with its numbers
- `exports/`: files you exported from the review page

## Tuning
- Too many clips from shouting → `[shout] over_normal_db = 15`. Too few → `10`
- Clips start too late/early after F9 → `[youtube_capture] latency_seconds`
- Re-render an old clip in another look: open it on the review page → Look → Save + re-render (raw files kept 7 days)

## Settings (⚙ at the top right)
- **⚙ Settings** opens the settings page (13 sections). Change things, then **Save Changes** (a bar shows unsaved changes;
  leaving the page asks first). **Reset to defaults** resets only the section you are on. Items marked RESTART need
  **About → Restart clipper**.
- **Quick Settings** (top right on every page): sensitivity, clip length, aspect ratio, upload privacy, auto-upload. Saved right away.
- Everything is saved in `config.toml` (comments kept). Keys go to `.env` only and are never shown again.
- Safety: automatic uploads are ALWAYS Private (or Scheduled). Public / Unlisted only when YOU upload a clip and confirm.
  Sign out, changing / removing a key, Clear cache and changing the export folder all ask "Are you sure?".
  Clear cache never deletes finished clips or anything from the last 7 days.
- OBS is only READ (Capture & Replay → OBS settings): the clipper never changes OBS. It tells you what to change in OBS.

## Look: "Reference style" (default)
- One big word at a time (Anton font, white, thick black outline), on the seam / at 44% height. *Action* words from
  the AI; the one on a real moment turns green. Swear words starred. No title / hook in the video (starts on the action).
- Colour flash + short RGB split on the 1-3 real moments, stronger colours. Your meme-sound settings still apply.
- Per clip you can still pick another look and switch title / captions on the clip page.

## Facecam and mic (auto)
- Checked at app start, at every stream start, when OBS (re)connects and when you change the Settings.
- OBS mode: a camera source visible in the program scene = facecam -> face on top (44%), gameplay below.
  A mic in OBS that is not muted = mic -> shout trigger + your voice as captions. OBS is only read, never changed.
- No facecam -> gameplay fills 9:16 (Smart Crop). No mic -> chat + hotkey + big game moments, AI action captions.
- Shown on the CAPTURE and MIC lamps. Override: Settings > Capture & Replay > Facecam / Microphone (Auto / On / Off).
- YouTube mode has no OBS: Auto = no facecam, and the mic follows "I use a microphone (YouTube mode)".

## Smart Crop (the vertical camera)
- A few frames per second (GPU) are checked for people, vehicles and faces, plus movement, who talks (captions)
  and the AI's "main action is here" hint. It does NOT just follow the biggest person: your over-the-shoulder
  character counts less, faces turned to the camera and moving people count more.
- Per scene (between camera cuts) it picks: **fill** (9:16 crop that follows), **wide** (zoomed out over a blurred
  copy, when the people don't fit) or **fit** (whole picture over a blurred copy). Never stretched, faces not cut,
  bottom strip (game subtitles / prompts) and minimap kept out.
- Smooth camera: dead zone + smoothing that looks ahead + a speed limit (no jumps, no jitter).
- Modes: Auto (picks per clip), Action focus, Multi-subject, Cinematic. Defaults in Settings > Clip Generation.
- Per clip: clip page > **Camera**: mode, priority, left/right, up/down, zoom, tracking, live preview. Save + re-render keeps it.
- Models: torchvision Faster R-CNN (COCO, BSD) and OpenCV YuNet faces (MIT) in `assets/models/`.
  If Smart Crop ever fails, the clip is still made with the simple crop.

## Meme sounds + emoji pop-ups (Settings > Clip Generation)
- The AI marks 0-3 REAL moments per clip (fail, shock, funny line). Only there: one quiet meme sound + a small emoji.
  No real moment = no sound. Max 2 per clip by default (never more than 3), at least 3 s apart.
- Always quieter than the clip's own sound (even its loudest instant), and quieter still while someone talks.
  Switch + volume slider in Settings.
- Copyright-free only: the clipper MAKES its own sounds (boom, whoosh, ding, fail horn, scratch, pop, bonk, riser,
  dun-dun) - a new variation for every clip, and the kinds rotate, so videos never share the same audio.
  Optional: your own CC0 / Pixabay sounds in `sounds/<kind>/`, listed in `sounds/licenses.csv` (see sounds/README.txt).
- Emoji pictures: Google Noto Emoji (Apache 2.0), downloaded once into `assets/emoji/`.

## Review page
- Top: the status lamps, a hype meter (one thin "Not live" line until you go live) and **Clip it now**.
  **More tools** holds Mark start/end, the old stream / link box, Auto-fill and recent activity.
- Clips are sorted **Best first**. Clips under score 5 are hidden; tick **Show low scores** to see them.
- Hover a clip for **Approve** / **Schedule**. Click it to open the editor.

## Which game (detected by itself)
At the start of each stream the clipper finds the game ONCE and locks it:
1. your YouTube **stream title** ("GTA 6 LIVE..." → GTA 6)  2. the **OBS scene name**  3. **3 frames** to the AI.
- The game shows at the top of the review page with where it came from. Change it with the dropdown (one click).
- **Yellow** = the AI is not sure: press **Yes, it's this** or pick the right game. Until then the last game you confirmed is used.
- A new stream title / OBS scene that names another game switches it (and logs it).
- Old recordings: the file name or video title first, then the picture.
- Names + hashtags: `config.toml` → `[games.*]` (GTA 5 and GTA 6 are separate, "GTA V" ≠ "GTA VI"). Add your own games there.
- Tip: put the game name in your stream title, e.g. "GTA 6 LIVE 🔴 ..." (a title like "GTA Day 6" has no clear game, so it uses the picture).

## No facecam layout
With no facecam the gameplay fills the whole 9:16 frame and the crop slowly follows the action.
`config.toml` → `[render] no_facecam_layout = "fill"` (or `"blur"` for the old blurred-background look).

## Uploads
Only score **6+** uploads by itself (PRIVATE). Under 6 only goes up if you approve it or press Upload.

## Schedule a clip to go public
Hover a clip → **Schedule** → pick the date, hour, minute and AM/PM (IST) → **Schedule**.
YouTube makes it public at that time by itself (the PC can be off). **Cancel schedule** keeps it private.
Not uploaded yet? It uploads right away (private) with the schedule attached.
The tile shows ⏰ and the time.

## In the video (per clip)
Tick boxes in the clip editor: **Title heading** (default on), **Captions** (default off), **Hook** (default off) → Save + re-render.
Change the defaults in `config.toml` → `[render] show_title / show_captions / show_hook`.

## Review page keys
Space play · A approve · R reject · S start here · D end here · E export · Enter re-render · ←/→ next clip · Esc close

## Commands (in this folder)
```
.venv\Scripts\python -m clipper doctor --deep
.venv\Scripts\python -m clipper offline "C:\Videos\old-stream.mkv"     (or a YouTube link)
.venv\Scripts\python -m clipper test-clip some-video.mkv
.venv\Scripts\python -m clipper login-youtube
```
