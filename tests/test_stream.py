import asyncio
import time
from pathlib import Path

from streamhub.hub import Hub
from streamhub.resolve import Resolved
from streamhub.stream import Client, Item, Stream

RESOLVED = Resolved(title="t", duration=60, live=False, video_url="u", audio_url=None,
                    vcodec="avc1", height=480, fps=30, acodec="mp4a", pix_fmt="yuv420p")


def silent(*_args, **_kwargs) -> None:
    pass


def test_client_queue_is_bounded(writer):
    client = Client("1.2.3.4", 1, writer)
    for _ in range(10):
        client.push(b"x" * 1000, 4000)
    assert client.queued_bytes <= 4000
    assert client.dropped > 0
    client.push(b"y" * 9000, 4000)  # a single oversized chunk must not loop forever
    assert client.queued_bytes <= 9000


async def test_queue_editing_tracks_the_cursor(cfg):
    stream = Stream(Hub(cfg, silent), 1, "480p", "auto")
    stream.items = [Item("u1"), Item("u2"), Item("u3")]
    stream.current = 1

    assert stream.queue_move(1, -1) == 0
    assert stream.current == 0 and stream.items[0].url == "u2"

    stream.current = 2
    assert stream.queue_remove(0) is False     # removed before the cursor
    assert stream.current == 1 and len(stream.items) == 2
    assert stream.queue_remove(1) is True      # removed the current item
    assert stream.queue_jump(0) is True
    assert stream.queue_jump(9) is False


async def test_skip_on_the_last_item_finishes_instead_of_looping(cfg):
    stream = Stream(Hub(cfg, silent), 1, "480p", "auto")
    stream.items = [Item("only")]
    await stream.skip()
    assert stream.state == "finished"
    assert stream.current == 1


async def test_seek_refuses_live(cfg):
    stream = Stream(Hub(cfg, silent), 1, "480p", "auto")
    stream.items = [Item("u")]
    stream.items[0].live = True
    assert "live" in await stream.seek(60)


async def test_no_resolve_before_a_player_connects(cfg, writer):
    """The bug this guards against: v5 asked yt-dlp for links while nobody was watching."""
    hub = Hub(cfg, silent)
    await hub.ensure_server()
    calls = []

    async def fake_resolve(url, quality, audio_only=False, log=None):
        calls.append(url)
        return RESOLVED

    async def fake_ffmpeg(item):
        await asyncio.sleep(5)
        return "idle"

    hub.resolve = fake_resolve
    stream = Stream(hub, 1, "480p", "auto")
    stream.items = [Item("https://y/1")]
    stream._run_ffmpeg = fake_ffmpeg
    hub.streams[1] = stream
    try:
        await stream.start()
        await asyncio.sleep(0.3)
        assert calls == [] and stream.state == "waiting"

        stream.clients[1] = Client("1.1.1.1", 1, writer)
        stream.have_client.set()
        await asyncio.sleep(0.3)
        assert calls == ["https://y/1"]
        assert stream.state == "streaming"
    finally:
        await hub.shutdown()


async def test_recording_runs_without_viewers(cfg, writer):
    hub = Hub(cfg, silent)
    await hub.ensure_server()
    calls = []

    async def fake_resolve(url, quality, audio_only=False, log=None):
        calls.append(url)
        return RESOLVED

    async def fake_ffmpeg(item):
        await asyncio.sleep(5)
        return "idle"

    hub.resolve = fake_resolve
    stream = Stream(hub, 1, "480p", "auto")
    stream.items = [Item("https://y/1")]
    stream._run_ffmpeg = fake_ffmpeg
    stream.recording = True
    hub.streams[1] = stream
    try:
        await stream.start()
        await asyncio.sleep(0.3)
        assert calls == ["https://y/1"]          # it did not wait for a player
        assert stream.view_state == "streaming"  # and does not claim "no players"
    finally:
        await hub.shutdown()


async def test_record_target_is_created_and_sanitised(cfg):
    hub = Hub(cfg, silent)
    stream = Stream(hub, 2, "480p", "auto")
    stream.recording = True
    item = Item("u", "Weird / name: part 1")
    target = stream._record_target(item)
    assert target is not None
    assert Path(target).parent == Path(cfg["record_dir"])
    assert Path(target).suffix == ".ts"
    assert "/" not in Path(target).name.replace(".ts", "").split("_", 2)[-1]
    assert Path(cfg["record_dir"]).is_dir()


async def test_snapshot_shape(cfg):
    stream = Stream(Hub(cfg, silent), 3, "720p30", "fixed", "Name")
    stream.items = [Item("u", "Title")]
    snapshot = stream.snapshot()
    for key in ("id", "name", "state", "quality", "mode", "clients", "queue", "recording", "url"):
        assert key in snapshot
    assert snapshot["queue"][0]["title"] == "Title"


async def test_state_survives_a_save_load_round_trip(cfg):
    hub = Hub(cfg, silent)
    stream = Stream(hub, 1, "480p", "fixed", "Kept")
    stream.items = [Item("u", "Title")]
    stream.items[0].position = 12.5
    stream.recording = True
    hub.streams[1] = stream
    hub.save(force=True)

    other = Hub(cfg, silent)
    other.load()
    restored = other.streams[1]
    assert restored.name == "Kept" and restored.mode == "fixed"
    assert restored.items[0].title == "Title"
    assert restored.items[0].position == 12.5
    assert restored.recording is True


async def test_state_from_the_single_file_script_is_readable(cfg):
    """The old script wrote "err" where the package writes "error"."""
    import json

    from streamhub.util import STATE_FILE
    STATE_FILE.write_text(json.dumps({"next_id": 2, "streams": [
        {"id": 1, "name": "Old", "quality": 480, "mode": "auto", "cur": 1, "items": [
            {"url": "u1", "title": "One", "pos": 5.0, "done": True, "duration": 10,
             "live": False, "err": "yt-dlp: video unavailable"},
            {"url": "u2", "title": "Two", "pos": 0, "done": False, "duration": None,
             "live": False, "err": None}]}]}))
    hub = Hub(cfg, silent)
    hub.load()
    stream = hub.streams[1]
    assert stream.name == "Old" and stream.quality == "480p"
    assert stream.items[0].error == "yt-dlp: video unavailable"
    assert stream.items[1].title == "Two"
    assert stream.recording is False


async def test_broken_state_record_is_skipped(cfg):
    import json

    from streamhub.util import STATE_FILE
    STATE_FILE.write_text(json.dumps({"streams": [{"no": "id"},
                                                  {"id": 5, "items": [{"url": "u"}]}]}))
    hub = Hub(cfg, silent)
    hub.load()
    assert list(hub.streams) == [5]


async def test_pause_hold_has_hysteresis(cfg, writer):
    """A paused player pops one chunk before blocking again.

    With a single threshold the hold was entered and left several times a second, which flooded
    the journal with "stopped reading" / "reading again" while the stream kept playing.
    """
    hub = Hub(cfg, silent)
    hub.cfg["pause_queue_kb"] = 128                     # high = 131072, low = 65536
    stream = Stream(hub, 1, "480p", "auto")
    stream.items = [Item("u")]
    client = Client("1.1.1.1", 1, writer)
    client.queued_bytes = 200_000                       # full: the hold must start
    stream.clients[client.id] = client

    task = asyncio.create_task(stream._wait_room())
    await asyncio.sleep(0.4)
    assert stream.stalled and not task.done()

    client.queued_bytes = 120_000                       # one chunk popped — below high…
    await asyncio.sleep(0.4)
    assert not task.done(), "resumed on a single popped chunk: the oscillation is back"

    client.queued_bytes = 10_000                        # …really drained: resume
    await asyncio.wait_for(task, 2)
    assert not stream.stalled


async def test_short_hold_is_not_logged(cfg, writer, monkeypatch):
    from streamhub import stream as stream_module
    monkeypatch.setattr(stream_module, "STALL_LOG_DELAY", 10.0)
    messages = []
    hub = Hub(cfg, lambda text, level="info": messages.append(text))
    hub.cfg["pause_queue_kb"] = 128
    stream = Stream(hub, 1, "480p", "auto")
    stream.items = [Item("u")]
    client = Client("1.1.1.1", 1, writer)
    client.queued_bytes = 200_000
    stream.clients[client.id] = client

    task = asyncio.create_task(stream._wait_room())
    await asyncio.sleep(0.4)
    client.queued_bytes = 0
    await asyncio.wait_for(task, 2)
    assert messages == [], f"a brief hold wrote to the journal: {messages}"


async def test_long_hold_is_logged_once(cfg, writer, monkeypatch):
    from streamhub import stream as stream_module
    monkeypatch.setattr(stream_module, "STALL_LOG_DELAY", 0.2)
    messages = []
    hub = Hub(cfg, lambda text, level="info": messages.append(text))
    hub.cfg["pause_queue_kb"] = 128
    stream = Stream(hub, 1, "480p", "auto")
    stream.items = [Item("u")]
    client = Client("1.1.1.1", 1, writer)
    client.queued_bytes = 200_000
    stream.clients[client.id] = client

    task = asyncio.create_task(stream._wait_room())
    await asyncio.sleep(1.5)                            # six poll cycles, one message
    client.queued_bytes = 0
    await asyncio.wait_for(task, 2)
    assert len(messages) == 2, messages
    assert "stopped reading" in messages[0] and "reading again" in messages[1]


async def test_paused_means_the_player_stopped_taking_data(cfg, writer):
    """A full queue is not a paused player.

    After a pause ffmpeg catches up in a burst, the queue fills, the hold kicks in, the player
    drains it, and so on. The status must not flicker to "paused" during that, and the journal
    must stay quiet: what matters is whether the player is still accepting bytes.
    """
    hub = Hub(cfg, silent)
    stream = Stream(hub, 1, "480p", "auto")
    stream.items = [Item("u")]
    stream.state = "streaming"
    client = Client("1.1.1.1", 1, writer)
    client.queued_bytes = 10_000_000          # queue full to the brim
    stream.clients[client.id] = client

    client.last_progress = time.monotonic()   # …but data keeps flowing
    assert stream.players_idle() is False
    assert stream.view_state == "streaming"

    client.last_progress = time.monotonic() - 30   # really stopped
    assert stream.players_idle() is True
    assert stream.view_state == "paused"


async def test_measured_speed_ignores_the_pause(cfg):
    """ffmpeg's own speed is an average since start, so a long hold drags it to 0.1x."""
    hub = Hub(cfg, silent)
    stream = Stream(hub, 1, "480p", "auto")
    assert stream.encode_speed() is None               # nothing measured yet

    now = time.monotonic()
    for offset in range(0, 11):                        # ten seconds of real-time encoding
        stream._speed_samples.append((now - 10 + offset, 100.0 + offset))
    assert abs(stream.encode_speed() - 1.0) < 0.05

    stream._speed_samples.clear()                      # a hold wipes the window
    assert stream.encode_speed() is None
    for offset in range(0, 11):                        # catching up after the pause
        stream._speed_samples.append((now - 10 + offset, 100.0 + offset * 4))
    assert stream.encode_speed() > 3


async def playing_stream(cfg, urls, run_ffmpeg):
    """A stream whose ffmpeg is replaced with a coroutine and that needs neither player nor yt-dlp."""
    hub = Hub(cfg, silent)
    await hub.ensure_server()
    stream = Stream(hub, 1, "480p", "auto")
    stream.items = [Item(url) for url in urls]
    stream.recording = True
    stream._run_ffmpeg = run_ffmpeg

    async def resolved(item):
        pass

    stream._ensure_resolved = resolved
    hub.streams[1] = stream
    return hub, stream


async def test_two_quick_skips_never_run_two_ffmpegs(cfg):
    running, most = 0, 0

    async def ffmpeg(item):
        nonlocal running, most
        running += 1
        most = max(most, running)
        try:
            await asyncio.sleep(30)
        finally:
            await asyncio.sleep(0.05)
            running -= 1

    hub, stream = await playing_stream(cfg, ["1", "2", "3", "4"], ffmpeg)
    try:
        await stream.start()
        await asyncio.sleep(0.05)
        await asyncio.gather(stream.skip(), stream.skip())
        await asyncio.sleep(0.2)
        assert stream.current == 2
        assert most == 1 and running == 1
    finally:
        await hub.shutdown()


async def test_late_progress_does_not_undo_a_seek(cfg):
    async def ffmpeg(item):
        try:
            await asyncio.sleep(30)
        finally:
            item.position = 100.0          # the last report of a dying ffmpeg

    hub, stream = await playing_stream(cfg, ["1"], ffmpeg)
    try:
        stream.items[0].duration = 1000
        stream.items[0].position = 100.0
        await stream.start()
        await asyncio.sleep(0.05)
        await stream.seek(60)
        assert stream.items[0].position == 160.0
    finally:
        await hub.shutdown()


async def test_repeat_starts_the_queue_over(cfg):
    played = []

    async def ffmpeg(item):
        played.append(item.url)
        stream._round_played = True
        await asyncio.sleep(0.01)
        return "eof"

    hub, stream = await playing_stream(cfg, ["1", "2"], ffmpeg)
    try:
        stream.repeat = True
        await stream.start()
        await asyncio.sleep(0.3)
        assert played[:5] == ["1", "2", "1", "2", "1"]
        stream.repeat = False
        await asyncio.sleep(0.2)
        assert stream.state == "finished"
    finally:
        await hub.shutdown()


async def test_repeat_gives_up_when_nothing_plays(cfg):
    from streamhub.resolve import PermanentError
    attempts = []

    async def ffmpeg(item):
        attempts.append(item.url)
        raise PermanentError("private video")

    hub, stream = await playing_stream(cfg, ["1", "2"], ffmpeg)
    try:
        stream.repeat = True
        await stream.start()
        await asyncio.sleep(0.3)
        assert attempts == ["1", "2"]              # one attempt each, no retries, no endless loop
        assert stream.state == "finished" and stream.message == "private video"
    finally:
        await hub.shutdown()


async def test_removing_the_playing_item_does_not_skip_the_next(cfg):
    played, go = [], asyncio.Event()

    async def ffmpeg(item):
        played.append(item.url)
        if item.url == "1":
            await go.wait()
        return "eof"

    hub, stream = await playing_stream(cfg, ["1", "2", "3"], ffmpeg)
    try:
        await stream.start()
        await asyncio.sleep(0.05)
        stream.queue_remove(0)
        go.set()
        await asyncio.sleep(0.2)
        assert played == ["1", "2", "3"]
    finally:
        await hub.shutdown()


async def test_a_paused_viewer_does_not_stop_a_recording(cfg, writer):
    stream = Stream(Hub(cfg, silent), 1, "480p", "auto")
    stream.items = [Item("u")]
    stream.recording = True
    client = Client("1.1.1.1", 1, writer)
    client.queued_bytes = 50_000_000
    stream.clients[client.id] = client
    await asyncio.wait_for(stream._wait_room(), 1)
    assert not stream.stalled


async def test_shuffle_leaves_the_current_item_alone(cfg):
    stream = Stream(Hub(cfg, silent), 1, "480p", "auto")
    stream.items = [Item(str(n)) for n in range(30)]
    stream.current = 3
    assert stream.queue_shuffle() == 26
    assert [i.url for i in stream.items[:4]] == ["0", "1", "2", "3"]
    assert sorted(int(i.url) for i in stream.items) == list(range(30))


async def test_playlist_link_starts_from_the_linked_video(cfg, monkeypatch):
    """watch?v=X&list=Y means "from X on", and the player must wait for the expansion."""
    from streamhub import hub as hub_module
    entries = [(f"https://www.youtube.com/watch?v={c * 11}", c) for c in "abc"]
    release = asyncio.Event()

    async def probe(url, cfg, limit):
        await release.wait()
        return list(entries)

    async def resolve(url, quality, audio_only=False, log=None):
        return RESOLVED

    monkeypatch.setattr(hub_module, "probe_playlist", probe)
    hub = Hub(cfg, silent)
    hub.resolve = resolve
    await hub.ensure_server()
    played = []

    async def ffmpeg(item):
        played.append(item.url)
        await asyncio.sleep(30)

    try:
        stream = hub.new_stream([f"https://www.youtube.com/watch?v={'b' * 11}&list=PL1"], "480p", "auto")
        stream._run_ffmpeg = ffmpeg
        stream.recording = True
        await stream.start()
        await asyncio.sleep(0.1)
        assert played == []
        release.set()
        await asyncio.sleep(0.2)
        assert played == [entries[1][0]]
        assert len(stream.items) == 3 and stream.current == 1
    finally:
        await hub.shutdown()


async def test_next_item_is_prepared_only_near_the_end(cfg):
    """Direct links expire in minutes: fetching them all through a film was a request every 150 s."""
    hub = Hub(cfg, silent)
    calls = []

    async def resolve(url, quality, audio_only=False, log=None):
        calls.append(url)
        raise RuntimeError("no luck")

    hub.resolve = resolve
    stream = Stream(hub, 1, "480p", "auto")
    stream.items = [Item("https://y/1"), Item("https://y/2")]
    stream.items[0].duration, stream.items[0].position = 3600, 10
    stream.runner = asyncio.create_task(asyncio.sleep(30))
    hub.streams[1] = stream
    await hub.maintain()
    assert calls == []
    stream.items[0].position = 3560
    await hub.maintain()
    await hub.maintain()                           # failed once: not again five seconds later
    assert calls == ["https://y/2"]
    stream.runner.cancel()


async def test_broken_state_file_is_kept(cfg):
    from streamhub.util import STATE_FILE
    STATE_FILE.write_text('{"streams": [oops')
    messages = []
    Hub(cfg, lambda text, level="info": messages.append(text)).load()
    backup = STATE_FILE.with_name("streams.json.broken")
    assert "oops" in backup.read_text() and "streams.json.broken" in messages[0]
    backup.unlink()


async def test_new_options_survive_a_restart(cfg):
    hub = Hub(cfg, silent)
    stream = Stream(hub, 1, "480p", "auto")
    stream.items, stream.repeat, stream.subtitles = [Item("u")], True, "ru"
    hub.streams[1] = stream
    hub.save(force=True)
    other = Hub(cfg, silent)
    other.load()
    assert other.streams[1].repeat is True and other.streams[1].subtitles == "ru"


async def test_alternating_ffmpeg_warnings_do_not_flood_the_journal(cfg):
    messages = []
    stream = Stream(Hub(cfg, lambda text, level="info": messages.append(text)), 1, "480p", "auto")
    reader = asyncio.StreamReader()
    for n in range(50):
        reader.feed_data(f"[NULL @ 0x55{n}ab] Invalid NAL unit size (-{n} > {n})\n"
                         f"[NULL @ 0x55{n}ab] missing picture of size {n}\n".encode())
    reader.feed_eof()
    await stream._stderr_loop(type("Proc", (), {"stderr": reader}), Item("u"))
    assert len(messages) == 2
