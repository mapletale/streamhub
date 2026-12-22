# StreamHub

**Re-stream YouTube — and anything else yt-dlp can open — over your LAN as plain MPEG-TS, so a
fifteen-year-old laptop can actually play it.**

[![CI](https://github.com/mapletale/streamhub/actions/workflows/ci.yml/badge.svg)](https://github.com/mapletale/streamhub/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)

A netbook from 2009 cannot decode VP9, cannot run a modern browser and will not survive
`youtube.com`. But it can play an MPEG-TS stream over HTTP all day long. StreamHub runs on the
capable machine you already own: it resolves links with **yt-dlp**, feeds them through
**ffmpeg** — copying the video when it already fits, re-encoding when it does not — and serves
every stream from **one HTTP port**. The old machine just opens a URL in VLC, mpv or MPC-HC.

![The terminal interface](docs/screenshots/main.png)

---

## Features

- **One port for everything.** `/1`, `/2`, … are the streams; `/playlist.m3u` is all of them;
  `/1.m3u` opens a single stream in VLC with a double click.
- **A queue per stream** with reordering, skipping, seeking and a progress bar — playlists and
  channel tabs expand into it automatically.
- **Copy or re-encode, decided per stream.** `copy` costs almost no CPU; `x264` targets weak
  decoders; `x264+` keeps a fixed frame size so the player window does not jump between videos;
  `audio` drops video entirely for radio and podcasts.
- **Survives the real world**: resumes where it stopped after a pause, backs off and retries on
  failures, restarts ffmpeg when it goes silent, and keeps playing when a player disappears.
- **Pausing a player pauses the server.** When nobody is reading, ffmpeg is held back instead of
  burning CPU and running ahead of the viewer.
- **Subtitles for players that cannot show any**: YouTube captions (translated automatically when
  needed), `.srt` files and `.mkv` tracks are drawn into the picture.
- **Local files too**: paste a path, or a folder — it becomes a queue. Repeat and shuffle included.
- **Recording to disk** while people watch — one encode, two outputs. Recording keeps a stream
  alive even with no viewers, so you can start it and walk away.
- **Watch right in the browser**, or use the web page as a remote control from a phone. Plus a **JSON API**, a **control API** and **Prometheus metrics**.
- **Headless mode** for systemd, a NAS or a Raspberry Pi — no terminal interface needed.
- **Fights YouTube's bot check for you**: documented workarounds are tried in order, the winner
  is remembered, requests are rate limited, and yt-dlp can be updated from inside the program.
- **English and Russian interface**, keys work on a Russian keyboard layout too.

## Install

```bash
sudo apt install pipx ffmpeg          # ffmpeg is the only hard requirement
pipx ensurepath                       # once, then log out and back in
pipx install "git+https://github.com/mapletale/streamhub"
pipx install "yt-dlp[default,deno]"   # with the JavaScript runtime YouTube needs
streamhub
```

pipx gives the program its own virtualenv under your home directory — no `sudo`, nothing
system-wide, and `pipx uninstall streamhub-tv` removes it completely. Updating is
`pipx upgrade streamhub-tv`.

From a clone, or without installing anything:

```bash
git clone https://github.com/mapletale/streamhub && cd streamhub
pipx install .          # or: pip install -e ".[dev]" inside a venv, to hack on it
python3 -m streamhub    # or just run it from the folder
```

If Textual is missing and you started from a clone, StreamHub offers to install it into a
private virtualenv (`~/.local/share/streamhub/venv`) and restarts itself. Nothing is installed
system-wide, and `--no-bootstrap` turns that off.

[docs/install.md](docs/install.md) covers updating, removing every trace, autostart and moving
to another machine.

## Quick start

1. Copy a YouTube link.
2. Press **p**. The stream is created and waits for a player.
3. On the old machine, open `http://<server-ip>:8888/1` in VLC/mpv/MPC-HC — or
   `http://<server-ip>:8888/` in a browser to see every stream.

Or skip the interface entirely:

```bash
streamhub "https://www.youtube.com/watch?v=..." --preset netbook
streamhub --headless                 # just the server, for systemd
```

![The web page](docs/screenshots/webpage.png)

## Modes and presets

| Mode | What it does | Use it for |
|------|--------------|-----------|
| `copy` | No re-encoding when the source is already H.264 within your limits | Everything, by default |
| `transcode` | x264, `-tune fastdecode` | Old CPUs, thin Wi-Fi |
| `fixed` | x264 with a constant frame size | Queues, so the player window stays put |
| `audio` | Audio only | Radio, podcasts, music streams |

`config.json` ships with presets (`netbook`, `old-laptop`, `phone`, `radio`); pick one with
`--preset` or in the new-stream dialog.

## Recording

Press **R** (or `POST /api/streams/<id>/record`). The same encoded stream is written to
`record_dir` while viewers keep watching — ffmpeg's `tee` muxer, so nothing is encoded twice,
and a full disk stops the recording rather than the stream. Recording also keeps the stream
running with no viewers, which makes "start it and go to bed" work.

## Remote control, status and metrics

| Endpoint | Method | Needs a token | What it gives you |
|----------|--------|---------------|-------------------|
| `/` `/index.html` | GET | no | the web page |
| `/1` | GET | no | the MPEG-TS stream |
| `/1.m3u`, `/playlist.m3u` | GET | no | playlists |
| `/status`, `/1/status`, `/api/status` | GET | no | JSON snapshot |
| `/metrics` | GET | no | Prometheus text format |
| `/api/streams` | POST | yes | create a stream |
| `/api/streams/<id>/{start,stop,skip,prev,restart,record,seek,add,jump,remove,shuffle,set}` | POST | yes | control it |
| `/api/streams/<id>` | DELETE | yes | remove it |

Set `api_token` in the settings to enable the write endpoints — the buttons on the web page
appear at the same time, which turns a phone into a remote control. Everything is still limited
to `allow_nets` (local networks by default). See [docs/api.md](docs/api.md).

## Running as a service

```bash
cp packaging/streamhub.service ~/.config/systemd/user/
systemctl --user enable --now streamhub
journalctl --user -u streamhub -f
```

## Keys

| | | | |
|---|---|---|---|
| **p** clipboard → new stream | **n** new stream | **a** add links | **f** favourites |
| **s** start/stop | **S** all streams | **r** restart item | **R** record |
| **>** next | **<** previous | **[** **]** seek ∓60 s | **i** queue manager |
| **v** quality | **m** mode | **e** rename | **d** delete |
| **t** subtitles | **w** repeat queue | | |
| **k** kick host | **K** kick all | **c** copy mpv line | **y** copy journal |
| **o** settings | **u** components/updates | **x** reset config | **?** help |

Right-clicking a stream opens a copy menu (stream address, source link, mpv command, playlist,
web page); right-clicking the journal copies it.

![Components and updates](docs/screenshots/components.png)

## When YouTube says "Sign in to confirm you're not a bot"

That message comes from YouTube, not from yt-dlp, and it means your requests looked automated.
StreamHub already does most of the work: it only asks for links once a player is actually
connected, spaces out requests, waits after a refusal, and tries documented workarounds in
order (keeping whichever one worked).

What is left for you, in order of effectiveness:

1. **Press `u` → "Own copy of yt-dlp".** Distribution packages lag by weeks; StreamHub installs
   a current yt-dlp together with a JavaScript runtime into its own virtualenv, without sudo. Turn on
   `ytdlp_auto_update` and it stays fresh.
2. **Check the JavaScript runtime** in the same window. "Own copy" brings one; your own has to be
   node 22+ or deno 2.3+ (Ubuntu's node is often older, and yt-dlp ignores it).
3. **Add cookies** in the settings (`cookies_from_browser = firefox`, or a `cookies_file`). Use a
   spare account and export from a private window you then close — YouTube rotates the cookies
   of a session you are actively using.

[docs/troubleshooting.md](docs/troubleshooting.md) has the longer version, plus no-audio,
stuttering and firewall problems.

![What a bot check looks like](docs/screenshots/botcheck.png)

## Configuration

`~/.config/streamhub/config.json`, editable from inside the program with **o**. New settings are
added to the file automatically on upgrade, invalid values are clamped (never fatal), and every
key is documented in [docs/configuration.md](docs/configuration.md).

| File | What it is |
|------|------------|
| `~/.config/streamhub/config.json` | settings |
| `~/.config/streamhub/favorites.json` | saved links |
| `~/.config/streamhub/streams.json` | streams and queues, restored on start |
| `~/.local/state/streamhub/streamhub.log` | rotating journal (full ffmpeg command lines live here) |

`streamhub --paths` prints all of them.

## How it works

```
 yt-dlp ──direct URLs──► ffmpeg ──MPEG-TS on stdout──► per-player queues ──► HTTP :8888/1
   ▲                        ▲                              │
   └ rate limited,          └ copy or x264,                └ back-pressure: when every player
     bot-check ladder         optional tee to disk            stops reading, ffmpeg is held
```

One asyncio process: an HTTP server, one ffmpeg per running stream, and a queue per connected
player. A player that falls behind drops its own data instead of everyone else's; a player that
pauses freezes the pipeline instead of wasting CPU.

## Development

```bash
pip install -e ".[dev]"
ruff check .
pytest -q -m "not ffmpeg"   # unit, HTTP and interface tests (fast)
pytest -q -m ffmpeg         # end-to-end against a real ffmpeg (~80 s)
python3 tools/make_ru_locale.py      # regenerate the Russian catalogue
python3 tools/make_screenshots.py    # regenerate the images in this README
```

The interface tests drive the real Textual app headlessly; the end-to-end tests generate a clip
with ffmpeg, stream it over a real socket and check pausing, resuming, recording and the
watchdog. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Licence

MIT — see [LICENSE](LICENSE). StreamHub is a front-end: yt-dlp and ffmpeg keep their own
licences, and what you do with the streams is between you and the people who publish them.
