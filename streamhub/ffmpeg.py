"""Building and controlling the ffmpeg process."""
from __future__ import annotations

import asyncio
import os
import re
import signal
import subprocess

from .config import CANVAS, parse_quality
from .resolve import Resolved, header_lines

_pace_cache: dict[str, list[str]] = {}


def _detect_pace_sync(ffmpeg: str) -> list[str]:
    try:
        out = subprocess.run([ffmpeg, "-hide_banner", "-h", "full"],
                             capture_output=True, text=True, timeout=30).stdout
        if "readrate_initial_burst" in out:
            # A small initial burst gives players a fast start without desynchronising the sockets.
            return ["-readrate", "1", "-readrate_initial_burst", "2"]
    except Exception:  # noqa: BLE001
        pass
    return ["-re"]


async def detect_pace(ffmpeg: str) -> list[str]:
    """Real-time pacing flags for non-live inputs.

    ``ffmpeg -h full`` prints megabytes of text, so this runs in a thread and is cached: doing it
    inline used to freeze the interface for up to 30 seconds on startup.
    """
    if ffmpeg not in _pace_cache:
        _pace_cache[ffmpeg] = await asyncio.to_thread(_detect_pace_sync, ffmpeg)
    return _pace_cache[ffmpeg]


def can_copy(res: Resolved, quality, mode: str, subtitles: str | None = None) -> bool:
    """Can the video be passed through untouched?"""
    if subtitles:  # text is drawn into the picture
        return False
    if mode in ("transcode", "fixed", "audio") or res.audio_only:
        return False
    height, fps = parse_quality(quality)
    if not res.vcodec.startswith(("avc1", "h264")):
        return False
    if res.pix_fmt not in (None, "yuv420p"):
        return False
    if res.height is None:
        # Unknown height is tolerable at 720p, but not below: otherwise a 1080p source would be
        # forwarded untouched to a machine that asked for 240p and cannot decode it.
        return height >= 720
    if res.height > height:
        return False
    return res.fps is None or res.fps <= fps + 0.5


def _tee_escape(path: str) -> str:
    return re.sub(r"([\\':|])", r"\\\1", str(path))


def _filter_escape(path: str) -> str:
    """Quote a path for use inside a filter graph: once for the option, once for the graph."""
    option = re.sub(r"([\\':])", r"\\\1", str(path))
    return re.sub(r"([\\'\[\],;])", r"\\\1", option)


def build_command(cfg, pace: list[str], res: Resolved, quality, copy: bool, position: float,
                  ts_offset: float, mode: str = "auto", record_path: str | None = None,
                  subtitles: str | None = None) -> list[str]:
    """Assemble the full ffmpeg command line for one queue item."""
    cmd = [cfg["ffmpeg"], "-hide_banner", "-nostdin", "-nostats", "-loglevel", "warning",
           "-progress", "pipe:2"]
    height, max_fps = parse_quality(quality)
    audio_only = mode == "audio" or res.audio_only

    def source(url: str) -> list[str]:
        opts = ["-thread_queue_size", "1024"]
        if not res.local and url.lower().startswith("http"):  # rtmp and friends reject these
            if res.user_agent:
                opts += ["-user_agent", res.user_agent]
            if res.headers:
                opts += ["-headers", header_lines(res.headers)]
            if ".m3u8" in url or ".mpd" in url or "manifest.googlevideo.com" in url:
                # Disable socket reuse across CDN hosts in HLS/DASH, otherwise the log fills
                # with "keepalive request failed".
                opts += ["-http_persistent", "0"]
            else:
                opts += ["-reconnect", "1", "-reconnect_streamed", "1",
                         "-reconnect_on_network_error", "1", "-reconnect_delay_max", "5"]
            opts += ["-rw_timeout", "20000000"]
        opts += ["-fflags", "+genpts"]
        if position > 0 and not res.live:
            opts += ["-ss", f"{position:.2f}"]
        if not res.live:
            opts += pace
        return opts + ["-i", url]

    if audio_only:
        cmd += source(res.audio_url or res.video_url)
        cmd += ["-map", "0:a:0?", "-vn"]
    elif res.audio_url:
        cmd += source(res.video_url)
        cmd += source(res.audio_url)
        cmd += ["-map", "0:v:0", "-map", "1:a:0"]
    else:
        cmd += source(res.video_url)
        cmd += ["-map", "0:v:0", "-map", "0:a:0?"]
    cmd += ["-sn", "-dn"]  # subtitles and data streams only get in the way of a weak player

    if not audio_only:
        if copy:
            cmd += ["-c:v", "copy"]
        else:
            if mode == "fixed":
                width, canvas_height = CANVAS.get(height, (1280, 720))
                video_filter = (
                    f"scale={width}:{canvas_height}:force_original_aspect_ratio=decrease:flags=bilinear,"
                    f"pad={width}:{canvas_height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1")
            else:
                video_filter = f"scale=-2:'min({height},ih)':flags=bilinear"
            if res.fps and res.fps > max_fps + 0.5:
                video_filter += f",fps={max_fps}"
            if subtitles:
                # -ss restarts the timestamps at zero, so shift them back while drawing the text.
                video_filter += (f",setpts=PTS+{max(0.0, position):.3f}/TB"
                                 f",subtitles=filename={_filter_escape(subtitles)}"
                                 f":force_style='Fontsize={int(cfg.get('subtitle_size') or 22)},"
                                 f"Outline=2,Shadow=0'"
                                 f",setpts=PTS-{max(0.0, position):.3f}/TB")
            level = "4.0" if height > 720 else ("3.2" if max_fps > 30 else "3.1")
            cmd += ["-vf", video_filter, "-c:v", "libx264", "-preset", str(cfg["x264_preset"]),
                    "-tune", "fastdecode", "-profile:v", "main", "-level", level,
                    "-pix_fmt", "yuv420p", "-crf", str(cfg["x264_crf"]),
                    "-maxrate", f"{cfg['x264_maxrate_k']}k",
                    "-bufsize", f"{cfg['x264_maxrate_k'] * 2}k", "-g", "50", "-sc_threshold", "0"]
    cmd += ["-af", "aresample=async=1", "-c:a", "aac", "-b:a", f"{cfg['audio_bitrate_k']}k",
            "-ac", "2", "-ar", "48000"]
    cmd += ["-max_muxing_queue_size", "1024", "-flush_packets", "1"]
    if ts_offset > 0:
        cmd += ["-output_ts_offset", f"{ts_offset:.3f}"]

    if record_path:
        # One encode, two destinations. onfail=ignore means a full disk kills the recording,
        # not the stream people are watching.
        container, live_options = "mpegts", ""
        if str(record_path).endswith(".mkv"):
            container = "matroska"
            if not audio_only and not copy:
                # Matroska wants the H.264 headers up front, MPEG-TS wants them in the stream.
                cmd += ["-flags:v", "+global_header"]
                live_options = ":bsfs/v=dump_extra=freq=keyframe"
        cmd += ["-f", "tee",
                f"[f=mpegts:mpegts_flags=+resend_headers{live_options}]pipe\\:1|"
                f"[f={container}:onfail=ignore]{_tee_escape(record_path)}"]
    else:
        cmd += ["-f", "mpegts", "-mpegts_flags", "+resend_headers", "pipe:1"]
    return cmd


def _signal_group(proc, sig) -> bool:
    """ffmpeg runs in its own session, so signal the whole group: stray children keep the pipe open."""
    try:
        os.killpg(os.getpgid(proc.pid), sig)
        return True
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.send_signal(sig)
            return True
        except (ProcessLookupError, OSError):
            return False


async def kill_process(proc) -> None:
    """Stop ffmpeg.

    The return code is polled rather than awaited: ``proc.wait()`` can block forever when our
    reader is paused (back-pressure while a player is paused) and asyncio never sees the pipe close.
    """
    if proc is None or proc.returncode is not None:
        return
    if not _signal_group(proc, signal.SIGTERM):
        return
    for _ in range(30):
        if proc.returncode is not None:
            return
        await asyncio.sleep(0.1)
    if not _signal_group(proc, signal.SIGKILL):
        return
    for _ in range(30):
        if proc.returncode is not None:
            return
        await asyncio.sleep(0.1)
