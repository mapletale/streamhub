import asyncio
import json
import socket

import pytest

from streamhub.hub import Hub
from streamhub.server import HttpServer


def silent(*_args, **_kwargs) -> None:
    pass


async def request(port: int, path: str, method: str = "GET", accept: str | None = None,
                  token: str | None = None, body: str | None = None, timeout: float = 5) -> str:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    head = f"{method} {path} HTTP/1.0\r\nHost: test\r\n"
    if accept:
        head += f"Accept: {accept}\r\n"
    if token:
        head += f"X-StreamHub-Token: {token}\r\n"
    payload = (body or "").encode()
    if payload:
        head += f"Content-Type: application/json\r\nContent-Length: {len(payload)}\r\n"
    writer.write(head.encode() + b"\r\n" + payload)
    await writer.drain()
    try:
        data = await asyncio.wait_for(reader.read(200_000), timeout)
    except asyncio.TimeoutError:
        data = b"<timeout>"
    writer.close()
    return data.decode("utf-8", "replace")


def body_of(response: str) -> str:
    return response.split("\r\n\r\n", 1)[1] if "\r\n\r\n" in response else response


@pytest.fixture
async def hub(cfg):
    instance = Hub(cfg, silent)
    await instance.ensure_server()
    stream = instance.new_stream(["/tmp/streamhub-does-not-exist.mp4"], "480p", "auto", "Demo")
    stream.items[0].title = "Test video"
    stream.items[0].duration = 120
    stream.items[0].position = 30
    stream.state = "streaming"
    yield instance
    await instance.shutdown()


async def test_status_json(hub):
    response = await request(hub.port, "/status")
    assert "200 OK" in response
    data = json.loads(body_of(response))
    assert data["port"] == hub.port
    assert data["streams"]["1"]["title"] == "Test video"


async def test_per_stream_status(hub):
    data = json.loads(body_of(await request(hub.port, "/1/status")))
    assert data["id"] == 1 and data["quality"] == "480p"


async def test_playlists(hub):
    everything = await request(hub.port, "/playlist.m3u")
    assert "#EXTM3U" in everything and f":{hub.port}/1" in everything
    assert "network-caching" in everything
    single = body_of(await request(hub.port, "/1.m3u"))
    assert single.count("http://") == 1


async def test_web_page_and_legacy_root(hub):
    page = await request(hub.port, "/", accept="text/html,*/*")
    assert "<!doctype html>" in page and "StreamHub" in page
    assert "/metrics" in page  # metrics are on by default
    assert "<!doctype html>" in await request(hub.port, "/index.html", accept="*/*")
    # a player (no text/html in Accept) is routed to the stream itself
    player = await request(hub.port, "/", accept="*/*", timeout=2)
    assert "503" in player or "video/mp2t" in player


async def test_metrics(hub):
    text = await request(hub.port, "/metrics")
    assert "streamhub_streams 1" in text
    assert 'streamhub_stream_state{stream="1",state=' in text
    assert "streamhub_recording{stream=\"1\"} 0" in text


async def test_unknown_path_explains_itself(hub):
    response = await request(hub.port, "/42")
    assert "404" in response and "Available: /1" in response


async def test_lan_only_answers_403(hub):
    hub.http.networks = [__import__("ipaddress").ip_network("10.0.0.0/8")]
    response = await request(hub.port, "/status")
    assert "403" in response and "allow_nets" in response


async def test_api_is_read_only_without_a_token(hub):
    readable = json.loads(body_of(await request(hub.port, "/api/status")))
    assert "streams" in readable
    denied = await request(hub.port, "/api/streams/1/stop", method="POST")
    assert "403" in denied and "api_token" in denied


async def test_api_control_with_a_token(hub):
    hub.cfg["api_token"] = "secret"
    assert "403" in await request(hub.port, "/api/streams/1/stop", method="POST", token="wrong")

    stopped = await request(hub.port, "/api/streams/1/stop", method="POST", token="secret")
    assert '"ok": true' in stopped.lower()
    assert hub.streams[1].manual_stop is True

    created = await request(hub.port, "/api/streams", method="POST", token="secret",
                            body=json.dumps({"urls": ["/tmp/streamhub-missing.mp4"],
                                             "quality": "360p", "mode": "audio"}))
    data = json.loads(body_of(created))
    assert data["stream"]["quality"] == "360p" and data["stream"]["mode"] == "audio"

    recording = json.loads(body_of(await request(
        hub.port, f"/api/streams/{data['stream']['id']}/record", method="POST", token="secret")))
    assert recording["stream"]["recording"] is True

    removed = await request(hub.port, f"/api/streams/{data['stream']['id']}",
                            method="DELETE", token="secret")
    assert '"ok": true' in removed.lower()
    assert len(hub.streams) == 1

    assert "404" in await request(hub.port, "/api/streams/99/stop", method="POST", token="secret")
    assert "400" in await request(hub.port, "/api/streams", method="POST", token="secret",
                                  body="{}")


async def test_port_fallback(cfg):
    blocker = socket.socket()
    blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    blocker.bind(("0.0.0.0", cfg["base_port"]))
    blocker.listen(1)
    hub = Hub(cfg, silent)
    try:
        await hub.ensure_server()
        assert hub.port == cfg["base_port"] + 1
    finally:
        await hub.shutdown()
        blocker.close()


async def test_bind_failure_is_reported(cfg):
    cfg["port_fallback"] = 0
    messages = []
    hub = Hub(cfg, lambda m, level="info": messages.append((level, m)))
    blocker = socket.socket()
    blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    blocker.bind(("0.0.0.0", cfg["base_port"]))
    blocker.listen(1)
    try:
        await hub.ensure_server()
        assert not hub.listening
        assert any(level == "error" for level, _ in messages)
    finally:
        blocker.close()


def test_page_template_is_valid(cfg):
    stub = type("StubHub", (), {"cfg": cfg, "streams": {}})()
    server = HttpServer(stub)
    server.port = 8888
    page = server.index_html("10.0.0.1").decode()
    assert "{{" not in page and "StreamHub" in page
    assert "const TOKEN = \"\";" in page


async def api(hub, path, body=None, method="POST"):
    hub.cfg["api_token"] = "secret"
    answer = await request(hub.port, f"/api/streams{path}", method=method, token="secret",
                           body=None if body is None else json.dumps(body))
    return answer.split()[1], json.loads(body_of(answer))


@pytest.mark.parametrize(("path", "body"), [
    ("", [1, 2]), ("", {"urls": 5}), ("", {"urls": ["/tmp/x.mp4"], "mode": "bogus"}),
    ("/1/frobnicate", None), ("/1/seek", {"delta": "abc"}), ("/1/jump", {"index": 99}),
    ("/1/jump", {}), ("/1/set", {"mode": "bogus"}), ("/1/set", {"subtitles": "?!"}),
])
async def test_api_answers_400_to_nonsense(hub, path, body):
    """These used to drop the connection, or to say "ok" and do nothing."""
    status, data = await api(hub, path, body)
    assert status == "400" and data["error"]


async def test_api_accepts_a_single_link_as_a_string(hub):
    status, data = await api(hub, "", {"urls": "https://example.com/v.mp4"})
    assert status == "200"
    assert [item["url"] for item in data["stream"]["queue"]] == ["https://example.com/v.mp4"]


async def test_api_edits_the_queue_and_the_settings(hub):
    stream = hub.streams[1]
    stream.manual_stop = True
    status, data = await api(hub, "/1/add", {"urls": ["/tmp/b.mp4", "/tmp/c.mp4"]})
    assert status == "200" and len(data["stream"]["queue"]) == 3
    _, data = await api(hub, "/1/remove", {"index": 1})
    assert [i["url"] for i in data["stream"]["queue"]][1:] == ["/tmp/c.mp4"]
    _, data = await api(hub, "/1/set", {"quality": "360p", "mode": "fixed", "subtitles": "ru",
                                        "repeat": True, "name": 42})
    got = data["stream"]
    assert (got["quality"], got["mode"], got["subtitles"], got["repeat"], got["name"]) == (
        "360p", "fixed", "ru", True, "42")
    _, data = await api(hub, "/1/jump", {"index": 1})
    assert data["stream"]["current"] == 1


async def test_token_in_the_query_is_decoded(hub):
    hub.cfg["api_token"] = "a b+ж"
    answer = await request(hub.port, "/api/streams/1/stop?token=a%20b%2B%D0%B6", method="POST")
    assert "200 OK" in answer


async def test_links_use_the_address_the_client_came_to(hub):
    reader, writer = await asyncio.open_connection("127.0.0.1", hub.port)
    writer.write(b"GET /playlist.m3u HTTP/1.1\r\nHost: 10.8.0.1:8888\r\n\r\n")
    text = (await asyncio.wait_for(reader.read(10000), 5)).decode()
    writer.close()
    assert f"http://10.8.0.1:{hub.port}/1" in text
    assert "evil" not in HttpServer.public_host({"host": 'evil"><script>'})


async def test_browser_player_is_served(hub):
    page = await request(hub.port, "/", accept="text/html")
    assert '<script src="/player.js"' in page and "__" not in page.split("<script>")[0]
    assert "mpegts" in await request(hub.port, "/player.js")


async def test_highest_port_does_not_crash(cfg):
    messages = []
    cfg.update(base_port=65535, bind="127.0.0.1")
    blocker = socket.socket()
    blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    blocker.bind(("127.0.0.1", 65535))
    blocker.listen(1)
    try:
        hub = Hub(cfg, lambda m, level="info": messages.append(level))
        await hub.ensure_server()
        assert not hub.listening and "error" in messages
    finally:
        blocker.close()


async def test_saving_settings_keeps_a_fallback_port(cfg):
    """8888 was taken, 8889 is in use: changing an unrelated setting must not restart the server."""
    blocker = socket.socket()
    blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    blocker.bind(("0.0.0.0", cfg["base_port"]))
    blocker.listen(1)
    hub = Hub(cfg, silent)
    try:
        await hub.ensure_server()
        server = hub.http.server
        hub.cfg = dict(cfg, idle_timeout=77)
        await hub._apply_async()
        assert hub.http.server is server
    finally:
        await hub.shutdown()
        blocker.close()
