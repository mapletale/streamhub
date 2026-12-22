"""One stream: a queue of items, the ffmpeg process feeding it and the players connected to it."""
from __future__ import annotations

import asyncio
import functools
import random
import re
import time
import traceback
from collections import deque
from datetime import datetime
from pathlib import Path

from .config import MODES, RESOLVE_TTL, normalise_quality
from .ffmpeg import build_command, can_copy, detect_pace, kill_process
from .resolve import BotCheckError, PermanentError, Resolved, forget
from .subtitles import prepare as prepare_subtitles
from .util import PIPE_LIMIT, TS_PACKET, file_log, fmt_bytes, fmt_time, lan_ip, safe_filename

STATES = ("stopped", "resolving", "waiting", "streaming", "idle", "paused",
          "noclients", "retry", "finished", "error")
# A player has to make no progress for this long before the journal says so.
STALL_LOG_DELAY = 3.0
# A player is considered paused when it has accepted nothing for this long.
IDLE_PLAYER_AFTER = 2.0
# Window used to measure the real encoding speed, in seconds.
SPEED_WINDOW = 12.0


def exclusive(method):
    """Run control operations of one stream strictly one after another.

    Two quick taps on "next" (web page, API, a second player) used to interleave: both waited for
    the same ffmpeg to die and then each started a new one. Nested calls from the same task pass.
    """
    @functools.wraps(method)
    async def wrapper(self, *args, **kwargs):
        task = asyncio.current_task()
        if self._control_owner is task:
            return await method(self, *args, **kwargs)
        async with self._control:
            self._control_owner = task
            try:
                return await method(self, *args, **kwargs)
            finally:
                self._control_owner = None
    return wrapper


class Item:
    """One entry in a stream's queue."""

    def __init__(self, url: str, title: str | None = None):
        self.url = url
        self.title = title or (url if url.startswith("http") else Path(url).name) or url
        self.duration: float | None = None
        self.position = 0.0
        self.done = False
        self.live = False
        self.error: str | None = None
        self.resolved: Resolved | None = None
        self.resolved_slot: str | None = None
        self.no_prefetch_before = 0.0
        self.ready = asyncio.Event()  # cleared while a playlist link is being expanded
        self.ready.set()

    @property
    def has_title(self) -> bool:
        return bool(self.title) and self.title != self.url

    def as_dict(self) -> dict:
        return {"url": self.url, "title": self.title, "pos": round(self.position, 2),
                "done": self.done, "duration": self.duration, "live": self.live,
                "error": self.error}

    @classmethod
    def from_dict(cls, data: dict) -> Item:
        item = cls(str(data["url"]), data.get("title"))
        item.position = float(data.get("pos") or 0.0)
        item.done = bool(data.get("done"))
        item.duration = data.get("duration")
        item.live = bool(data.get("live"))
        item.error = data.get("error", data.get("err"))  # "err" came from the single-file script
        return item


class Client:
    """One connected player."""

    _counter = 0

    def __init__(self, ip: str, port: int, writer):
        Client._counter += 1
        self.id = Client._counter
        self.ip, self.port, self.writer = ip, port, writer
        self.queue: deque[bytes] = deque()
        self.queued_bytes = 0
        self.event = asyncio.Event()
        self.since = time.time()
        self.sent = 0
        self.last_sent = 0
        self.last_progress = time.monotonic()
        self.rate = 0.0
        self.dropped = 0
        self.closed = False
        self.eof = False

    def push(self, data: bytes, limit: int) -> None:
        self.queue.append(data)
        self.queued_bytes += len(data)
        if self.queued_bytes > limit:
            # Slow player: throw away the oldest data instead of growing without bound.
            while self.queue and self.queued_bytes > limit // 2:
                chunk = self.queue.popleft()
                self.queued_bytes -= len(chunk)
                self.dropped += len(chunk)
        self.event.set()

    def kick(self) -> None:
        self.closed = True
        self.event.set()
        try:
            # The writer may be stuck in drain() (player paused) and will never see the flag.
            self.writer.transport.abort()
        except Exception:  # noqa: BLE001
            pass

    def finish(self) -> None:
        self.eof = True
        self.event.set()


class Stream:
    """A numbered stream served at ``/<id>``."""

    def __init__(self, hub, stream_id: int, quality, mode: str, name: str | None = None):
        self.hub, self.id = hub, stream_id
        self.quality = normalise_quality(quality)
        self.mode = mode if mode in MODES else "auto"
        self.name = str(name or f"Stream {stream_id}")[:60]
        self.items: list[Item] = []
        self.current = 0
        self.state = "stopped"
        self.manual_stop = False
        self.message = ""
        self.clients: dict[int, Client] = {}
        self.backlog: deque[tuple[float, bytes]] = deque()
        self.runner: asyncio.Task | None = None
        self.proc = None
        self.have_client = asyncio.Event()
        self.stalled = False
        self.empty_since = time.monotonic()
        self.last_data = time.monotonic()
        self.ts_offset = 0.0
        self.bytes_out = 0
        self.out_rate = 0.0
        self.output_info = ""
        self.last_stderr = ""
        self.retries = 0
        self.repeat = False
        self.subtitles = ""  # language code, empty = off
        self._round_played = False
        self._control = asyncio.Lock()
        self._control_owner: asyncio.Task | None = None
        self.recording = False
        self.record_file: str | None = None
        self._speed_samples: deque[tuple[float, float]] = deque(maxlen=64)
        self._reason: str | None = None
        self.progress: dict = {}
        self._run_start = 0.0
        self.reset_progress()

    # ───────────────────────────── small helpers ─────────────────────────────
    @property
    def port(self) -> int:
        return self.hub.port

    @property
    def path(self) -> str:
        return f"/{self.id}"

    @property
    def item(self) -> Item | None:
        return self.items[self.current] if 0 <= self.current < len(self.items) else None

    @property
    def active(self) -> bool:
        return self.runner is not None and not self.runner.done()

    @property
    def slot(self) -> str:
        return "audio" if self.mode == "audio" else self.quality

    @property
    def view_state(self) -> str:
        """What the interface shows: "streaming" is refined into why nothing is moving."""
        if self.state == "streaming":
            if self.clients and self.players_idle():
                return "paused"
            if not self.clients and not self.recording:
                return "noclients"
        return self.state

    def players_idle(self, seconds: float = IDLE_PLAYER_AFTER) -> bool:
        """True when every connected player has accepted nothing for a while.

        This is what "paused" really means. A full queue is not: right after a pause ffmpeg
        catches up in a burst, fills the queue, gets held, the player drains it and so on —
        the pipeline cycles while the player is reading perfectly well.
        """
        alive = [client for client in self.clients.values() if not client.closed]
        if not alive:
            return False
        now = time.monotonic()
        return all(now - client.last_progress > seconds for client in alive)

    def encode_speed(self) -> float | None:
        """How fast we move through the content, measured over the last seconds.

        ffmpeg's own ``speed`` is an average since it started, so a two-minute pause drags it
        down to 0.1x long after everything is fine again. Samples taken while the pipeline is
        held are dropped, because the position does not move then by design.
        """
        if len(self._speed_samples) < 2:
            return None
        (first_at, first_pos), (last_at, last_pos) = self._speed_samples[0], self._speed_samples[-1]
        if last_at - first_at < 3.0:
            return None
        return (last_pos - first_pos) / (last_at - first_at)

    @property
    def host_count(self) -> int:
        return len({c.ip for c in self.clients.values()})

    def reset_progress(self) -> None:
        self.progress = {"speed": None, "bitrate": None, "fps": None,
                         "frame": 0, "drop": 0, "out": 0.0}

    def log(self, message: str, level: str = "info") -> None:
        self.hub.log(f"[#{self.id}] {message}", level)

    def drop_cache(self) -> None:
        """Forget resolved URLs so a restart fetches fresh ones."""
        for item in self.items:
            item.resolved = None
            item.resolved_slot = None
            forget(item.url)

    # ───────────────────────────── control ─────────────────────────────
    def _spawn(self) -> None:
        self.runner = asyncio.create_task(self._run())
        self.runner.add_done_callback(self._runner_done)

    def _runner_done(self, task: asyncio.Task) -> None:
        """Without this, a crash inside the runner is swallowed and the stream silently freezes."""
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            self.state = "error"
            self.message = f"internal error: {error!r}"
            self.log("crashed: " + "".join(traceback.format_exception(
                type(error), error, error.__traceback__))[-600:], "error")

    def _rewind_queue(self) -> None:
        self.current = 0
        self._round_played = False
        for item in self.items:
            item.position, item.done, item.error = 0.0, False, None

    def _wrap(self) -> bool:
        """At the end of a repeating queue go back to the top, unless nothing in it plays."""
        if not self.repeat or not self.items or not self._round_played:
            return False
        self._rewind_queue()
        self.log("the queue starts over (repeat)")
        return True

    @exclusive
    async def start(self, reset_finished: bool = True) -> None:
        self.manual_stop = False
        if self.active or not self.items:
            return
        await self.hub.ensure_server()
        if not self.hub.listening:
            self.state = "error"
            self.message = f"port {self.hub.cfg['base_port']} is unavailable — see the journal"
            return
        if reset_finished and self.current >= len(self.items):
            self._rewind_queue()
            self.ts_offset = 0.0
        if self.current >= len(self.items):
            await self._finish()
            return
        self.message = ""
        self.retries = 0
        self.log(f"live on :{self.port}{self.path}")
        self._spawn()

    @exclusive
    async def stop(self, state: str = "stopped", manual: bool = False) -> None:
        if manual:
            self.manual_stop = True
        await self._cancel_runner()
        self.drop_cache()
        for client in list(self.clients.values()):
            client.kick()
        self.backlog.clear()
        self.state = state
        self.stalled = False
        if state == "stopped":
            self.message = ""

    async def _cancel_runner(self) -> None:
        # Clear the attribute only *after* cancelling: while the runner dies `active` stays True,
        # so a player connecting at that moment cannot start a second ffmpeg for the same stream.
        task = self.runner
        if task and not task.done():
            task.cancel()
            try:
                await task
            except BaseException:  # noqa: BLE001
                pass
        self.runner = None

    @exclusive
    async def respawn(self) -> None:
        """Restart the current item with fresh URLs; connected players stay connected."""
        self.manual_stop = False
        was_active = self.active
        await self._cancel_runner()
        self.drop_cache()
        if self.current >= len(self.items):
            await self._finish()
            return
        if not was_active or not self.hub.listening:
            await self.start(reset_finished=False)
            return
        self.message, self.retries = "", 0
        self._spawn()

    # The three below stop ffmpeg *before* touching the position: its last progress report
    # would otherwise overwrite the new value.
    @exclusive
    async def skip(self) -> None:
        was_active = self.active
        await self._cancel_runner()
        item = self.item
        if item:
            item.position, item.done = 0.0, True
        self.current = min(self.current + 1, len(self.items))
        if self.current >= len(self.items) and not self._wrap():
            await self._finish()
            return
        await self._resume(was_active)

    @exclusive
    async def previous(self) -> None:
        was_active = self.active
        await self._cancel_runner()
        if self.current > 0:
            self.current = min(self.current, len(self.items)) - 1
            item = self.items[self.current]
            item.position, item.done, item.error = 0.0, False, None
        elif self.item:
            self.item.position = 0.0
        await self._resume(was_active)

    @exclusive
    async def seek(self, delta: float) -> str:
        """Jump inside the current item (restarts ffmpeg). Returns an error message or ''."""
        item = self.item
        if not item:
            return "nothing is playing"
        if item.live or (item.resolved and item.resolved.live):
            return "this is a live stream, seeking is not possible"
        was_active = self.active
        await self._cancel_runner()
        position = max(0.0, item.position + delta)
        if item.duration:
            position = min(position, max(0.0, item.duration - 5))
        item.position = position
        await self._resume(was_active)
        return ""

    async def _resume(self, was_active: bool) -> None:
        if was_active and self.hub.listening:
            self.manual_stop, self.message, self.retries = False, "", 0
            self.drop_cache()
            self._spawn()
        else:
            await self.respawn()

    @exclusive
    async def jump(self, index: int) -> bool:
        """Play the queue item with this index."""
        if not 0 <= index < len(self.items):
            return False
        was_active = self.active
        await self._cancel_runner()
        self.queue_jump(index)
        await self._resume(was_active)
        return True

    def kick_all(self) -> None:
        for client in list(self.clients.values()):
            client.kick()

    @exclusive
    async def set_recording(self, on: bool) -> None:
        """Turn recording on or off. ffmpeg is restarted because its output changes."""
        if bool(on) == self.recording:
            return
        self.recording = bool(on)
        if not self.recording:
            self.log(f"recording stopped: {self.record_file}" if self.record_file else "recording off")
        if self.active:
            await self.respawn()
        elif self.recording:
            await self.start(reset_finished=False)

    # ───────────────────────────── queue editing ─────────────────────────────
    def queue_remove(self, index: int) -> bool:
        """Remove an item. Returns True when the removed item was the current one."""
        if not 0 <= index < len(self.items):
            return False
        was_current = index == self.current
        self.items.pop(index)
        if index < self.current:
            self.current -= 1
        self.current = max(0, min(self.current, len(self.items)))
        return was_current

    def queue_move(self, index: int, delta: int) -> int | None:
        target = index + delta
        if not (0 <= index < len(self.items) and 0 <= target < len(self.items)):
            return None
        self.items[index], self.items[target] = self.items[target], self.items[index]
        if self.current == index:
            self.current = target
        elif self.current == target:
            self.current = index
        return target

    def queue_shuffle(self) -> int:
        """Shuffle everything after the current item. Returns how many items were mixed."""
        start = self.current + 1 if self.item else 0
        rest = self.items[start:]
        random.shuffle(rest)
        self.items[start:] = rest
        return len(rest)

    def queue_jump(self, index: int) -> bool:
        if not 0 <= index < len(self.items):
            return False
        self.current = index
        self.items[index].done = False
        self.items[index].error = None
        return True

    # ───────────────────────────── the main loop ─────────────────────────────
    async def _ensure_resolved(self, item: Item) -> None:
        resolved = item.resolved
        if resolved and item.resolved_slot == self.slot and (
                resolved.local or time.time() - resolved.at < RESOLVE_TTL):
            return
        self.state = "resolving"
        item.resolved = await self.hub.resolve(item.url, self.quality,
                                               audio_only=(self.mode == "audio"), log=self.log)
        item.resolved_slot = self.slot
        item.title = item.resolved.title
        item.duration = item.resolved.duration
        item.live = item.resolved.live

    async def _run(self) -> None:
        cfg = self.hub.cfg
        try:
            while self.current < len(self.items) or self._wrap():
                item = self.items[self.current]
                started_at, bot_check, permanent = None, False, False
                try:
                    # Wait for a viewer *before* going to yt-dlp. Asking for links nobody will use
                    # is both wasted work and the main reason YouTube starts asking for a captcha.
                    if not self.clients and not self.recording:
                        self.state = "idle" if item.position > 1 else "waiting"
                        await self.have_client.wait()
                    if not item.ready.is_set():
                        # A playlist link is about to be replaced by its videos.
                        self.state = "resolving"
                        await item.ready.wait()
                        continue
                    await self._ensure_resolved(item)
                    self.state, self.message = "streaming", ""
                    started_at = time.monotonic()
                    reason = await self._run_ffmpeg(item)
                except asyncio.CancelledError:
                    raise
                except Exception as error:  # noqa: BLE001
                    reason, self.message = "error", str(error)
                    bot_check = isinstance(error, BotCheckError)
                    permanent = isinstance(error, PermanentError)

                # The queue may have been edited while this item played: move on only if the
                # cursor still points at it.
                if reason == "eof":
                    item.position, item.done, self.retries = 0.0, True, 0
                    self.current += self.item is item
                    self.log(f"finished: {item.title}")
                    self.hub.touch()
                elif reason == "error":
                    if started_at and time.monotonic() - started_at > 120:
                        self.retries = 0  # it played fine for a while, do not count earlier failures
                    self.retries += 1
                    item.resolved, item.resolved_slot = None, None
                    forget(item.url)
                    if not permanent:
                        self.log(f"failure ({self.retries}/{cfg['max_retries']}): {self.message}",
                                 "warn")
                    if permanent or self.retries > cfg["max_retries"]:
                        item.error, item.done, self.retries = self.message, True, 0
                        self.current += self.item is item
                        self.log(f"giving up on: {item.title} — {self.message}", "error")
                    else:
                        self.state = "retry"
                        pause = (float(cfg["botcheck_cooldown"]) if bot_check
                                 else min(cfg["retry_backoff_max"], 3 * self.retries))
                        if bot_check:
                            self.log(f"waiting {int(pause)}s: YouTube is not handing out links", "warn")
                        await asyncio.sleep(pause)
            await self._finish()
        except asyncio.CancelledError:
            raise

    async def _finish(self) -> None:
        self.state = "finished"
        # When nothing at all could be played, say why instead of a cheerful "finished".
        errors = [item.error for item in self.items if item.error]
        self.message = errors[-1] if errors and len(errors) == len(self.items) else ""
        self.log("queue finished")
        for client in list(self.clients.values()):
            client.finish()
        self.backlog.clear()
        self.hub.touch()

    def _record_target(self, item: Item) -> str | None:
        if not self.recording:
            return None
        cfg = self.hub.cfg
        folder = Path(cfg["record_dir"]).expanduser()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            self.log(f"cannot create {folder}: {error} — recording off", "error")
            self.recording = False
            return None
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        name = safe_filename(item.title, f"stream-{self.id}")
        path = folder / f"{stamp}_{name}.{cfg['record_container']}"
        return str(path)

    async def _run_ffmpeg(self, item: Item) -> str:
        resolved, cfg = item.resolved, self.hub.cfg
        subtitles = None
        if self.subtitles and not resolved.live and self.mode != "audio" and not resolved.audio_only:
            subtitles = await prepare_subtitles(item.url, self.subtitles, cfg, self.log)
        copy = can_copy(resolved, self.quality, self.mode, subtitles)
        pace = self.hub.pace = await detect_pace(cfg["ffmpeg"])
        record_path = self._record_target(item)
        command = build_command(cfg, pace, resolved, self.quality, copy, item.position,
                                self.ts_offset, self.mode, record_path, subtitles)

        dimensions = f"{resolved.height or '?'}p{int(resolved.fps) if resolved.fps else ''}"
        audio_only = self.mode == "audio" or resolved.audio_only
        has_audio = resolved.audio_url is not None or resolved.acodec not in (None, "none")
        if not has_audio:
            self.log(f"WARNING: no audio track found, the stream will be silent. {resolved.debug}",
                     "error")
        if resolved.debug:
            self.log("yt-dlp: " + resolved.debug)
        audio_info = (f"audio {(resolved.acodec or '?').split('.')[0]}→AAC {cfg['audio_bitrate_k']}k"
                      if has_audio else "NO AUDIO")
        if audio_only:
            self.output_info = "audio only · " + audio_info
        elif copy:
            self.output_info = f"video copy ({resolved.vcodec.split('.')[0]} {dimensions}) + {audio_info}"
        else:
            self.output_info = (f"video x264 {cfg['x264_preset']} ≤{self.quality}"
                                f"{' fixed frame' if self.mode == 'fixed' else ''} "
                                f"(from {resolved.vcodec.split('.')[0]} {dimensions}) + {audio_info}")
        if subtitles:
            self.output_info += f" + subtitles {self.subtitles}"
        self.log(f"start '{item.title}' at {fmt_time(item.position)} — {self.output_info}")
        if record_path:
            self.record_file = record_path
            self.log(f"recording to {record_path}")
        file_log("  ffmpeg: " + " ".join(command))  # the full command goes to the log file only

        self.reset_progress()
        self._speed_samples.clear()
        self.backlog.clear()  # the tail of the previous run belongs to a different continuity
        self._run_start, self.last_stderr, self._reason = item.position, "", None
        self.last_data = time.monotonic()
        try:
            proc = await asyncio.create_subprocess_exec(
                *command, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, limit=PIPE_LIMIT, start_new_session=True)
        except (OSError, ValueError) as error:
            self.message = f"could not start ffmpeg ({cfg['ffmpeg']}): {error}"
            return "error"
        self.proc = proc
        tasks = [asyncio.create_task(self._pump(proc)),
                 asyncio.create_task(self._read_stderr(proc, item)),
                 asyncio.create_task(self._watchdog(proc))]
        try:
            returncode = await proc.wait()
            try:
                await asyncio.wait_for(
                    asyncio.gather(tasks[0], tasks[1], return_exceptions=True), 5)
            except asyncio.TimeoutError:
                pass
        finally:
            for task in tasks:
                task.cancel()
            await kill_process(proc)
            self.proc = None
            self.stalled = False
            self.ts_offset += self.progress["out"]
            self.backlog.clear()
            # googlevideo URLs are single-use: always drop them, otherwise a restart gets a 403.
            if not resolved.local:
                item.resolved, item.resolved_slot = None, None
                forget(item.url)

        if self._reason == "idle":
            item.position = max(0.0, item.position - cfg["resume_rewind"])
        if self._reason:
            return self._reason
        duration = item.duration
        if returncode == 0:
            if resolved.live:
                # A clean exit on a live stream means the broadcast dropped: retry with backoff.
                self.message = "the live stream ended or dropped"
                return "error"
            if item.position > 1 and self.progress["out"] < 1:
                # Resumed at the very end: the file is simply shorter than its metadata claims.
                return "eof"
            if duration and item.position < duration - 20:
                self.message = (f"stream ended early at {fmt_time(item.position)} "
                                f"of {fmt_time(duration)}")
                return "error"
            return "eof"
        if duration and item.position >= duration - 5:
            return "eof"
        self.message = f"ffmpeg exit code {returncode}: {self.last_stderr}"[:200]
        return "error"

    # ───────────────────────────── data path ─────────────────────────────
    async def _wait_room(self) -> None:
        """Back-pressure.

        While every connected player has a full queue and reads nothing (paused player, weak
        Wi-Fi), stop reading from ffmpeg: it blocks on write and waits. Nothing is thrown away.
        The same applies when nobody is connected at all — otherwise ffmpeg would burn through
        the video while no one watches and the remembered position would run ahead of the player.
        A live input cannot be held like that (its sockets time out), and a recording must keep
        running even with no viewers — and just as well when the only viewer is paused.
        """
        item = self.item
        live = bool(item and (item.live or (item.resolved and item.resolved.live)))
        while not self.clients and not live and not self.recording and not self._reason:
            self.last_data = time.monotonic()  # silence by design is not a hung ffmpeg
            await asyncio.sleep(0.25)

        high = int(self.hub.cfg["pause_queue_kb"]) * 1024
        low = max(high // 2, TS_PACKET * 256)
        announced, since = False, 0.0
        while self.clients and not self.recording:
            alive = [c for c in self.clients.values() if not c.closed]
            if not alive:
                break
            # Hysteresis. A paused player still pops one chunk before blocking again, so a
            # single threshold makes the queue oscillate around it: the hold is entered and
            # left several times a second and the journal fills with "stopped reading" /
            # "reading again". Start holding when every queue is full, resume only once some
            # player has drained to half.
            if any(client.queued_bytes < (low if self.stalled else high) for client in alive):
                break
            if not self.stalled:
                self.stalled = True
                since = time.monotonic()
                self._speed_samples.clear()
            elif (not announced and time.monotonic() - since > STALL_LOG_DELAY
                  and self.players_idle(STALL_LOG_DELAY)):
                # Only a player that is really not taking anything is worth a line. Holding
                # while it keeps draining the queue is ordinary flow control, not news.
                announced = True
                self.log("player stopped reading (paused?) — holding, nothing is lost")
            await asyncio.sleep(0.25)
        if self.stalled:
            self.stalled = False
            self.last_data = time.monotonic()
            if announced:
                self.log("player is reading again — resuming")

    async def _pump(self, proc) -> None:
        """Forward ffmpeg's output, but only in whole 188-byte TS packets."""
        buffer = b""
        while True:
            await self._wait_room()
            chunk = await proc.stdout.read(TS_PACKET * 128)
            if not chunk:
                return
            self.last_data = time.monotonic()
            buffer += chunk
            usable = len(buffer) // TS_PACKET * TS_PACKET
            if usable:
                self._broadcast(buffer[:usable])
                buffer = buffer[usable:]

    def _broadcast(self, data: bytes) -> None:
        now = time.monotonic()
        self.backlog.append((now, data))
        while self.backlog and now - self.backlog[0][0] > self.hub.cfg["backlog_sec"]:
            self.backlog.popleft()
        self.bytes_out += len(data)
        limit = int(self.hub.cfg["client_queue_mb"] * 1048576)
        for client in list(self.clients.values()):
            client.push(data, limit)

    async def _read_stderr(self, proc, item: Item) -> None:
        try:
            await self._stderr_loop(proc, item)
        except ValueError:  # a line longer than the pipe buffer; progress parsing is optional
            self.log("ffmpeg: stderr line too long, progress parsing disabled", "warn")

    async def _stderr_loop(self, proc, item: Item) -> None:
        digits = re.compile(r"0x[0-9a-fA-F]+|-?\d+")
        seen: dict[str, float] = {}
        async for raw in proc.stderr:
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            key, separator, value = line.partition("=")
            value = value.strip()
            progress = self.progress
            try:
                if separator and key == "out_time_us":
                    progress["out"] = max(0.0, int(value) / 1e6)
                    item.position = self._run_start + progress["out"]
                    if progress["out"] > 1:
                        self._round_played = True
                    if not self.stalled:
                        now = time.monotonic()
                        self._speed_samples.append((now, item.position))
                        while (len(self._speed_samples) > 2
                               and now - self._speed_samples[0][0] > SPEED_WINDOW):
                            self._speed_samples.popleft()
                elif separator and key == "speed":
                    progress["speed"] = float(value.rstrip("x"))
                elif separator and key == "bitrate":
                    progress["bitrate"] = float(value.replace("kbits/s", ""))
                elif separator and key == "fps":
                    progress["fps"] = float(value)
                elif separator and key == "frame":
                    progress["frame"] = int(value)
                elif separator and key == "drop_frames":
                    progress["drop"] = int(value)
                elif separator and key in ("progress", "stream_0_0_q", "total_size",
                                           "dup_frames", "out_time", "out_time_ms"):
                    pass
                else:
                    # Numbers inside the text change every time (Non-monotonic DTS …),
                    # so repeats are detected on the shape of the line. Several shapes may take
                    # turns, hence a table and not just the previous one.
                    shape, now = digits.sub("#", line)[:120], time.monotonic()
                    self.last_stderr = line
                    if self.recording and "slave muxer #1 failed" in line.lower():
                        self.message = "recording failed, people can keep watching: " + (
                            line.partition("failed:")[2].partition(", continuing")[0].strip() or line)
                        self.log(self.message, "error")
                    if now - seen.get(shape, float("-inf")) > 30:
                        self.log("ffmpeg: " + line[:180], "warn")
                        if len(seen) > 200:
                            seen.clear()
                        seen[shape] = now
            except ValueError:
                pass  # "N/A" and friends

    async def _watchdog(self, proc) -> None:
        """Two checks: nobody watching → pause; ffmpeg alive but silent → restart."""
        cfg = self.hub.cfg
        while True:
            await asyncio.sleep(2)
            if not self.clients and not self.recording:
                if time.monotonic() - self.empty_since > cfg["idle_timeout"]:
                    self._reason = "idle"
                    self.log(f"no players for {cfg['idle_timeout']}s — pausing at "
                             f"{fmt_time(self.item.position if self.item else 0)}")
                    await kill_process(proc)
                    return
                continue
            if self.stalled:
                continue
            quiet = time.monotonic() - self.last_data
            if quiet > cfg["data_timeout"]:
                self._reason = "error"
                self.message = f"ffmpeg produced nothing for {int(quiet)}s — restarting"
                self.log(self.message, "warn")
                await kill_process(proc)
                return

    # ───────────────────────────── serving a player ─────────────────────────────
    async def handle_client(self, reader, writer, ip: str, port: int, method: str, http: bool) -> None:
        # A HEAD probe answers 200 and starts nothing (players probe before playing).
        if method == "HEAD" and http and not self.manual_stop and self.state != "finished":
            writer.write(b"HTTP/1.0 200 OK\r\nContent-Type: video/mp2t\r\nCache-Control: no-cache\r\n"
                         b"Accept-Ranges: none\r\nConnection: close\r\n\r\n")
            await writer.drain()
            return
        if not self.active and self.items and not self.manual_stop and self.state != "finished":
            await self.start()

        if not self.active or self.state == "finished":
            if http:
                reason = ("Stream stopped by user" if self.manual_stop else
                          ("Stream finished" if self.state == "finished" else "Stream not running"))
                body = f"{reason} (press 's' in StreamHub to start)\n".encode()
                writer.write(b"HTTP/1.0 503 Service Unavailable\r\n"
                             b"Content-Type: text/plain; charset=utf-8\r\n"
                             b"Content-Length: %d\r\nConnection: close\r\n\r\n" % len(body) + body)
                await writer.drain()
            return

        client = None
        try:
            if http:
                writer.write(b"HTTP/1.0 200 OK\r\nContent-Type: video/mp2t\r\n"
                             b"Cache-Control: no-cache\r\nAccept-Ranges: none\r\n"
                             b"Connection: close\r\n\r\n")
            if method == "HEAD":
                await writer.drain()
                return
            client = Client(ip, port, writer)
            for _, chunk in self.backlog:  # fast start: the last couple of seconds
                client.queue.append(chunk)
                client.queued_bytes += len(chunk)
            self.clients[client.id] = client
            self.have_client.set()
            self.log(f"+ player {ip}:{port} on {self.path} ({len(self.clients)} total)")

            async def watch_disconnect():
                try:
                    while await reader.read(4096):
                        pass
                except Exception:  # noqa: BLE001
                    pass
                client.kick()

            watcher = asyncio.create_task(watch_disconnect())
            try:
                while not client.closed:
                    if not client.queue:
                        if client.eof or self.state == "finished":
                            break
                        client.event.clear()
                        await client.event.wait()
                        continue
                    chunk = client.queue.popleft()
                    client.queued_bytes -= len(chunk)
                    writer.write(chunk)
                    await asyncio.wait_for(writer.drain(), self.hub.cfg["stall_timeout"])
                    client.sent += len(chunk)
                    client.last_progress = time.monotonic()
            finally:
                watcher.cancel()
        except (ConnectionError, asyncio.TimeoutError, OSError):
            pass
        finally:
            if client:
                self.clients.pop(client.id, None)
                if not self.clients:
                    self.have_client.clear()
                    self.empty_since = time.monotonic()
                self.log(f"− player {ip}:{port}, sent {fmt_bytes(client.sent)} "
                         f"({len(self.clients)} left)")

    # ───────────────────────────── serialisation ─────────────────────────────
    def record_size(self) -> int:
        if not self.record_file:
            return 0
        try:
            return Path(self.record_file).stat().st_size
        except OSError:
            return 0

    def snapshot(self) -> dict:
        item = self.item
        return {
            "id": self.id, "name": self.name, "port": self.port, "path": self.path,
            "url": f"http://{lan_ip()}:{self.port}/{self.id}",
            "state": self.view_state, "quality": self.quality, "mode": self.mode,
            "output": self.output_info, "retries": self.retries, "error": self.message or None,
            "bytes_out": self.bytes_out,
            "repeat": self.repeat, "subtitles": self.subtitles,
            "recording": self.recording, "record_file": self.record_file,
            "record_bytes": self.record_size(),
            "clients": [{"ip": c.ip, "sent": c.sent, "kbps": round(c.rate * 8 / 1000),
                         "queue": c.queued_bytes, "dropped": c.dropped}
                        for c in self.clients.values()],
            "title": item.title if item else None,
            "live": bool(item and item.live),
            "pos": round(item.position, 1) if item else None,
            "duration": item.duration if item else None,
            "ffmpeg": {k: v for k, v in self.progress.items() if k != "out"},
            "speed": self.encode_speed(),
            "queue": [{"title": i.title, "url": i.url, "done": i.done, "error": i.error}
                      for i in self.items],
            "current": self.current,
        }

    def as_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "quality": self.quality, "mode": self.mode,
                "cur": self.current, "recording": self.recording,
                "repeat": self.repeat, "subtitles": self.subtitles,
                "items": [i.as_dict() for i in self.items]}
