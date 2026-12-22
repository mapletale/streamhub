# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[semantic versioning](https://semver.org/).

## [0.2.0] — 2026-12-22

### Added

- **Watch in the browser.** The web page plays any stream itself (video and radio), no VLC needed.
  The player is mpegts.js, shipped with the program.
- **Subtitles drawn into the picture** (**t**): YouTube captions including the automatic
  translation, `.srt`/`.ass`/`.vtt` files next to a movie (old windows-1251 ones too) and text
  tracks inside `.mkv`. New settings `subtitle_languages` and `subtitle_size`, `--subtitles ru`.
- **Repeat** (**w**, `--repeat`) and **shuffle** (**h** in the queue window).
- **A folder is a queue**: paste its path to play everything inside, episodes in natural order.
- **The web page is a full remote**: previous/next, seeking, quality, mode, subtitles, repeat, the
  queue itself, adding links and deleting streams. It speaks the language of the interface.
- API: `add`, `jump`, `remove`, `shuffle` and `set` actions.
- "Own copy of yt-dlp" brings its own JavaScript runtime (deno) — no sudo, no old node from apt.
- A bare channel link (`youtube.com/@name`) becomes a queue of its videos, and
  `watch?v=X&list=Y` starts from X instead of the top of the list.

### Fixed

- **Enter did nothing in the favourites and queue windows**: the table kept the key to itself.
- **x264 + mkv recordings were empty** while the screen said REC, and so were recordings with a long
  Cyrillic title or a quote in the folder name. A failed recording is now reported.
- **Recording froze when the only viewer paused the player.**
- **Two quick "next" presses could start two ffmpeg processes** for one stream.
- **A typo in `config.json`, `favorites.json` or `streams.json` wiped the file.** The unreadable
  version is now kept as `*.broken`.
- The next queue item was requested from YouTube again every 150 seconds for as long as the current
  one played, and every 5 seconds after a failure — a good way to earn the bot check. Links are now
  fetched once, shortly before they are needed.
- Age-restricted videos were mistaken for the bot check. They and private, removed or
  region-locked videos are skipped at once instead of being retried five times.
- "Own copy" and updates installed yt-dlp without its JavaScript solver; a runtime too old for
  yt-dlp was reported as fine.
- StreamHub refused to start without node or yt-dlp, although it can install the latter itself.
- Direct links to media files were re-encoded for nothing and reported as having no sound.
- Titles with square brackets (`[Official Video]`) lost words or crashed the window.
- The "new stream" window with nothing entered created a stream called `Select.NULL`.
- "copy link" on the web page never worked outside localhost.
- The API dropped the connection on malformed input, answered `ok` to unknown actions and took a
  single link given as a string apart into letters.
- Playlists and the web page use the address the client came to, which matters with a VPN.
- The playback position is saved every 30 seconds, not only on a clean exit.
- `--record` was ignored without `--headless`; `--port` and `--mode` leaked into the saved settings;
  ports near 65535 crashed; saving any setting restarted the server after a port fallback.
- Player speeds in `/status` were always zero in headless mode.
- The install instructions pointed at a PyPI package that does not exist; they use GitHub now.
- Alternating ffmpeg warnings no longer flood the journal.

## [0.1.2] — 2026-12-06

### Fixed

- **"Paused" now means the player stopped taking data**, not "its queue is full". After a pause
  ffmpeg catches up in a burst, fills the queue, gets held, the player drains it and so on —
  normal flow control that used to show up as a stuck *paused* status and an endless
  stopped-reading/reading-again loop in the journal while playback was perfectly fine.
- **The encoding speed is measured over the last twelve seconds** instead of being taken from
  ffmpeg, whose `speed` is an average since it started: a two-minute pause dragged it down to
  0.09x and produced a false "the server cannot encode fast enough" long after the stream had
  recovered. Samples taken while the pipeline is held are discarded.

### Changed

- The journal copy key (**y**) is visible in the footer again, the components window can copy
  its own log, and the footer labels are translated like the rest of the interface.

## [0.1.1] — 2026-12-06

### Fixed

- **Pausing a player flooded the journal.** The back-pressure hold used one threshold, so a
  paused player — which still pops one chunk before blocking again — made the queue oscillate
  around it: "player stopped reading" / "player is reading again" several times a second, and a
  status that kept flicking back to *playing*. The hold now has hysteresis (start when every
  queue is full, resume only once a player has drained to half) and a short hold is not written
  to the journal at all.

## [0.1.0] — 2026-12-06

First public release. StreamHub started as a single script that piped `yt-dlp` into `ffmpeg`
for one netbook; this is that idea turned into a program.

### Added

- Textual interface: streams table, per-stream detail with progress, connected players,
  journal, and a right-click copy menu.
- One HTTP server for everything: `/1`, `/1.m3u`, `/playlist.m3u`, `/status`, `/metrics`,
  a web page that works on a phone, and a token-protected control API.
- Queue per stream with a manager (reorder, remove, jump), seeking, previous/next, and
  automatic expansion of playlists and channel tabs.
- Four modes: `copy`, `transcode`, `fixed` (constant frame size) and `audio`.
- Recording to disk with ffmpeg's `tee` muxer — one encode, two outputs; a stream being
  recorded keeps running with no viewers.
- Headless mode (`--headless`) plus a systemd user unit.
- Components screen (**u**): versions of yt-dlp, ffmpeg, JS runtime and Textual, with
  one-key updates, an "own copy of yt-dlp" installer and a YouTube connectivity test.
- Settings screen (**o**) that edits `config.json` in place, with validation and clamping.
- Bot-check handling: rate limiting, cooldown, a ladder of documented workarounds with the
  winner remembered, `-4`, cookies from a browser or a file.
- Prometheus metrics, JSON status, presets, favourites, English and Russian interfaces.
- Test suite: unit, HTTP, headless-interface and end-to-end tests against a real ffmpeg.

### Notes for people coming from the single-file script

The configuration, favourites and state files are in the same place and are read as they
were, so an existing setup carries over. Keys are unchanged; `R` (record), `i` (queue),
`u` (components), `<`, `[`, `]` and `Shift+S` are new.
