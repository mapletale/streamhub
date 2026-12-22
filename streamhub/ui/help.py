"""The help screen text. One translatable blob — see locales/*.json."""

HELP = """[b]Keys[/b]
  [b]p[/b]  new stream from the clipboard (copy a link → press p)
  [b]n[/b]  new stream (dialog + favourites)        [b]a[/b]  add links to the selected stream
  [b]f[/b]  ★ favourites (quick start / edit)       [b]b[/b]  ★ save what is playing
  [b]i[/b]  queue manager: order, removal, jump to any item
  [b]s[/b]  start / stop         [b]Shift+S[/b]  start / stop every stream
  [b]r[/b]  restart the current item (fetch fresh links)
  [b]>[/b]  next in queue        [b]<[/b]  previous        [b][[/b] / []][/b]  seek ∓60 s
  [b]R[/b]  record to disk (keeps running even when nobody is watching)
  [b]t[/b]  subtitles drawn into the picture        [b]w[/b]  repeat the queue
  [b]v[/b]  quality 240p…1080p30 [b]m[/b]  mode copy / x264 / x264+ / audio
  [b]e[/b]  rename the stream    [b]d[/b]  delete the stream
  [b]k[/b]  kick the selected host   [b]Shift+K[/b]  kick every host of the stream
  [b]c[/b]  copy the mpv command     [b]y[/b] (or [b]right-click the journal[/b]) copy the log
  [b]right-click a stream[/b] — copy menu (address, source, mpv, playlist, web page)
  [b]o[/b]  settings (config.json, right here)      [b]x[/b]  reset settings
  [b]u[/b]  components: versions, update yt-dlp / textual, test YouTube access
  [b]l[/b]  journal size          [b]Q[/b]  quit

[b]One port, several paths[/b]
  • Every stream lives on one port (8888 by default). If it is taken, the next free one is used.
    [b]http://IP:8888/1[/b] — stream #1, [b]/2[/b] — stream #2, and so on.
  • [b]http://IP:8888/[/b] — web page with every stream (works on a phone, refreshes itself).
    [b]Watch here[/b] plays a stream right in the browser. With [b]api_token[/b] set, the page is
    also a remote control: queue, seeking, quality, subtitles, recording.
  • [b]http://IP:8888/playlist.m3u[/b] — all streams, [b]/1.m3u[/b] — one stream
    (double-clicking such a file opens it in VLC / MPC-HC).
  • [b]http://IP:8888/status[/b] and [b]/1/status[/b] — JSON. [b]/metrics[/b] — Prometheus.
  • A stream stopped with [b]s[/b], or one that finished its queue, will not be restarted by a
    player on its own until you press [b]s[/b] again.

[b]Modes[/b]
  [b]copy[/b]   — no re-encoding when the source already fits (almost no CPU on the server).
  [b]x264[/b]   — re-encode tuned for fast decoding: for old players and thin links.
  [b]x264+[/b]  — same, with a fixed frame size so the player window survives the next video.
  [b]audio[/b]  — audio only: radio, podcasts, music streams (no video decoding at all).

[b]Subtitles[/b]
  [b]t[/b] switches languages: YouTube captions (translated automatically when needed), an .srt / .ass
  next to a local movie, or a track inside an .mkv. The text becomes part of the picture, so any
  player shows it; the price is re-encoding. Languages: [b]subtitle_languages[/b], for example ru,en.

[b]Local files[/b]
  Paste a path instead of a link. A folder becomes a queue of all videos and music inside it.

[b]Recording[/b]
  [b]R[/b] writes the same encoded stream to a file while people keep watching (one ffmpeg, two
  outputs). Recording keeps a stream alive even with no viewers, so you can start it and walk
  away. Files land in the folder set by [b]record_dir[/b]; a restart or a retry starts a new part.

[b]When YouTube complains[/b]
  "[b]Sign in to confirm you're not a bot[/b]" comes from YouTube, not from yt-dlp: it decided the
  request looks automated. StreamHub fights that on its own, but the order that works is:
  [b]1.[/b] A fresh yt-dlp. Distribution packages lag by weeks while YouTube keeps changing.
     Press [b]u[/b] → [b]Own copy[/b]: StreamHub installs a current yt-dlp into its own virtualenv
     (no sudo, with a JavaScript runtime) and uses it from then on. Automatic updates: [b]ytdlp_auto_update[/b].
  [b]2.[/b] A JavaScript runtime. [b]Own copy[/b] brings one. Your own works too: node 22 or newer,
     deno 2.3 or newer. Without one you get "Requested format is not available".
  [b]3.[/b] Fewer requests. Links are fetched only once a player actually connects, calls are
     spaced out ([b]ytdlp_min_interval[/b]) and a refusal is followed by a cooldown
     ([b]botcheck_cooldown[/b]). Documented workarounds ([b]ytdlp_retry_args[/b]) are tried
     automatically and the winner is reused.
  [b]4.[/b] Cookies. Settings ([b]o[/b]) → [b]cookies_from_browser = firefox[/b] (or chromium), or
     [b]cookies_file[/b] with a cookies.txt. Use a [b]spare account[/b] and export from a private
     window you then close — YouTube rotates the cookies of an active session.
  [b]5.[/b] IPv4. [b]force_ipv4[/b] is on by default; IPv6 trips the check more often.
  Check whether it helped: [b]u[/b] → [b]Test YouTube[/b].

[b]Players on very old hardware[/b]
  [b]1) MPC-HC (Windows 7):[/b]
    • Renderer (View → Options → Playback → Output): [b]Overlay Mixer[/b] (lightest) or plain
      [b]EVR[/b] without Custom Presenter. With EVR Custom use [b]Bilinear[/b] resizing, 3–4 buffers.
    • Internal video decoder: decoding threads = [b]2[/b].
    • Audio: [b]System Default[/b] / DirectSound renderer, enable [b]Auto A/V Sync correction[/b],
      disable [b]Normalize[/b] in Audio Switcher.
  [b]2) VLC (old Linux and Windows):[/b]
    • Video → Output: [b]XVideo output (XCB)[/b] on Linux, enable [b]Accelerated video output[/b],
      set [b]Deinterlacing[/b] to [b]Off[/b].
    • Audio → Output module: [b]ALSA[/b] on Linux (DirectX on Windows). Turn off
      [b]Time-Stretching[/b] and [b]Dolby Surround[/b], they desynchronise the start.
    • Input & Codecs: [b]Skip H.264 in-loop deblocking filter[/b] → [b]All[/b] (or Non-ref):
      worth up to 30% of an Atom CPU at 480p.
  [b]3) mpv:[/b] press [b]c[/b] to copy a ready-made command line with sane cache settings.

Esc / Enter — close this help"""
