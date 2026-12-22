"""Modal screens: new stream, favourites, queue, settings, components, copy menu, help."""
from __future__ import annotations

import sys

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Input, Label, RichLog, Select, Static, TextArea

from .. import __version__
from ..config import (
    EDITABLE,
    MODE_HINT,
    MODES,
    QUALITIES,
    add_favourites,
    load_favourites,
    normalise_quality,
    save_favourites,
    validate,
)
from ..i18n import t
from ..maintenance import (
    KIND_LABEL,
    check_youtube,
    install_own_ytdlp,
    js_runtime,
    tool_path,
    update_textual,
    update_ytdlp,
    ytdlp_install_kind,
)
from ..resolve import TEST_URL, sticky_args, version_age_days
from ..server import mpv_command
from ..stream import Stream
from ..util import CONFIG_FILE, extract_urls, fmt_time, read_clipboard, short_version, tool_version
from .help import HELP


def escape(text) -> str:
    """Make any text safe inside Textual markup.

    rich.markup.escape is written for another parser and lets "[Official Video]" through, which
    Textual then swallows as a tag.
    """
    safe = str(text).replace("\\[", "\\\u200b[").replace("[", "\\[")
    return safe + "\u200b" if safe.endswith("\\") else safe


def is_set(value) -> bool:
    """Has something been picked in a Select? (Its "nothing" marker is an object, not None.)"""
    return isinstance(value, str) and bool(value)


# The same physical keys on a Russian keyboard layout, so the hotkeys work without switching.
ALT_LAYOUT = {
    "a": "ф", "b": "и", "c": "с", "d": "в", "e": "у", "f": "а", "h": "р", "i": "ш", "k": "л", "l": "д",
    "m": "ь", "n": "т", "o": "щ", "p": "з", "r": "к", "s": "ы", "t": "е", "u": "г", "v": "м",
    "w": "ц", "x": "ч", "y": "н", "K": "Л", "Q": "Й", "R": "К", "S": "Ы",
}


def kb(key: str, action: str, description: str, show: bool = True) -> list[Binding]:
    """One binding plus its twin on the Russian layout.

    The description shows up in the footer, so it goes through the catalogue. Bindings are
    class attributes, evaluated at import time — which is why the language is selected before
    the interface package is imported (see cli.main).
    """
    label = t(description)
    out = [Binding(key, action, label, show=show)]
    alternate = ALT_LAYOUT.get(key)
    if alternate:
        out.append(Binding(alternate, action, label, show=False))
    return out


class PasteArea(TextArea):
    """Text area where Ctrl+V / Shift+Insert read the real system clipboard."""

    BINDINGS = [Binding("ctrl+v", "sys_paste", t("Paste")),
                Binding("shift+insert", "sys_paste", t("Paste")),
                Binding("ctrl+shift+v", "sys_paste", t("Paste"))]

    async def action_sys_paste(self) -> None:
        text, have_tool = await read_clipboard()
        if text:
            self.insert(text)
        elif not have_tool:
            self.app.notify(t("No xclip / xsel / wl-paste found: sudo apt install xclip"),
                            severity="warning", timeout=8)
        else:
            self.app.notify(t("Clipboard is empty"), severity="warning")


class PickTable(DataTable):
    """A table that hands Enter to its dialog; DataTable keeps the key to itself."""

    def __init__(self, on_enter, **kwargs):
        super().__init__(cursor_type="row", zebra_stripes=True, **kwargs)
        self.on_enter = on_enter

    def action_select_cursor(self) -> None:
        self.on_enter()


class Confirm(ModalScreen):
    BINDINGS = [*kb("y", "yes", "Yes"), *kb("n", "no", "No"), Binding("escape", "no", t("No"))]

    def __init__(self, text: str):
        super().__init__()
        self.text = text

    def compose(self) -> ComposeResult:
        with Vertical(id="dlg"):
            yield Label(self.text)
            yield Label(t("[b]Y[/b] — yes     [b]N[/b] / Esc — no"))

    def action_yes(self) -> None:
        self.dismiss(True)

    def action_no(self) -> None:
        self.dismiss(False)


class TextPrompt(ModalScreen):
    """A single-line question (renaming a stream, for example)."""

    BINDINGS = [Binding("escape", "cancel", t("Cancel"))]

    def __init__(self, title: str, value: str = "", placeholder: str = ""):
        super().__init__()
        self.prompt_title, self.value, self.placeholder = title, value, placeholder

    def compose(self) -> ComposeResult:
        with Vertical(id="dlg"):
            yield Label(f"[b]{escape(self.prompt_title)}[/b]")
            yield Input(value=self.value, placeholder=self.placeholder, id="prompt")
            with Horizontal(id="btns"):
                yield Button(t("OK (Enter)"), variant="success", id="ok")
                yield Button(t("Cancel (Esc)"), id="cancel")

    def on_mount(self) -> None:
        self.query_one("#prompt", Input).focus()

    def on_input_submitted(self, event) -> None:
        event.stop()
        self.dismiss(event.value.strip())

    def on_button_pressed(self, event) -> None:
        if event.button.id == "ok":
            self.dismiss(self.query_one("#prompt", Input).value.strip())
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


def favourite_options(favourites: list[dict]) -> list[tuple[Content, str]]:
    return [(Content(f"★ {f['title'][:48]}  ({f['url'][:45]})"), f["url"]) for f in favourites]


class UrlDialog(ModalScreen):
    """Create a stream or append links to an existing one."""

    BINDINGS = [
        Binding("escape", "cancel", t("Cancel")),
        Binding("ctrl+s", "ok", t("OK")),
        Binding("ctrl+b", "save_to_fav", t("To favourites")),
    ]

    def __init__(self, cfg: dict, text: str = "", stream: Stream | None = None):
        super().__init__()
        self.cfg, self.text, self.stream = cfg, text, stream
        self.favourites = load_favourites()

    def compose(self) -> ComposeResult:
        title = (t("Add to the queue of stream #{id}", id=self.stream.id) if self.stream
                 else t("New stream"))
        options = favourite_options(self.favourites)
        with Vertical(id="dlg"):
            yield Label(f"[b]{title}[/b]")
            yield Label(t("Paste links (YouTube, Twitch, direct URLs), file paths, or pick a favourite:"))
            yield PasteArea(self.text, id="urls")
            with Horizontal(id="fav_bar"):
                yield Label(t("★ Favourites "))
                yield Select(options, prompt=t("pick a saved channel or link…"),
                             allow_blank=True, id="fav_sel")
                yield Button(t("+ Insert"), id="fav_ins")
                yield Button(t("★ Save (Ctrl+B)"), id="fav_save")
            if not self.stream:
                presets = list((self.cfg.get("presets") or {}).items())
                with Horizontal(id="opts"):
                    if presets:
                        yield Label(t("Preset "))
                        yield Select([(name, name) for name, _ in presets],
                                     prompt=t("custom"), allow_blank=True, id="preset")
                    yield Label(t(" Quality "))
                    yield Select([(q, q) for q in QUALITIES],
                                 value=normalise_quality(self.cfg["default_quality"]),
                                 allow_blank=False, id="quality")
                    yield Label(t(" Mode "))
                    yield Select([(t(MODE_HINT[m]), m) for m in MODES],
                                 value=self.cfg["default_mode"], allow_blank=False, id="mode")
            with Horizontal(id="btns"):
                yield Button(t("Create / add  (Ctrl+S)"), variant="success", id="ok")
                yield Button(t("Paste  (Ctrl+V)"), id="paste")
                yield Button(t("Cancel  (Esc)"), id="cancel")

    def on_mount(self) -> None:
        area = self.query_one("#urls", PasteArea)
        area.focus()
        area.move_cursor(area.document.end)
        if not self.text.strip():
            self.run_worker(self._prefill())

    async def _prefill(self) -> None:
        text, _ = await read_clipboard()
        urls = extract_urls(text)
        area = self.query_one("#urls", PasteArea)
        if urls and not area.text.strip():
            area.insert("\n".join(urls))
            self.notify(t("Taken from the clipboard: {count}", count=len(urls)))

    def on_select_changed(self, event: Select.Changed) -> None:
        if not is_set(event.value):
            return
        if event.select.id == "fav_sel":
            self._insert_url(str(event.value))
        elif event.select.id == "preset":
            preset = (self.cfg.get("presets") or {}).get(str(event.value))
            if preset:
                self.query_one("#quality", Select).value = preset["quality"]
                self.query_one("#mode", Select).value = preset["mode"]

    def _insert_url(self, url: str) -> None:
        area = self.query_one("#urls", PasteArea)
        current = area.text.strip()
        if url not in extract_urls(current):
            area.text = (current + "\n" + url).strip() if current else url
            area.move_cursor(area.document.end)
        self.notify(t("Added: {url}", url=url))

    def action_save_to_fav(self) -> None:
        urls = extract_urls(self.query_one("#urls", PasteArea).text)
        if not urls:
            self.notify(t("There are no links in the box"), severity="warning")
            return
        added = add_favourites([(u, u) for u in urls])
        self.favourites = load_favourites()
        self.query_one("#fav_sel", Select).set_options(
            favourite_options(self.favourites))
        self.notify(t("Saved to favourites (new: {count})", count=added))

    async def on_button_pressed(self, event) -> None:
        which = event.button.id
        if which == "ok":
            self.action_ok()
        elif which == "paste":
            await self.query_one("#urls", PasteArea).action_sys_paste()
            self.query_one("#urls", PasteArea).focus()
        elif which == "fav_ins":
            select = self.query_one("#fav_sel", Select)
            if is_set(select.value):
                self._insert_url(str(select.value))
            elif self.favourites:
                self._insert_url(self.favourites[0]["url"])
        elif which == "fav_save":
            self.action_save_to_fav()
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)

    def action_ok(self) -> None:
        urls = extract_urls(self.query_one("#urls", PasteArea).text)
        if not urls:
            select = self.query_one("#fav_sel", Select)
            if is_set(select.value):
                urls = [str(select.value)]
        if not urls:
            self.notify(t("No links or file paths found"), severity="warning")
            return
        result = {"urls": urls}
        if not self.stream:
            result["quality"] = self.query_one("#quality", Select).value
            result["mode"] = self.query_one("#mode", Select).value
        self.dismiss(result)


class FavouritesDialog(ModalScreen):
    """Saved links: quick start and list management."""

    BINDINGS = [
        Binding("escape", "close", t("Close")),
        Binding("enter", "play_new", t("New stream")),
        *kb("a", "queue_cur", "+Queue"),
        *kb("d", "del_fav", "Delete"),
        *kb("p", "paste_url", "From clipboard"),
        *kb("e", "rename_fav", "Rename"),
    ]

    def __init__(self, cfg: dict, has_stream: bool = False):
        super().__init__()
        self.cfg = cfg
        self.has_stream = has_stream
        self.favourites: list[dict] = []

    def compose(self) -> ComposeResult:
        with Vertical(id="dlg"):
            yield Label(t("[b]★ Favourite links and channels[/b]  (file: ~/.config/streamhub/favorites.json)"))
            yield PickTable(self.action_play_new, id="fav_table")
            yield Label(t("Add a new entry:"))
            with Horizontal(id="fav_add_row"):
                yield Input(placeholder=t("Title (optional)"), id="fav_title")
                yield Input(placeholder="https://youtube.com/@NASA/live", id="fav_url")
                yield Button(t("+ Save"), variant="primary", id="fav_add_btn")
                yield Button(t("From clipboard (p)"), id="fav_paste_btn")
            with Horizontal(id="btns"):
                yield Button(t("▶ New stream (Enter)"), variant="success", id="play_new")
                if self.has_stream:
                    yield Button(t("+ To queue (a)"), id="queue_cur")
                yield Button(t("Rename (e)"), id="rename_fav")
                yield Button(t("Delete (d)"), variant="error", id="del_fav")
                yield Button(t("Close (Esc)"), id="close")

    def on_mount(self) -> None:
        table = self.query_one("#fav_table", DataTable)
        table.add_column("#", key="idx", width=4)
        table.add_column(t("Title"), key="title", width=36)
        table.add_column(t("Link / path"), key="url", width=56)
        self._reload()
        table.focus()

    def _reload(self) -> None:
        self.favourites = load_favourites()
        table = self.query_one("#fav_table", DataTable)
        keep = None
        try:
            if table.row_count:
                keep = int(table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value)
        except Exception:  # noqa: BLE001
            pass
        table.clear()
        for index, favourite in enumerate(self.favourites):
            table.add_row(str(index + 1), Text(favourite["title"][:36]), Text(favourite["url"][:56]),
                          key=str(index))
        if table.row_count:
            table.move_cursor(row=min(keep or 0, table.row_count - 1), animate=False)

    def _selected_index(self) -> int | None:
        table = self.query_one("#fav_table", DataTable)
        if table.row_count == 0:
            return None
        try:
            index = int(table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value)
            return index if 0 <= index < len(self.favourites) else None
        except Exception:  # noqa: BLE001
            return None

    def _selected(self) -> dict | None:
        index = self._selected_index()
        return self.favourites[index] if index is not None else None

    def _in_input(self) -> bool:
        return bool(self.focused and self.focused.id in ("fav_title", "fav_url"))

    async def action_paste_url(self) -> None:
        if self._in_input() and self.focused.id == "fav_title":
            return
        text, have_tool = await read_clipboard()
        urls = extract_urls(text)
        if urls:
            self.query_one("#fav_url", Input).value = urls[0]
            self.notify(t("Pasted: {url}", url=urls[0]))
        elif not have_tool:
            self.notify(t("No xclip / xsel / wl-paste found"), severity="warning")
        else:
            self.notify(t("No links in the clipboard"), severity="warning")

    def _add_from_inputs(self) -> None:
        url_input = self.query_one("#fav_url", Input)
        title_input = self.query_one("#fav_title", Input)
        urls = extract_urls(url_input.value)
        if not urls:
            self.notify(t("Enter a valid link or file path"), severity="warning")
            return
        title = title_input.value.strip() or urls[0]
        add_favourites([(urls[0], title)])
        url_input.value = ""
        title_input.value = ""
        self._reload()
        self.query_one("#fav_table", DataTable).focus()
        self.notify(t("Added to favourites: {title}", title=title))

    def action_play_new(self) -> None:
        if self._in_input():
            self._add_from_inputs()
            return
        favourite = self._selected()
        if not favourite:
            self.notify(t("The favourites list is empty"), severity="warning")
            return
        self.dismiss({"action": "new", "urls": [favourite["url"]], "title": favourite["title"]})

    def action_queue_cur(self) -> None:
        if self._in_input():
            return
        favourite = self._selected()
        if not favourite:
            self.notify(t("The favourites list is empty"), severity="warning")
            return
        self.dismiss({"action": "add", "urls": [favourite["url"]], "title": favourite["title"]})

    def action_del_fav(self) -> None:
        if self._in_input():
            return
        index = self._selected_index()
        if index is None:
            return
        removed = self.favourites.pop(index)
        save_favourites(self.favourites)
        self._reload()
        self.notify(t("Removed: {title}", title=removed["title"]))

    def action_rename_fav(self) -> None:
        if self._in_input():
            return
        index = self._selected_index()
        if index is None:
            return
        favourite = self.favourites[index]

        def done(name: str | None) -> None:
            if name:
                favourites = load_favourites()
                for entry in favourites:
                    if entry["url"] == favourite["url"]:
                        entry["title"] = name
                save_favourites(favourites)
                self._reload()
                self.notify(t("Renamed: {title}", title=name))

        self.app.push_screen(TextPrompt(t("New title"), favourite["title"]), done)

    def action_close(self) -> None:
        self.dismiss(None)

    def on_input_submitted(self, event) -> None:
        if event.input.id in ("fav_title", "fav_url"):
            event.stop()
            self._add_from_inputs()

    async def on_button_pressed(self, event) -> None:
        which = event.button.id
        if which == "fav_add_btn":
            self._add_from_inputs()
        elif which == "fav_paste_btn":
            await self.action_paste_url()
        elif which == "play_new":
            favourite = self._selected()
            if favourite:
                self.dismiss({"action": "new", "urls": [favourite["url"]],
                              "title": favourite["title"]})
        elif which == "queue_cur":
            favourite = self._selected()
            if favourite:
                self.dismiss({"action": "add", "urls": [favourite["url"]],
                              "title": favourite["title"]})
        elif which == "rename_fav":
            self.action_rename_fav()
        elif which == "del_fav":
            self.action_del_fav()
        else:
            self.dismiss(None)


class QueueDialog(ModalScreen):
    """Reorder, remove and jump around the queue of one stream."""

    BINDINGS = [
        Binding("escape", "close", t("Close")),
        Binding("enter", "jump", t("Play this")),
        *kb("d", "remove", "Remove"),
        *kb("w", "up", "Up"),
        *kb("s", "down", "Down"),
        *kb("h", "shuffle", "Shuffle"),
        *kb("b", "to_fav", "To favourites"),
    ]

    def __init__(self, stream: Stream):
        super().__init__()
        self.stream = stream
        self.need_respawn = False
        self.changed = False

    def compose(self) -> ComposeResult:
        with Vertical(id="dlg"):
            yield Label(t("[b]Queue of stream #{id} — {name}[/b]",
                          id=self.stream.id, name=escape(self.stream.name)))
            yield Label(t("Enter — play · d — remove · w / s — move · h — shuffle · b — to favourites"))
            yield PickTable(self.action_jump, id="q_table")
            with Horizontal(id="btns"):
                yield Button(t("▶ Play (Enter)"), variant="success", id="jump")
                yield Button(t("Remove (d)"), variant="error", id="remove")
                yield Button(t("Up (w)"), id="up")
                yield Button(t("Down (s)"), id="down")
                yield Button(t("Shuffle (h)"), id="shuffle")
                yield Button(t("Close (Esc)"), id="close")

    def on_mount(self) -> None:
        table = self.query_one("#q_table", DataTable)
        table.add_column("#", key="idx", width=4)
        table.add_column("", key="mark", width=3)
        table.add_column(t("Title"), key="title", width=58)
        table.add_column(t("Length"), key="dur", width=9)
        table.add_column(t("State"), key="state", width=22)
        self._reload(0)
        table.focus()

    def _reload(self, keep: int | None = None) -> None:
        table = self.query_one("#q_table", DataTable)
        if keep is None:
            keep = self._index() or 0
        table.clear()
        for index, item in enumerate(self.stream.items):
            mark = "▶" if index == self.stream.current else ("✖" if item.error else
                                                             ("✔" if item.done else "·"))
            state = (item.error[:22] if item.error else
                     (t("played") if item.done else
                      (t("current") if index == self.stream.current else t("queued"))))
            table.add_row(str(index + 1), mark, Text((item.title or item.url)[:58]),
                          fmt_time(item.duration) if item.duration else "—", Text(state), key=str(index))
        if table.row_count:
            table.move_cursor(row=max(0, min(keep, table.row_count - 1)), animate=False)

    def _index(self) -> int | None:
        table = self.query_one("#q_table", DataTable)
        if table.row_count == 0:
            return None
        try:
            return int(table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value)
        except Exception:  # noqa: BLE001
            return None

    def action_jump(self) -> None:
        index = self._index()
        if index is not None and index < len(self.stream.items):
            self.dismiss({"respawn": True, "changed": True, "jump": index})

    def action_shuffle(self) -> None:
        if self.stream.queue_shuffle():
            self.changed = True
            self._reload()

    def action_remove(self) -> None:
        index = self._index()
        if index is None:
            return
        was_current = self.stream.queue_remove(index)
        self.changed = True
        self.need_respawn = self.need_respawn or was_current
        self._reload(index)
        if not self.stream.items:
            self.dismiss({"respawn": self.need_respawn, "changed": True})

    def action_up(self) -> None:
        self._move(-1)

    def action_down(self) -> None:
        self._move(1)

    def _move(self, delta: int) -> None:
        index = self._index()
        if index is None:
            return
        target = self.stream.queue_move(index, delta)
        if target is not None:
            self.changed = True
            self._reload(target)

    def action_to_fav(self) -> None:
        index = self._index()
        if index is None:
            return
        item = self.stream.items[index]
        add_favourites([(item.url, item.title)])
        self.notify(t("★ In favourites: {title}", title=item.title[:50]))

    def action_close(self) -> None:
        self.dismiss({"respawn": self.need_respawn, "changed": self.changed})

    def on_button_pressed(self, event) -> None:
        {"jump": self.action_jump, "remove": self.action_remove, "up": self.action_up,
         "down": self.action_down, "shuffle": self.action_shuffle}.get(event.button.id, self.action_close)()


class SettingsDialog(ModalScreen):
    """Edit config.json without leaving the program."""

    BINDINGS = [Binding("escape", "cancel", t("Cancel")), Binding("ctrl+s", "save", t("Save"))]

    def __init__(self, cfg: dict):
        super().__init__()
        self.cfg = cfg

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="dlg"):
            yield Label(t("[b]Settings[/b]  ({path})", path=CONFIG_FILE))
            yield Label(t("Ctrl+S — save and apply · Esc — cancel. Bad values are clamped."))
            yield Label(t("[dim]Switches: true / false · quality: {qualities} · modes: {modes}[/dim]",
                          qualities=" / ".join(QUALITIES), modes=" / ".join(MODES)))
            for key, description in EDITABLE:
                with Horizontal(classes="cfg_row"):
                    yield Label(f"{t(description)} [dim]({key})[/dim]", classes="cfg_label")
                    yield Input(value=str(self.cfg.get(key, "")), id=f"cfg_{key}",
                                classes="cfg_input")
            with Horizontal(id="btns"):
                yield Button(t("Save (Ctrl+S)"), variant="success", id="save")
                yield Button(t("Cancel (Esc)"), id="cancel")

    def action_save(self) -> None:
        updated = dict(self.cfg)
        for key, _ in EDITABLE:
            try:
                updated[key] = self.query_one(f"#cfg_{key}", Input).value.strip()
            except Exception:  # noqa: BLE001
                pass
        cfg, notes = validate(updated)
        self.dismiss({"cfg": cfg, "notes": notes})

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event) -> None:
        if event.button.id == "save":
            self.action_save()
        else:
            self.dismiss(None)


class ComponentsDialog(ModalScreen):
    """Versions of everything StreamHub leans on, plus the buttons that refresh them."""

    BINDINGS = [
        Binding("escape", "close", t("Close")),
        *kb("u", "upd_ytdlp", "Update yt-dlp"),
        *kb("o", "own_ytdlp", "Own copy"),
        *kb("t", "upd_textual", "Update textual"),
        *kb("c", "check", "Test YouTube"),
        *kb("y", "copy_log", "Copy journal"),
    ]

    def __init__(self, cfg: dict, test_url: str | None = None, on_config=None):
        super().__init__()
        self.cfg = cfg
        self.test_url = test_url or TEST_URL
        self.on_config = on_config
        self.busy = False

    def compose(self) -> ComposeResult:
        with Vertical(id="dlg"):
            yield Label(t("[b]Components and updates[/b]  ·  StreamHub {version}",
                          version=__version__))
            yield Static(id="comp_body")
            yield RichLog(id="comp_log", markup=True, wrap=True, max_lines=200)
            with Horizontal(id="btns"):
                yield Button(t("Update yt-dlp (u)"), variant="success", id="upd_ytdlp")
                yield Button(t("Own copy of yt-dlp (o)"), variant="primary", id="own_ytdlp")
                yield Button(t("Test YouTube (c)"), id="check")
                yield Button(t("textual (t)"), id="upd_textual")
                yield Button(t("Copy journal (y)"), id="copy_log")
                yield Button(t("Close (Esc)"), id="close")

    def on_mount(self) -> None:
        log_view = self.query_one("#comp_log", RichLog)
        log_view.border_title = t("What is happening")
        log_view.write(Text.from_markup(t(
            "[dim]Press a button — every step shows up here and in the journal.[/dim]")))
        self.query_one("#comp_body", Static).update(t("collecting information…"))
        self.run_worker(self._refresh())

    def say(self, message: str, level: str = "info") -> None:
        colour = {"error": "red", "warn": "yellow"}.get(level, "white")
        try:
            self.query_one("#comp_log", RichLog).write(
                Text(str(message), style=colour))
        except Exception:  # noqa: BLE001
            pass
        self.app.log_line(message, level)

    async def _refresh(self) -> None:
        cfg = self.cfg
        ytdlp = await tool_version(cfg["ytdlp"])
        age = version_age_days(ytdlp)
        kind = ytdlp_install_kind(cfg)
        ffmpeg = short_version(await tool_version(cfg["ffmpeg"]))
        ffprobe = short_version(await tool_version(cfg["ffprobe"]))
        found = await js_runtime()
        if found is None:
            runtime_text = t("not found") + t("  [red]— YouTube needs one: press o, 'Own copy' brings it[/red]")
        else:
            name, version, fresh = found
            version = version.removeprefix(name).strip().split(" ")[0]
            runtime_text = escape(f"{name} {version}") + ("" if fresh else t(
                "  [red]— too old for yt-dlp: press o, 'Own copy' brings a newer one[/red]"))
        try:
            import textual
            textual_version = textual.__version__
        except Exception:  # noqa: BLE001
            textual_version = "?"

        if age is None:
            age_text = ""
        elif age > int(cfg.get("ytdlp_stale_days") or 30):
            age_text = t("  [red]({days} days old — update it)[/red]", days=age)
        else:
            age_text = f"  [dim]({age} d)[/dim]"
        if cfg.get("cookies_from_browser"):
            cookies = t("browser {name}", name=escape(cfg["cookies_from_browser"]))
        elif cfg.get("cookies_file"):
            cookies = t("file {path}", path=escape(cfg["cookies_file"]))
        else:
            cookies = t("[yellow]not configured[/yellow] — the main cure for the bot check "
                        "(settings, key o)")
        workaround = " ".join(sticky_args()) or t("not needed")

        lines = [
            f"[b]yt-dlp[/b]      {escape(ytdlp)}{age_text}",
            t("            from: {kind} · {path}", kind=t(KIND_LABEL.get(kind, kind)),
              path=escape(tool_path(cfg["ytdlp"]))),
            f"[b]ffmpeg[/b]      {escape(ffmpeg)}",
            f"[b]ffprobe[/b]     {escape(ffprobe)}",
            f"[b]JS runtime[/b]  {runtime_text}",
            f"[b]textual[/b]     {textual_version}   [dim]python {sys.version.split()[0]}[/dim]",
            t("[b]Cookies[/b]     {state}", state=cookies),
            t("[b]IPv4 only[/b]   {flag} · {gap}s between yt-dlp calls",
              flag=t("yes") if cfg.get("force_ipv4") else t("no"),
              gap=cfg.get("ytdlp_min_interval")),
            t("[b]Workaround[/b]  {args}", args=escape(workaround)),
            "",
            t("[dim]ffmpeg is a system package: sudo apt install --only-upgrade ffmpeg.[/dim]"),
        ]
        if kind == "system":
            lines.insert(2, t("            [yellow]distribution packages lag by weeks — "
                              "'Own copy' is the actual cure for the bot check[/yellow]"))
        try:
            self.query_one("#comp_body", Static).update("\n".join(lines))
        except Exception:  # noqa: BLE001
            pass

    def _guard(self) -> bool:
        if self.busy:
            self.notify(t("Already running, hold on"), severity="warning")
            return False
        return True

    async def _job(self, coro) -> None:
        self.busy = True
        try:
            await coro
        finally:
            self.busy = False
            await self._refresh()

    def action_upd_ytdlp(self) -> None:
        if self._guard():
            self.run_worker(self._job(update_ytdlp(self.cfg, self.say)))

    def action_own_ytdlp(self) -> None:
        if self._guard():
            self.run_worker(self._job(self._own_copy()))

    async def _own_copy(self) -> None:
        executable = await install_own_ytdlp(self.say)
        if not executable:
            return
        self.cfg["ytdlp"] = executable
        if self.on_config:
            self.on_config(self.cfg)
        self.say(t("now using {path} ({version})", path=executable,
                   version=await tool_version(executable)))

    def action_upd_textual(self) -> None:
        if self._guard():
            self.run_worker(self._job(update_textual(self.say)))

    def action_check(self) -> None:
        if self._guard():
            self.run_worker(self._job(check_youtube(self.cfg, self.test_url, self.say)))

    def action_copy_log(self) -> None:
        self.app.action_copy_log()

    def action_close(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event) -> None:
        {"upd_ytdlp": self.action_upd_ytdlp, "own_ytdlp": self.action_own_ytdlp,
         "upd_textual": self.action_upd_textual, "check": self.action_check,
         "copy_log": self.action_copy_log,
         }.get(event.button.id, self.action_close)()


class CopyDialog(ModalScreen):
    """Right-click menu: everything worth putting on the clipboard."""

    BINDINGS = [
        Binding("escape", "close", t("Close")),
        Binding("1", "copy_stream", t("Stream address")),
        Binding("enter", "copy_stream", t("Stream address")),
        Binding("2", "copy_source", t("Source link")),
        Binding("3", "copy_mpv", t("mpv command")),
        Binding("4", "copy_m3u", t("Playlist")),
        Binding("5", "copy_page", t("Web page")),
        Binding("6", "copy_log", t("Journal")),
    ]

    def __init__(self, stream: Stream, ip: str, log_text: str = ""):
        super().__init__()
        self.stream = stream
        self.log_text = log_text
        self.stream_url = f"http://{ip}:{stream.port}/{stream.id}"
        item = stream.item or (stream.items[0] if stream.items else None)
        self.source_url = item.url if item else ""
        self.mpv = mpv_command(ip, stream.port, stream.id)
        self.playlist_url = f"http://{ip}:{stream.port}/playlist.m3u"
        self.page_url = f"http://{ip}:{stream.port}/index.html"

    def compose(self) -> ComposeResult:
        with Vertical(id="dlg"):
            yield Label(t("[b]Copy — stream #{id} ({name})[/b]  [dim](address already copied)[/dim]",
                          id=self.stream.id, name=escape(self.stream.name)))
            yield Button(Content(f"[1] {t('Stream address')}:  {self.stream_url}"),
                         variant="success", id="cp_stream")
            if self.source_url:
                yield Button(Content(f"[2] {t('Source link')}:  {self.source_url[:68]}"),
                             variant="primary", id="cp_source")
            yield Button(f"[3] {t('mpv command')}:  {self.mpv[:60]}…", id="cp_mpv")
            yield Button(f"[4] {t('Playlist')}:  {self.playlist_url}", id="cp_m3u")
            yield Button(f"[5] {t('Web page')}:  {self.page_url}", id="cp_page")
            if self.log_text:
                yield Button(t("[6] Copy the journal (last 60 lines)"), variant="warning",
                             id="cp_log")
            yield Button(t("Close (Esc)"), id="cp_cancel")

    def action_copy_stream(self) -> None:
        self.dismiss((self.stream_url, t("Stream address")))

    def action_copy_source(self) -> None:
        if self.source_url:
            self.dismiss((self.source_url, t("Source link")))

    def action_copy_mpv(self) -> None:
        self.dismiss((self.mpv, t("mpv command")))

    def action_copy_m3u(self) -> None:
        self.dismiss((self.playlist_url, t("Playlist")))

    def action_copy_page(self) -> None:
        self.dismiss((self.page_url, t("Web page")))

    def action_copy_log(self) -> None:
        if self.log_text:
            self.dismiss((self.log_text, t("Journal")))

    def action_close(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event) -> None:
        {"cp_stream": self.action_copy_stream, "cp_source": self.action_copy_source,
         "cp_mpv": self.action_copy_mpv, "cp_m3u": self.action_copy_m3u,
         "cp_page": self.action_copy_page, "cp_log": self.action_copy_log,
         }.get(event.button.id, self.action_close)()


class HelpScreen(ModalScreen):
    BINDINGS = [Binding("escape", "close", t("Close")), Binding("enter", "close", t("Close")),
                Binding("question_mark", "close", "")]

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="dlg"):
            yield Static(t(HELP))

    def action_close(self) -> None:
        self.dismiss()
