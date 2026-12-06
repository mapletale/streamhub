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
import ipaddress
import json
import re
import socket
from html import escape as html_escape

from .config import MODE_LABEL
from .util import fmt_time, lan_ip

MAX_BODY = 64 * 1024

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>StreamHub</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
 :root {{ color-scheme: dark light; --bg:#15171c; --fg:#dfe3ea; --dim:#8b93a1; --line:#2a2f38;
          --card:#1b1f27; --accent:#6cb6ff; --ok:#5fd97a; --warn:#e3c171; --err:#ff7b72; }}
 @media (prefers-color-scheme: light) {{
   :root {{ --bg:#f6f7f9; --fg:#1d2128; --dim:#5d6672; --line:#dfe3e8; --card:#fff; --accent:#0969da; }} }}
 * {{ box-sizing: border-box }}
 body {{ background:var(--bg); color:var(--fg); margin:0; padding:18px;
        font:15px/1.5 system-ui,Segoe UI,DejaVu Sans,sans-serif }}
 header {{ display:flex; align-items:baseline; gap:12px; flex-wrap:wrap; margin-bottom:14px }}
 h1 {{ font-size:20px; margin:0 }} .dim {{ color:var(--dim) }}
 a {{ color:var(--accent); text-decoration:none }} a:hover {{ text-decoration:underline }}
 .grid {{ display:grid; gap:12px; grid-template-columns:repeat(auto-fill,minmax(330px,1fr)) }}
 .card {{ background:var(--card); border:1px solid var(--line); border-radius:10px; padding:12px 14px }}
 .row {{ display:flex; align-items:center; gap:8px; flex-wrap:wrap }}
 .badge {{ font-size:12px; padding:2px 8px; border-radius:999px; border:1px solid var(--line) }}
 .on {{ color:var(--ok) }} .warn {{ color:var(--warn) }} .err {{ color:var(--err) }}
 .title {{ font-weight:600; margin:6px 0 2px; overflow-wrap:anywhere }}
 .bar {{ height:6px; background:var(--line); border-radius:3px; overflow:hidden; margin:8px 0 4px }}
 .bar i {{ display:block; height:100%; background:var(--accent) }}
 code {{ background:var(--line); padding:2px 6px; border-radius:4px; font-size:13px;
         overflow-wrap:anywhere }}
 button {{ font:inherit; font-size:13px; padding:4px 10px; border-radius:6px; cursor:pointer;
           border:1px solid var(--line); background:transparent; color:var(--fg) }}
 button:hover {{ border-color:var(--accent); color:var(--accent) }}
 footer {{ margin-top:18px; color:var(--dim) }}
 .rec {{ color:var(--err); font-weight:600 }}
</style></head><body>
<header><h1>StreamHub</h1><span class="dim" id="sub">{host}</span></header>
<div class="grid" id="grid"></div>
<noscript><p>JavaScript is off — use <a href="/playlist.m3u">/playlist.m3u</a> or
<a href="/status">/status</a>.</p></noscript>
<footer>
 <p>All streams: <a href="/playlist.m3u">/playlist.m3u</a> · JSON: <a href="/status">/status</a>{metrics}</p>
 <p class="dim">On a weak machine: <code>{mpv}</code></p>
</footer>
<script>
const TOKEN = {token};
const states = {{streaming:["playing","on"],paused:["paused","warn"],noclients:["idle","dim"],
 waiting:["waiting for a player","dim"],idle:["paused, nobody watching","warn"],
 resolving:["resolving","warn"],retry:["retrying","warn"],finished:["finished","dim"],
 error:["error","err"],stopped:["stopped","dim"]}};
function fmt(s) {{ if (s==null) return ""; s=Math.max(0,Math.floor(s));
 const h=Math.floor(s/3600),m=Math.floor(s%3600/60),x=s%60;
 return h? `${{h}}:${{String(m).padStart(2,"0")}}:${{String(x).padStart(2,"0")}}`
         : `${{m}}:${{String(x).padStart(2,"0")}}`; }}
function mb(n) {{ return (n/1048576).toFixed(1)+" MB"; }}
async function act(id, what) {{
  await fetch(`/api/streams/${{id}}/${{what}}`, {{method:"POST",
    headers: TOKEN ? {{"X-StreamHub-Token": TOKEN}} : {{}}}});
  setTimeout(refresh, 250);
}}
async function addUrl() {{
  const url = prompt("Link to play (YouTube, Twitch, direct URL…)");
  if (!url) return;
  await fetch("/api/streams", {{method:"POST", headers: Object.assign({{"Content-Type":"application/json"}},
    TOKEN ? {{"X-StreamHub-Token": TOKEN}} : {{}}), body: JSON.stringify({{urls:[url]}})}});
  setTimeout(refresh, 400);
}}
function card(s) {{
  const [label, cls] = states[s.state] || [s.state, "dim"];
  const pos = s.live ? "live " + fmt(s.pos) : (s.duration ? fmt(s.pos)+" / "+fmt(s.duration) : fmt(s.pos));
  const pct = (s.duration && s.pos) ? Math.min(100, 100*s.pos/s.duration) : 0;
  const ctl = TOKEN ? `<div class="row" style="margin-top:10px">
      <button onclick="act(${{s.id}},'start')">start</button>
      <button onclick="act(${{s.id}},'stop')">stop</button>
      <button onclick="act(${{s.id}},'skip')">next</button>
      <button onclick="act(${{s.id}},'record')">${{s.recording ? "stop rec" : "record"}}</button>
    </div>` : "";
  return `<div class="card">
    <div class="row"><b>#${{s.id}}</b><span class="badge ${{cls}}">${{label}}</span>
      <span class="dim">${{s.quality}} · ${{s.mode}}</span>
      <span class="dim">${{s.clients.length}} player(s)</span>
      ${{s.recording ? '<span class="rec">● REC '+mb(s.record_bytes)+'</span>' : ''}}</div>
    <div class="title">${{(s.title||s.name||"").replace(/[<>&]/g,"")}}</div>
    ${{s.duration ? `<div class="bar"><i style="width:${{pct}}%"></i></div>` : ""}}
    <div class="dim">${{pos}}${{s.error ? ' · <span class="err">'+s.error.replace(/[<>&]/g,"")+'</span>' : ''}}</div>
    <div class="row" style="margin-top:8px">
      <a href="${{s.path}}">${{s.path}}</a> · <a href="${{s.path}}.m3u">m3u</a>
      <button onclick="navigator.clipboard.writeText('${{s.url}}')">copy link</button></div>
    ${{ctl}}</div>`;
}}
async function refresh() {{
  try {{
    const r = await fetch("/status", {{cache:"no-store"}});
    const d = await r.json();
    const list = Object.values(d.streams).sort((a,b)=>a.id-b.id);
    document.getElementById("sub").textContent =
      `http://${{d.host}}:${{d.port}} · ${{list.length}} stream(s) · v${{d.version}}`;
    document.getElementById("grid").innerHTML = list.length ? list.map(card).join("")
      : '<p class="dim">No streams yet — create one in the StreamHub window (key n or p).</p>'
        + (TOKEN ? '<p><button onclick="addUrl()">+ add a link</button></p>' : '');
    if (TOKEN && list.length) document.getElementById("grid").insertAdjacentHTML("beforeend",
      '<div class="card"><button onclick="addUrl()">+ new stream from a link</button></div>');
  }} catch (e) {{ document.getElementById("sub").textContent = "connection lost"; }}
}}
refresh(); setInterval(refresh, 3000);
</script></body></html>"""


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
        base = int(cfg["base_port"])
        last_error = None
        for port in range(base, base + int(cfg["port_fallback"]) + 1):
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
            title = stream.item.title if stream.item else stream.name
            lines.append(f"#EXTINF:-1,Stream #{stream.id} "
                         f"({stream.quality}/{MODE_LABEL[stream.mode]}) — {title}")
            lines.append("#EXTVLCOPT:network-caching=3000")
            lines.append(f"http://{host}:{self.port}/{stream.id}")
        return ("\n".join(lines) + "\n").encode("utf-8")

    def index_html(self, host: str) -> bytes:
        token = self.hub.cfg.get("api_token") or ""
        first = min(self.hub.streams) if self.hub.streams else 1
        page = PAGE.format(
            host=html_escape(f"http://{host}:{self.port}"),
            metrics=" · <a href=\"/metrics\">/metrics</a>" if self.hub.cfg.get("metrics") else "",
            mpv=html_escape(mpv_command(host, self.port, first)),
            token=json.dumps(token),
        )
        return page.encode("utf-8")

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
            match = re.search(r"(?:^|&)token=([^&]+)", query or "")
            given = match.group(1) if match else ""
        return given == token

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

        if method == "POST" and path == "/api/streams":
            urls = payload.get("urls") or ([payload["url"]] if payload.get("url") else [])
            urls = [str(u).strip() for u in urls if str(u).strip()]
            if not urls:
                self._json(writer, {"error": "no urls given"}, "400 Bad Request")
                return True
            quality, mode = hub.cfg["default_quality"], hub.cfg["default_mode"]
            preset = hub.cfg["presets"].get(str(payload.get("preset") or ""))
            if preset:
                quality, mode = preset["quality"], preset["mode"]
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

    @staticmethod
    async def _run_action(stream, action: str, payload: dict) -> None:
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
            await stream.seek(float(payload.get("delta", 60)))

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

        host = lan_ip()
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
