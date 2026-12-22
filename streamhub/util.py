"""Paths, formatting, logging, subprocess and clipboard helpers."""
from __future__ import annotations

import asyncio
import logging
import logging.handlers
import os
import re
import shutil
import socket
import time
from pathlib import Path

APP = "streamhub"
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / APP
DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / APP
CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / APP
CONFIG_FILE = CONFIG_DIR / "config.json"
FAVOURITES_FILE = CONFIG_DIR / "favorites.json"
STATE_FILE = CONFIG_DIR / "streams.json"
LOG_FILE = STATE_DIR / "streamhub.log"
VENV_DIR = DATA_DIR / "venv"
SUBS_DIR = CACHE_DIR / "subtitles"

VIDEO_SUFFIXES = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v", ".ts", ".m2ts", ".mpg", ".mpeg",
                  ".wmv", ".flv", ".ogv", ".3gp", ".vob"}
AUDIO_SUFFIXES = {".mp3", ".m4a", ".flac", ".ogg", ".opus", ".wav", ".aac", ".wma"}
FOLDER_LIMIT = 500  # files taken from one folder

TS_PACKET = 188
# How much of ffmpeg's stdout asyncio may buffer for us. Keep it small: a large buffer lets ffmpeg
# run seconds ahead of the player, which shows up as a wrong position after a pause.
PIPE_LIMIT = 1 << 15

logging.raiseExceptions = False  # a broken log file must never paint over the interface

_file_handler: logging.handlers.RotatingFileHandler | None = None
_log_megabytes = 2


def set_log_size(megabytes: int) -> None:
    global _log_megabytes
    _log_megabytes = max(1, int(megabytes or 1))


def file_log(line: str) -> None:
    """Append one line to the rotating log file (opened lazily, never raises)."""
    global _file_handler
    try:
        if _file_handler is None:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            _file_handler = logging.handlers.RotatingFileHandler(
                LOG_FILE, maxBytes=_log_megabytes * 1_000_000, backupCount=2, encoding="utf-8")
            _file_handler.setFormatter(logging.Formatter("%(message)s"))
        _file_handler.emit(logging.makeLogRecord(
            {"msg": line, "levelname": "INFO", "levelno": logging.INFO}))
    except OSError:
        pass


# ───────────────────────────── formatting ─────────────────────────────

def fmt_time(seconds) -> str:
    if seconds is None:
        return "--:--"
    seconds = int(max(0, seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def fmt_bytes(n) -> str:
    value = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return "0 B"


def fmt_rate(bytes_per_second) -> str:
    kbit = (bytes_per_second or 0) * 8 / 1000
    return f"{kbit / 1000:.1f} Mb/s" if kbit >= 10000 else f"{kbit:.0f} kb/s"


def safe_filename(name: str, fallback: str = "stream") -> str:
    """Make a title usable as a file name on any filesystem."""
    cleaned = re.sub(r"[^\w\s.\-()\[\]]", "", str(name or ""), flags=re.UNICODE).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)[:120]
    # The limit on a file name is 255 *bytes*, and a Cyrillic letter takes two of them.
    cleaned = cleaned.encode("utf-8")[:180].decode("utf-8", "ignore").strip(" .")
    return cleaned or fallback


def keep_broken_copy(path: Path) -> Path | None:
    """Set an unreadable file aside, so writing defaults does not destroy what the user had."""
    try:
        backup = path.with_name(path.name + ".broken")
        shutil.copy2(path, backup)
        return backup
    except OSError:
        return None


# ───────────────────────────── network ─────────────────────────────

_lan_cache = [0.0, "127.0.0.1"]


def lan_ip() -> str:
    """Best guess at the address other machines should use. Cached for half a minute."""
    now = time.monotonic()
    if _lan_cache[0] and now - _lan_cache[0] < 30:
        return _lan_cache[1]
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 9))  # TEST-NET-1: never routed, no packet is sent
        ip = sock.getsockname()[0]
    except OSError:
        ip = "127.0.0.1"
    finally:
        sock.close()
    _lan_cache[0], _lan_cache[1] = now, ip
    return ip


# ───────────────────────────── URLs ─────────────────────────────

_URL_RE = re.compile(r"https?://[^\s'\"<>]+")
_ID_RE = re.compile(r"(?:v=|/shorts/|/live/|youtu\.be/|/embed/)([A-Za-z0-9_-]{11})")


def _trim_url(url: str) -> str:
    """Drop trailing punctuation: people copy links together with a comma or a closing bracket."""
    url = url.strip().rstrip(".,;:!?")
    while url.endswith(")") and url.count("(") < url.count(")"):
        url = url[:-1]
    while url.endswith("]") and url.count("[") < url.count("]"):
        url = url[:-1]
    return url


def _natural_key(path: Path) -> list:
    """Sort "episode 2" before "episode 10"."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part)
            for part in re.split(r"(\d+)", str(path).lower()) if part]


def media_files(folder: Path, limit: int = FOLDER_LIMIT) -> list[Path]:
    """Videos and music in a folder and its direct subfolders (a season, an album), in order."""
    def scan(place: Path) -> tuple[list[Path], list[Path]]:
        files, folders = [], []
        try:
            for entry in place.iterdir():
                if entry.name.startswith("."):
                    continue
                if entry.is_dir():
                    folders.append(entry)
                elif entry.suffix.lower() in VIDEO_SUFFIXES | AUDIO_SUFFIXES:
                    files.append(entry)
        except OSError:
            pass
        return sorted(files, key=_natural_key), sorted(folders, key=_natural_key)

    found, folders = scan(folder)
    for sub in folders[:100]:
        if len(found) >= limit:
            break
        found += scan(sub)[0]
    return found[:limit]


def extract_urls(text) -> list[str]:
    """Pull links, existing files and folders of media out of pasted text, however messy."""
    found: list[str] = []
    for line in str(text or "").splitlines():
        line = line.strip().strip("'\"")
        if not line:
            continue
        if not line.lower().startswith(("http://", "https://")):
            try:
                # Absolute, because the queue outlives the folder the program was started from.
                path = Path(os.path.abspath(Path(line).expanduser()))
                if path.is_dir():
                    found += [str(p) for p in media_files(path)]
                    continue
                if path.exists():
                    found.append(str(path))
                    continue
            except (OSError, ValueError, RuntimeError):
                pass
        found += [_trim_url(u) for u in _URL_RE.findall(line)]
    seen, result = set(), []
    for url in found:
        if url and url not in seen:
            seen.add(url)
            result.append(url)
    return result


def video_id(url: str) -> str | None:
    match = _ID_RE.search(url or "")
    return match.group(1) if match else None


_CHANNEL_RE = re.compile(
    r"(https?://(?:www\.|m\.)?youtube\.com/(?:@[^/?#]+|(?:channel|c|user)/[^/?#]+))(?:/featured)?/?(?:[?#].*)?$",
    re.IGNORECASE)


def playlist_target(url: str) -> str:
    """A bare channel address lists tabs, not videos, so ask for its videos tab."""
    match = _CHANNEL_RE.match(url or "")
    return match.group(1) + "/videos" if match else url


def is_playlist_url(url: str) -> bool:
    """Does this look like a playlist or a channel tab worth expanding into a queue?"""
    low = (url or "").lower()
    if not low.startswith(("http://", "https://")):
        return False
    if re.search(r"[?&]list=", low) or "/playlist" in low:
        return True
    if _CHANNEL_RE.match(low):
        return True
    return bool(re.search(r"/(channel|user|c)/[^/]+/(videos|streams|shorts)", low)
                or re.search(r"/@[^/]+/(videos|streams|shorts)", low))


# ───────────────────────────── subprocess ─────────────────────────────

async def run_capture(cmd: list[str], timeout: float) -> tuple[int, bytes, str]:
    """Run a command, capture stdout/stderr, never leave a stray process behind."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.DEVNULL, limit=1 << 26)
    except FileNotFoundError:
        raise RuntimeError(f"{cmd[0]} is not installed or not in PATH") from None
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError(f"{Path(cmd[0]).name}: timed out after {timeout:g}s") from None
    except asyncio.CancelledError:
        proc.kill()
        raise
    return proc.returncode, out, err.decode("utf-8", "replace")


def short_version(text: str) -> str:
    """``ffmpeg version 6.1.1-3ubuntu5 Copyright …`` → ``6.1.1-3ubuntu5``."""
    match = re.search(r"version\s+(\S+)", text or "")
    return match.group(1) if match else (text or "?").strip()[:40]


async def tool_version(command: str, args=("--version",)) -> str:
    try:
        rc, out, err = await run_capture([command, *args], 15)
        lines = (out.decode("utf-8", "replace") or err).strip().splitlines()
        return lines[0][:80] if lines else "?"
    except Exception as exc:  # noqa: BLE001 - reported as text, never fatal
        return f"not runnable ({exc})"


# ───────────────────────────── clipboard ─────────────────────────────

async def read_clipboard() -> tuple[str, bool]:
    """Read the system clipboard (and the X PRIMARY selection).

    Returns ``(text, any_tool_found)`` so the caller can tell "clipboard is empty" from
    "xclip/xsel/wl-paste is not installed".
    """
    commands: list[list[str]] = []
    if os.environ.get("WAYLAND_DISPLAY"):
        commands += [["wl-paste", "--no-newline"], ["wl-paste", "--primary", "--no-newline"]]
    commands += [["xclip", "-selection", "clipboard", "-o"], ["xsel", "-b", "-o"],
                 ["xclip", "-selection", "primary", "-o"], ["xsel", "-p", "-o"]]
    have_tool, first = False, ""
    for cmd in commands:
        if not shutil.which(cmd[0]):
            continue
        have_tool = True
        try:
            rc, out, _ = await run_capture(cmd, 3)
        except Exception:  # noqa: BLE001
            continue
        text = out.decode("utf-8", "replace") if rc == 0 else ""
        if extract_urls(text):
            return text, True
        first = first or text
    return first, have_tool


async def write_clipboard(text: str) -> bool:
    commands: list[list[str]] = []
    if os.environ.get("WAYLAND_DISPLAY"):
        commands += [["wl-copy"], ["wl-copy", "--primary"]]
    commands += [["xclip", "-selection", "clipboard", "-i"], ["xsel", "-b", "-i"],
                 ["xclip", "-selection", "primary", "-i"], ["xsel", "-p", "-i"]]
    ok, data = False, text.encode("utf-8")
    for cmd in commands:
        if not shutil.which(cmd[0]):
            continue
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL)
            await asyncio.wait_for(proc.communicate(data), 3)
            if proc.returncode == 0:
                ok = True
        except Exception:  # noqa: BLE001
            continue
    return ok
