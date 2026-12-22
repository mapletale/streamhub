"""The hub: owns every stream, the HTTP server and the state file."""
from __future__ import annotations

import asyncio
import json
import time

from . import __version__
from .config import RESOLVE_TTL, normalise_quality, subtitle_codes
from .ffmpeg import detect_pace
from .resolve import probe_playlist, probe_titles, resolve, version_age_days
from .stream import Item, Stream
from .util import (
    CONFIG_DIR,
    STATE_FILE,
    is_playlist_url,
    keep_broken_copy,
    lan_ip,
    short_version,
    tool_version,
    video_id,
)

PREFETCH_BEFORE_END = 90.0  # prepare the next item this long before the current one ends
PREFETCH_PAUSE = 60.0       # after a failed attempt to prepare an item, leave it alone this long
SAVE_POSITION_EVERY = 30.0  # seconds; a power cut should not cost more than this

class Hub:
    def __init__(self, cfg: dict, log):
        from .server import HttpServer  # imported here to keep the module graph acyclic
        self.cfg = cfg
        self._log = log
        self.streams: dict[int, Stream] = {}
        self.semaphore = asyncio.Semaphore(2)
        self.pace: list[str] = ["-re"]
        self.http = HttpServer(self)
        self.started_at = time.time()
        self._background: set[asyncio.Task] = set()
        self._dirty = False
        self._maintaining = False
        self._last_sample = time.monotonic()
        self._last_position_save = time.monotonic()

    # ───────────────────────────── plumbing ─────────────────────────────
    @property
    def port(self) -> int:
        return self.http.port

    @property
    def listening(self) -> bool:
        return self.http.listening

    def log(self, message: str, level: str = "info") -> None:
        self._log(message, level)

    def touch(self) -> None:
        self._dirty = True

    def spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        return task

    def sample_rates(self) -> None:
        """Measure how fast each player reads since the previous call."""
        now = time.monotonic()
        delta = max(0.2, now - self._last_sample)
        self._last_sample = now
        for stream in self.streams.values():
            for client in stream.clients.values():
                client.rate = (client.sent - client.last_sent) / delta
                client.last_sent = client.sent
            stream.out_rate = sum(client.rate for client in stream.clients.values())

    async def ensure_server(self) -> None:
        await self.http.start()

    async def close_server(self) -> None:
        await self.http.close()

    async def setup(self) -> None:
        """Slow checks, run once the interface is already on screen."""
        self.pace = await detect_pace(self.cfg["ffmpeg"])
        self.log(f"ffmpeg: {short_version(await tool_version(self.cfg['ffmpeg']))} "
                 f"· pacing: {' '.join(self.pace)}")
        version = await tool_version(self.cfg["ytdlp"])
        age = version_age_days(version)
        self.log(f"yt-dlp: {version}" + (f" · {age} days old" if age is not None else ""))
        stale = int(self.cfg.get("ytdlp_stale_days") or 0)
        if age is not None and stale and age > stale:
            if self.cfg.get("ytdlp_auto_update"):
                from .maintenance import update_ytdlp
                await update_ytdlp(self.cfg, self.log)
            else:
                self.log(f"yt-dlp is older than {stale} days — that is the usual reason YouTube "
                         f"starts asking you to confirm you are not a bot. Press u to update", "warn")
        from .maintenance import js_runtime
        runtime = await js_runtime()
        if runtime is None:
            self.log("no JavaScript runtime found: yt-dlp needs one for YouTube. Press u → 'Own copy', "
                     "it brings its own", "warn")
        elif not runtime[2]:
            self.log(f"{runtime[0]} {runtime[1]} is too old for yt-dlp, it will be ignored. Press u → "
                     "'Own copy', it brings its own JavaScript runtime", "warn")

    def apply_config(self, cfg: dict) -> None:
        from .resolve import reset_state
        self.cfg = cfg
        self.http.reload_config()
        reset_state()
        self.spawn(self._apply_async())

    async def _apply_async(self) -> None:
        self.pace = await detect_pace(self.cfg["ffmpeg"])
        # Compare with what was asked for, not with the port in use: when 8888 was taken and we
        # moved to 8889, saving any setting used to restart the server for nothing.
        if self.listening and self.http.requested != self.http.wanted():
            bind, port = self.http.wanted()
            self.log(f"address changed: {bind}:{port}, restarting the server")
            await self.close_server()
            await self.ensure_server()

    def status(self) -> dict:
        return {"version": __version__, "port": self.port, "host": lan_ip(),
                "uptime": int(time.time() - self.started_at),
                "streams": {s.id: s.snapshot()
                            for s in sorted(self.streams.values(), key=lambda x: x.id)}}

    # ───────────────────────────── streams ─────────────────────────────
    async def resolve(self, url: str, quality, audio_only: bool = False, log=None):
        async with self.semaphore:
            return await resolve(url, quality, self.cfg, audio_only=audio_only, log=log)

    def new_stream(self, urls: list[str], quality, mode: str, name: str | None = None) -> Stream:
        stream_id = 1
        while stream_id in self.streams:  # lowest free number
            stream_id += 1
        stream = Stream(self, stream_id, quality, mode, name)
        self.streams[stream.id] = stream
        self.add_urls(stream, urls)
        return stream

    def add_urls(self, stream: Stream, urls: list[str],
                 titles: dict[str, str] | None = None) -> list[Item]:
        items = []
        for url in urls:
            item = Item(url, (titles or {}).get(url))
            stream.items.append(item)
            items.append(item)
            if self.cfg["expand_playlists"] and is_playlist_url(url):
                item.ready.clear()
        self.touch()
        self.spawn(self._after_add(stream, items))
        return items

    async def enqueue(self, stream: Stream, urls: list[str]) -> list[Item]:
        """Add links; a stream that had already finished its queue carries on with them."""
        finished = stream.state == "finished"
        items = self.add_urls(stream, urls)
        if finished and items:
            await stream.start(reset_finished=False)
        return items

    async def _after_add(self, stream: Stream, items: list[Item]) -> None:
        """Expand playlists, fetch titles and prepare only the item that is about to play.

        Resolving the whole queue up front is wasted work: direct URLs expire within minutes,
        and every extra request makes YouTube more suspicious.
        """
        for item in list(items):
            if item.ready.is_set():
                continue
            try:
                await self._expand(stream, item, items)
            finally:
                item.ready.set()

        # The item about to play gets its title together with its links: one request, not two.
        current = stream.item
        upcoming = current in items and stream.id in self.streams
        unnamed = [i for i in items
                   if i in stream.items and not i.has_title and str(i.url).startswith("http")
                   and not (upcoming and i is current)]
        if unnamed:
            try:
                titles = await probe_titles([i.url for i in unnamed], self.cfg)
            except Exception:  # noqa: BLE001
                titles = {}
            for item in unnamed:
                if titles.get(item.url):
                    item.title = titles[item.url]
            if titles:
                self.touch()

        if upcoming and current is stream.item and current.resolved is None:
            await self._prefetch(stream, current)

    async def _expand(self, stream: Stream, item: Item, items: list[Item]) -> None:
        """Replace a playlist link in the queue with its videos."""
        try:
            entries = await probe_playlist(item.url, self.cfg, self.cfg["playlist_limit"])
        except Exception as error:  # noqa: BLE001
            self.log(f"[#{stream.id}] could not expand '{item.url[:60]}': {error}", "warn")
            return
        if not entries or item not in stream.items:
            return
        # "watch?v=X&list=Y" means "start from X", not from the top of the list.
        wanted, start = video_id(item.url), 0
        if wanted:
            start = next((n for n, (url, _) in enumerate(entries) if video_id(url) == wanted), -1)
            if start < 0:  # further down than playlist_limit
                entries.insert(0, (f"https://www.youtube.com/watch?v={wanted}", ""))
                start = 0
        index = stream.items.index(item)
        expanded = [Item(url, title) for url, title in entries]
        stream.items[index:index + 1] = expanded
        items += expanded
        if index < stream.current:
            stream.current += len(expanded) - 1
        elif index == stream.current:
            stream.current += start
        self.log(f"[#{stream.id}] playlist expanded: {len(expanded)} videos")
        self.touch()

    async def _prefetch(self, stream: Stream, item: Item) -> None:
        try:
            resolved = await self.resolve(item.url, stream.quality,
                                          audio_only=(stream.mode == "audio"))
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001
            self.log(f"[#{stream.id}] could not prepare '{item.url[:60]}': {error}", "warn")
            item.no_prefetch_before = time.monotonic() + PREFETCH_PAUSE
            return
        if item in stream.items:
            item.resolved, item.resolved_slot = resolved, stream.slot
            item.title, item.duration, item.live = resolved.title, resolved.duration, resolved.live
            self.touch()

    @staticmethod
    def _ends_soon(stream: Stream) -> bool:
        """Links live for RESOLVE_TTL seconds, so fetching them earlier only annoys YouTube.

        They used to be refreshed every 150 seconds for as long as the current video played.
        """
        item = stream.item
        if item is None or item.live or not item.duration:
            return False
        return item.duration - item.position < PREFETCH_BEFORE_END

    async def maintain(self) -> None:
        """Periodic housekeeping: prepare upcoming items of running streams, persist state."""
        if self._maintaining:
            return
        self._maintaining = True
        try:
            ahead = int(self.cfg["prefetch_ahead"])
            for stream in list(self.streams.values()):
                if not stream.active or ahead <= 0 or not self._ends_soon(stream):
                    continue
                for index in range(stream.current + 1,
                                   min(len(stream.items), stream.current + 1 + ahead)):
                    item = stream.items[index]
                    if (item.done or item.error or not item.ready.is_set()
                            or time.monotonic() < item.no_prefetch_before):
                        continue
                    fresh = (item.resolved is not None and item.resolved_slot == stream.slot
                             and (item.resolved.local
                                  or time.time() - item.resolved.at < RESOLVE_TTL))
                    if not fresh:
                        await self._prefetch(stream, item)
            now = time.monotonic()
            if (now - self._last_position_save > SAVE_POSITION_EVERY
                    and any(stream.proc is not None for stream in self.streams.values())):
                self._last_position_save = now
                self.touch()
            self.save()
        finally:
            self._maintaining = False

    async def delete(self, stream: Stream) -> None:
        await stream.stop(manual=True)
        self.streams.pop(stream.id, None)
        self.touch()
        self.save()

    async def shutdown(self) -> None:
        self.save(force=True)
        for task in list(self._background):  # background yt-dlp calls must not outlive us
            task.cancel()
        await asyncio.gather(*[s.stop() for s in self.streams.values()], return_exceptions=True)
        await self.close_server()

    # ───────────────────────────── persistence ─────────────────────────────
    def save(self, force: bool = False) -> None:
        if not (self._dirty or force):
            return
        data = {"version": __version__,
                "streams": [s.as_dict() for s in sorted(self.streams.values(), key=lambda x: x.id)]}
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            tmp = STATE_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(STATE_FILE)
            self._dirty = False
        except OSError as error:
            self.log(f"could not write {STATE_FILE.name}: {error}", "warn")

    def load(self) -> None:
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as error:
            backup = keep_broken_copy(STATE_FILE)
            self.log(f"{STATE_FILE.name} could not be read ({error}), starting with no streams"
                     + (f"; the file is kept as {backup.name}" if backup else ""), "warn")
            return
        if not isinstance(data, dict) or not isinstance(data.get("streams"), list):
            return
        for entry in data["streams"]:
            try:  # one broken record must not stop the program from starting
                stream = Stream(self, int(entry["id"]),
                                normalise_quality(entry.get("quality", "720p60")),
                                entry.get("mode", "auto"), entry.get("name"))
                stream.current = max(0, int(entry.get("cur", 0)))
                stream.recording = bool(entry.get("recording"))
                stream.repeat = bool(entry.get("repeat"))
                stream.subtitles = (subtitle_codes(entry.get("subtitles")) or [""])[0]
                for raw in entry.get("items", []):
                    stream.items.append(Item.from_dict(raw))
            except (KeyError, TypeError, ValueError, AttributeError) as error:
                self.log(f"skipping a broken record in {STATE_FILE.name}: {error!r}", "warn")
                continue
            if stream.items and stream.current >= len(stream.items):
                stream.state = "finished"
            self.streams[stream.id] = stream
