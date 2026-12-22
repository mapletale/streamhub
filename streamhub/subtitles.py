"""Subtitles drawn into the picture.

A fifteen-year-old player will not show a separate subtitle track over HTTP, so the text is
burned into the video. Whatever the source is — YouTube captions (including the automatic
translation), an .srt next to a movie, a track inside an .mkv — it ends up as one UTF-8 file in
the cache directory, and ffmpeg only ever sees that file.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from pathlib import Path

from .config import subtitle_codes
from .i18n import language
from .resolve import base_command, gate
from .util import SUBS_DIR, run_capture

SIDECARS = (".srt", ".ass", ".ssa", ".vtt")
TEXT_CODECS = ("subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text")
# Containers tag languages with three letters, people type two.
THREE_LETTERS = {"ru": ("rus",), "en": ("eng",), "uk": ("ukr",), "de": ("ger", "deu"),
                 "fr": ("fre", "fra"), "es": ("spa",), "it": ("ita",), "pl": ("pol",),
                 "pt": ("por",), "ja": ("jpn",), "zh": ("chi", "zho"), "ko": ("kor",),
                 "tr": ("tur",), "be": ("bel",), "kk": ("kaz",)}
RETRY_AFTER = 600       # do not ask for missing captions again for ten minutes
KEEP_SECONDS = 14 * 86400

_missing: dict[tuple[str, str], float] = {}


def choices(cfg) -> list[str]:
    """What the subtitle key cycles through: the configured languages or the interface one + English."""
    return subtitle_codes(cfg.get("subtitle_languages")) or list(dict.fromkeys([language(), "en"]))


def _matches(tag: str, code: str) -> bool:
    tag, code = (tag or "").lower(), code.lower().split("-")[0]
    return tag.split("-")[0] == code or tag in THREE_LETTERS.get(code, ())


def _cache_file(url: str, code: str, suffix: str) -> Path:
    digest = hashlib.sha1(f"{url}\n{code}".encode("utf-8", "replace")).hexdigest()[:20]
    return SUBS_DIR / (digest + suffix)


def _prune() -> None:
    try:
        for path in SUBS_DIR.iterdir():
            if time.time() - path.stat().st_mtime > KEEP_SECONDS:
                path.unlink()
    except OSError:
        pass


def find_sidecar(movie: Path, code: str) -> Path | None:
    """``movie.ru.srt`` first, then ``movie.srt``."""
    plain = None
    try:
        nearby = sorted(movie.parent.iterdir())
    except OSError:
        return None
    for path in nearby:
        if path.suffix.lower() not in SIDECARS or not path.name.startswith(movie.stem):
            continue
        middle = path.name[len(movie.stem):-len(path.suffix)]
        if not middle:
            plain = plain or path
        elif middle[0] in "._- " and _matches(middle[1:], code):
            return path
    return plain


def decode_text(data: bytes) -> str:
    """Old Russian .srt files are usually windows-1251, which libass would show as garbage."""
    for encoding in ("utf-8-sig", "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8",
                     "cp1251"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


async def _local(movie: Path, code: str, cfg) -> Path | None:
    sidecar = await asyncio.to_thread(find_sidecar, movie, code)
    if sidecar:
        target = _cache_file(str(movie), code, sidecar.suffix.lower())
        data = await asyncio.to_thread(sidecar.read_bytes)
        target.write_text(decode_text(data), encoding="utf-8")
        return target

    rc, out, _ = await run_capture([cfg["ffprobe"], "-v", "error", "-print_format", "json",
                                    "-show_streams", "-select_streams", "s", str(movie)], 30)
    tracks = json.loads(out).get("streams", []) if rc == 0 else []
    chosen = None
    for index, track in enumerate(tracks):
        if track.get("codec_name") not in TEXT_CODECS:
            continue  # DVD and Blu-ray subtitles are pictures
        tag = (track.get("tags") or {}).get("language", "")
        if _matches(tag, code):
            chosen = index
            break
        if chosen is None and tag in ("", "und"):
            chosen = index
    if chosen is None:
        return None
    target = _cache_file(f"{movie}\n{movie.stat().st_mtime}", code, ".ass")
    if not target.exists():
        partial = target.with_name("partial-" + target.name)
        rc, _, _ = await run_capture([cfg["ffmpeg"], "-v", "error", "-nostdin", "-y", "-i", str(movie),
                                      "-map", f"0:s:{chosen}", str(partial)], 300)
        if rc:
            partial.unlink(missing_ok=True)
            return None
        partial.replace(target)
    return target


async def _remote(url: str, code: str, cfg, log) -> Path | None:
    for suffix in SIDECARS:
        cached = _cache_file(url, code, suffix)
        if cached.exists():
            return cached
    stem = _cache_file(url, code, "")
    await gate(cfg, log=log)
    rc, _, err = await run_capture(
        base_command(cfg) + ["--skip-download", "-I", "1", "--write-subs", "--write-auto-subs",
                             "--sub-langs", code, "--sub-format", "srt/ass/vtt/best",
                             "-o", f"{stem}.%(ext)s", url], 120)
    for path in SUBS_DIR.glob(stem.name + ".*"):
        if path.suffix.lower() in SIDECARS and path.stat().st_size:
            target = _cache_file(url, code, path.suffix.lower())
            path.replace(target)
            return target
    if rc and log:
        log("subtitles: yt-dlp: " + (err.strip().splitlines() or ["failed"])[-1][:160], "warn")
    return None


async def prepare(url: str, code: str, cfg, log=None) -> str | None:
    """Return a subtitle file for ``url`` or None. Never raises: a film without subtitles still plays."""
    if not code:
        return None
    key = (url, code)
    if time.monotonic() - _missing.get(key, float("-inf")) < RETRY_AFTER:
        return None
    try:
        SUBS_DIR.mkdir(parents=True, exist_ok=True)
        _prune()
        if url.lower().startswith(("http://", "https://")):
            path = await _remote(url, code, cfg, log)
            if path is None:
                _missing[key] = time.monotonic()
        else:
            path = await _local(Path(url), code, cfg)
    except (OSError, RuntimeError, ValueError) as error:
        if log:
            log(f"subtitles: {error}", "warn")
        return None
    if path is None:
        if log:
            log(f"no '{code}' subtitles for this one, playing without", "warn")
        return None
    return str(path)
