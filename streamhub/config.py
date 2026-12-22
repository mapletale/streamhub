"""Defaults, validation and the three JSON files StreamHub keeps on disk.

A broken or hand-edited config must never stop the program: every value is coerced into its
type and clamped into a sane range, and the problems are reported as a list of notes that the
caller shows in the journal.
"""
from __future__ import annotations

import ipaddress
import json
import re
from pathlib import Path

from .util import CONFIG_DIR, CONFIG_FILE, FAVOURITES_FILE, keep_broken_copy, set_log_size

QUALITIES = ["240p", "360p", "480p", "720p30", "720p60", "1080p30"]
MODES = ["auto", "transcode", "fixed", "audio"]
MODE_LABEL = {"auto": "copy", "transcode": "x264", "fixed": "x264+", "audio": "audio"}
MODE_HINT = {
    "auto": "copy (no re-encoding when the source already fits)",
    "transcode": "x264 (always re-encode, tuned for fast decoding)",
    "fixed": "x264+ fixed frame size (player window stays put between videos)",
    "audio": "audio only (radio, podcasts — no video decoding at all)",
}
# Frame size for "fixed" mode: identical for every item so the player never re-creates its window.
CANVAS = {240: (426, 240), 360: (640, 360), 480: (854, 480), 720: (1280, 720), 1080: (1920, 1080)}
X264_PRESETS = ("ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow",
                "slower", "veryslow")
# How long a resolved direct URL is considered fresh.
RESOLVE_TTL = 150


def normalise_quality(value) -> str:
    """Accept old integers, sloppy strings and unknown values; always return a valid quality."""
    if isinstance(value, (int, float)):
        try:
            number = int(value)
        except (ValueError, OverflowError):  # NaN and Infinity are legal in Python's JSON
            return "720p60"
        return "720p60" if number == 720 else (f"{number}p" if f"{number}p" in QUALITIES else "720p60")
    text = str(value).strip().lower().replace(" ", "")
    if text in ("720", "720p", "720p60"):
        return "720p60"
    if text in ("1080", "1080p", "1080p30"):
        return "1080p30"
    if text in ("720p30", "720p60"):
        return text
    if not text.endswith("p"):
        text += "p"
    return text if text in QUALITIES else "720p60"


def parse_quality(value) -> tuple[int, int]:
    """Return ``(height, max_fps)``."""
    text = normalise_quality(value)
    if text == "720p60":
        return 720, 60
    if text == "720p30":
        return 720, 30
    if text == "1080p30":
        return 1080, 30
    return int(text.rstrip("p")), 30


DEFAULTS: dict = {
    # ── server ────────────────────────────────────────────────────────────────
    "bind": "0.0.0.0",
    "base_port": 8888,
    "port_fallback": 10,           # if base_port is taken, try this many ports after it
    "lan_only": True,              # only serve clients from allow_nets
    "allow_nets": ["127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
                   "169.254.0.0/16", "::1/128", "fe80::/10", "fc00::/7"],
    "api_token": "",               # non-empty enables the control API and the buttons on the web page
    "metrics": True,               # expose /metrics in Prometheus text format
    # ── defaults for new streams ──────────────────────────────────────────────
    "default_quality": "720p60",
    "default_mode": "auto",
    "presets": {
        "netbook": {"quality": "480p", "mode": "fixed"},
        "old-laptop": {"quality": "720p30", "mode": "auto"},
        "phone": {"quality": "360p", "mode": "transcode"},
        "radio": {"quality": "240p", "mode": "audio"},
    },
    # ── external tools ────────────────────────────────────────────────────────
    "ytdlp": "yt-dlp",
    "ytdlp_args": ["--js-runtimes", "node"],
    "ffmpeg": "ffmpeg",
    "ffprobe": "ffprobe",
    # ── talking to YouTube without being treated as a robot ───────────────────
    "cookies_from_browser": "",    # firefox / chromium / brave …
    "cookies_file": "",            # or a cookies.txt exported from a private window
    "force_ipv4": True,            # requests over IPv6 trip the bot check far more often
    "ytdlp_min_interval": 2,       # minimum seconds between two yt-dlp calls
    "botcheck_cooldown": 90,       # wait this long after "confirm you're not a bot"
    "ytdlp_stale_days": 30,        # warn when yt-dlp is older than this
    "ytdlp_auto_update": False,    # update yt-dlp on startup when it is stale
    # Tried in order when YouTube answers with the bot check; the first one that works is reused.
    "ytdlp_retry_args": [
        ["--rm-cache-dir"],
        ["--extractor-args", "youtube:player_client=default,-android_sdkless"],
        ["--extractor-args", "youtube:player_client=tv"],
        ["--extractor-args", "youtube:player_client=web_safari"],
    ],
    "expand_playlists": True,      # a playlist/channel link becomes a whole queue
    "playlist_limit": 50,
    # ── streaming behaviour ───────────────────────────────────────────────────
    "backlog_sec": 2,              # a new player immediately gets the last N seconds
    "idle_timeout": 45,            # no players for this long → ffmpeg stops, position remembered
    "resume_rewind": 15,           # rewind this much when resuming after a pause
    "client_queue_mb": 8,          # per-player queue cap; older data is dropped past it
    "pause_queue_kb": 1024,        # every player buffered this much and stopped reading → hold ffmpeg
    "stall_timeout": 1800,         # disconnect a player that has not read anything for this long
    "data_timeout": 60,            # ffmpeg alive but silent for this long → restart it
    "socket_sndbuf_kb": 192,       # per-client send buffer; 0 leaves it to the kernel
    "max_retries": 5,
    "retry_backoff_max": 30,
    "prefetch_ahead": 1,           # resolve this many upcoming queue items in advance
    # ── encoding ──────────────────────────────────────────────────────────────
    "x264_preset": "veryfast",
    "x264_crf": 26,
    "x264_maxrate_k": 1400,
    "audio_bitrate_k": 128,
    # ── subtitles ─────────────────────────────────────────────────────────────
    "subtitle_languages": "",      # what the subtitle key cycles through, e.g. "ru,en"; empty = automatic
    "subtitle_size": 22,           # height of burned-in text, in libass units
    # ── recording ─────────────────────────────────────────────────────────────
    "record_dir": str(Path.home() / "Videos/streamhub"),
    "record_container": "ts",      # ts (safest, resumable) or mkv
    # ── misc ──────────────────────────────────────────────────────────────────
    "language": "auto",
    "autostart_restored": False,   # start restored streams as soon as the program starts
    "log_keep_mb": 2,
}

# Numeric settings: (minimum, maximum). Anything else is clamped instead of crashing.
NUMERIC = {
    "base_port": (1, 65535), "port_fallback": (0, 50), "playlist_limit": (1, 500),
    "backlog_sec": (0, 60), "idle_timeout": (5, 86400), "resume_rewind": (0, 300),
    "client_queue_mb": (1, 512), "pause_queue_kb": (64, 262144), "stall_timeout": (5, 86400),
    "data_timeout": (10, 3600), "max_retries": (0, 100), "retry_backoff_max": (1, 600),
    "prefetch_ahead": (0, 20), "x264_crf": (10, 45), "x264_maxrate_k": (200, 20000),
    "audio_bitrate_k": (32, 320), "log_keep_mb": (1, 100), "socket_sndbuf_kb": (0, 8192),
    "subtitle_size": (10, 60),
    "ytdlp_min_interval": (0, 60), "botcheck_cooldown": (0, 3600), "ytdlp_stale_days": (0, 365),
}
BOOLEAN = ("lan_only", "expand_playlists", "autostart_restored", "force_ipv4",
           "ytdlp_auto_update", "metrics")
TEXT = ("bind", "ytdlp", "ffmpeg", "ffprobe", "cookies_from_browser", "cookies_file",
        "x264_preset", "record_dir", "record_container", "language", "api_token",
        "subtitle_languages")

# What the in-app settings screen shows, in this order.
EDITABLE: list[tuple[str, str]] = [
    ("base_port", "HTTP port for every stream"),
    ("bind", "Listen on address (0.0.0.0 = everywhere)"),
    ("lan_only", "Only allow local networks"),
    ("api_token", "Control API token (empty = read-only)"),
    ("default_quality", "Default quality"),
    ("default_mode", "Default mode"),
    ("record_dir", "Recordings folder"),
    ("record_container", "Recording container (ts/mkv)"),
    ("backlog_sec", "Fast-start buffer, sec"),
    ("idle_timeout", "Pause when nobody watches, sec"),
    ("resume_rewind", "Rewind on resume, sec"),
    ("client_queue_mb", "Per-player queue, MB"),
    ("pause_queue_kb", "\"Player stopped reading\" threshold, KB"),
    ("socket_sndbuf_kb", "Per-player send buffer, KB (0 = kernel)"),
    ("stall_timeout", "Drop a frozen player after, sec"),
    ("data_timeout", "Restart silent ffmpeg after, sec"),
    ("max_retries", "Retries per queue item"),
    ("retry_backoff_max", "Longest pause between retries, sec"),
    ("prefetch_ahead", "Resolve this many items ahead"),
    ("expand_playlists", "Expand playlists into the queue"),
    ("playlist_limit", "Videos taken from one playlist"),
    ("autostart_restored", "Start restored streams on launch"),
    ("cookies_from_browser", "Cookies from browser"),
    ("cookies_file", "cookies.txt file (instead of a browser)"),
    ("force_ipv4", "IPv4 only for yt-dlp (-4)"),
    ("ytdlp_min_interval", "Minimum seconds between yt-dlp calls"),
    ("botcheck_cooldown", "Pause after a bot check, sec"),
    ("ytdlp_stale_days", "Warn when yt-dlp is older than, days"),
    ("ytdlp_auto_update", "Update yt-dlp on startup"),
    ("x264_preset", "x264 preset"),
    ("x264_crf", "x264 quality (CRF, lower is better)"),
    ("x264_maxrate_k", "Video bitrate ceiling, kbit/s"),
    ("audio_bitrate_k", "Audio bitrate, kbit/s"),
    ("subtitle_languages", "Subtitle languages (ru,en; empty = automatic)"),
    ("subtitle_size", "Subtitle size"),
    ("language", "Interface language (auto/en/ru…)"),
    ("ytdlp", "yt-dlp command"),
    ("ffmpeg", "ffmpeg command"),
    ("ffprobe", "ffprobe command"),
]

DEFAULT_FAVOURITES = [
    {"title": "NASA TV", "url": "https://www.youtube.com/@NASA/live"},
    {"title": "Yahoo Finance — Markets Live", "url": "https://youtube.com/@markets/live"},
]


def as_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on", "y"):
        return True
    if text in ("0", "false", "no", "off", "n"):
        return False
    return default


def subtitle_codes(value) -> list[str]:
    """``"ru, en"`` → ``["ru", "en"]``; anything that is not a language code is dropped."""
    codes = re.split(r"[\s,;]+", str(value or "").strip())
    return list(dict.fromkeys(c for c in codes if re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*", c)))


def validate(raw: dict) -> tuple[dict, list[str]]:
    """Coerce a config dictionary into something usable. Returns ``(config, notes)``."""
    cfg = dict(DEFAULTS)
    cfg.update(raw or {})
    notes: list[str] = []

    for key, (low, high) in NUMERIC.items():
        try:
            number = int(float(cfg.get(key, DEFAULTS[key])))
        except (TypeError, ValueError, OverflowError):
            notes.append(f"{key}: {cfg.get(key)!r} is not a number, using {DEFAULTS[key]}")
            number = DEFAULTS[key]
        if not low <= number <= high:
            notes.append(f"{key}: {number} is outside {low}..{high}, clamping")
            number = max(low, min(high, number))
        cfg[key] = number

    # The hold must start before the per-player queue overflows, or a paused player loses data.
    ceiling = cfg["client_queue_mb"] * 1024 * 3 // 4
    if cfg["pause_queue_kb"] > ceiling:
        notes.append(f"pause_queue_kb: {cfg['pause_queue_kb']} does not fit into client_queue_mb, "
                     f"using {ceiling}")
        cfg["pause_queue_kb"] = ceiling

    for key in BOOLEAN:
        cfg[key] = as_bool(cfg.get(key), DEFAULTS[key])

    for key in TEXT:
        value = cfg.get(key)
        cfg[key] = str(value).strip() if value is not None else DEFAULTS[key]
    for key in ("ytdlp", "ffmpeg", "ffprobe"):
        cfg[key] = cfg[key] or DEFAULTS[key]
    cfg["bind"] = cfg["bind"] or "0.0.0.0"
    cfg["record_dir"] = cfg["record_dir"] or DEFAULTS["record_dir"]
    if cfg["record_container"] not in ("ts", "mkv"):
        notes.append(f"record_container: {cfg['record_container']!r} unknown, using ts")
        cfg["record_container"] = "ts"

    if cfg["x264_preset"] not in X264_PRESETS:
        notes.append(f"x264_preset: {cfg['x264_preset']!r} unknown, using {DEFAULTS['x264_preset']}")
        cfg["x264_preset"] = DEFAULTS["x264_preset"]
    cfg["subtitle_languages"] = ",".join(subtitle_codes(cfg["subtitle_languages"]))

    cfg["default_quality"] = normalise_quality(cfg.get("default_quality", "720p60"))
    if cfg.get("default_mode") not in MODES:
        notes.append(f"default_mode: {cfg.get('default_mode')!r} unknown, using auto")
        cfg["default_mode"] = "auto"

    args = cfg.get("ytdlp_args")
    if args is None:
        args = list(DEFAULTS["ytdlp_args"])
    if not isinstance(args, list):
        notes.append("ytdlp_args must be a list of strings, using the default")
        args = list(DEFAULTS["ytdlp_args"])
    cfg["ytdlp_args"] = [str(x) for x in args]

    retry = cfg.get("ytdlp_retry_args")
    if not isinstance(retry, list):
        notes.append("ytdlp_retry_args must be a list of argument lists, using the default")
        retry = list(DEFAULTS["ytdlp_retry_args"])
    cleaned: list[list[str]] = []
    for row in retry:
        if isinstance(row, list) and all(isinstance(x, str) for x in row):
            cleaned.append(list(row))
        elif isinstance(row, str):
            cleaned.append(row.split())
    cfg["ytdlp_retry_args"] = cleaned

    presets = cfg.get("presets")
    if not isinstance(presets, dict):
        notes.append("presets must be an object, using the default")
        presets = dict(DEFAULTS["presets"])
    good: dict[str, dict] = {}
    for name, body in presets.items():
        if not isinstance(body, dict):
            continue
        good[str(name)] = {
            "quality": normalise_quality(body.get("quality", cfg["default_quality"])),
            "mode": body.get("mode") if body.get("mode") in MODES else cfg["default_mode"],
        }
    cfg["presets"] = good

    networks, broken = [], []
    source = cfg.get("allow_nets")
    if not isinstance(source, list):
        source = list(DEFAULTS["allow_nets"])
    for net in source:
        try:
            ipaddress.ip_network(str(net), strict=False)
            networks.append(str(net))
        except ValueError:
            broken.append(str(net))
    if broken:
        notes.append("allow_nets: could not parse " + ", ".join(broken) + " (entries skipped)")
    cfg["allow_nets"] = networks or list(DEFAULTS["allow_nets"])
    return cfg, notes


def _kept(path: Path) -> str:
    backup = keep_broken_copy(path)
    return f"; your version is kept in {backup.name}" if backup else ""


def load() -> tuple[dict, list[str]]:
    """Read config.json, add keys introduced by newer versions and write it back."""
    raw: dict = {}
    notes: list[str] = []
    try:
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            notes.append(f"{CONFIG_FILE.name}: expected a JSON object, using defaults"
                         + _kept(CONFIG_FILE))
            raw = {}
    except FileNotFoundError:
        pass
    except Exception as exc:  # noqa: BLE001 - a broken config must not stop the program
        notes.append(f"{CONFIG_FILE.name} could not be read ({exc}), using defaults"
                     + _kept(CONFIG_FILE))
    cfg, problems = validate(raw)
    notes += problems
    set_log_size(cfg["log_keep_mb"])
    missing = [key for key in DEFAULTS if key not in raw]
    if missing or problems or not CONFIG_FILE.exists():
        if missing and CONFIG_FILE.exists():
            notes.append("new settings added to config.json: " + ", ".join(missing))
        save(cfg)
    return cfg, notes


def save(cfg: dict) -> bool:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG_FILE.with_suffix(".tmp")
        body = {key: cfg[key] for key in DEFAULTS if key in cfg}
        tmp.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(CONFIG_FILE)
        return True
    except OSError:
        return False


def reset() -> tuple[dict, list[str]]:
    try:
        CONFIG_FILE.unlink(missing_ok=True)
    except OSError:
        pass
    return load()


# ───────────────────────────── favourites ─────────────────────────────

def load_favourites() -> list[dict]:
    try:
        data = json.loads(FAVOURITES_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            out = []
            for item in data:
                if isinstance(item, dict) and item.get("url"):
                    out.append({"title": str(item.get("title") or item["url"]), "url": str(item["url"])})
                elif isinstance(item, str) and item.strip():
                    out.append({"title": item.strip(), "url": item.strip()})
            return out
    except FileNotFoundError:
        save_favourites(DEFAULT_FAVOURITES)
        return list(DEFAULT_FAVOURITES)
    except Exception:  # noqa: BLE001
        keep_broken_copy(FAVOURITES_FILE)  # the next save would overwrite the whole list
    return list(DEFAULT_FAVOURITES)


def save_favourites(favourites: list[dict]) -> bool:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = FAVOURITES_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(favourites, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(FAVOURITES_FILE)
        return True
    except OSError:
        return False


def add_favourites(entries: list[tuple[str, str]]) -> int:
    """Add ``(url, title)`` pairs without duplicates. Returns how many were new."""
    favourites = load_favourites()
    by_url = {item["url"]: item for item in favourites}
    added = 0
    for url, title in entries:
        url = (url or "").strip()
        if not url:
            continue
        title = (title or url).strip()
        if url in by_url:
            if title and title != url:
                by_url[url]["title"] = title
        else:
            item = {"title": title, "url": url}
            favourites.append(item)
            by_url[url] = item
            added += 1
    save_favourites(favourites)
    return added
