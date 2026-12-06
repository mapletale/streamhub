"""StreamHub — re-stream YouTube and friends over the LAN as MPEG-TS.

The package is split so that every piece can be tested on its own:

* :mod:`streamhub.config`      — defaults, validation, config/favourites/state files
* :mod:`streamhub.util`        — formatting, logging, clipboard, URL helpers
* :mod:`streamhub.resolve`     — the yt-dlp layer (direct URLs, bot-check handling)
* :mod:`streamhub.ffmpeg`      — command building, pacing detection, process control
* :mod:`streamhub.stream`      — one stream: queue, ffmpeg lifecycle, connected players
* :mod:`streamhub.server`      — the single HTTP server (TS, M3U, web page, JSON, API)
* :mod:`streamhub.hub`         — owns streams, the server and persistent state
* :mod:`streamhub.maintenance` — component versions and in-app updates
* :mod:`streamhub.ui`          — the Textual interface
"""

__version__ = "0.1.1"
__all__ = ["__version__"]
