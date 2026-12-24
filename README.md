# GTA AI Clipper

A Windows app that finds the best moments in your gaming live streams and turns them into vertical Shorts. You review every clip in your browser before it goes anywhere.

Built with the help of AI coding tools.

## Features

- **Finds moments by itself:** shouting, busy chat, big game sounds, spoken highlights, or a hotkey (F9)
- **Writes captions:** speech to text runs on your own PC with Whisper
- **Picks titles and hashtags:** uses Google Gemini, which also scores each clip from 1 to 10
- **Smart Crop:** follows the action when turning a wide video into 9:16
- **Works with old videos:** use a finished stream or a video file
- **Review page:** trim, edit, approve, schedule and upload to YouTube

## How it works

```
Live stream or video -> find a moment -> speech to text -> Gemini scores it -> cut to 9:16 -> you review -> YouTube
```

## What you need

- Windows 10 or 11
- Python 3.13
- [FFmpeg](https://ffmpeg.org/) and [Deno](https://deno.com/)
- An NVIDIA graphics card (recommended; the app is much slower without one)
- A Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey)
- About 10 GB of free space for the AI models and packages

## Set up

Use a short folder outside OneDrive, such as `C:\clipper`.

```bat
winget install Gyan.FFmpeg
winget install DenoLand.Deno

python -m venv .venv
.venv\Scripts\python -m pip install torch==2.11.0 torchvision==0.26.0 --index-url https://download.pytorch.org/whl/cu128
.venv\Scripts\python -m pip install -r requirements.txt

copy .env.example .env
```

1. Open `.env` and add your Gemini key.
2. Open `config.toml` and set your channel link, handle and language.
3. Double-click `doctor.bat`. It checks each part and tells you what to fix.
4. Double-click `start-clipper.bat`. The review page opens at http://127.0.0.1:8770

**To upload to YouTube (optional):** create a desktop OAuth client in Google Cloud with the YouTube Data API turned on. Save it in this folder as `youtube_client.json`, then run `youtube-login.bat`.

## Folders

| Path | What is inside |
|---|---|
| `clipper/` | The Python app |
| `web/` | The review page |
| `looks/` | Caption styles |
| `assets/` | Font, emoji and face detection model |
| `sounds/` | Put your own copyright-free sounds here |
| `config.toml` | All settings |
| `docs/GUIDE.md` | Full user guide |

## Privacy

- Your keys stay in `.env`, which Git ignores.
- Videos, clips and logs stay in `data/`, which Git also ignores.
- Clip audio, text and some frames are sent to Google Gemini for scoring and titles.
- The review page is only open to your own PC.

## Good to know

- This is a personal project. There is no automated test suite yet.
- Only use videos you own or have permission to use, and follow YouTube's rules.
- Not connected to Rockstar Games, YouTube or Google.

## Credits

[Whisper large-v3](https://github.com/openai/whisper) through [faster-whisper](https://github.com/SYSTRAN/faster-whisper), [OpenCV YuNet](https://github.com/opencv/opencv_zoo) (MIT), [Noto Emoji](https://github.com/googlefonts/noto-emoji), Anton and Inter fonts (SIL Open Font License).
