"""The single HTTP server: MPEG-TS streams, M3U playlists, a web page, JSON and the control API.

Everything is served from one port so there is exactly one firewall rule to remember:

    /                   web page (browsers) or the first active stream (players)
    /1 /2 …             the streams themselves, as MPEG-TS
    /1.m3u              one-stream playlist (double-click opens VLC)
    /playlist.m3u       every stream
    /status /api/status JSON snapshot
    /metrics            Prometheus text format
    /api/…              control API (POST/DELETE, needs api_token)
"""
from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import re
import socket
from html import escape as html_escape
from pathlib import Path
from urllib.parse import parse_qs

from .config import MODE_LABEL, MODES, QUALITIES, normalise_quality, subtitle_codes
from .i18n import language, t
from .subtitles import choices as subtitle_choices
from .util import extract_urls, fmt_time, lan_ip

MAX_BODY = 64 * 1024


class BadRequest(ValueError):
    """The API was asked for something that makes no sense; the text goes back to the caller."""


WEB_DIR = Path(__file__).with_name("web")


def page_strings() -> dict[str, str]:
    """Everything the web page says, in the language of the interface."""
    return {
        "state_streaming": t("playing"), "state_paused": t("paused"),
        "state_noclients": t("no players"), "state_waiting": t("waiting for a player"),
        "state_idle": t("paused, nobody watching"), "state_resolving": t("getting links"),
        "state_retry": t("retrying"), "state_finished": t("finished"), "state_error": t("error"),
        "state_stopped": t("stopped"),
        "watch": t("Watch here"), "copy": t("Copy link"), "copied": t("Link copied"),
        "start": t("Start"), "stop": t("Stop"), "prev": t("Previous"), "next": t("Next in queue"),
        "record": t("Record"), "stop_rec": t("Stop recording"), "repeat": t("Repeat"),
        "quality": t("Quality"), "mode": t("Mode"), "subtitles": t("Subtitles"),
        "no_subtitles": t("No subtitles"), "add_link": t("+ Add link"), "del": t("Delete"),
        "new_stream": t("+ New stream from a link"), "queue": t("Queue"), "shuffle": t("Shuffle"),
        "players": t("Players"), "streams": t("Streams"), "live": t("live"), "close": t("Close"),
        "ask_link": t("Link to play (YouTube, Twitch, direct URL…)"),
        "sure": t("Delete this stream together with its queue?"),
        "empty": t("No streams yet — create one in the StreamHub window (key n or p)."),
        "lost": t("Connection lost"), "loading": t("loading…"), "ended": t("the stream has ended"),
        "failed": t("Playback failed"),
        "no_player": t("This browser cannot play the stream. Open the link in VLC instead."),
    }


def script_json(value) -> str:
    """JSON that is safe inside a <script> element."""
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")


def mpv_command(ip: str, port: int, stream_id: int) -> str:
    return (f"mpv --vo=xv --vd-lavc-fast --vd-lavc-skiploopfilter=nonref --framedrop=vo "
            f"--cache=yes --demuxer-readahead-secs=20 --demuxer-max-bytes=32MiB "
            f"--cache-pause-wait=3 http://{ip}:{port}/{stream_id}")


class HttpServer:
    """Owns the asyncio server socket and routes every request."""

    def __init__(self, hub):
        self.hub = hub
        self.server: asyncio.AbstractServer | None = None
        self.port = int(hub.cfg["base_port"])
        self.networks = self._parse_networks(hub.cfg)
        self.requested: tuple[str, int] | None = None

    def wanted(self) -> tuple[str, int]:
        """The address the configuration asks for; ``--port`` wins for this run without being saved."""
        cfg = self.hub.cfg
        return cfg["bind"], int(cfg.get("run_port") or cfg["base_port"])

    # ───────────────────────────── lifecycle ─────────────────────────────
    @staticmethod
    def _parse_networks(cfg) -> list:
        networks = []
        for net in cfg.get("allow_nets", []):
            try:
                networks.append(ipaddress.ip_network(net, strict=False))
            except ValueError:
                pass
        return networks

    def reload_config(self) -> None:
        self.networks = self._parse_networks(self.hub.cfg)

    @property
    def listening(self) -> bool:
        return self.server is not None

    async def start(self) -> None:
        if self.server is not None:
            return
        cfg = self.hub.cfg
        self.requested = self.wanted()
        base = self.requested[1]
        last_error = None
        for port in range(base, min(base + int(cfg["port_fallback"]), 65535) + 1):
            try:
                self.server = await asyncio.start_server(
                    self._on_client, cfg["bind"], port, limit=1 << 16)
                self.port = port
                extra = "" if port == base else f" ({base} was taken, took the next free one)"
                self.hub.log(f"HTTP server listening on {cfg['bind']}:{port}{extra} "
                             f"— paths /1, /2, /playlist.m3u")
                return
            except OSError as error:
                last_error = error
        self.hub.log(f"could not bind {base}..{base + cfg['port_fallback']}: "
                     f"{getattr(last_error, 'strerror', last_error)}", "error")

    async def close(self) -> None:
        if self.server:
            self.server.close()
            try:
                await asyncio.wait_for(self.server.wait_closed(), 3)
            except Exception:  # noqa: BLE001
                pass
            self.server = None

    # ───────────────────────────── helpers ─────────────────────────────
    def allowed(self, ip: str) -> bool:
        if not self.hub.cfg["lan_only"]:
            return True
        try:
            address = ipaddress.ip_address(ip.split("%")[0])
            if getattr(address, "ipv4_mapped", None):
                address = address.ipv4_mapped
            return any(address in net for net in self.networks)
        except ValueError:
            return False

    def _tune_socket(self, writer) -> None:
        """Keepalive plus a bounded send buffer.

        The buffer matters: by default the kernel happily swallows 1-2 MB for a player that is
        not reading. The data counts as "sent", our queues stay empty, and a paused player is
        only noticed ten seconds later — all of it encoded for nothing.
        """
        try:
            sock = writer.get_extra_info("socket")
            if sock is None:
                return
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            for name, value in (("TCP_KEEPIDLE", 30), ("TCP_KEEPINTVL", 10), ("TCP_KEEPCNT", 3)):
                if hasattr(socket, name):
                    sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), value)
            kilobytes = int(self.hub.cfg.get("socket_sndbuf_kb") or 0)
            if kilobytes:  # the kernel usually doubles what we ask for
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, kilobytes * 1024 // 2)
        except (OSError, ValueError):
            pass

    @staticmethod
    def _respond(writer, body: bytes, content_type: str = "text/plain; charset=utf-8",
                 status: str = "200 OK") -> None:
        writer.write(f"HTTP/1.0 {status}\r\nContent-Type: {content_type}\r\n".encode("latin1")
                     + b"Content-Length: %d\r\nConnection: close\r\n"
                       b"Cache-Control: no-store\r\n\r\n" % len(body) + body)

    def _json(self, writer, data, status: str = "200 OK") -> None:
        body = json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8")
        self._respond(writer, body, "application/json; charset=utf-8", status)

    # ───────────────────────────── payloads ─────────────────────────────
    def playlist(self, streams, host: str) -> bytes:
        lines = ["#EXTM3U"]
        for stream in streams:
            title = " ".join((stream.item.title if stream.item else stream.name).split())
            lines.append(f"#EXTINF:-1,Stream #{stream.id} "
                         f"({stream.quality}/{MODE_LABEL[stream.mode]}) — {title}")
            lines.append("#EXTVLCOPT:network-caching=3000")
            lines.append(f"http://{host}:{self.port}/{stream.id}")
        return ("\n".join(lines) + "\n").encode("utf-8")

    def index_html(self, host: str) -> bytes:
        cfg = self.hub.cfg
        first = min(self.hub.streams) if self.hub.streams else 1
        values = {
            "LANG": language(),
            "HOST": html_escape(f"http://{host}:{self.port}"),
            "METRICS": " · <a href=\"/metrics\">/metrics</a>" if cfg.get("metrics") else "",
            "MPV": html_escape(mpv_command(host, self.port, first)),
            "TOKEN": script_json((cfg.get("api_token") or "").strip()),
            "STRINGS": script_json(page_strings()),
            "QUALITIES": script_json(QUALITIES),
            "MODES": script_json(MODE_LABEL),
            "SUBTITLES": script_json(subtitle_choices(cfg)),
        }
        page = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        return re.sub(r"__([A-Z]+)__", lambda m: values.get(m[1], m[0]), page).encode("utf-8")

    @staticmethod
    def public_host(headers: dict) -> str:
        """The address links should use: the one the client itself came to.

        A machine with a VPN or docker has several, and lan_ip() can only guess. Localhost is no
        good on another machine, so there the guess is still better.
        """
        match = re.fullmatch(r"(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9._-]+)(?::\d+)?", headers.get("host", ""))
        host = match.group(1) if match else ""
        if not host or host.lower() in ("localhost", "[::1]") or host.startswith("127."):
            return lan_ip()
        return host

    def metrics(self) -> bytes:
        lines = [
            "# HELP streamhub_streams Number of configured streams",
            "# TYPE streamhub_streams gauge",
            f"streamhub_streams {len(self.hub.streams)}",
            "# HELP streamhub_clients Connected players per stream",
            "# TYPE streamhub_clients gauge",
            "# HELP streamhub_bytes_sent_total Bytes sent to players per stream",
            "# TYPE streamhub_bytes_sent_total counter",
            "# HELP streamhub_position_seconds Playback position of the current item",
            "# TYPE streamhub_position_seconds gauge",
            "# HELP streamhub_ffmpeg_speed Encoding speed reported by ffmpeg (1.0 = real time)",
            "# TYPE streamhub_ffmpeg_speed gauge",
            "# HELP streamhub_recording Whether the stream is being written to disk",
            "# TYPE streamhub_recording gauge",
            "# HELP streamhub_stream_state Current state, as a label",
            "# TYPE streamhub_stream_state gauge",
        ]
        for stream in sorted(self.hub.streams.values(), key=lambda s: s.id):
            tag = f'{{stream="{stream.id}"}}'
            item = stream.item
            lines += [
                f"streamhub_clients{tag} {len(stream.clients)}",
                f"streamhub_bytes_sent_total{tag} {stream.bytes_out}",
                f"streamhub_position_seconds{tag} {item.position if item else 0:.1f}",
                f"streamhub_ffmpeg_speed{tag} {stream.progress.get('speed') or 0:.3f}",
                f"streamhub_recording{tag} {1 if stream.recording else 0}",
                f'streamhub_stream_state{{stream="{stream.id}",state="{stream.view_state}"}} 1',
            ]
        return ("\n".join(lines) + "\n").encode("utf-8")

    # ───────────────────────────── control API ─────────────────────────────
    def _api_authorised(self, headers: dict, query: str) -> bool:
        token = (self.hub.cfg.get("api_token") or "").strip()
        if not token:
            return False
        given = headers.get("x-streamhub-token", "")
        if not given:
            given = parse_qs(query or "").get("token", [""])[0]
        return hmac.compare_digest(given.encode("utf-8", "replace"), token.encode("utf-8", "replace"))

    async def _handle_api(self, writer, method: str, path: str, query: str,
                          headers: dict, body: bytes) -> bool:
        """Returns True when the request was an API call (answered here)."""
        if not path.startswith("/api/"):
            return False
        hub = self.hub
        if method == "GET" and path in ("/api/status", "/api/streams"):
            self._json(writer, hub.status())
            return True
        if not self._api_authorised(headers, query):
            reason = ("api_token is empty in config.json — the control API is disabled"
                      if not (hub.cfg.get("api_token") or "").strip() else "bad or missing token")
            self._json(writer, {"error": reason}, "403 Forbidden")
            return True

        payload = {}
        if body:
            try:
                payload = json.loads(body.decode("utf-8", "replace")) or {}
            except ValueError:
                self._json(writer, {"error": "body is not valid JSON"}, "400 Bad Request")
                return True
        try:
            if not isinstance(payload, dict):
                raise BadRequest("body must be a JSON object")
            return await self._dispatch_api(writer, method, path, payload)
        except BadRequest as error:
            self._json(writer, {"error": str(error)}, "400 Bad Request")
            return True

    @staticmethod
    def _urls(payload: dict) -> list[str]:
        urls = payload.get("urls") or payload.get("url") or []
        urls = [urls] if isinstance(urls, str) else urls
        if not isinstance(urls, list):
            raise BadRequest("urls must be a list of links")
        found: list[str] = []
        for url in urls:
            text = str(url).strip()
            found += extract_urls(text) or ([text] if text.startswith("/") else [])
        if not found:
            raise BadRequest("no urls given")
        return found

    async def _dispatch_api(self, writer, method: str, path: str, payload: dict) -> bool:
        hub = self.hub
        if method == "POST" and path == "/api/streams":
            urls = self._urls(payload)
            quality, mode = hub.cfg["default_quality"], hub.cfg["default_mode"]
            preset = hub.cfg["presets"].get(str(payload.get("preset") or ""))
            if preset:
                quality, mode = preset["quality"], preset["mode"]
            if payload.get("mode") and payload["mode"] not in MODES:
                raise BadRequest(f"mode must be one of {', '.join(MODES)}")
            stream = hub.new_stream(urls, payload.get("quality") or quality,
                                    payload.get("mode") or mode, payload.get("name"))
            await stream.start()
            self._json(writer, {"ok": True, "stream": stream.snapshot()})
            return True

        match = re.match(r"^/api/streams/(\d+)(?:/([a-z]+))?$", path)
        if match:
            stream = hub.streams.get(int(match.group(1)))
            action = match.group(2)
            if stream is None:
                self._json(writer, {"error": "no such stream"}, "404 Not Found")
                return True
            if method == "DELETE" and not action:
                await hub.delete(stream)
                self._json(writer, {"ok": True})
                return True
            if method == "POST" and action:
                await self._run_action(stream, action, payload)
                hub.touch()
                self._json(writer, {"ok": True, "stream": stream.snapshot()})
                return True
            if method == "GET" and not action:
                self._json(writer, stream.snapshot())
                return True
        self._json(writer, {"error": "unknown endpoint"}, "404 Not Found")
        return True

    async def _run_action(self, stream, action: str, payload: dict) -> None:
        if action == "start":
            await stream.start()
        elif action == "stop":
            await stream.stop(manual=True)
        elif action == "skip":
            await stream.skip()
        elif action in ("prev", "previous"):
            await stream.previous()
        elif action == "restart":
            await stream.respawn()
        elif action == "record":
            await stream.set_recording(not stream.recording
                                       if "on" not in payload else bool(payload["on"]))
        elif action == "seek":
            try:
                delta = float(payload.get("delta", 60))
            except (TypeError, ValueError):
                raise BadRequest("delta must be a number of seconds") from None
            if delta != delta or abs(delta) > 1e6:
                raise BadRequest("delta must be a number of seconds")
            error = await stream.seek(delta)
            if error:
                raise BadRequest(error)
        elif action == "add":
            await self.hub.enqueue(stream, self._urls(payload))
        elif action == "shuffle":
            stream.queue_shuffle()
        elif action in ("jump", "remove"):
            index = payload.get("index")
            if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(stream.items):
                raise BadRequest("index must be the number of a queue item, starting from 0")
            if action == "jump":
                await stream.jump(index)
            elif stream.queue_remove(index) and stream.active:
                await stream.respawn()
        elif action == "set":
            await self._change(stream, payload)
        else:
            raise BadRequest(f"unknown action '{action}'")

    @staticmethod
    async def _change(stream, payload: dict) -> None:
        """Change settings of a stream; what is playing now restarts from the same place if needed."""
        before = (stream.quality, stream.mode, stream.subtitles)
        if "mode" in payload and payload["mode"] not in MODES:
            raise BadRequest(f"mode must be one of {', '.join(MODES)}")
        subtitles = str(payload.get("subtitles") or "")
        if subtitles and not subtitle_codes(subtitles):
            raise BadRequest("subtitles must be a language code such as ru, or empty")
        if "quality" in payload:
            stream.quality = normalise_quality(payload["quality"])
        if "mode" in payload:
            stream.mode = payload["mode"]
        if "subtitles" in payload:
            stream.subtitles = (subtitle_codes(subtitles) or [""])[0]
        if "repeat" in payload:
            stream.repeat = bool(payload["repeat"])
        if payload.get("name"):
            stream.name = str(payload["name"])[:60]
        if (stream.quality, stream.mode, stream.subtitles) != before:
            stream.drop_cache()
            if stream.proc is not None:
                await stream.respawn()

    # ───────────────────────────── request handling ─────────────────────────────
    async def _on_client(self, reader, writer) -> None:
        peer = writer.get_extra_info("peername") or ("?", 0)
        ip, port = peer[0], peer[1]
        if not self.allowed(ip):
            # Closing the socket silently looks like "server is down" in a player.
            self.hub.log(f"refused {ip}: not in allow_nets (lan_only)", "warn")
            try:
                body = (f"403: {ip} is not in allow_nets. Edit allow_nets or turn off lan_only.\n"
                        ).encode()
                self._respond(writer, body, status="403 Forbidden")
                await asyncio.wait_for(writer.drain(), 3)
            except Exception:  # noqa: BLE001
                pass
            writer.close()
            return
        self._tune_socket(writer)

        method, raw_path, http, headers = "GET", "/", False, {}
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
            lines = head.decode("latin1").split("\r\n")
            first = lines[0].split()
            if len(first) >= 2:
                method, raw_path, http = first[0].upper(), first[1], True
            for line in lines[1:]:
                key, separator, value = line.partition(":")
                if separator:
                    headers[key.strip().lower()] = value.strip()
        except Exception:  # noqa: BLE001
            pass

        path, _, query = raw_path.partition("?")
        body = b""
        try:
            length = min(int(headers.get("content-length", "0") or 0), MAX_BODY)
            if length:
                body = await asyncio.wait_for(reader.readexactly(length), 10)
        except (ValueError, asyncio.IncompleteReadError, asyncio.TimeoutError):
            body = b""

        host = self.public_host(headers)
        try:
            if await self._handle_api(writer, method, path, query, headers, body):
                await writer.drain()
                return

            if path == "/status":
                self._json(writer, self.hub.status())
                await writer.drain()
                return

            match = re.match(r"^/(?:stream/)?(\d+)/status$", path)
            if match:
                stream = self.hub.streams.get(int(match.group(1)))
                if stream:
                    self._json(writer, stream.snapshot())
                    await writer.drain()
                    return

            if path == "/metrics" and self.hub.cfg.get("metrics"):
                self._respond(writer, self.metrics(), "text/plain; version=0.0.4; charset=utf-8")
                await writer.drain()
                return

            if path in ("/playlist.m3u", "/playlist.m3u8", "/streams.m3u"):
                streams = sorted(self.hub.streams.values(), key=lambda s: s.id)
                self._respond(writer, self.playlist(streams, host), "audio/x-mpegurl; charset=utf-8")
                await writer.drain()
                return

            match = re.match(r"^/(?:stream/)?(\d+)\.m3u8?$", path)
            if match:
                stream = self.hub.streams.get(int(match.group(1)))
                if stream:
                    self._respond(writer, self.playlist([stream], host),
                                  "audio/x-mpegurl; charset=utf-8")
                    await writer.drain()
                    return

            if path == "/player.js":
                script = await asyncio.to_thread((WEB_DIR / "mpegts.js").read_bytes)
                self._respond(writer, script, "text/javascript; charset=utf-8")
                await writer.drain()
                return

            if path in ("/favicon.ico", "/robots.txt"):
                self._respond(writer, b"", status="404 Not Found")
                await writer.drain()
                return

            wants_html = "text/html" in headers.get("accept", "")
            if path in ("/index.html", "/ui", "/ui/") or (path in ("/", "") and wants_html):
                self._respond(writer, self.index_html(host), "text/html; charset=utf-8")
                await writer.drain()
                return

            target = None
            match = re.match(r"^/(?:stream/)?(\d+)(?:\.[a-zA-Z0-9]+)?(?:/|$)", path)
            if match:
                target = self.hub.streams.get(int(match.group(1)))
            elif path in ("/", ""):
                target = next((s for s in self.hub.streams.values() if s.active), None)
                if target is None:
                    target = next((s for s in self.hub.streams.values()
                                   if not s.manual_stop and s.state != "finished"), None)

            if target is None:
                available = ", ".join(f"/{sid}" for sid in sorted(self.hub.streams)) or "none yet"
                body = (f"No stream at '{path}'.\nAvailable: {available}\n"
                        f"Web page: http://{host}:{self.port}/index.html\n").encode()
                self._respond(writer, body, status="404 Not Found")
                await writer.drain()
                return

            await target.handle_client(reader, writer, ip, port, method, http)
        except (ConnectionError, asyncio.TimeoutError, OSError):
            pass
        finally:
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass


def describe_position(item) -> str:
    """Short "12:34 / 1:02:00" or "live 12:34" used by the web page and the TUI."""
    if item is None:
        return "—"
    if item.live:
        return "live " + fmt_time(item.position)
    return (f"{fmt_time(item.position)} / {fmt_time(item.duration)}"
            if item.duration else fmt_time(item.position))
