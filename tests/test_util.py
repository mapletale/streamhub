from streamhub import util


def test_time_and_size_formatting():
    assert util.fmt_time(None) == "--:--"
    assert util.fmt_time(-5) == "00:00"
    assert util.fmt_time(3661) == "1:01:01"
    assert util.fmt_bytes(0) == "0 B"
    assert util.fmt_bytes(1536).startswith("1.5 KB")
    assert util.fmt_rate(1000) == "8 kb/s"
    assert util.fmt_rate(10_000_000).endswith("Mb/s")


def test_extract_urls_handles_messy_text():
    text = "look (https://youtu.be/abc12345678), nice.\nhttps://youtu.be/abc12345678"
    assert util.extract_urls(text) == ["https://youtu.be/abc12345678"]
    assert util.extract_urls("[https://e.com/x]") == ["https://e.com/x"]
    assert util.extract_urls("\x00\x00\n" + "z" * 400) == []
    assert util.extract_urls(None) == []


def test_extract_urls_finds_local_files(tmp_path):
    movie = tmp_path / "clip.mp4"
    movie.write_bytes(b"x")
    assert util.extract_urls(str(movie)) == [str(movie)]


def test_playlist_detection():
    assert util.is_playlist_url("https://www.youtube.com/playlist?list=PL1")
    assert util.is_playlist_url("https://youtube.com/@channel/videos")
    assert not util.is_playlist_url("https://youtu.be/abc12345678")
    assert not util.is_playlist_url("/home/user/video.mkv")


def test_video_id():
    assert util.video_id("https://youtu.be/abc12345678") == "abc12345678"
    assert util.video_id("https://www.youtube.com/watch?v=abc12345678&t=5") == "abc12345678"
    assert util.video_id("https://example.com/") is None


def test_safe_filename():
    assert util.safe_filename("Hello / World: part 1") == "Hello World part 1"
    assert util.safe_filename("///") == "stream"
    assert len(util.safe_filename("x" * 300)) <= 120


def test_short_version():
    assert util.short_version("ffmpeg version 6.1.1-3ubuntu5 Copyright") == "6.1.1-3ubuntu5"
    assert util.short_version("2026.11.02") == "2026.11.02"


async def test_run_capture_timeout(script):
    path = script("import time\ntime.sleep(30)\n")
    try:
        await util.run_capture([path], 0.5)
    except RuntimeError as error:
        assert "timed out" in str(error)
    else:  # pragma: no cover
        raise AssertionError("the timeout did not fire")


def test_safe_filename_counts_bytes():
    """120 Cyrillic letters plus the date used to exceed the 255-byte limit: no recording at all."""
    assert len((util.safe_filename("Ж" * 300)).encode()) <= 180


def test_folder_becomes_a_queue(tmp_path, monkeypatch):
    for name in ("Episode 10.mkv", "Episode 2.mkv", "cover.jpg", ".hidden.mp4"):
        (tmp_path / name).write_bytes(b"x")
    (tmp_path / "Extras").mkdir()
    (tmp_path / "Extras" / "bonus.mp4").write_bytes(b"x")
    names = [p.rsplit("/", 1)[-1] for p in util.extract_urls(str(tmp_path))]
    assert names == ["Episode 2.mkv", "Episode 10.mkv", "bonus.mp4"]
    monkeypatch.chdir(tmp_path)
    assert util.extract_urls("Episode 2.mkv") == [str(tmp_path / "Episode 2.mkv")]  # absolute


def test_channel_links():
    assert util.is_playlist_url("https://www.youtube.com/@NASA")
    assert util.playlist_target("https://www.youtube.com/@NASA") == "https://www.youtube.com/@NASA/videos"
    assert not util.is_playlist_url("https://www.youtube.com/@NASA/live")
    assert not util.is_playlist_url("https://shop.example/?wishlist=1")
    url = "https://www.youtube.com/playlist?list=PL1"
    assert util.playlist_target(url) == url
