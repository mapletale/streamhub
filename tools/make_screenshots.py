#!/usr/bin/env python3
"""Regenerate the images in docs/screenshots.

    python3 tools/make_screenshots.py

The terminal shots come from Textual's own SVG export (converted with cairosvg); the web page
is photographed with Playwright against a real, running StreamHub. Everything on them is fake
data created here — no real stream is contacted.
"""
from __future__ import annotations

import asyncio
import os
import socket
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SHOTS = ROOT / "docs" / "screenshots"
SANDBOX = tempfile.mkdtemp(prefix="streamhub-shots-")
os.environ.update(XDG_CONFIG_HOME=f"{SANDBOX}/config", XDG_STATE_HOME=f"{SANDBOX}/state",
                  XDG_DATA_HOME=f"{SANDBOX}/data", STREAMHUB_LANG="en",
                  COLUMNS="150", LINES="46")

from streamhub.config import validate  # noqa: E402
from streamhub.hub import Hub  # noqa: E402
from streamhub.stream import Client  # noqa: E402
from streamhub.ui.app import StreamHubApp  # noqa: E402


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class FakeWriter:
    class _Transport:
        @staticmethod
        def abort() -> None:
            pass

    transport = _Transport()

    def write(self, data) -> None:
        pass

    def get_extra_info(self, name, default=None):
        return default


def populate(hub: Hub) -> None:
    """Three streams that show off the different states."""
    live = hub.new_stream(["https://www.youtube.com/@NASA/live"], "480p", "auto", "NASA TV")
    live.items[0].title = "NASA TV — live from the ISS"
    live.items[0].live = True
    live.items[0].position = 1830
    live.state = "streaming"
    live.output_info = "video copy (h264 480p30) + audio opus→AAC 128k"
    live.progress = {"speed": 1.0, "bitrate": 1180.0, "fps": 30.0, "frame": 54900,
                     "drop": 0, "out": 1830}
    live.bytes_out = 268_435_456
    for ip in ("192.168.1.60", "192.168.1.77"):
        client = Client(ip, 51410, FakeWriter())
        client.sent, client.rate, client.queued_bytes = 94_000_000, 147_000, 32_000
        client.last_sent = client.sent - 147_000
        live.clients[client.id] = client

    lectures = hub.new_stream(["https://youtu.be/aaaaaaaaaaa", "https://youtu.be/bbbbbbbbbbb"],
                              "720p30", "fixed", "Lectures")
    lectures.items[0].title = "Power supply teardown, part 3"
    lectures.items[0].duration = 3720
    lectures.items[0].position = 1240
    lectures.items[1].title = "Power supply teardown, part 4"
    lectures.items[1].duration = 2980
    lectures.state = "retry"
    lectures.retries = 2
    lectures.message = "yt-dlp: YouTube wants you to confirm you are not a bot"

    radio = hub.new_stream(["https://youtube.com/@somejazz/live"], "240p", "audio", "Jazz radio")
    radio.items[0].title = "Late night jazz — 24/7"
    radio.items[0].live = True
    radio.items[0].position = 420
    radio.state = "streaming"
    radio.recording = True
    radio.record_file = "/home/you/Videos/streamhub/2026-12-06_21-15-00_Late night jazz.ts"
    radio.output_info = "audio only · audio opus→AAC 128k"
    radio.bytes_out = 41_943_040


async def terminal_shots() -> None:
    cfg, _ = validate({"base_port": free_port(), "api_token": "demo-token"})
    app = StreamHubApp(cfg)
    async with app.run_test(size=(150, 46)) as pilot:
        await pilot.pause()
        populate(app.hub)
        app.log_line("HTTP server listening on 0.0.0.0:8888 — paths /1, /2, /playlist.m3u")
        app.log_line("[#1] + player 192.168.1.60:51410 on /1 (2 total)")
        app.log_line("[#2] bot check — trying: yt-dlp --rm-cache-dir", "warn")
        app.log_line("[#2] that worked, keeping it: yt-dlp --extractor-args "
                     "youtube:player_client=tv")
        app.log_line("[#3] recording to ~/Videos/streamhub/2026-12-06_21-15-00_Late night jazz.ts")
        app.refresh_ui(True)
        await pilot.pause()
        app.save_screenshot(str(SHOTS / "main.svg"))

        app.query_one("#streams").move_cursor(row=1, animate=False)
        app.refresh_ui()
        await pilot.pause()
        app.save_screenshot(str(SHOTS / "botcheck.svg"))

        app.query_one("#streams").move_cursor(row=0, animate=False)
        app.refresh_ui()
        await pilot.press("u")
        for _ in range(12):
            await pilot.pause(0.25)
        app.save_screenshot(str(SHOTS / "components.svg"))
        await pilot.press("escape")
        await pilot.pause()

        await pilot.press("i")
        await pilot.pause()
        app.save_screenshot(str(SHOTS / "queue.svg"))
        await pilot.press("escape")
        await pilot.pause()
        await app.hub.shutdown()


async def web_shot() -> None:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("playwright is not installed — skipping the web page screenshot")
        return
    port = free_port()
    cfg, _ = validate({"base_port": port, "api_token": "demo-token"})
    hub = Hub(cfg, lambda *a, **k: None)
    await hub.ensure_server()
    populate(hub)
    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(
                executable_path=os.environ.get("CHROME_PATH", "/usr/bin/google-chrome"),
                args=["--no-sandbox"])
            page = await browser.new_page(viewport={"width": 1120, "height": 430},
                                          device_scale_factor=2, color_scheme="dark")
            await page.goto(f"http://127.0.0.1:{port}/index.html")
            await page.wait_for_timeout(1200)
            await page.screenshot(path=str(SHOTS / "webpage.png"))
            await browser.close()
        print("wrote", SHOTS / "webpage.png")
    finally:
        await hub.shutdown()


def convert_svgs() -> None:
    try:
        import cairosvg
    except ImportError:
        print("cairosvg is not installed — keeping the SVG files only")
        return
    for svg in sorted(SHOTS.glob("*.svg")):
        png = svg.with_suffix(".png")
        cairosvg.svg2png(url=str(svg), write_to=str(png), scale=1.3)
        svg.unlink()
        print("wrote", png)


def main() -> None:
    SHOTS.mkdir(parents=True, exist_ok=True)
    asyncio.run(terminal_shots())
    convert_svgs()
    asyncio.run(web_shot())


if __name__ == "__main__":
    main()
