# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[semantic versioning](https://semver.org/).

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
