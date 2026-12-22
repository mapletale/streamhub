"""The yt-dlp layer: turn a page URL into direct media URLs, and survive YouTube's bot check.

Everything that talks to yt-dlp lives here, including the rate limiting. Asking YouTube for
links too often is the main reason it starts answering with "Sign in to confirm you're not a
bot", so this module is deliberately stingy: one gate for all callers, a cooldown after a
refusal, and a ladder of documented workarounds whose winner is remembered.
"""
from __future__ import annotations

import asyncio
import json
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import RESOLVE_TTL, normalise_quality, parse_quality
from .util import VENV_DIR, fmt_bytes, playlist_target, run_capture, video_id


class BotCheckError(RuntimeError):
    """YouTube answered "confirm you're not a bot". Needs different treatment than a normal error."""


class PermanentError(RuntimeError):
    """Asking again will not help (private, removed, age-restricted): skip the item, do not retry."""


@dataclass
class Resolved:
    """Everything ffmpeg needs to play one item."""
    title: str
    duration: float | None
    live: bool
    video_url: str
    audio_url: str | None
    vcodec: str
    height: int | None
    fps: float | None
    acodec: str | None = None
    user_agent: str | None = None
    headers: dict[str, str] = field(default_factory=dict)  # Referer and friends, some sites need them
    pix_fmt: str | None = None
    local: bool = False
    audio_only: bool = False
    debug: str = ""
    at: float = field(default_factory=time.time)

    @property
    def fresh(self) -> bool:
        return self.local or time.time() - self.at < RESOLVE_TTL


# Headers yt-dlp says the media server wants; without Referer several sites answer 403.
_FORWARDED = ("referer", "origin", "cookie", "authorization")
FALLBACK_SELECTOR = "bv*+ba/b"
# The oldest video on YouTube; handy as a connectivity canary.
TEST_URL = "https://www.youtube.com/watch?v=jNQXAC9IVRw"

# Arguments that already beat the bot check in this session — reused first from now on.
_sticky: list[str] = []
_gate: dict = {"lock": None, "last": 0.0, "cooldown": 0.0}
_cache: dict[tuple[str, str], Resolved] = {}
_locks: dict[tuple[str, str], asyncio.Lock] = {}
_CACHE_MAX = 200


def sticky_args() -> list[str]:
    return list(_sticky)


def reset_state() -> None:
    """Forget cached URLs, the learned workaround and any cooldown (used after an update)."""
    _cache.clear()
    _sticky.clear()
    _gate["cooldown"] = 0.0


def forget(url: str) -> None:
    """Drop cached direct URLs for one page URL (all qualities and modes)."""
    for key in [k for k in _cache if k[0] == url]:
        _cache.pop(key, None)


def _prune() -> None:
    if len(_cache) > _CACHE_MAX:
        for key in sorted(_cache, key=lambda k: _cache[k].at)[:len(_cache) - _CACHE_MAX]:
            _cache.pop(key, None)
    if len(_locks) > _CACHE_MAX * 2:
        for key in [k for k, lock in list(_locks.items()) if not lock.locked()]:
            _locks.pop(key, None)


def format_selector(quality, audio_only: bool = False) -> str:
    """Prefer plain HTTPS progressive/adaptive H.264 — that is what weak players decode best."""
    if audio_only:
        return "bestaudio[protocol=https]/bestaudio/best[protocol=https]/best"
    height, fps = parse_quality(quality)
    return (
        f"bestvideo[height<={height}][fps<={fps}][vcodec^=avc1][protocol=https]+bestaudio[protocol=https]/"
        f"bestvideo[height<={height}][fps<=?{fps}][vcodec^=avc1][protocol=https]+bestaudio[protocol=https]/"
        f"best[height<={height}][fps<=?{fps}][vcodec^=avc1]/"
        f"bestvideo[height<={height}][fps<={fps}][vcodec^=avc1]+bestaudio/"
        f"bestvideo[height<=?{height}][fps<=?{fps}][vcodec^=avc1]+bestaudio/"
        f"best[height<=?{height}][fps<=?{fps}][vcodec^=avc1]/"
        f"bestvideo[height<=?{height}][fps<=?{fps}]+bestaudio/"
        f"best[height<=?{height}]/best"
    )


def cookie_args(cfg) -> list[str]:
    browser = (cfg.get("cookies_from_browser") or "").strip()
    if browser:
        return ["--cookies-from-browser", browser]
    path = (cfg.get("cookies_file") or "").strip()
    if path and Path(path).expanduser().exists():
        return ["--cookies", str(Path(path).expanduser())]
    return []


def runtime_args(args: list[str]) -> list[str]:
    """Drop ``--js-runtimes X`` when X is not installed and help yt-dlp find one that is.

    yt-dlp looks for deno by itself, so without node the default configuration still works there.
    """
    out, index = [], 0
    while index < len(args):
        if args[index] == "--js-runtimes" and index + 1 < len(args):
            name, _, path = args[index + 1].partition(":")
            if path or shutil.which(name):
                out += args[index:index + 2]
            index += 2
            continue
        out.append(args[index])
        index += 1
    return out


def base_command(cfg, selector: str | None = None, extra: list[str] | None = None) -> list[str]:
    cmd = [cfg["ytdlp"], "--no-playlist", "--no-warnings", "--no-progress"]
    if selector:
        cmd += ["-f", selector]
    if cfg.get("force_ipv4", True):
        cmd += ["-4"]
    cmd += cookie_args(cfg)
    cmd += list(_sticky if extra is None else extra)
    own = VENV_DIR / "bin" / "deno"  # installed together with our own copy of yt-dlp
    if own.exists():
        cmd += ["--js-runtimes", f"deno:{own}"]
    cmd += runtime_args(list(cfg.get("ytdlp_args") or []))
    return cmd


def is_bot_check(text: str) -> bool:
    low = (text or "").lower()
    if "confirm your age" in low:  # same opening words, but no workaround will ever help
        return False
    return (("confirm you" in low and "bot" in low) or "sign in to confirm" in low
            or "http error 429" in low or "too many requests" in low)


def explain_error(stderr: str, returncode: int) -> str:
    """Turn yt-dlp's last line into something a human can act on."""
    low = (stderr or "").lower()
    last = stderr.strip().splitlines()[-1] if stderr.strip() else f"exit code {returncode}"
    if is_bot_check(stderr):
        return "YouTube wants you to confirm you are not a bot (the built-in workarounds did not help)"
    if "confirm your age" in low or "age-restricted" in low:
        return "age-restricted video: cookies are required (see Components → cookies)"
    if "requested format is not available" in low:
        return "no suitable format (missing JS runtime? try another quality)"
    if "unable to download webpage" in low or "failed to resolve" in low:
        return "the site is unreachable (network/DNS): " + last[:120]
    if "private video" in low:
        return "private video"
    if "video unavailable" in low:
        return "video unavailable"
    return last[:200]


_PERMANENT = ("private video", "confirm your age", "age-restricted", "has been removed",
              "video has been deleted", "account associated with this video has been terminated",
              "members-only", "join this channel to get access", "not available in your country",
              "not made this video available in your country", "unsupported url")


def is_permanent(text: str) -> bool:
    low = (text or "").lower()
    if "try again later" in low:
        return False
    return any(phrase in low for phrase in _PERMANENT) or "video unavailable" in low


async def gate(cfg, respect_cooldown: bool = True, log=None) -> None:
    """Throttle calls to yt-dlp; after a bot check, wait out the cooldown as well."""
    if _gate["lock"] is None:
        _gate["lock"] = asyncio.Lock()
    announced = False
    while True:
        # Sleep outside the lock: whoever sits out the cooldown must not block the workarounds
        # that could end it.
        async with _gate["lock"]:
            now = time.monotonic()
            wait = max(float(cfg.get("ytdlp_min_interval") or 0) - (now - _gate["last"]), 0.0)
            if respect_cooldown:
                wait = max(wait, _gate["cooldown"] - now)
            if wait <= 0:
                _gate["last"] = now
                return
        if wait > 5 and log and not announced:
            announced = True
            log(f"waiting {int(wait)}s after YouTube refused, to avoid another block")
        await asyncio.sleep(min(wait, 1.0) if respect_cooldown else wait)


def frame_rate(video: dict | None) -> float | None:
    try:
        num, den = str((video or {}).get("avg_frame_rate", "0/1")).split("/")
        return float(num) / float(den) if float(den) else None
    except ValueError:
        return None


async def identify(result: Resolved, cfg) -> None:
    """Ask ffprobe what is behind a direct link: yt-dlp does not look inside such files.

    Without this a plain .mp4 was re-encoded for nothing and reported as silent.
    """
    cmd = [cfg["ffprobe"], "-v", "error", "-print_format", "json", "-show_streams", "-show_format"]
    if result.user_agent:
        cmd += ["-user_agent", result.user_agent]
    if result.headers:
        cmd += ["-headers", header_lines(result.headers)]
    try:
        rc, out, _ = await run_capture([*cmd, result.video_url], 20)
        info = json.loads(out) if rc == 0 else {}
    except (RuntimeError, ValueError):
        return
    streams = info.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not video and not audio:
        return
    result.acodec = audio.get("codec_name") if audio else "none"
    if video:
        result.vcodec, result.height = video.get("codec_name") or "?", video.get("height")
        result.fps, result.pix_fmt = frame_rate(video), video.get("pix_fmt")
    else:
        result.vcodec, result.audio_only = "none", True
    try:
        result.duration = result.duration or float(info["format"]["duration"])
    except (KeyError, TypeError, ValueError):
        pass


def header_lines(headers: dict[str, str]) -> str:
    """Headers in the form ffmpeg wants; line breaks inside a value would smuggle in another one."""
    return "".join(f"{k}: " + re.sub(r"[\r\n]", "", v) + "\r\n" for k, v in headers.items())


async def resolve_local(path: Path, cfg) -> Resolved:
    """Probe a local file with ffprobe."""
    rc, out, err = await run_capture([cfg["ffprobe"], "-v", "error", "-print_format", "json",
                                      "-show_format", "-show_streams", str(path)], 30)
    if rc:
        raise RuntimeError("ffprobe: " + err.strip()[-200:])
    info = json.loads(out)
    video = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)  # cover art
    audio = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not video and not audio:
        raise RuntimeError("the file has neither video nor audio")
    fps = frame_rate(video)
    duration = info.get("format", {}).get("duration")
    try:
        size = fmt_bytes(path.stat().st_size)
    except OSError:
        size = "?"
    return Resolved(
        title=path.name, duration=float(duration) if duration else None, live=False,
        video_url=str(path), audio_url=None, vcodec=(video or {}).get("codec_name", "none"),
        height=(video or {}).get("height"), fps=fps, pix_fmt=(video or {}).get("pix_fmt"),
        acodec=audio.get("codec_name") if audio else None, local=True, audio_only=not video,
        debug=f"local file, {size}")


async def resolve(url: str, quality, cfg, audio_only: bool = False, log=None) -> Resolved:
    """Return direct media URLs for ``url``. Cached, rate limited and bot-check aware."""
    path = None
    if not str(url).lower().startswith(("http://", "https://")):
        path = Path(url).expanduser()
        if path.exists():
            return await resolve_local(path, cfg)
        raise PermanentError(f"file not found: {url}")

    quality = normalise_quality(quality)
    key = (url, "audio" if audio_only else quality)
    lock = _locks.setdefault(key, asyncio.Lock())
    async with lock:  # keeps prefetch and playback from resolving the same item twice
        cached = _cache.get(key)
        if cached and cached.fresh:
            return cached

        selector = format_selector(quality, audio_only)

        async def call(sel, extra=None, cooldown=True):
            await gate(cfg, respect_cooldown=cooldown, log=log)
            return await run_capture(base_command(cfg, sel, extra) + ["--skip-download", "-I", "1", "-J", url],
                                     120)

        rc, out, err = await call(selector)

        if rc != 0 and "requested format is not available" in err.lower() and not is_bot_check(err):
            if log:
                log("strict format list did not match, trying the generic one (-f bv*+ba/b)", "warn")
            selector = "bestaudio/best" if audio_only else FALLBACK_SELECTOR
            rc, out, err = await call(selector)

        if rc != 0 and is_bot_check(err):
            # Hold back every *later* request, but try the workarounds right away.
            _gate["cooldown"] = time.monotonic() + float(cfg.get("botcheck_cooldown") or 0)
            if _sticky:
                if log:
                    log("workaround '" + " ".join(_sticky) + "' stopped working, picking another", "warn")
                _sticky.clear()
            for extra in (cfg.get("ytdlp_retry_args") or []):
                if log:
                    log("bot check — trying: yt-dlp " + " ".join(extra), "warn")
                rc2, out2, err2 = await call(selector, extra, cooldown=False)
                if rc2 == 0:
                    rc, out, err = rc2, out2, err2
                    _sticky[:] = list(extra)
                    _gate["cooldown"] = 0.0
                    if log:
                        log("that worked, keeping it for this session: yt-dlp " + " ".join(extra))
                    break
                if not is_bot_check(err2):
                    rc, out, err = rc2, out2, err2
                    break

        if rc != 0:
            message = "yt-dlp: " + explain_error(err, rc)
            if is_bot_check(err):
                raise BotCheckError(message)
            raise PermanentError(message) if is_permanent(err) else RuntimeError(message)

        try:
            info = json.loads(out)
        except ValueError:
            raise RuntimeError("yt-dlp returned something that is not JSON (update it: key u)") from None
        for _ in range(3):  # a channel is a playlist of playlists
            if info.get("entries"):
                info = next((e for e in info["entries"] if e), info)

        formats = info.get("requested_formats") or []
        if formats:
            video = next((f for f in formats if f.get("vcodec") not in (None, "none")), formats[0])
            audio = next((f for f in formats
                          if f is not video and f.get("acodec") not in (None, "none")), None)
            if audio_only:
                video = next((f for f in formats if f.get("acodec") not in (None, "none")), formats[0])
                audio = None
        else:
            video, audio = info, None

        video_url = video.get("url") or video.get("manifest_url")
        audio_url = (audio.get("url") or audio.get("manifest_url")) if audio else None

        # Fall back to -g when the JSON carried no direct link (rare, but it happens on live DASH).
        if not video_url or (formats and len(formats) > 1 and not audio_url and not audio_only):
            await gate(cfg, respect_cooldown=False, log=log)
            rc_g, out_g, _ = await run_capture(base_command(cfg, selector) + ["-g", url], 120)
            if rc_g == 0:
                links = [line.strip() for line in out_g.decode("utf-8", "replace").splitlines()
                         if line.strip().startswith("http")]
                if links:
                    video_url = video_url or links[0]
                    if len(links) > 1 and not audio_url and not audio_only:
                        audio_url = links[1]
        if not video_url:
            raise RuntimeError("yt-dlp did not return a direct media URL")

        vcodec = video.get("vcodec") or "?"
        acodec = (audio.get("acodec") if audio else video.get("acodec")) or None
        if audio_only:
            acodec, vcodec = acodec or video.get("acodec") or "?", "none"
        headers = video.get("http_headers") or info.get("http_headers") or {}
        debug = "formats: " + (
            ", ".join(f"{f.get('format_id')}[{f.get('vcodec')}/{f.get('acodec')}]" for f in formats)
            if formats else f"{video.get('format_id')}[{video.get('vcodec')}/{video.get('acodec')}]")

        result = Resolved(
            title=info.get("title") or url,
            duration=info.get("duration"),
            live=bool(info.get("is_live")),
            video_url=video_url, audio_url=audio_url, vcodec=vcodec,
            height=None if audio_only else video.get("height"),
            fps=None if audio_only else video.get("fps"),
            user_agent=headers.get("User-Agent"),
            headers={k: str(v) for k, v in headers.items() if k.lower() in _FORWARDED},
            pix_fmt=None if audio_only else video.get("pix_fmt"),
            acodec=acodec, audio_only=audio_only, debug=debug,
        )
        if not formats and not audio_only and video.get("vcodec") is None and not result.live:
            await identify(result, cfg)
        _cache[key] = result
        _prune()
        return result


_GONE = ("[Private video]", "[Deleted video]", "[Unavailable video]")


async def probe_playlist(url: str, cfg, limit: int) -> list[tuple[str, str]]:
    """Expand a playlist or channel tab into ``(url, title)`` pairs without resolving formats."""
    cmd = [cfg["ytdlp"], "--flat-playlist", "--no-warnings", "--no-progress", "--ignore-errors",
           "--playlist-end", str(int(limit)), "-J", playlist_target(url)]
    if cfg.get("force_ipv4", True):
        cmd += ["-4"]
    cmd += cookie_args(cfg)
    await gate(cfg)
    rc, out, err = await run_capture(cmd, 120)
    if rc != 0 and not out.strip():
        if is_bot_check(err):
            raise BotCheckError("yt-dlp: " + explain_error(err, rc))
        raise RuntimeError("yt-dlp: " + explain_error(err, rc))
    try:
        info = json.loads(out)
    except ValueError:
        return []
    entries = info.get("entries") or []
    result: list[tuple[str, str]] = []
    for entry in entries[:int(limit)]:
        if not isinstance(entry, dict) or entry.get("title") in _GONE:
            continue
        link = entry.get("url") or entry.get("webpage_url")
        if (not link or not str(link).startswith("http")) and entry.get("id"):
            link = f"https://www.youtube.com/watch?v={entry['id']}"
        if link:
            result.append((str(link), str(entry.get("title") or link)))
    return result


async def probe_titles(urls: list[str], cfg) -> dict[str, str]:
    """Fetch titles for a batch of URLs in a single yt-dlp run (no format resolution: fast)."""
    urls = [u for u in urls if str(u).startswith("http")][:20]
    if not urls:
        return {}
    cmd = [cfg["ytdlp"], "--no-playlist", "--flat-playlist", "--no-warnings", "--no-progress",
           "--ignore-errors", "-O", "%(id)s\t%(title)s"]
    if cfg.get("force_ipv4", True):
        cmd += ["-4"]
    cmd += cookie_args(cfg)
    await gate(cfg)
    rc, out, _ = await run_capture(cmd + urls, 180)
    pairs = []
    for line in out.decode("utf-8", "replace").splitlines():
        if not line.strip():
            continue
        ident, _, title = line.partition("\t")
        pairs.append((ident.strip(), title.strip() or ident.strip()))
    titles: dict[str, str] = {}
    if len(pairs) == len(urls):          # everything resolved, order preserved
        for url, (_, title) in zip(urls, pairs, strict=True):
            if title:
                titles[url] = title
    else:                                 # some failed: match by video id instead
        by_id = {ident: title for ident, title in pairs if ident}
        for url in urls:
            ident = video_id(url)
            if ident and ident in by_id:
                titles[url] = by_id[ident]
    return titles


_VERSION_DATE = re.compile(r"(\d{4})\.(\d{2})\.(\d{2})")


def version_age_days(version: str) -> int | None:
    """yt-dlp versions are dates, so its age is exact."""
    from datetime import datetime
    match = _VERSION_DATE.match((version or "").strip())
    if not match:
        return None
    try:
        released = datetime(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        return None
    return max(0, (datetime.now() - released).days)
