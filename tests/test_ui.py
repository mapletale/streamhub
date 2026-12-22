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


async def test_enter_starts_a_favourite(app_and_pilot):
    """The table swallowed Enter, so the main button of both dialogs did nothing."""
    app, pilot = app_and_pilot
    config_module.save_favourites([{"title": "One [/b] two", "url": "/tmp/none.mp4"}])
    await pilot.press("f")
    await pilot.pause()
    await pilot.press("enter")
    await pilot.pause()
    assert len(app.screen_stack) == 1 and len(app.hub.streams) == 1


async def test_enter_jumps_in_the_queue(app_and_pilot):
    app, pilot = app_and_pilot
    stream = app.hub.new_stream(["/tmp/a.mp4", "/tmp/b.mp4", "/tmp/c.mp4"], "480p", "auto", "Demo")
    app.refresh_ui()
    await pilot.pause()
    await pilot.press("i")
    await pilot.pause()
    await pilot.press("down")
    await pilot.press("enter")
    await pilot.pause()
    assert len(app.screen_stack) == 1 and stream.current == 1


async def test_empty_dialog_does_not_create_a_stream(app_and_pilot):
    """An untouched favourites list used to come back as a link called "Select.NULL"."""
    app, pilot = app_and_pilot
    await pilot.press("n")
    await pilot.pause()
    app.screen.query_one("#urls").text = ""
    await pilot.press("ctrl+s")
    await pilot.pause()
    assert isinstance(app.screen, UrlDialog) and not app.hub.streams


@pytest.mark.parametrize("title", ["[Official Video] Song", "a [/b] b", "[/] x", "50% [@click=x]", "end\\"])
async def test_brackets_in_titles_are_just_text(app_and_pilot, title):
    app, pilot = app_and_pilot
    stream = app.hub.new_stream(["/tmp/none.mp4"], "480p", "auto", title)
    stream.items[0].title = title
    app.refresh_ui()
    await pilot.pause()
    shown = app.query_one("#detail").render().plain.replace("\u200b", "")
    assert shown.count(title) >= 2                      # the name and the title
    for key in ("b", "i", "e", "d", "f", "n"):
        await pilot.press(key)
        await pilot.pause()
        if len(app.screen_stack) > 1:
            await pilot.press("escape")
            await pilot.pause()
    assert len(app.screen_stack) == 1


async def test_subtitle_and_repeat_keys(app_and_pilot):
    app, pilot = app_and_pilot
    app.cfg["subtitle_languages"] = "ru,en"
    stream = app.hub.new_stream(["/tmp/none.mp4"], "480p", "auto", "Demo")
    app.refresh_ui()
    await pilot.pause()
    seen = []
    for _ in range(3):
        await pilot.press("t")
        await pilot.pause()
        seen.append(stream.subtitles)
    assert seen == ["ru", "en", ""]
    await pilot.press("w")
    await pilot.pause()
    assert stream.repeat is True


async def test_command_line_options_reach_the_stream(cfg):
    app = StreamHubApp(cfg, urls=["/tmp/none.mp4"], mode="audio", record=True, repeat=True,
                       subtitles="ru")
    async with app.run_test(size=(140, 44)) as pilot:
        await pilot.pause()
        stream = app.hub.streams[1]
        assert (stream.mode, stream.recording, stream.repeat, stream.subtitles) == (
            "audio", True, True, "ru")
        assert app.cfg["default_mode"] == "auto"        # this run only
        await app.hub.shutdown()
