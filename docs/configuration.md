# Configuration

Everything lives in `~/.config/streamhub/config.json` (or `$XDG_CONFIG_HOME/streamhub/`).
Press **o** inside StreamHub to edit it without leaving the program, **x** to reset it.

Four rules the file follows:

* **Missing keys are added** on every start, so an upgrade never leaves you with a half-written
  config.
* **Invalid values are clamped, not fatal.** A string where a number belongs, a typo in
  `allow_nets`, an unknown mode — StreamHub reports it in the journal and carries on with a sane
  value. (An earlier version crashed on a bad `allow_nets` entry; that is what this is for.)
* **A file with a syntax error is kept** as `config.json.broken` and defaults are used.
* **Unknown keys are dropped** the next time the file is written.

## Server

| Key | Default | Meaning |
|-----|---------|---------|
| `bind` | `0.0.0.0` | Address to listen on. `127.0.0.1` makes it local-only. |
| `base_port` | `8888` | The one port everything is served from. |
| `port_fallback` | `10` | If `base_port` is taken, try this many ports after it. |
| `lan_only` | `true` | Serve only clients inside `allow_nets`; others get a 403 explaining why. |
| `allow_nets` | private ranges | Networks allowed when `lan_only` is on. |
| `api_token` | `""` | Non-empty enables the write API and the buttons on the web page. |
| `metrics` | `true` | Expose `/metrics` in Prometheus text format. |

## Defaults for new streams

| Key | Default | Meaning |
|-----|---------|---------|
| `default_quality` | `720p60` | One of `240p`, `360p`, `480p`, `720p30`, `720p60`, `1080p30`. |
| `default_mode` | `auto` | `auto` (copy when possible), `transcode`, `fixed`, `audio`. |
| `presets` | four presets | Named `{quality, mode}` pairs for `--preset` and the new-stream dialog. |

## External tools

| Key | Default | Meaning |
|-----|---------|---------|
| `ytdlp` | `yt-dlp` | Command or absolute path. "Own copy" in the components screen points this at StreamHub's virtualenv. |
| `ytdlp_args` | `["--js-runtimes", "node"]` | Extra arguments for every yt-dlp call. |
| `ffmpeg` / `ffprobe` | `ffmpeg` / `ffprobe` | Commands or absolute paths. |

## Talking to YouTube

| Key | Default | Meaning |
|-----|---------|---------|
| `cookies_from_browser` | `""` | `firefox`, `chromium`, … Passed to `--cookies-from-browser`. |
| `cookies_file` | `""` | Path to a `cookies.txt` (used when the browser option is empty). |
| `force_ipv4` | `true` | Adds `-4`. IPv6 requests trip the bot check noticeably more often. |
| `ytdlp_min_interval` | `2` | Minimum seconds between two yt-dlp calls, globally. |
| `botcheck_cooldown` | `90` | How long to wait after "confirm you're not a bot". |
| `ytdlp_retry_args` | four entries | Workarounds tried in order after a bot check; the first that works is reused for the session. |
| `ytdlp_stale_days` | `30` | Warn when yt-dlp is older than this. |
| `ytdlp_auto_update` | `false` | Update yt-dlp on startup when it is stale. |
| `expand_playlists` | `true` | A playlist or channel-tab link becomes a whole queue. |
| `playlist_limit` | `50` | Maximum videos taken from one playlist. |

## Streaming behaviour

| Key | Default | Meaning |
|-----|---------|---------|
| `backlog_sec` | `2` | A connecting player immediately gets the last N seconds, so playback starts fast. |
| `idle_timeout` | `45` | With nobody watching (and not recording), ffmpeg stops after this and the position is remembered. |
| `resume_rewind` | `15` | Rewind this much when resuming, to cover what was still in buffers. |
| `client_queue_mb` | `8` | Per-player queue cap. Beyond it, that player's oldest data is dropped — nobody else is affected. |
| `pause_queue_kb` | `1024` | When every player has buffered this much and stopped reading, ffmpeg is held back. |
| `socket_sndbuf_kb` | `192` | Per-client kernel send buffer. `0` leaves it to the kernel, which will happily hide 1–2 MB and make a paused player look busy for ten seconds. |
| `stall_timeout` | `1800` | Disconnect a player that has not accepted a byte for this long. |
| `data_timeout` | `60` | ffmpeg alive but producing nothing for this long → restart it. |
| `max_retries` | `5` | Failures per queue item before it is skipped. |
| `retry_backoff_max` | `30` | Upper bound for the pause between retries. |
| `prefetch_ahead` | `1` | Resolve this many upcoming items while the current one plays. |

## Encoding

| Key | Default | Meaning |
|-----|---------|---------|
| `x264_preset` | `veryfast` | Any x264 preset. `superfast`/`ultrafast` if the server cannot keep up. |
| `x264_crf` | `26` | Lower is better quality and more bandwidth. |
| `x264_maxrate_k` | `1400` | Bitrate ceiling in kbit/s (`bufsize` is twice this). |
| `audio_bitrate_k` | `128` | AAC bitrate. |

## Subtitles

Pressing **t** (or the menu on the web page) turns them on for a stream. They are drawn into the
picture, so the video is re-encoded even in `copy` mode. Not available for live streams.

| Key | Default | Meaning |
|-----|---------|---------|
| `subtitle_languages` | `""` | Languages to switch between, for example `ru,en`. Empty: the interface language and English. |
| `subtitle_size` | `22` | Text size. |

## Encoding notes

If the stream row shows the output rate in red, ffmpeg reported a speed below 1.0× — the server
cannot encode in real time. Raise `x264_crf`, use a faster preset, lower the quality, or switch
the stream to `copy`.

## Recording

| Key | Default | Meaning |
|-----|---------|---------|
| `record_dir` | `~/Videos/streamhub` | Where recordings are written. |
| `record_container` | `ts` | `ts` (resumable, survives a crash) or `mkv`. |

## Misc

| Key | Default | Meaning |
|-----|---------|---------|
| `language` | `auto` | `auto`, `en`, `ru`, … `auto` follows `STREAMHUB_LANG` then `LANG`. |
| `autostart_restored` | `false` | Start restored streams as soon as the program starts (useful with systemd). |
| `log_keep_mb` | `2` | Size of each of the three rotating log files. |

## Command line

```
streamhub [urls …] [-q QUALITY] [-m MODE] [--preset NAME] [--record]
          [--port N] [--lang CODE] [--headless] [--reset-config] [--paths]
          [--no-bootstrap] [--version]
```

`--port` and `--lang` apply to one run and are not written to the config.
