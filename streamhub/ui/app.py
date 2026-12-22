"""The main Textual application."""
from __future__ import annotations

import asyncio
import time
import traceback
from collections import deque
from datetime import datetime

from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import DataTable, Footer, Header, RichLog, Static

from ..config import MODE_LABEL, MODES, QUALITIES, add_favourites, load_favourites
from ..config import reset as reset_config
from ..config import save as save_config
from ..hub import Hub
from ..i18n import t
from ..resolve import is_bot_check
from ..server import mpv_command
from ..stream import Client, Stream
from ..subtitles import choices as subtitle_choices
from ..util import (
    CONFIG_FILE,
    LOG_FILE,
    extract_urls,
    file_log,
    fmt_bytes,
    fmt_rate,
    fmt_time,
    lan_ip,
    read_clipboard,
    write_clipboard,
)
from .dialogs import (
    ComponentsDialog,
    Confirm,
    CopyDialog,
    FavouritesDialog,
    HelpScreen,
    QueueDialog,
    SettingsDialog,
    TextPrompt,
    UrlDialog,
    escape,
    kb,
)

STATE_LABELS = {
    "stopped": ("■ stopped", "dim"),
    "resolving": ("… resolving links", "yellow"),
    "waiting": ("◌ waiting for a player", "cyan"),
    "streaming": ("▶ playing", "bold green"),
    "idle": ("⏸ paused, nobody watching", "yellow"),
    "paused": ("⏸ paused: player not reading", "yellow"),
    "noclients": ("◌ no players", "cyan"),
    "retry": ("↻ retrying", "bold yellow"),
    "finished": ("✔ finished", "blue"),
    "error": ("✖ error", "bold red"),
}


def progress_bar(fraction: float, width: int = 34) -> str:
    fraction = max(0.0, min(1.0, fraction))
    filled = int(fraction * width)
    return "█" * filled + "░" * (width - filled)


class StreamHubApp(App):
    TITLE = "StreamHub"
    CSS = """
    Screen { layout: vertical; }
    #streams { height: 9; border: round $accent; }
    #mid { height: 1fr; }
    #detail_box { width: 1fr; border: round $primary; padding: 0 1; }
    #clients { width: 64; max-width: 45%; min-width: 30; border: round $secondary; }
    #log { height: 9; border: round $surface; }
    #log.big { height: 18; }
    UrlDialog, FavouritesDialog, CopyDialog, Confirm, HelpScreen, SettingsDialog,
    QueueDialog, TextPrompt, ComponentsDialog { align: center middle; }
    CopyDialog Button { width: 100%; margin-top: 1; }
    #dlg { width: 92%; max-width: 118; height: auto; max-height: 92%; border: thick $accent;
           background: $surface; padding: 1 2; }
    #urls { height: 7; margin: 1 0; }
    #fav_bar { height: 3; margin-bottom: 1; }
    #fav_bar Label { padding: 1 0; }
    #fav_bar Select { width: 1fr; margin-right: 1; }
    #fav_bar Button { margin-right: 1; }
    #fav_table { height: 10; margin: 1 0; border: round $primary; }
    #q_table { height: 14; margin: 1 0; border: round $primary; }
    #comp_body { margin: 1 0; }
    #comp_log { height: 6; margin: 1 0; border: round $surface; }
    #fav_add_row { height: 3; margin: 1 0; }
    #fav_add_row #fav_title { width: 28; margin-right: 1; }
    #fav_add_row #fav_url { width: 1fr; margin-right: 1; }
    #fav_add_row Button { margin-right: 1; }
    #opts { height: 3; }
    #opts Label { padding: 1 0; }
    #opts Select { width: 42; }
    #opts #quality { width: 16; }
    #opts #preset { width: 20; }
    #prompt { margin: 1 0; }
    .cfg_row { height: 3; }
    .cfg_label { width: 44; padding: 1 0; }
    .cfg_input { width: 1fr; }
    #btns { height: 3; margin-top: 1; }
    #btns Button { margin-right: 2; }
    """
    BINDINGS = [
        *kb("n", "new", "New"),
        *kb("p", "paste_new", "Clipboard"),
        *kb("f", "favourites", "★Saved"),
        *kb("b", "add_current_fav", "+Save", show=False),
        *kb("a", "add", "+Links"),
        *kb("s", "toggle", "Start/stop"),
        *kb("S", "toggle_all", "All on/off", show=False),
        *kb("r", "restart", "Restart"),
        Binding("greater_than_sign", "skip", t("Next")),
        Binding("less_than_sign", "previous", t("Prev"), show=False),
        Binding("left_square_bracket", "seek_back", t("−60s"), show=False),
        Binding("right_square_bracket", "seek_forward", t("+60s"), show=False),
        *kb("R", "record", "Record"),
        *kb("i", "queue", "Queue"),
        *kb("e", "rename", "Rename", show=False),
        *kb("d", "delete", "Delete", show=False),
        *kb("v", "quality", "Quality"),
        *kb("m", "mode", "Mode"),
        *kb("t", "subtitles", "Subtitles", show=False),
        *kb("w", "repeat", "Repeat", show=False),
        *kb("k", "kick", "Kick", show=False),
        *kb("K", "kick_all", "Kick all", show=False),
        *kb("c", "copy_mpv", "Copy mpv", show=False),
        *kb("y", "copy_log", "Copy journal"),
        *kb("o", "options", "Settings"),
        *kb("u", "components", "Components"),
        *kb("x", "reset_config", "Reset cfg", show=False),
        *kb("l", "log_size", "Log", show=False),
        *kb("Q", "quit_app", "Quit"),
        Binding("ctrl+q", "quit_app", t("Quit"), show=False),
        Binding("question_mark", "help", t("Help")),
    ]

    STREAM_COLUMNS = [("id", "#", 3), ("path", "Path", 6), ("state", "State", 24),
                      ("now", "Now playing", 36), ("pos", "Position", 13), ("quality", "Qual.", 8),
                      ("mode", "Mode", 6), ("hosts", "Hosts", 6), ("out", "Out", 11),
                      ("total", "Sent", 9)]
    CLIENT_COLUMNS = [("ip", "Host", 15), ("conn", "Conn", 4), ("since", "Uptime", 7),
                      ("sent", "Sent", 9), ("rate", "Rate", 9), ("queue", "Queue", 8),
                      ("drop", "Dropped", 7)]

    def __init__(self, cfg: dict, notes: list[str] | None = None, urls=None, quality=None,
                 mode=None, record: bool = False, repeat: bool = False, subtitles: str = ""):
        super().__init__()
        self.cfg = cfg
        self._config_notes = notes or []
        self.cli_urls = urls or []
        self.cli_quality = quality
        self.cli_mode = mode
        self.cli_options = {"record": record, "repeat": repeat, "subtitles": subtitles}
        self.hub: Hub | None = None
        self.log_lines: deque[str] = deque(maxlen=400)
        load_favourites()  # creates favorites.json on first run

    # ───────────────────────────── layout ─────────────────────────────
    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield DataTable(id="streams", cursor_type="row", zebra_stripes=True)
        with Horizontal(id="mid"):
            with VerticalScroll(id="detail_box"):
                yield Static(id="detail")
            yield DataTable(id="clients", cursor_type="row", zebra_stripes=True)
        yield RichLog(id="log", markup=True, wrap=True, max_lines=800)
        yield Footer()

    async def on_mount(self) -> None:
        self.hub = Hub(self.cfg, self.log_line)
        streams = self.query_one("#streams", DataTable)
        for key, label, width in self.STREAM_COLUMNS:
            streams.add_column(t(label), key=key, width=width)
        clients = self.query_one("#clients", DataTable)
        for key, label, width in self.CLIENT_COLUMNS:
            clients.add_column(t(label), key=key, width=width)
        streams.border_title = t("Streams")
        clients.border_title = t("Players on the selected stream")
        self.query_one("#detail_box").border_title = t("Selected stream")
        self.query_one("#log").border_title = t("Journal — press y or right-click to copy")
        streams.focus()
        self._install_loop_handler()

        for note in self._config_notes:
            self.log_line(f"config.json: {note}", "warn")
        await self.hub.ensure_server()
        self.hub.load()
        if self.hub.streams:
            self.log_line(t("restored {count} stream(s)", count=len(self.hub.streams)))
        self.log_line(t("this machine: http://{ip}:{port}/  (stream #1: /1, playlist: "
                        "/playlist.m3u) · help: ?", ip=lan_ip(), port=self.hub.port))
        self.set_interval(1, lambda: self.refresh_ui(True))
        self.set_interval(5, self.hub.maintain)
        self.refresh_ui()
        self.run_worker(self.hub.setup())

        if self.cfg["autostart_restored"]:
            for stream in list(self.hub.streams.values()):
                if stream.items and stream.state != "finished":
                    await stream.start(reset_finished=False)
        if self.cli_urls:
            await self._create({"urls": self.cli_urls,
                                "quality": self.cli_quality or self.cfg["default_quality"],
                                "mode": self.cli_mode or self.cfg["default_mode"],
                                **self.cli_options})

    def _install_loop_handler(self) -> None:
        """Unhandled exceptions in background tasks belong in the journal, not in the void."""
        def handler(loop, context):
            error = context.get("exception")
            if isinstance(error, asyncio.CancelledError):
                return
            self.log_line(t("internal error: {message}",
                            message=context.get("message") or "background task failed"), "error")
            if error is not None:
                file_log("".join(traceback.format_exception(type(error), error,
                                                            error.__traceback__)))
        try:
            asyncio.get_running_loop().set_exception_handler(handler)
        except RuntimeError:
            pass

    def notify(self, message: str, **kwargs) -> None:
        """Messages carry video titles and links, so "[Official Video]" is text, not markup."""
        kwargs["markup"] = False
        super().notify(message, **kwargs)

    # ───────────────────────────── journal ─────────────────────────────
    def log_line(self, message: str, level: str = "info") -> None:
        colour = {"error": "red", "warn": "yellow"}.get(level, "white")
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_lines.append(f"{stamp} [{level}] {message}")
        try:
            self.screen_stack[0].query_one("#log", RichLog).write(
                Text.assemble((stamp, "dim"), " ", (str(message), colour)))
        except Exception:  # noqa: BLE001
            pass
        file_log(f"{datetime.now().isoformat(timespec='seconds')} {level} {message}")

    def recent_log(self, count: int = 60) -> str:
        lines = list(self.log_lines)[-count:]
        if not lines and LOG_FILE.exists():
            try:
                lines = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()[-count:]
            except OSError:
                pass
        return "\n".join(lines)

    # ───────────────────────────── selection ─────────────────────────────
    def selected(self) -> Stream | None:
        table = self.query_one("#streams", DataTable)
        if table.row_count == 0 or not self.hub:
            return None
        try:
            key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key
            return self.hub.streams.get(int(key.value))
        except Exception:  # noqa: BLE001
            return None

    def selected_clients(self, stream: Stream | None) -> list[Client]:
        table = self.query_one("#clients", DataTable)
        if stream is None or table.row_count == 0:
            return []
        try:
            ip = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
            return [c for c in stream.clients.values() if c.ip == ip]
        except Exception:  # noqa: BLE001
            return []

    def _require(self) -> Stream | None:
        stream = self.selected()
        if not stream:
            self.notify(t("Create a stream first (n, p or f)"), severity="warning")
        return stream

    # ───────────────────────────── creating ─────────────────────────────
    async def _create(self, request: dict) -> None:
        stream = self.hub.new_stream(
            request["urls"], request.get("quality") or self.cfg["default_quality"],
            request.get("mode") or self.cfg["default_mode"], request.get("name"))
        stream.repeat = bool(request.get("repeat"))
        stream.subtitles = request.get("subtitles") or ""
        if request.get("record"):
            await stream.set_recording(True)
        await stream.start()
        self.refresh_ui()
        table = self.query_one("#streams", DataTable)
        keys = [k.value for k in table.rows]
        if str(stream.id) in keys:
            table.move_cursor(row=keys.index(str(stream.id)), animate=False)
        self.notify(t("Stream #{id}: point your player at http://{ip}:{port}/{id}",
                      id=stream.id, ip=lan_ip(), port=stream.port), timeout=8)

    def action_new(self, text: str = "") -> None:
        self.push_screen(UrlDialog(self.cfg, text), self._on_new)

    async def _on_new(self, result) -> None:
        if result:
            await self._create(result)

    async def action_paste_new(self) -> None:
        text, have_tool = await read_clipboard()
        urls = extract_urls(text)
        if urls:
            await self._create({"urls": urls})
        elif not have_tool:
            self.notify(t("No xclip / xsel / wl-paste found: sudo apt install xclip"),
                        severity="warning", timeout=8)
        else:
            self.notify(t("No links in the clipboard"), severity="warning")

    def action_favourites(self) -> None:
        self.push_screen(FavouritesDialog(self.cfg, has_stream=self.selected() is not None),
                         self._on_favourites)

    async def _on_favourites(self, result) -> None:
        if not result:
            return
        if result["action"] == "add" and self.selected():
            await self._on_add(self.selected(), {"urls": result["urls"]})
            return
        await self._create({"urls": result["urls"], "name": result.get("title")})

    def action_add_current_fav(self) -> None:
        stream = self._require()
        if not stream or not stream.items:
            return
        item = stream.item or stream.items[0]
        added = add_favourites([(item.url, item.title)])
        self.log_line(t("★ saved to favourites: '{title}' ({url})",
                        title=item.title, url=item.url))
        self.notify(t("★ In favourites: {title}", title=item.title) if added
                    else t("★ Updated: {title}", title=item.title))

    def action_add(self) -> None:
        stream = self._require()
        if stream:
            self.push_screen(UrlDialog(self.cfg, "", stream), lambda r: self._on_add(stream, r))

    async def _on_add(self, stream: Stream, result) -> None:
        if not result:
            return
        await self.hub.enqueue(stream, result["urls"])
        self.notify(t("Added to the queue: {count}", count=len(result["urls"])))

    # ───────────────────────────── stream control ─────────────────────────────
    async def action_toggle(self) -> None:
        stream = self._require()
        if not stream:
            return
        if stream.active:
            await stream.stop(manual=True)
            self.log_line(t("[#{id}] stopped by hand", id=stream.id))
        else:
            await stream.start()
        self.hub.save(force=True)

    async def action_toggle_all(self) -> None:
        if not self.hub.streams:
            return
        any_active = any(s.active for s in self.hub.streams.values())
        for stream in list(self.hub.streams.values()):
            if any_active and stream.active:
                await stream.stop(manual=True)
            elif not any_active and stream.items:
                await stream.start()
        self.notify(t("All streams stopped") if any_active else t("All streams started"))
        self.hub.save(force=True)

    async def action_restart(self) -> None:
        stream = self._require()
        if stream and stream.items:
            await stream.respawn()
            self.notify(t("Stream #{id}: cached links dropped, restarting…", id=stream.id))

    async def action_skip(self) -> None:
        stream = self.selected()
        if stream and stream.items:
            await stream.skip()

    async def action_previous(self) -> None:
        stream = self.selected()
        if stream and stream.items:
            await stream.previous()

    async def action_seek_back(self) -> None:
        await self._seek(-60)

    async def action_seek_forward(self) -> None:
        await self._seek(60)

    async def _seek(self, delta: int) -> None:
        stream = self.selected()
        if not stream or not stream.item:
            return
        error = await stream.seek(delta)
        if error:
            self.notify(error, severity="warning")
        else:
            self.notify(t("Seeking to {position} — restarting ffmpeg",
                          position=fmt_time(stream.item.position)))

    async def action_record(self) -> None:
        stream = self._require()
        if not stream:
            return
        if not stream.items:
            self.notify(t("Nothing to record: the queue is empty"), severity="warning")
            return
        await stream.set_recording(not stream.recording)
        self.hub.save(force=True)
        if stream.recording:
            self.notify(t("Recording to {folder} — the stream keeps running even with no viewers",
                          folder=self.cfg["record_dir"]), timeout=8)
        else:
            self.notify(t("Recording stopped"))

    def action_rename(self) -> None:
        stream = self._require()
        if not stream:
            return

        def done(name: str | None) -> None:
            if name:
                stream.name = name[:60]
                self.hub.save(force=True)
                self.refresh_ui()

        self.push_screen(TextPrompt(t("New name for stream #{id}", id=stream.id), stream.name), done)

    def action_queue(self) -> None:
        stream = self._require()
        if not stream:
            return
        if not stream.items:
            self.notify(t("The queue is empty"), severity="warning")
            return
        self.push_screen(QueueDialog(stream), lambda r: self._on_queue(stream, r))

    async def _on_queue(self, stream: Stream, result) -> None:
        if not result:
            return
        if result.get("changed"):
            self.hub.save(force=True)
            self.refresh_ui()
        if result.get("respawn"):
            if "jump" in result:
                await stream.jump(result["jump"])
            elif stream.items:
                await stream.respawn()
            else:
                await stream.stop()

    def action_delete(self) -> None:
        stream = self._require()
        if stream:
            self.push_screen(
                Confirm(t("Delete '{name}' ({path}) together with its queue?",
                          name=escape(stream.name), path=stream.path)),
                lambda ok: self._on_delete(stream, ok))

    async def _on_delete(self, stream: Stream, ok) -> None:
        if ok:
            await self.hub.delete(stream)
            self.refresh_ui()

    def _cycle(self, stream: Stream, attribute: str, values: list[str]) -> None:
        current = getattr(stream, attribute)
        index = (values.index(current) + 1) % len(values) if current in values else 0
        setattr(stream, attribute, values[index])
        stream.drop_cache()
        self.hub.save(force=True)
        self.refresh_ui()

    def action_quality(self) -> None:
        stream = self._require()
        if stream:
            self._cycle(stream, "quality", QUALITIES)
            self.notify(t("Quality {value} — applies on the next start (r for now)",
                          value=stream.quality))

    def action_mode(self) -> None:
        stream = self._require()
        if stream:
            self._cycle(stream, "mode", MODES)
            self.notify(t("Mode '{value}' — applies on the next start (r for now)",
                          value=MODE_LABEL[stream.mode]))

    async def action_subtitles(self) -> None:
        stream = self._require()
        if not stream:
            return
        options = ["", *subtitle_choices(self.cfg)]
        index = options.index(stream.subtitles) + 1 if stream.subtitles in options else 0
        stream.subtitles = options[index % len(options)]
        self.hub.save(force=True)
        self.refresh_ui()
        self.notify(t("Subtitles: {value} — applies on the next start (r for now)",
                      value=stream.subtitles or t("off")))

    def action_repeat(self) -> None:
        stream = self._require()
        if stream:
            stream.repeat = not stream.repeat
            self.hub.save(force=True)
            self.refresh_ui()
            self.notify(t("The queue will start over when it ends") if stream.repeat
                        else t("Repeat is off"))

    def action_kick(self) -> None:
        stream = self.selected()
        clients = self.selected_clients(stream)
        if clients:
            for client in clients:
                client.kick()
            self.notify(t("Host {ip} disconnected", ip=clients[0].ip))

    def action_kick_all(self) -> None:
        stream = self.selected()
        if stream and stream.clients:
            stream.kick_all()
            self.notify(t("Stream #{id}: every host disconnected", id=stream.id))

    # ───────────────────────────── service ─────────────────────────────
    async def _copy(self, text: str, label: str) -> None:
        self.copy_to_clipboard(text)
        system_ok = await write_clipboard(text)
        suffix = " (system clipboard + OSC52)" if system_ok else " (OSC52)"
        self.notify(f"{label}: {text[:64]}{suffix}")

    def action_copy_mpv(self) -> None:
        stream = self._require()
        if stream:
            self.run_worker(self._copy(mpv_command(lan_ip(), stream.port, stream.id),
                                       t("mpv command copied")))

    def action_copy_log(self) -> None:
        text = self.recent_log(60)
        if not text:
            self.notify(t("The journal is empty"), severity="warning")
            return
        self.run_worker(self._copy(text, t("Journal copied ({lines} lines)",
                                           lines=len(text.splitlines()))))

    def action_log_size(self) -> None:
        self.query_one("#log").toggle_class("big")

    def action_help(self) -> None:
        self.push_screen(HelpScreen())

    def action_options(self) -> None:
        self.push_screen(SettingsDialog(self.cfg), self._on_options)

    def _on_options(self, result) -> None:
        if not result:
            return
        self.cfg = result["cfg"]
        for note in result["notes"]:
            self.log_line(f"settings: {note}", "warn")
        saved = save_config(self.cfg)
        self.hub.apply_config(self.cfg)
        self.log_line(t("settings saved") if saved
                      else t("could not write {path}", path=CONFIG_FILE),
                      "info" if saved else "error")
        self.notify(t("Settings applied. Quality, mode and port take effect on the next start"),
                    timeout=6)
        self.refresh_ui()

    def action_reset_config(self) -> None:
        self.push_screen(
            Confirm(t("Delete {path} and recreate it with the defaults?", path=CONFIG_FILE)),
            self._on_reset)

    def _on_reset(self, ok) -> None:
        if not ok:
            return
        self.cfg, notes = reset_config()
        for note in notes:
            self.log_line(f"config.json: {note}", "warn")
        self.hub.apply_config(self.cfg)
        self.log_line(t("configuration reset to defaults"))
        self.notify(t("Settings reset"))
        self.refresh_ui()

    def action_components(self) -> None:
        stream = self.selected()
        item = stream.item if stream else None
        url = item.url if (item and str(item.url).startswith("http")) else None
        if not url:
            favourites = load_favourites()
            if favourites and str(favourites[0]["url"]).startswith("http"):
                url = favourites[0]["url"]
        self.push_screen(ComponentsDialog(self.cfg, url, self._on_components))

    def _on_components(self, cfg) -> None:
        if not cfg:
            return
        self.cfg = cfg
        save_config(cfg)
        if self.hub:
            self.hub.apply_config(cfg)

    async def action_quit_app(self) -> None:
        recording = [s for s in self.hub.streams.values() if s.recording]
        if recording:
            self.push_screen(Confirm(t("{count} stream(s) are recording. Quit anyway?",
                                       count=len(recording))), self._on_quit)
        elif any(s.clients for s in self.hub.streams.values()):
            self.push_screen(Confirm(t("Players are connected. Quit and stop every stream?")),
                             self._on_quit)
        else:
            await self._on_quit(True)

    async def _on_quit(self, ok) -> None:
        if ok:
            await self.hub.shutdown()
            self.exit()

    # ───────────────────────────── mouse and paste ─────────────────────────────
    def on_paste(self, event: events.Paste) -> None:
        if len(self.screen_stack) == 1 and extract_urls(event.text):
            event.stop()
            self.action_new(event.text)

    async def on_mouse_down(self, event: events.MouseDown) -> None:
        """Right-click: on the journal copies the log, on a stream opens the copy menu."""
        if event.button != 3 or len(self.screen_stack) != 1:
            return
        in_streams = in_detail = in_log = False
        node = event.widget
        while node is not None:
            identifier = getattr(node, "id", None)
            if identifier == "streams":
                in_streams = True
                break
            if identifier in ("detail_box", "detail"):
                in_detail = True
                break
            if identifier == "log":
                in_log = True
                break
            node = getattr(node, "parent", None)
        if in_log:
            event.stop()
            self.action_copy_log()
            return
        if not (in_streams or in_detail):
            return
        event.stop()
        table = self.query_one("#streams", DataTable)
        if in_streams and table.row_count:
            meta = getattr(event.style, "meta", None) or {}
            row = meta.get("row")
            if isinstance(row, int) and 0 <= row < table.row_count:
                table.move_cursor(row=row, animate=False)
        stream = self.selected()
        if not stream:
            return
        ip = lan_ip()
        await self._copy(f"http://{ip}:{stream.port}/{stream.id}",
                         t("Stream #{id} copied", id=stream.id))
        self.push_screen(CopyDialog(stream, ip, self.recent_log(60)), self._on_copy_dialog)

    def _on_copy_dialog(self, result) -> None:
        if result:
            text, label = result
            self.run_worker(self._copy(text, label))

    def on_data_table_row_highlighted(self, event) -> None:
        if event.data_table.id == "streams":
            self.refresh_ui()

    # ───────────────────────────── painting ─────────────────────────────
    @staticmethod
    def _sync_table(table: DataTable, rows: dict, column_keys) -> None:
        current = [k.value for k in table.rows]
        if current != list(rows):
            previous = None
            if table.row_count:
                try:
                    previous = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
                except Exception:  # noqa: BLE001
                    pass
            table.clear()
            for key, cells in rows.items():
                table.add_row(*cells, key=key)
            if table.row_count:
                index = list(rows).index(previous) if previous in rows else 0
                table.move_cursor(row=index, animate=False)
        else:
            for key, cells in rows.items():
                for column, value in zip(column_keys, cells, strict=False):
                    table.update_cell(key, column, value, update_width=False)

    def refresh_ui(self, tick: bool = False) -> None:
        if not self.hub:
            return
        if tick:  # rates are sampled on the timer; cursor movement would skew them
            self.hub.sample_rates()

        total_hosts, rows = 0, {}
        for stream in sorted(self.hub.streams.values(), key=lambda s: s.id):
            stream.out_rate = sum(c.rate for c in stream.clients.values())
            hosts = stream.host_count
            total_hosts += hosts
            item = stream.item
            label, style = STATE_LABELS[stream.view_state]
            label = t(label)
            if stream.view_state == "retry" and stream.retries:
                label = t("↻ retry {n}/{total}", n=stream.retries, total=self.cfg["max_retries"])
            if stream.recording:
                label = "● " + label
            if stream.repeat:
                label += " ⟳"
            title = (f"[{min(stream.current + 1, len(stream.items))}/{len(stream.items)}] "
                     f"{item.title if item else '—'}") if stream.items else "—"
            position = "—"
            if item and stream.state in ("streaming", "idle", "retry", "waiting", "resolving"):
                if item.live:
                    position = t("live ") + fmt_time(item.position)
                else:
                    position = (f"{fmt_time(item.position)}/{fmt_time(item.duration)}"
                                if item.duration else fmt_time(item.position))
            speed = stream.encode_speed()
            slow = stream.state == "streaming" and speed is not None and speed < 0.95
            rows[str(stream.id)] = [
                Text(str(stream.id)), Text(stream.path),
                Text(label, style="bold red" if stream.recording else style),
                Text(title[:36], no_wrap=True), Text(position), Text(str(stream.quality)),
                Text(MODE_LABEL[stream.mode]), Text(str(hosts)),
                Text(fmt_rate(stream.out_rate) if stream.clients else "—",
                     style="red" if slow else ""),
                Text(fmt_bytes(stream.bytes_out))]
        self._sync_table(self.query_one("#streams", DataTable), rows,
                         [c[0] for c in self.STREAM_COLUMNS])
        self.sub_title = t("http://{ip}:{port} · {streams} stream(s) · {hosts} host(s)",
                           ip=lan_ip(), port=self.hub.port, streams=len(self.hub.streams),
                           hosts=total_hosts)

        stream = self.selected()
        client_rows = {}
        if stream:
            by_ip: dict[str, list[Client]] = {}
            for client in stream.clients.values():
                by_ip.setdefault(client.ip, []).append(client)
            for ip, clients in sorted(by_ip.items()):
                dropped = sum(c.dropped for c in clients)
                client_rows[ip] = [
                    Text(ip), Text(str(len(clients))),
                    Text(fmt_time(time.time() - min(c.since for c in clients))),
                    Text(fmt_bytes(sum(c.sent for c in clients))),
                    Text(fmt_rate(sum(c.rate for c in clients))),
                    Text(fmt_bytes(sum(c.queued_bytes for c in clients))),
                    Text(fmt_bytes(dropped), style="red" if dropped else "")]
        self._sync_table(self.query_one("#clients", DataTable), client_rows,
                         [c[0] for c in self.CLIENT_COLUMNS])
        self.query_one("#detail", Static).update(self.detail(stream))

    def detail(self, stream: Stream | None) -> str:
        if not stream:
            port = self.hub.port if self.hub else self.cfg["base_port"]
            return t(
                "[b]No streams yet.[/b]\n\nCopy a link and press [b]p[/b] (or [b]n[/b]) — the "
                "stream is created and waits for a player.\n"
                "[b]f[/b] — start from ★ favourites, [b]o[/b] — settings, [b]u[/b] — components, "
                "[b]?[/b] — help.\nWeb page: [u]http://{ip}:{port}/[/u]", ip=lan_ip(), port=port)
        ip = lan_ip()
        label, style = STATE_LABELS[stream.view_state]
        lines = [
            t("[b]{name}[/b]   [{style}]{state}[/{style}]   path [b]{path}[/b] "
              "(port {port}, {mode}, {quality})",
              name=escape(stream.name), style=style, state=t(label), path=stream.path,
              port=stream.port, mode=MODE_LABEL[stream.mode], quality=stream.quality),
            t("Player address:  [u]http://{ip}:{port}/{id}[/u]   "
              "[dim](playlist: /{id}.m3u · all: /playlist.m3u)[/dim]",
              ip=ip, port=stream.port, id=stream.id),
        ]
        if stream.recording:
            lines.append(t("[bold red]● RECORDING[/bold red] {file} · {size}",
                           file=escape(str(stream.record_file or "")),
                           size=fmt_bytes(stream.record_size())))
        extras = [t("queue repeats ([b]w[/b])")] if stream.repeat else []
        if stream.subtitles:
            extras.append(t("subtitles: {code} ([b]t[/b])", code=stream.subtitles))
        if extras:
            lines.append(" · ".join(extras))
        item = stream.item
        if item:
            lines.append(t("Now: [b]{title}[/b]", title=escape(item.title)))
            if item.duration:
                lines.append(f"{progress_bar(item.position / item.duration)} "
                             f"{fmt_time(item.position)} / {fmt_time(item.duration)}"
                             f"   [dim]([ / ] — ∓60 s)[/dim]")
            elif item.live:
                lines.append(t("live, {time} into this session", time=fmt_time(item.position)))
            if stream.output_info:
                lines.append(t("Output:  {info}", info=escape(stream.output_info)))
            progress = stream.progress
            if stream.state == "streaming":
                speed = stream.encode_speed()
                speed_text = f"{speed:.2f}x" if speed is not None else t("measuring…")
                if speed is not None and speed < 0.95:
                    speed_text = t("[red]{value} — the server cannot encode fast enough[/red]",
                                   value=speed_text)
                bitrate = f"{progress['bitrate']:.0f} kb/s" if progress.get("bitrate") else "—"
                lines.append(t("ffmpeg: speed {speed} · bitrate {bitrate} · frames {frames} "
                               "· fps {fps}", speed=speed_text, bitrate=bitrate,
                               frames=progress.get("frame", 0), fps=progress.get("fps") or "—")
                             + (t(" · [red]{n} dropped[/red]", n=progress["drop"])
                                if progress.get("drop") else ""))
                quiet = time.monotonic() - stream.last_data
                if quiet > 10 and not stream.stalled:
                    lines.append(t("[yellow]no data for {quiet}s (restart after {limit}s)[/yellow]",
                                   quiet=int(quiet), limit=self.cfg["data_timeout"]))
        if stream.retries:
            lines.append(t("[yellow]consecutive failures: {n} of {total}[/yellow]",
                           n=stream.retries, total=self.cfg["max_retries"]))
        if stream.message:
            lines.append(f"[red]{escape(stream.message)}[/red]")
            if is_bot_check(stream.message) or "not a bot" in stream.message:
                lines.append(t("[yellow]What to do: [b]u[/b] — update yt-dlp (or 'Own copy'), "
                               "[b]o[/b] — set cookies_from_browser: firefox[/yellow]"))
        if stream.items:
            lines.append("")
            lines.append(t("Queue ([b]i[/b] — manager, [b]b[/b] — save current to ★):"))
            first = max(0, min(stream.current - 3, len(stream.items) - 12))  # keep the cursor visible
            if first:
                lines.append(t(" … {n} before", n=first))
            for index, queued in enumerate(stream.items[first:first + 12], first):
                mark = ("[bold green]▶[/]" if index == stream.current and stream.state != "finished"
                        else ("[red]✖[/]" if queued.error
                              else ("[blue]✔[/]" if queued.done else "·")))
                lines.append(f" {mark} {index + 1}. {escape((queued.title or queued.url)[:66])}"
                             + (f" [dim]({fmt_time(queued.duration)})[/dim]"
                                if queued.duration else ""))
            if len(stream.items) > first + 12:
                lines.append(t(" … {n} more", n=len(stream.items) - first - 12))
        lines += ["", t("[b]On the old machine[/b] ([b]c[/b] to copy):"),
                  f"[cyan]{escape(mpv_command(ip, stream.port, stream.id))}[/cyan]"]
        return "\n".join(lines)
