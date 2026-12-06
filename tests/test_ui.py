"""Headless Textual tests: the interface must mount, open every dialog and survive key mashing."""
import json

import pytest

from streamhub import config as config_module
from streamhub.ui.app import StreamHubApp
from streamhub.ui.dialogs import (
    ComponentsDialog,
    Confirm,
    FavouritesDialog,
    HelpScreen,
    QueueDialog,
    SettingsDialog,
    TextPrompt,
    UrlDialog,
)
from streamhub.util import CONFIG_FILE

pytestmark = pytest.mark.usefixtures("clean_resolver")


@pytest.fixture
async def app_and_pilot(cfg):
    app = StreamHubApp(cfg)
    async with app.run_test(size=(140, 44)) as pilot:
        await pilot.pause()
        yield app, pilot
        await app.hub.shutdown()


async def test_mounts_and_serves(app_and_pilot):
    app, _ = app_and_pilot
    assert app.hub.listening
    assert app.query_one("#streams").row_count == 0
    assert "No streams yet" in app.detail(None)


async def test_stream_row_is_rendered(app_and_pilot):
    app, pilot = app_and_pilot
    stream = app.hub.new_stream(["/tmp/none.mp4"], "480p", "auto", "Demo")
    stream.items[0].title = "Test video"
    stream.items[0].duration = 120
    stream.items[0].position = 30
    stream.state = "streaming"
    app.refresh_ui(True)
    await pilot.pause()
    assert app.query_one("#streams").row_count == 1
    assert "Test video" in app.detail(stream)
    assert "mpv" in app.detail(stream)


@pytest.mark.parametrize(("key", "screen"), [
    ("question_mark", HelpScreen),
    ("o", SettingsDialog),
    ("f", FavouritesDialog),
    ("n", UrlDialog),
    ("u", ComponentsDialog),
])
async def test_dialogs_open_and_close(app_and_pilot, key, screen):
    app, pilot = app_and_pilot
    await pilot.press(key)
    await pilot.pause()
    assert isinstance(app.screen, screen)
    await pilot.press("escape")
    await pilot.pause()
    assert len(app.screen_stack) == 1


async def test_stream_specific_dialogs(app_and_pilot):
    app, pilot = app_and_pilot
    app.hub.new_stream(["/tmp/none.mp4"], "480p", "auto", "Demo")
    app.refresh_ui()
    await pilot.pause()
    for key, screen in (("i", QueueDialog), ("e", TextPrompt), ("d", Confirm)):
        await pilot.press(key)
        await pilot.pause()
        assert isinstance(app.screen, screen), key
        await pilot.press("escape")
        await pilot.pause()
        assert len(app.screen_stack) == 1


async def test_settings_dialog_saves_and_clamps(app_and_pilot):
    from textual.widgets import Input
    app, pilot = app_and_pilot
    await pilot.press("o")
    await pilot.pause()
    app.screen.query_one("#cfg_idle_timeout", Input).value = "99"
    app.screen.query_one("#cfg_client_queue_mb", Input).value = "rubbish"
    await pilot.press("ctrl+s")
    await pilot.pause()
    assert app.cfg["idle_timeout"] == 99
    assert app.cfg["client_queue_mb"] == config_module.DEFAULTS["client_queue_mb"]
    assert json.loads(CONFIG_FILE.read_text())["idle_timeout"] == 99


async def test_hotkeys_do_not_crash(app_and_pilot):
    app, pilot = app_and_pilot
    app.hub.new_stream(["/tmp/none.mp4"], "480p", "auto", "Demo")
    app.refresh_ui()
    for key in ["v", "m", "greater_than_sign", "less_than_sign", "left_square_bracket",
                "right_square_bracket", "k", "K", "l", "b", "y", "c", "s", "S", "r", "R"]:
        await pilot.press(key)
        await pilot.pause()
    assert len(app.screen_stack) == 1
    assert len(app.log_lines) > 1


async def test_recording_toggle_from_the_keyboard(app_and_pilot):
    app, pilot = app_and_pilot
    stream = app.hub.new_stream(["/tmp/none.mp4"], "480p", "auto", "Demo")
    app.refresh_ui()
    await pilot.pause()
    await pilot.press("R")
    await pilot.pause()
    assert stream.recording is True
    await pilot.press("R")
    await pilot.pause()
    assert stream.recording is False
