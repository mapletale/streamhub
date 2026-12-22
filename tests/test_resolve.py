import json

import pytest

from streamhub import resolve as R

GOOD_JSON = {
    "title": "A video", "duration": 123, "is_live": False,
    "requested_formats": [
        {"url": "https://x/v.mp4", "vcodec": "avc1.4d401f", "acodec": "none", "height": 1080,
         "fps": 30, "format_id": "137", "pix_fmt": "yuv420p",
         "http_headers": {"User-Agent": "UA/1"}},
        {"url": "https://x/a.m4a", "vcodec": "none", "acodec": "mp4a.40.2", "format_id": "140"},
    ],
}

# the fake yt-dlp prints this exact JSON text
PRINT_GOOD = f"print({json.dumps(GOOD_JSON)!r})"

FALLBACK_ONLY = f"""
import sys
args = sys.argv[1:]
selector = args[args.index("-f") + 1] if "-f" in args else ""
if "avc1" in selector:
    print("ERROR: [youtube] xx: Requested format is not available", file=sys.stderr)
    sys.exit(1)
{PRINT_GOOD}
"""

BOT_CHECK = f"""
import os, sys
args = sys.argv[1:]
open(os.environ["ATTEMPTS"], "a").write(" ".join(args) + "\\n")
if "youtube:player_client=tv" not in args:
    print("ERROR: [youtube] zz: Sign in to confirm you're not a bot. "
          "Use --cookies-from-browser or --cookies for the authentication.", file=sys.stderr)
    sys.exit(1)
{PRINT_GOOD}
"""

ALWAYS_BOT = """
import sys
print("ERROR: Sign in to confirm you're not a bot", file=sys.stderr)
sys.exit(1)
"""


def test_error_messages_are_human():
    assert "not a bot" in R.explain_error("ERROR: Sign in to confirm you are not a bot", 1)
    assert R.explain_error("ERROR: Private video", 1) == "private video"
    assert R.is_bot_check("HTTP Error 429: Too Many Requests")
    assert not R.is_bot_check("ERROR: Video unavailable")


def test_version_age():
    assert R.version_age_days("2020.01.01") > 1000
    assert R.version_age_days("not a version") is None


async def test_fallback_selector_saves_the_day(cfg, script):
    cfg["ytdlp"], cfg["ytdlp_args"] = script(FALLBACK_ONLY), []
    messages = []
    resolved = await R.resolve("https://y/watch?v=aaaaaaaaaaa", "720p60", cfg,
                               log=lambda m, level="info": messages.append(m))
    assert resolved.title == "A video"
    assert resolved.video_url.endswith("v.mp4") and resolved.audio_url.endswith("a.m4a")
    assert resolved.user_agent == "UA/1"
    assert any("generic" in m for m in messages)
    # second call comes from the cache
    assert await R.resolve("https://y/watch?v=aaaaaaaaaaa", "720p60", cfg) is resolved
    R.forget("https://y/watch?v=aaaaaaaaaaa")
    assert not any(key[0].startswith("https://y/") for key in R._cache)


async def test_audio_only_slot(cfg, script):
    cfg["ytdlp"], cfg["ytdlp_args"] = script(FALLBACK_ONLY), []
    resolved = await R.resolve("https://y/watch?v=bbbbbbbbbbb", "720p60", cfg, audio_only=True)
    assert resolved.audio_only and resolved.vcodec == "none"


async def test_missing_local_file(cfg, script):
    cfg["ytdlp"] = script(FALLBACK_ONLY)
    with pytest.raises(RuntimeError, match="file not found"):
        await R.resolve("/no/such/file.mp4", "480p", cfg)


async def test_bot_check_ladder_and_sticky(cfg, script, tmp_path, monkeypatch):
    attempts = tmp_path / "attempts.txt"
    monkeypatch.setenv("ATTEMPTS", str(attempts))
    cfg.update(ytdlp=script(BOT_CHECK), ytdlp_args=[], cookies_from_browser="firefox")

    messages = []
    resolved = await R.resolve("https://y/watch?v=ccccccccccc", "480p", cfg,
                               log=lambda m, level="info": messages.append(m))
    tried = [line for line in attempts.read_text().splitlines() if line.strip()]

    assert resolved.title == "A video"
    assert "-4" in tried[0] and "--cookies-from-browser firefox" in tried[0]
    assert "--rm-cache-dir" in tried[1]
    assert R.sticky_args() == ["--extractor-args", "youtube:player_client=tv"]
    assert any("trying:" in m for m in messages)

    # the workaround is remembered: the next resolve needs a single attempt
    before = len(tried)
    R.forget("https://y/watch?v=ccccccccccc")
    await R.resolve("https://y/watch?v=ccccccccccc", "480p", cfg)
    after = len([line for line in attempts.read_text().splitlines() if line.strip()])
    assert after == before + 1


async def test_unbeatable_bot_check_raises_its_own_error(cfg, script):
    cfg.update(ytdlp=script(ALWAYS_BOT), ytdlp_args=[],
               ytdlp_retry_args=[["--rm-cache-dir"]])
    with pytest.raises(R.BotCheckError, match="not a bot"):
        await R.resolve("https://y/watch?v=ddddddddddd", "480p", cfg)


async def test_probe_playlist_and_titles(cfg, script):
    playlist = """
import json, sys
print(json.dumps({"entries": [{"id": "a" * 11, "title": "First"},
                              {"url": "https://x/2", "title": "Second"}]}))
"""
    cfg["ytdlp"], cfg["ytdlp_args"] = script(playlist), []
    entries = await R.probe_playlist("https://y/playlist?list=X", cfg, 10)
    assert entries == [(f"https://www.youtube.com/watch?v={'a' * 11}", "First"),
                       ("https://x/2", "Second")]

    titles_script = """
import sys
print("aaaaaaaaaaa\\tTitle one")
print("bbbbbbbbbbb\\tTitle two")
"""
    cfg["ytdlp"] = script(titles_script)
    titles = await R.probe_titles(["https://youtu.be/aaaaaaaaaaa",
                                   "https://youtu.be/bbbbbbbbbbb"], cfg)
    assert titles["https://youtu.be/bbbbbbbbbbb"] == "Title two"


FAILS_WITH = """
import os, sys
open(os.environ["ATTEMPTS"], "a").write("x")
print({message!r}, file=sys.stderr)
sys.exit(1)
"""


@pytest.mark.parametrize("message", [
    "ERROR: [youtube] a: Sign in to confirm your age. This video may be inappropriate",
    "ERROR: [youtube] a: Private video. Sign in if you've been granted access",
])
async def test_hopeless_videos_are_not_retried(cfg, script, tmp_path, monkeypatch, message):
    """The age gate starts with the same words as the bot check and used to trigger its ladder."""
    monkeypatch.setenv("ATTEMPTS", str(tmp_path / "n"))
    cfg.update(ytdlp=script(FAILS_WITH.format(message=message)), ytdlp_args=[])
    with pytest.raises(R.PermanentError):
        await R.resolve("https://y/watch?v=eeeeeeeeeee", "480p", cfg)
    assert (tmp_path / "n").read_text() == "x"


def test_temporary_unavailability_is_retried():
    assert R.is_permanent("ERROR: Video unavailable. This video has been removed by the uploader")
    assert not R.is_permanent("Video unavailable. This content isn't available, try again later.")


async def test_cooldown_does_not_block_the_workarounds(cfg):
    import asyncio
    import time
    R._gate["cooldown"] = time.monotonic() + 30
    waiting = asyncio.create_task(R.gate(cfg))
    await asyncio.sleep(0.05)
    await asyncio.wait_for(R.gate(cfg, respect_cooldown=False), 1)
    R._gate["cooldown"] = 0.0                       # a workaround helped: nobody waits any longer
    await asyncio.wait_for(waiting, 3)


def test_missing_runtime_is_not_passed_on():
    assert R.runtime_args(["--js-runtimes", "no-such-runtime", "-v"]) == ["-v"]
    assert R.runtime_args(["--js-runtimes", "deno:/opt/deno"]) == ["--js-runtimes", "deno:/opt/deno"]


async def test_dead_playlist_entries_are_skipped(cfg, script):
    cfg["ytdlp"] = script("""
import json
print(json.dumps({"entries": [{"id": "a" * 11, "title": "[Private video]"},
                              {"id": "b" * 11, "title": "Fine"}]}))
""")
    entries = await R.probe_playlist("https://y/playlist?list=X", cfg, 10)
    assert [title for _, title in entries] == ["Fine"]
