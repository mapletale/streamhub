"""Command line entry point, including the headless (no-TUI) mode."""
from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import signal
import subprocess
import sys
import traceback
from datetime import datetime
from pathlib import Path

from . import __version__
from .config import MODES, QUALITIES, normalise_quality, subtitle_codes
from .config import load as load_config
from .config import reset as reset_config
from .i18n import available_languages, detect_language, set_language
from .util import CONFIG_FILE, LOG_FILE, VENV_DIR, extract_urls, file_log, lan_ip

TEXTUAL_SPEC = "textual>=8.0,<9.0"


# ───────────────────────────── optional self-bootstrap ─────────────────────────────

def _venv_python(venv: Path = VENV_DIR) -> Path | None:
    for relative in ("bin/python", "bin/python3", "Scripts/python.exe"):
        candidate = venv / relative
        if candidate.exists():
            return candidate
    return None


def bootstrap_textual() -> None:
    """Install Textual into a private virtualenv and re-exec, for people who just cloned the repo.

    Skipped entirely when StreamHub was installed with pip/pipx (Textual is a dependency there).
    """
    if os.environ.get("STREAMHUB_BOOT"):
        sys.exit(f"textual still will not import. Remove {VENV_DIR} and try again, "
                 "or install StreamHub with: pipx install git+https://github.com/mapletale/streamhub")
    python = _venv_python()
    broken = python is not None and subprocess.run(
        [str(python), "-c", "import textual"], capture_output=True).returncode != 0
    if python is None or broken:
        print(f"First run: installing {TEXTUAL_SPEC} into {VENV_DIR} …")
        if python is None:
            if subprocess.run([sys.executable, "-m", "venv", str(VENV_DIR)]).returncode:
                shutil.rmtree(VENV_DIR, ignore_errors=True)
                sys.exit("Could not create the virtualenv. Try: sudo apt install python3-venv")
            python = _venv_python()
        if python is None or subprocess.run(
                [str(python), "-m", "pip", "install", "-q", TEXTUAL_SPEC]).returncode:
            shutil.rmtree(VENV_DIR, ignore_errors=True)
            sys.exit("pip could not install textual (no internet?).")
    env = dict(os.environ, STREAMHUB_BOOT="1")
    root = Path(__file__).resolve().parents[1]
    if (root / "streamhub" / "__init__.py").exists():  # running from a source checkout
        env["PYTHONPATH"] = str(root) + os.pathsep + env.get("PYTHONPATH", "")
    os.execve(str(python), [str(python), "-m", "streamhub", *sys.argv[1:]], env)


# ───────────────────────────── checks ─────────────────────────────

def missing_tools(cfg: dict) -> list[str]:
    """Only what nothing works without. yt-dlp and a JS runtime can be installed from the inside
    (key u), and local files need neither, so their absence is a warning, not a refusal."""
    return [name for name in (cfg["ffmpeg"], cfg["ffprobe"]) if not shutil.which(name)]


# ───────────────────────────── headless ─────────────────────────────

async def run_headless(cfg: dict, notes: list[str], urls: list[str], quality=None, mode=None,
                       record: bool = False, stop: asyncio.Event | None = None,
                       repeat: bool = False, subtitles: str = "") -> int:
    """Run the server with no interface — for systemd, a NAS or a Raspberry Pi."""
    from .hub import Hub

    def log(message: str, level: str = "info") -> None:
        line = f"{datetime.now().isoformat(timespec='seconds')} {level} {message}"
        print(line, flush=True)
        file_log(line)

    for note in notes:
        log(f"config.json: {note}", "warn")
    hub = Hub(cfg, log)
    await hub.ensure_server()
    if not hub.listening:
        return 2
    hub.load()
    log(f"headless mode · http://{lan_ip()}:{hub.port}/ · "
        f"{len(hub.streams)} stream(s) restored")
    await hub.setup()

    if urls:
        stream = hub.new_stream(urls, quality or cfg["default_quality"],
                                mode or cfg["default_mode"])
        stream.repeat, stream.subtitles = repeat, subtitles
        stream.recording = record
        await stream.start()
    for stream in list(hub.streams.values()):
        if (stream.items and stream.state != "finished"
                and (cfg["autostart_restored"] or stream.recording)):
            await stream.start(reset_finished=False)

    stop = stop or asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass
    try:
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), 5)
            except asyncio.TimeoutError:
                hub.sample_rates()
                hub.spawn(hub.maintain())  # may wait for yt-dlp; stopping must not wait for it
    finally:
        log("shutting down")
        await hub.shutdown()
    return 0


# ───────────────────────────── entry point ─────────────────────────────

def _port(value: str) -> int:
    number = int(value)
    if not 1 <= number <= 65535:
        raise argparse.ArgumentTypeError("a port is a number from 1 to 65535")
    return number


def _language_code(value: str) -> str:
    codes = subtitle_codes(value)
    if not codes:
        raise argparse.ArgumentTypeError("expected a language code such as ru or en")
    return codes[0]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="streamhub",
        description=f"StreamHub {__version__} — re-stream YouTube and friends over your LAN")
    parser.add_argument("urls", nargs="*",
                        help="links or files to turn into one stream right away")
    parser.add_argument("-q", "--quality", type=normalise_quality, choices=QUALITIES,
                        help="quality for the stream created from the command line")
    parser.add_argument("-m", "--mode", choices=MODES, help="copy / transcode / fixed / audio")
    parser.add_argument("--preset", help="use a preset from config.json (presets section)")
    parser.add_argument("--record", action="store_true",
                        help="start recording that stream immediately")
    parser.add_argument("--repeat", action="store_true",
                        help="start that stream over when its queue ends")
    parser.add_argument("--subtitles", metavar="LANG", type=_language_code,
                        help="draw subtitles in this language into the picture, for example ru")
    parser.add_argument("--port", type=_port, help="HTTP port for this run only")
    parser.add_argument("--lang", help=f"interface language: {', '.join(available_languages())}")
    parser.add_argument("--headless", action="store_true",
                        help="no interface: just the server (systemd, NAS, Raspberry Pi)")
    parser.add_argument("--reset-config", action="store_true",
                        help="delete config.json and recreate it with the defaults")
    parser.add_argument("--paths", action="store_true", help="print the file locations and exit")
    parser.add_argument("--no-bootstrap", action="store_true",
                        help="never create a virtualenv, fail instead")
    parser.add_argument("--version", action="version", version=f"StreamHub {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.paths:
        print(f"config:     {CONFIG_FILE}")
        print(f"favourites: {CONFIG_FILE.with_name('favorites.json')}")
        print(f"state:      {CONFIG_FILE.with_name('streams.json')}")
        print(f"log:        {LOG_FILE}")
        print(f"virtualenv: {VENV_DIR}")
        return 0

    if args.reset_config:
        reset_config()
        print(f"{CONFIG_FILE} deleted and recreated with the defaults.")

    cfg, notes = load_config()
    if args.port:
        cfg["run_port"] = args.port  # this run only: saving the settings must not make it permanent
    set_language(detect_language(args.lang or (cfg.get("language") or None)))

    quality, mode = args.quality, args.mode
    if args.preset:
        preset = (cfg.get("presets") or {}).get(args.preset)
        if not preset:
            available = ", ".join(sorted(cfg.get("presets") or {})) or "none"
            print(f"Unknown preset {args.preset!r}. Available: {available}", file=sys.stderr)
            return 2
        quality = quality or preset["quality"]
        mode = mode or preset["mode"]

    missing = missing_tools(cfg)
    if missing:
        print("Not found in PATH: " + ", ".join(missing), file=sys.stderr)
        print("Install them, for example:\n"
              "  sudo apt install ffmpeg", file=sys.stderr)
        return 2
    if not shutil.which(cfg["ytdlp"]):
        notes.append(f"{cfg['ytdlp']} not found: only local files will play. Press u → 'Own copy', "
                     "or run: pipx install 'yt-dlp[default]'")

    urls = extract_urls("\n".join(args.urls))
    if args.urls and not urls:
        print("Nothing to play: no such file, link or folder with media: " + ", ".join(args.urls),
              file=sys.stderr)
        return 2

    if args.headless:
        try:
            return asyncio.run(run_headless(cfg, notes, urls, quality, mode, args.record,
                                            repeat=args.repeat, subtitles=args.subtitles or ""))
        except KeyboardInterrupt:
            return 0

    try:
        import textual  # noqa: F401
    except ImportError:
        if args.no_bootstrap:
            print("textual is not installed. pip install 'textual<9' (or use --headless).",
                  file=sys.stderr)
            return 2
        bootstrap_textual()

    from .ui import StreamHubApp
    app = StreamHubApp(cfg, notes, urls, quality, mode, record=args.record, repeat=args.repeat,
                       subtitles=args.subtitles or "")
    try:
        app.run()
    except Exception:
        file_log("=== CRASH ===\n" + traceback.format_exc())
        print(f"StreamHub crashed. The traceback is in {LOG_FILE}", file=sys.stderr)
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
