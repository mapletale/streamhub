"""Finding subtitles; drawing them is checked in test_e2e_ffmpeg.py."""
from pathlib import Path

import pytest

from streamhub import subtitles

SRT = "1\n00:00:01,000 --> 00:00:30,000\nПривет\n"


@pytest.fixture(autouse=True)
def forget_missing():
    subtitles._missing.clear()


async def test_sidecar_in_the_right_language_and_old_encoding(cfg, tmp_path):
    movie = tmp_path / "Film.mkv"
    movie.write_bytes(b"x")
    (tmp_path / "Film.srt").write_text("plain", encoding="utf-8")
    (tmp_path / "Film.rus.srt").write_bytes(SRT.encode("cp1251"))
    found = await subtitles.prepare(str(movie), "ru", cfg)
    assert "Привет" in Path(found).read_text(encoding="utf-8")
    found = await subtitles.prepare(str(movie), "en", cfg)      # nothing English: the unnamed one
    assert Path(found).read_text(encoding="utf-8") == "plain"


async def test_captions_come_from_ytdlp_once(cfg, script, tmp_path, monkeypatch):
    monkeypatch.setenv("CALLS", str(tmp_path / "calls"))
    cfg["ytdlp"] = script(f"""
import os, sys
open(os.environ["CALLS"], "a").write("x")
args = sys.argv
assert args[args.index("--sub-langs") + 1] == "ru"
open(args[args.index("-o") + 1].replace("%(ext)s", "ru.srt"), "w").write({SRT!r})
""")
    first = await subtitles.prepare("https://y/watch?v=1", "ru", cfg)
    assert "Привет" in Path(first).read_text(encoding="utf-8")
    assert await subtitles.prepare("https://y/watch?v=1", "ru", cfg) == first
    assert (tmp_path / "calls").read_text() == "x"


async def test_no_subtitles_is_not_an_error(cfg, script, tmp_path, monkeypatch):
    monkeypatch.setenv("CALLS", str(tmp_path / "calls"))
    cfg["ytdlp"] = script('import os\nopen(os.environ["CALLS"], "a").write("x")\nraise SystemExit(1)\n')
    messages = []
    for _ in range(2):
        assert await subtitles.prepare("https://y/watch?v=2", "ru", cfg,
                                       lambda m, level="info": messages.append(m)) is None
    assert (tmp_path / "calls").read_text() == "x"              # and it is not asked again at once
    assert any("playing without" in m for m in messages)


def test_choices(cfg):
    cfg["subtitle_languages"] = "ru, en;de"
    assert subtitles.choices(cfg) == ["ru", "en", "de"]
    cfg["subtitle_languages"] = ""
    assert "en" in subtitles.choices(cfg)
