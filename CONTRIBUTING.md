# Contributing

Bug reports with a journal excerpt are welcome, and so are small, focused pull requests.

## Getting set up

```bash
git clone https://github.com/mapletale/streamhub && cd streamhub
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
python3 -m streamhub
```

You need `ffmpeg`, `ffprobe` and `yt-dlp` on `PATH`; `node` or `deno` is strongly recommended.

## Before you open a pull request

```bash
ruff check .                 # lint, line length 110
pytest -q -m "not ffmpeg"    # fast: unit, HTTP, headless interface
pytest -q -m ffmpeg          # slower: real ffmpeg, ~80 seconds
```

CI runs the same three on Python 3.10–3.13.

## How the code is laid out

| Module | Responsibility |
|--------|----------------|
| `config.py` | defaults, validation, config/favourites files |
| `util.py` | paths, formatting, subprocess, clipboard, URL handling |
| `resolve.py` | everything that talks to yt-dlp, including the bot-check ladder |
| `ffmpeg.py` | command building, pacing detection, process termination |
| `stream.py` | one stream: queue, ffmpeg lifecycle, players, back-pressure |
| `subtitles.py` | finding captions and turning them into one file ffmpeg can draw |
| `web/` | the web page and the bundled mpegts.js player (Apache 2.0) |
| `server.py` | the HTTP server: media, playlists, web page, JSON, API, metrics |
| `hub.py` | owns streams, the server and the state file |
| `maintenance.py` | component versions and in-app updates |
| `ui/` | Textual app, dialogs, help text |

Rules of thumb that keep this project honest:

* **Nothing blocks the event loop.** Anything slow goes through `asyncio` or `to_thread`.
* **A bad config never crashes the program**; it is clamped and reported.
* **Be stingy with yt-dlp.** Every extra request makes YouTube more suspicious. Links are
  fetched only when a player is connected.
* **Never silently swallow an exception** from a background task — log it.
* New behaviour comes with a test. The end-to-end tests show how to drive a real stream.

## Translations

The UI uses English strings as translation keys, so an incomplete catalogue simply shows
English. To add a language, create `streamhub/locales/<code>.json` with
`{"English string": "translated string"}` pairs and run with `--lang <code>`.

The Russian catalogue is generated: edit `tools/make_ru_locale.py` and run it. CI fails if
`ru.json` is out of date, and a test fails if a catalogue contains strings that no longer
exist in the code.

## Screenshots

`python3 tools/make_screenshots.py` regenerates everything in `docs/screenshots/` from fake
data (Textual's SVG export plus Playwright for the web page).
