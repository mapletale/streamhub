"""Translation coverage and the command line."""
from __future__ import annotations

import ast
import asyncio
import json
from pathlib import Path

import pytest

from streamhub import cli, i18n
from streamhub.config import EDITABLE, MODE_HINT
from streamhub.maintenance import KIND_LABEL
from streamhub.ui.app import STATE_LABELS, StreamHubApp
from streamhub.ui.help import HELP

PACKAGE = Path(__file__).resolve().parents[1] / "streamhub"


def translatable_strings() -> set[str]:
    """Every string that can reach ``t()``: literals plus the tables fed through it."""
    found: set[str] = {HELP}
    for path in PACKAGE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            if (node.func.id == "t" and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)):
                found.add(node.args[0].value)
            # kb() passes its description through t() at import time (footer labels)
            if (node.func.id == "kb" and len(node.args) >= 3
                    and isinstance(node.args[2], ast.Constant)
                    and isinstance(node.args[2].value, str) and node.args[2].value):
                found.add(node.args[2].value)
    found |= {label for label, _style in STATE_LABELS.values()}
    found |= set(MODE_HINT.values())
    found |= set(KIND_LABEL.values())
    found |= {description for _key, description in EDITABLE}
    found |= {label for _key, label, _width in StreamHubApp.STREAM_COLUMNS}
    found |= {label for _key, label, _width in StreamHubApp.CLIENT_COLUMNS}
    return found


def test_language_detection(monkeypatch):
    monkeypatch.delenv("STREAMHUB_LANG", raising=False)
    monkeypatch.setenv("LANG", "ru_RU.UTF-8")
    assert i18n.detect_language() == "ru"
    assert i18n.detect_language("de") == "de"
    monkeypatch.setenv("STREAMHUB_LANG", "fr")
    assert i18n.detect_language() == "fr"
    monkeypatch.setenv("LANG", "C")
    monkeypatch.delenv("STREAMHUB_LANG")
    assert i18n.detect_language() == "en"


def test_unknown_language_falls_back_to_english():
    assert i18n.set_language("klingon") == "en"
    assert i18n.t("Streams") == "Streams"
    i18n.set_language("en")


def test_russian_catalogue_is_current():
    catalogue = json.loads((PACKAGE / "locales" / "ru.json").read_text(encoding="utf-8"))
    known = translatable_strings()

    stale = [key for key in catalogue if key not in known]
    assert not stale, ("ru.json has entries that no longer exist in the code: "
                       + "; ".join(repr(k[:60]) for k in stale[:5])
                       + " — run tools/make_ru_locale.py")

    missing = [key for key in known if key not in catalogue]
    coverage = 1 - len(missing) / max(1, len(known))
    assert coverage > 0.9, (f"only {coverage:.0%} of the interface is translated; "
                            f"missing for example: {missing[:5]}")


def test_russian_catalogue_keeps_placeholders():
    i18n.set_language("ru")
    try:
        assert i18n.t("Streams") == "Потоки"
        assert "7" in i18n.t("Stream #{id} copied", id=7)
        assert i18n.t("not a key in the catalogue") == "not a key in the catalogue"
    finally:
        i18n.set_language("en")


def test_cli_parser_basics():
    parser = cli.build_parser()
    args = parser.parse_args(["https://y/1", "-q", "480p", "--mode", "audio", "--port", "9000"])
    assert args.urls == ["https://y/1"] and args.quality == "480p"
    assert args.mode == "audio" and args.port == 9000
    assert parser.parse_args(["--headless"]).headless is True


def test_cli_paths(capsys):
    assert cli.main(["--paths"]) == 0
    printed = capsys.readouterr().out
    assert "config:" in printed and "log:" in printed


def test_only_ffmpeg_is_required_to_start(cfg):
    """yt-dlp and node can be installed from the inside, which needs a running program."""
    cfg = dict(cfg, ytdlp="no-such-ytdlp", ytdlp_args=["--js-runtimes", "no-such-node"],
               ffmpeg="no-such-ffmpeg")
    missing = cli.missing_tools(cfg)
    assert "no-such-ffmpeg" in missing
    assert not any("ytdlp" in name or "node" in name for name in missing)


def test_cli_rejects_nonsense(capsys, monkeypatch, cfg):
    parser = cli.build_parser()
    for bad in (["--port", "99999"], ["--port", "0"], ["--subtitles", "?!"]):
        with pytest.raises(SystemExit):
            parser.parse_args(bad)
    monkeypatch.setattr(cli, "load_config", lambda: (cfg, []))
    monkeypatch.setattr(cli, "missing_tools", lambda _cfg: [])
    assert cli.main(["/no/such/movie.mkv", "--headless"]) == 2
    assert "/no/such/movie.mkv" in capsys.readouterr().err


def test_unknown_preset_is_reported(cfg, monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_config", lambda: (cfg, []))
    monkeypatch.setattr(cli, "missing_tools", lambda _cfg: [])
    assert cli.main(["--preset", "nope", "--headless"]) == 2
    assert "Unknown preset" in capsys.readouterr().err


@pytest.mark.asyncio
async def test_headless_serves_and_stops(cfg):
    stop = asyncio.Event()
    task = asyncio.create_task(cli.run_headless(cfg, [], [], stop=stop))
    await asyncio.sleep(0.5)
    reader, writer = await asyncio.open_connection("127.0.0.1", cfg["base_port"])
    writer.write(b"GET /status HTTP/1.0\r\n\r\n")
    await writer.drain()
    answer = (await asyncio.wait_for(reader.read(60000), 5)).decode()
    writer.close()
    assert "200 OK" in answer and '"streams"' in answer
    stop.set()
    assert await asyncio.wait_for(task, 10) == 0
