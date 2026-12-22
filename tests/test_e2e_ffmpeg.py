"""End-to-end tests against a real ffmpeg: a local file in, MPEG-TS over HTTP out.

Run them with ``pytest -m ffmpeg``; they are skipped automatically when ffmpeg is missing.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import socket
import subprocess
from pathlib import Path

import pytest

from streamhub.hub import Hub

pytestmark = [
    pytest.mark.ffmpeg,
    pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
                       reason="ffmpeg/ffprobe not installed"),
]


def silent(*_args, **_kwargs) -> None:
    pass


def make_clip(path: Path, seconds: int, size: str = "640x360", rate: int = 25) -> Path:
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", f"testsrc=size={size}:rate={rate}:duration={seconds}",
         "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-shortest", str(path)], check=True)
    return path


@pytest.fixture(scope="session")
def long_clip(tmp_path_factory) -> Path:
    return make_clip(tmp_path_factory.mktemp("clips") / "long.mp4", 40)


@pytest.fixture(scope="session")
def short_clip(tmp_path_factory) -> Path:
    return make_clip(tmp_path_factory.mktemp("clips") / "short.mp4", 3, "320x240", 15)


@pytest.fixture
def journal() -> list[tuple[str, str]]:
    return []


@pytest.fixture
async def hub(cfg, journal):
    cfg.update(idle_timeout=5, resume_rewind=8, data_timeout=10, backlog_sec=2,
               pause_queue_kb=64, client_queue_mb=1, max_retries=1, socket_sndbuf_kb=64)
    instance = Hub(cfg, lambda message, level="info": journal.append((level, message)))
    await instance.setup()
    await instance.ensure_server()
    yield instance
    await instance.shutdown()


async def pull(port: int, path: str, seconds: float) -> tuple[str, int, int | None]:
    """Behave like a player: connect, read for a while, return (headers, bytes, first byte)."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(f"GET {path} HTTP/1.0\r\nHost: t\r\nUser-Agent: test-player\r\n\r\n".encode())
    await writer.drain()
    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
    received, first = 0, None
    loop = asyncio.get_event_loop()
    deadline = loop.time() + seconds
    while loop.time() < deadline:
        try:
            chunk = await asyncio.wait_for(reader.read(65536), max(0.2, deadline - loop.time()))
        except asyncio.TimeoutError:
            break
        if not chunk:
            break
        if first is None:
            first = chunk[0]
        received += len(chunk)
    writer.close()
    return head.decode("latin1"), received, first


async def test_local_file_streams_as_mpegts(hub, long_clip):
    stream = hub.new_stream([str(long_clip)], "480p", "auto", "e2e")
    await asyncio.sleep(0.5)
    assert 38 < stream.items[0].duration < 42      # ffprobe read the file
    assert stream.items[0].title == "long.mp4"
    await stream.start()
    await asyncio.sleep(0.3)
    assert stream.state in ("waiting", "resolving", "idle")

    head, received, first = await pull(hub.port, "/1", 2.0)
    assert "200 OK" in head and "video/mp2t" in head
    assert received > 20000
    assert first == 0x47                            # TS sync byte: packets are aligned
    assert stream.state == "streaming"
    assert stream.items[0].position > 0.5
    assert "copy" in stream.output_info             # 360p source into a 480p stream
    assert stream.bytes_out > 20000


async def test_pause_when_nobody_watches_keeps_the_position(hub, long_clip):
    """With no players, ffmpeg must be held — not left running until idle_timeout.

    The position is checked twice instead of comparing against a fixed number of seconds:
    how far ffmpeg gets before the pipe and the reader buffers fill up depends on the bitrate
    and the machine, but once it is held the position must stop moving altogether.
    """
    hub.cfg["idle_timeout"] = 30                    # long enough to watch the position settle
    stream = hub.new_stream([str(long_clip)], "480p", "auto", "e2e")
    await asyncio.sleep(0.4)
    await stream.start()
    await pull(hub.port, "/1", 2.0)
    await asyncio.sleep(0.5)
    assert not stream.clients

    await asyncio.sleep(4)                          # buffers fill, ffmpeg blocks on write
    first = stream.items[0].position
    await asyncio.sleep(4)
    second = stream.items[0].position
    assert second - first < 0.6, (
        f"ffmpeg kept running with nobody watching: {first:.1f}s → {second:.1f}s")
    assert stream.state == "streaming" and stream.proc is not None

    hub.cfg["idle_timeout"] = 1                     # now let the watchdog stop it
    for _ in range(20):
        await asyncio.sleep(0.5)
        if stream.state in ("idle", "waiting"):
            break
    assert stream.state in ("idle", "waiting")
    assert stream.proc is None
    assert 0 <= stream.items[0].position <= second  # resume_rewind moved it back, not forward

    _, received, _ = await pull(hub.port, "/1", 1.5)
    assert received > 10000                         # and it resumes


async def test_two_players_and_kick(hub, long_clip):
    stream = hub.new_stream([str(long_clip)], "480p", "auto", "e2e")
    await asyncio.sleep(0.4)
    await stream.start()
    first = asyncio.ensure_future(pull(hub.port, "/1", 2.5))
    await asyncio.sleep(0.8)
    second = asyncio.ensure_future(pull(hub.port, "/1", 1.5))
    await asyncio.sleep(0.8)
    assert len(stream.clients) == 2
    snapshot = stream.snapshot()
    assert len(snapshot["clients"]) == 2 and snapshot["state"] == "streaming"
    stream.kick_all()
    await asyncio.sleep(0.4)
    assert not stream.clients
    for task in (first, second):
        task.cancel()


async def test_paused_player_freezes_ffmpeg_without_losing_data(hub, long_clip):
    stream = hub.new_stream([str(long_clip)], "240p", "auto", "e2e")
    await asyncio.sleep(0.4)
    await stream.start()

    frozen = socket.socket()                        # a player that never reads a byte
    frozen.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    frozen.connect(("127.0.0.1", hub.port))
    frozen.sendall(f"GET {stream.path} HTTP/1.0\r\n\r\n".encode())
    try:
        loop = asyncio.get_event_loop()
        deadline = loop.time() + 40
        while not stream.stalled and loop.time() < deadline:
            await asyncio.sleep(0.5)
        assert stream.stalled and stream.view_state == "paused"

        await asyncio.sleep(4)                      # let the buffers drain into the socket
        frozen_at = stream.items[0].position
        await asyncio.sleep(4)
        assert stream.items[0].position - frozen_at < 0.5
        assert all(c.dropped == 0 for c in stream.clients.values())

        frozen.setblocking(False)                   # "un-pause"
        received, deadline = 0, loop.time() + 4
        while loop.time() < deadline:
            try:
                chunk = frozen.recv(65536)
            except BlockingIOError:
                await asyncio.sleep(0.05)
                continue
            if not chunk:
                break
            received += len(chunk)
        await asyncio.sleep(1)
        assert received > 100000 and not stream.stalled
    finally:
        frozen.close()
        await stream.stop()


async def test_transcode_and_audio_only(hub, long_clip):
    transcoded = hub.new_stream([str(long_clip)], "240p", "transcode", "x264")
    audio = hub.new_stream([str(long_clip)], "480p", "audio", "radio")
    await asyncio.sleep(0.5)
    await transcoded.start()
    await audio.start()

    _, received, _ = await pull(hub.port, transcoded.path, 3.0)
    assert received > 10000 and "x264" in transcoded.output_info

    _, received, first = await pull(hub.port, audio.path, 2.0)
    assert received > 5000 and first == 0x47
    assert "audio only" in audio.output_info


async def test_recording_writes_a_playable_file(hub, long_clip):
    stream = hub.new_stream([str(long_clip)], "240p", "transcode", "rec")
    await asyncio.sleep(0.4)
    await stream.set_recording(True)
    assert stream.recording
    await asyncio.sleep(6)                          # records even with nobody connected

    path = stream.record_file
    assert path and Path(path).exists()
    await stream.set_recording(False)
    await asyncio.sleep(1)

    size = Path(path).stat().st_size
    assert size > 20000, f"recording is only {size} bytes"
    probe = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json",
                            "-show_streams", "-show_format", path],
                           capture_output=True, text=True, check=True)
    info = json.loads(probe.stdout)
    kinds = {s["codec_type"] for s in info["streams"]}
    assert {"video", "audio"} <= kinds
    assert float(info["format"]["duration"]) > 2


async def test_recording_and_watching_at_the_same_time(hub, long_clip):
    stream = hub.new_stream([str(long_clip)], "240p", "auto", "rec+watch")
    await asyncio.sleep(0.4)
    await stream.set_recording(True)
    _, received, first = await pull(hub.port, stream.path, 3.0)
    await stream.set_recording(False)
    assert received > 20000 and first == 0x47
    assert Path(stream.record_file).stat().st_size > 20000


async def test_queue_reaches_the_end_and_then_refuses(hub, short_clip):
    stream = hub.new_stream([str(short_clip)], "240p", "auto", "eof")
    await asyncio.sleep(0.4)
    await stream.start()
    loop = asyncio.get_event_loop()
    deadline = loop.time() + 40
    watchers = []
    while stream.state != "finished" and loop.time() < deadline:
        if not stream.clients:
            watchers.append(asyncio.ensure_future(pull(hub.port, stream.path, 2.0)))
        await asyncio.sleep(1)
    for watcher in watchers:
        watcher.cancel()
    await asyncio.gather(*watchers, return_exceptions=True)
    assert stream.state == "finished"

    reader, writer = await asyncio.open_connection("127.0.0.1", hub.port)
    writer.write(f"GET {stream.path} HTTP/1.0\r\n\r\n".encode())
    await writer.drain()
    answer = (await asyncio.wait_for(reader.read(4000), 5)).decode("latin1")
    writer.close()
    assert "503" in answer and "finished" in answer


async def test_watchdog_restarts_a_silent_ffmpeg(hub, long_clip, script, journal):
    hub.cfg["ffmpeg"] = script("import time\ntime.sleep(600)\n")
    from streamhub.ffmpeg import _pace_cache
    _pace_cache[hub.cfg["ffmpeg"]] = ["-re"]

    stream = hub.new_stream([str(long_clip)], "480p", "auto", "watchdog")
    await asyncio.sleep(0.4)
    await stream.start()
    watcher = asyncio.ensure_future(pull(hub.port, stream.path, 26.0))
    await asyncio.sleep(22)
    assert any("produced nothing" in message for _, message in journal)
    assert stream.retries >= 1 or stream.state in ("retry", "error")
    watcher.cancel()
    await stream.stop(manual=True)


@pytest.mark.parametrize(("mode", "container"), [("transcode", "mkv"), ("auto", "mkv"), ("audio", "mkv"),
                                                 ("transcode", "ts")])
async def test_every_recording_is_playable(hub, long_clip, tmp_path, mode, container):
    """x264 + mkv used to write an empty file while the screen said REC; so did a quote in the path."""
    folder = tmp_path / "it's a [test], ok: yes"
    hub.cfg.update(record_dir=str(folder), record_container=container)
    stream = hub.new_stream([str(long_clip)], "240p", mode, "rec")
    await stream.set_recording(True)
    head, received, first = await pull(hub.port, stream.path, 4.0)
    assert received > 5000 and first == 0x47
    path = stream.record_file
    await stream.set_recording(False)
    assert not stream.message
    result = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "null", "-"],
                            capture_output=True, text=True)
    assert result.returncode == 0 and Path(path).stat().st_size > 10000, result.stderr


async def test_failed_recording_is_reported(hub, long_clip, monkeypatch):
    stream = hub.new_stream([str(long_clip)], "240p", "transcode", "rec")
    monkeypatch.setattr(stream, "_record_target", lambda item: "/proc/no/such/place.ts")
    await stream.set_recording(True)
    await asyncio.sleep(3)
    assert "recording failed" in stream.message and stream.state == "streaming"


@pytest.fixture(scope="session")
def black_movie(tmp_path_factory) -> Path:
    """Black picture; subtitles only between seconds 20 and 30, one file beside and one track inside."""
    folder = tmp_path_factory.mktemp("subs")
    text = "1\n00:00:20,000 --> 00:00:30,000\nПривет, StreamHub\n"
    (folder / "inside.srt").write_text(text, encoding="utf-8")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:size=640x360:rate=25:d=40",
                    "-f", "lavfi", "-i", "sine=duration=40", "-i", str(folder / "inside.srt"),
                    "-map", "0", "-map", "1", "-map", "2", "-metadata:s:s:0", "language=rus",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    "-c:s", "srt", str(folder / "inside.mkv")], check=True)
    shutil.copy(folder / "inside.mkv", folder / "beside.mkv")
    (folder / "beside.ru.srt").write_bytes(text.encode("cp1251"))
    return folder


@pytest.mark.parametrize("name", ["inside", "beside"])
@pytest.mark.parametrize(("start", "visible"), [(22.0, True), (5.0, False)])
async def test_subtitles_appear_at_the_right_time(hub, black_movie, tmp_path, name, start, visible):
    from streamhub.ffmpeg import build_command
    from streamhub.resolve import resolve_local
    from streamhub.subtitles import prepare
    movie = black_movie / f"{name}.mkv"
    text = await prepare(str(movie), "ru", hub.cfg)
    assert text
    command = build_command(hub.cfg, [], await resolve_local(movie, hub.cfg), "480p", False, start, 0,
                            "transcode", None, text)
    out = tmp_path / "out.ts"
    result = subprocess.run([*command[:-1], "-t", "2", str(out)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    frame = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-frames:v", "1", "-f", "rawvideo",
                            "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
    assert (max(frame) > 150) is visible


async def test_quote_in_the_cache_path(hub, black_movie, tmp_path):
    from streamhub.ffmpeg import build_command
    from streamhub.resolve import resolve_local
    odd = tmp_path / "it's [a], b; c: d.srt"
    shutil.copy(black_movie / "inside.srt", odd)
    movie = await resolve_local(black_movie / "inside.mkv", hub.cfg)
    command = build_command(hub.cfg, [], movie, "480p", False, 0, 0, "fixed", None, str(odd))
    result = subprocess.run([*command[:-1], "-t", "1", str(tmp_path / "o.ts")],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


async def test_position_continues_after_a_seek(hub, long_clip):
    """The timestamp offset between two runs must not leak into the position."""
    stream = hub.new_stream([str(long_clip)], "480p", "auto", "seek")
    await asyncio.sleep(0.4)
    await stream.start()
    watcher = asyncio.ensure_future(pull(hub.port, stream.path, 9.0))
    await asyncio.sleep(3)
    before = stream.items[0].position
    await stream.seek(15)
    await asyncio.sleep(2.5)
    assert before + 15 <= stream.items[0].position < before + 23
    watcher.cancel()


async def test_direct_link_is_identified(hub, long_clip, script):
    """yt-dlp says nothing about the codecs of a plain file; it used to be re-encoded and "silent"."""
    from streamhub.resolve import resolve
    hub.cfg["ytdlp"] = script(f"""
import json
print(json.dumps({{"title": "clip", "url": {str(long_clip)!r}, "ext": "mp4"}}))
""")
    result = await resolve("https://example.com/clip.mp4", "480p", hub.cfg)
    assert result.vcodec == "h264" and result.height == 360 and result.acodec == "aac"
    assert 38 < result.duration < 42
