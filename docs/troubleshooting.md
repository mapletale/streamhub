# Troubleshooting

The journal at the bottom of the window is the first place to look; **y** copies the last 60
lines, and the full history (including the exact ffmpeg command lines) is in
`~/.local/state/streamhub/streamhub.log`.

## "Sign in to confirm you're not a bot"

The message comes from YouTube, not from yt-dlp: it decided the request looked automated. It is
usually intermittent — the retry a minute later often succeeds.

What StreamHub already does without being asked:

* asks for links **only when a player is actually connected** (no speculative requests),
* keeps at least `ytdlp_min_interval` seconds between calls and waits `botcheck_cooldown`
  after a refusal,
* sends `-4` (IPv6 trips the check more often),
* tries the workarounds in `ytdlp_retry_args` one by one and keeps whichever worked,
* warns on startup when yt-dlp is older than `ytdlp_stale_days` or no JS runtime is installed.

What is left for you, in order:

1. **A fresh yt-dlp.** Press **u** → *Own copy of yt-dlp*. StreamHub installs the current
   release into `~/.local/share/streamhub/venv` and points `ytdlp` at it — no sudo, nothing
   system-wide. Distribution packages are often weeks behind, which is enough on its own to
   trigger the bot check. Set `ytdlp_auto_update` to keep it fresh.
2. **A JavaScript runtime.** *Own copy* installs one (deno) along with yt-dlp. If you prefer your
   own, it has to be node 22+ or deno 2.3+: yt-dlp ignores older ones, and the node in Ubuntu 24.04
   is version 18. Without a runtime you get "Requested format is not available".
3. **Cookies.** Settings (**o**) → `cookies_from_browser = firefox` (or `chromium`), or
   `cookies_file` pointing at a `cookies.txt`. Two things matter: use a **spare account**, and
   export from a **private window that you then close** — YouTube rotates the cookies of a
   session you keep using, so an export from your everyday profile goes stale quickly.
4. **Check it worked**: **u** → *Test YouTube*.

If none of that helps, your IP is probably the problem (a VPS or a shared/CGNAT address).
Nothing in the program can fix that; a different network can.

## "Requested format is not available"

Almost always a missing JS runtime (see above). StreamHub automatically retries with a generic
format selector (`-f bv*+ba/b`) and says so in the journal — if that works but the picture is
too big for the old machine, set the stream to `transcode` or `fixed`.

## No audio

The journal prints `WARNING: no audio track found` with the formats yt-dlp returned. Common
causes: a video that really has no audio, or an extractor that returned only a video format.
Press **r** to restart with fresh links; if it persists, update yt-dlp (**u**).

## The picture stutters on the old machine

* Look at the stream row: a red output rate means ffmpeg reported a speed below 1.0×, i.e. the
  **server** cannot encode fast enough. Use a faster `x264_preset`, a higher `x264_crf`, a lower
  quality, or `copy` mode.
* If the server is fine, the client is the bottleneck. Lower the quality to `480p` or `360p`,
  use `fixed` mode, and configure the player (see the in-app help, **?**): Overlay Mixer in
  MPC-HC, XVideo in VLC, "skip H.264 deblocking" — worth up to 30% of an Atom CPU.
* `mpv` users: press **c** to copy a command line with cache settings that work on slow machines.

## The player connects but nothing happens for a few seconds

Normal: yt-dlp needs a moment to resolve links before ffmpeg starts. Some players give up and
reconnect on their own — that is the `+ player … − player … + player` pattern in the journal
and is harmless.

## "403: … is not in allow_nets"

`lan_only` is on and the client's address is not covered. Add its network to `allow_nets` (for
example a VPN subnet like `10.8.0.0/24`), or turn `lan_only` off if you know what you are doing.

## The port is taken

StreamHub automatically takes the next free port (up to `port_fallback` ports after
`base_port`) and says so in the journal. The window subtitle always shows the real address.
`ss -tlnp | grep 8888` tells you who had it.

## Nothing works after an update

* **Interface broken after updating Textual**: `~/.local/share/streamhub/venv/bin/pip install
  'textual<9'`.
* **Config suspicious**: press **x** to recreate it, or delete
  `~/.config/streamhub/config.json`. Invalid values are clamped anyway and reported in the
  journal at startup.
* **Everything stuck**: `streamhub --paths` prints every file it uses; `streams.json` can be
  deleted to forget all streams.

## Reporting a bug

Include:

* `streamhub --version` and the versions from the components screen (**u**),
* the last lines of the journal (**y** copies them),
* what the stream row showed (state, mode, quality),
* for playback problems: the player and the machine.
