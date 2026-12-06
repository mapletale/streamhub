"""The hub: owns every stream, the HTTP server and the state file."""
from __future__ import annotations

import asyncio
import json
import shutil
import time

from . import __version__
from .config import RESOLVE_TTL, normalise_quality
from .ffmpeg import detect_pace
from .resolve import probe_playlist, probe_titles, resolve, version_age_days
from .stream import Item, Stream
from .util import CONFIG_DIR, STATE_FILE, is_playlist_url, lan_ip, short_version, tool_version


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
        if not any(shutil.which(runtime) for runtime in ("node", "deno", "bun")):
            self.log("no JavaScript runtime found: without node/deno yt-dlp cannot solve YouTube's "
                     "challenges and hits the bot check far more often. sudo apt install nodejs",
                     "warn")

    def apply_config(self, cfg: dict) -> None:
        from .resolve import reset_state
        self.cfg = cfg
        self.http.reload_config()
        reset_state()
        self.spawn(self._apply_async())

    async def _apply_async(self) -> None:
        self.pace = await detect_pace(self.cfg["ffmpeg"])
        if self.listening and self.port != int(self.cfg["base_port"]):
            self.log(f"port changed: {self.port} → {self.cfg['base_port']}, restarting the server")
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
        self.touch()
        self.spawn(self._after_add(stream, items))
        return items

    async def _after_add(self, stream: Stream, items: list[Item]) -> None:
        """Expand playlists, fetch titles and prepare only the item that is about to play.

        Resolving the whole queue up front is wasted work: direct URLs expire within minutes,
        and every extra request makes YouTube more suspicious.
        """
        if self.cfg["expand_playlists"]:
            for item in list(items):
                if not is_playlist_url(item.url) or item not in stream.items:
                    continue
                try:
                    entries = await probe_playlist(item.url, self.cfg, self.cfg["playlist_limit"])
                except Exception as error:  # noqa: BLE001
                    self.log(f"[#{stream.id}] could not expand '{item.url[:60]}': {error}", "warn")
                    continue
                if len(entries) <= 1:
                    continue
                index = stream.items.index(item)
                expanded = [Item(url, title) for url, title in entries]
                stream.items[index:index + 1] = expanded
                items += expanded
                if index < stream.current:
                    stream.current += len(expanded) - 1
                self.log(f"[#{stream.id}] playlist expanded: {len(expanded)} videos")
                self.touch()

        unnamed = [i for i in stream.items
                   if i in items and not i.has_title and str(i.url).startswith("http")]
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

        current = stream.item
        if current is not None and current.resolved is None:
            await self._prefetch(stream, current)

    async def _prefetch(self, stream: Stream, item: Item) -> None:
        try:
            resolved = await self.resolve(item.url, stream.quality,
                                          audio_only=(stream.mode == "audio"))
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001
            self.log(f"[#{stream.id}] could not prepare '{item.url[:60]}': {error}", "warn")
            return
        if item in stream.items:
            item.resolved, item.resolved_slot = resolved, stream.slot
            item.title, item.duration, item.live = resolved.title, resolved.duration, resolved.live
            self.touch()

    async def maintain(self) -> None:
        """Periodic housekeeping: prepare upcoming items of running streams, persist state."""
        if self._maintaining:
            return
        self._maintaining = True
        try:
            ahead = int(self.cfg["prefetch_ahead"])
            for stream in list(self.streams.values()):
                if not stream.active or ahead <= 0:
                    continue
                for index in range(stream.current + 1,
                                   min(len(stream.items), stream.current + 1 + ahead)):
                    item = stream.items[index]
                    if item.done or item.error:
                        continue
                    fresh = (item.resolved is not None and item.resolved_slot == stream.slot
                             and (item.resolved.local
                                  or time.time() - item.resolved.at < RESOLVE_TTL))
                    if not fresh:
                        await self._prefetch(stream, item)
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
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        for entry in data.get("streams", []):
            try:  # one broken record must not stop the program from starting
                stream = Stream(self, int(entry["id"]),
                                normalise_quality(entry.get("quality", "720p60")),
                                entry.get("mode", "auto"), entry.get("name"))
                stream.current = max(0, int(entry.get("cur", 0)))
                stream.recording = bool(entry.get("recording"))
                for raw in entry.get("items", []):
                    stream.items.append(Item.from_dict(raw))
            except (KeyError, TypeError, ValueError, AttributeError) as error:
                self.log(f"skipping a broken record in {STATE_FILE.name}: {error!r}", "warn")
                continue
            if stream.items and stream.current >= len(stream.items):
                stream.state = "finished"
            self.streams[stream.id] = stream
