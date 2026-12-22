# HTTP interface

Everything is served from one port (`base_port`, 8888 by default) and limited to `allow_nets`
while `lan_only` is on. Clients outside those networks get a `403` that says so, instead of a
silently dropped connection.

## Media

| Path | What it is |
|------|------------|
| `/1`, `/2`, … | the stream itself: MPEG-TS over HTTP/1.0, `Content-Type: video/mp2t` |
| `/stream/1`, `/1.ts` | the same thing, for players that insist on an extension |
| `/1.m3u`, `/1.m3u8` | one-stream playlist (a double click opens VLC) |
| `/playlist.m3u` | every stream, with `#EXTVLCOPT:network-caching=3000` |
| `/` | the web page for browsers; players without `text/html` in `Accept` get the first active stream |
| `/index.html` | always the web page |

A `HEAD` request answers `200` without starting anything — players probe before playing.
A stream that you stopped by hand, or that finished its queue, answers `503` with the reason
rather than starting itself again.

## Status

`GET /status`, `GET /api/status`

```json
{
  "version": "0.2.0",
  "port": 8888,
  "host": "192.168.1.50",
  "uptime": 3714,
  "streams": {
    "1": {
      "id": 1, "name": "NASA TV", "path": "/1", "url": "http://192.168.1.50:8888/1",
      "state": "streaming", "quality": "480p", "mode": "auto",
      "output": "video copy (h264 480p30) + audio opus→AAC 128k",
      "title": "NASA TV — live from the ISS", "live": true, "pos": 1830.4, "duration": null,
      "recording": false, "record_file": null, "record_bytes": 0,
      "bytes_out": 268435456, "retries": 0, "error": null,
      "ffmpeg": {"speed": 1.0, "bitrate": 1180.0, "fps": 30.0, "frame": 54900, "drop": 0},
      "clients": [{"ip": "192.168.1.60", "sent": 94000000, "kbps": 1176,
                   "queue": 32000, "dropped": 0}],
      "queue": [{"title": "…", "url": "…", "done": false, "error": null}],
      "current": 0
    }
  }
}
```

`GET /1/status` returns just that stream. States are `stopped`, `resolving`, `waiting`,
`streaming`, `paused` (player not reading), `noclients`, `idle`, `retry`, `finished`, `error`.

## Metrics

`GET /metrics` — Prometheus text format, when `metrics` is true:

```
streamhub_streams 3
streamhub_clients{stream="1"} 2
streamhub_bytes_sent_total{stream="1"} 268435456
streamhub_position_seconds{stream="1"} 1830.4
streamhub_ffmpeg_speed{stream="1"} 1.000
streamhub_recording{stream="1"} 0
streamhub_stream_state{stream="1",state="streaming"} 1
```

## Control API

Set `api_token` in the settings to switch it on; the buttons on the web page appear at the same
time. Pass the token as `X-StreamHub-Token: <token>` or `?token=<token>`.

Without a token every write returns `403` and explains which of the two cases it is (no token
configured, or a wrong one).

| Method | Path | Body | Effect |
|--------|------|------|--------|
| `POST` | `/api/streams` | `{"urls": ["…"], "quality": "480p", "mode": "auto", "preset": "netbook", "name": "…"}` | create a stream and start it |
| `POST` | `/api/streams/<id>/start` | — | start |
| `POST` | `/api/streams/<id>/stop` | — | stop (and block auto-start by players) |
| `POST` | `/api/streams/<id>/skip` | — | next queue item |
| `POST` | `/api/streams/<id>/prev` | — | previous item |
| `POST` | `/api/streams/<id>/restart` | — | restart the current item with fresh links |
| `POST` | `/api/streams/<id>/record` | `{}` toggles, `{"on": true}` forces | recording on/off |
| `POST` | `/api/streams/<id>/seek` | `{"delta": -60}` | seek within the item |
| `POST` | `/api/streams/<id>/add` | `{"urls": ["…"]}` | add links to the queue |
| `POST` | `/api/streams/<id>/jump` | `{"index": 3}` | play this queue item (counted from 0) |
| `POST` | `/api/streams/<id>/remove` | `{"index": 3}` | remove a queue item |
| `POST` | `/api/streams/<id>/shuffle` | — | shuffle what comes after the current item |
| `POST` | `/api/streams/<id>/set` | any of `quality`, `mode`, `subtitles`, `repeat`, `name` | change settings; what is playing continues from the same place |
| `GET` | `/api/streams/<id>` | — | that stream's snapshot |
| `DELETE` | `/api/streams/<id>` | — | delete the stream and its queue |

Every write answers `{"ok": true, "stream": {…}}` with the snapshot after the change. A request that
makes no sense is answered with `400` and `{"error": "…"}`.

```bash
TOKEN=secret HOST=192.168.1.50:8888
curl -s -X POST -H "X-StreamHub-Token: $TOKEN" -H 'Content-Type: application/json' \
     -d '{"urls":["https://www.youtube.com/watch?v=..."],"preset":"netbook"}' \
     "http://$HOST/api/streams"
curl -s -X POST -H "X-StreamHub-Token: $TOKEN" "http://$HOST/api/streams/1/record"
curl -s "http://$HOST/status" | jq '.streams["1"].state'
```

## A note on security

This is a tool for your own network. The token is a convenience lock, not a security boundary:
it travels in plain HTTP, and the web page hands it to every browser that loads the page. Keep
`lan_only` on, do not forward the port, and if you need it from outside, put it behind a VPN
(WireGuard, Tailscale) or a reverse proxy with TLS and real authentication.
