import pytest

from streamhub.ffmpeg import build_command, can_copy
from streamhub.resolve import Resolved

BASE = {"title": "t", "duration": 10, "live": False, "video_url": "u", "audio_url": None,
        "acodec": "mp4a", "pix_fmt": "yuv420p"}


def make(**kwargs) -> Resolved:
    return Resolved(**{**BASE, **kwargs})


@pytest.mark.parametrize(("resolved", "quality", "mode", "expected"), [
    (make(vcodec="avc1.4d401f", height=720, fps=60), "720p60", "auto", True),
    (make(vcodec="avc1", height=1080, fps=30), "720p60", "auto", False),
    (make(vcodec="vp09.00", height=480, fps=30), "480p", "auto", False),
    (make(vcodec="h264", height=720, fps=60), "720p30", "auto", False),
    (make(vcodec="avc1", height=480, fps=30, pix_fmt="yuv420p10le"), "480p", "auto", False),
    (make(vcodec="avc1", height=360, fps=30), "480p", "transcode", False),
    # unknown height: fine at 720p, refused below — otherwise 1080p reaches a 240p client
    (make(vcodec="avc1", height=None, fps=None), "720p60", "auto", True),
    (make(vcodec="avc1", height=None, fps=None), "480p", "auto", False),
])
def test_can_copy(resolved, quality, mode, expected):
    assert can_copy(resolved, quality, mode) is expected


def test_copy_command(cfg):
    command = build_command(cfg, ["-re"], make(vcodec="avc1", height=720, fps=30),
                            "720p30", True, 0, 0)
    assert command[command.index("-c:v") + 1] == "copy"
    assert command[-1] == "pipe:1"
    assert "-sn" in command and "-dn" in command


def test_transcode_fixed_canvas_and_seek(cfg):
    command = build_command(cfg, ["-re"], make(vcodec="avc1", height=720, fps=30),
                            "480p", False, 123.5, 60.25, "fixed")
    assert any("pad=854:480" in part for part in command)
    assert command.index("-ss") < command.index("-i")
    assert "123.50" in command
    assert command[command.index("-output_ts_offset") + 1] == "60.250"
    assert "libx264" in command and str(cfg["x264_crf"]) in command


def test_audio_only_uses_the_audio_url(cfg):
    resolved = make(vcodec="none", height=None, fps=None, audio_only=True, audio_url="AUDIO")
    command = build_command(cfg, ["-re"], resolved, "480p", False, 0, 0, "audio")
    assert "-vn" in command and "libx264" not in command
    assert "AUDIO" in command and "u" not in command[command.index("-i") + 1:][:1]


def test_live_input_is_not_paced_or_seeked(cfg):
    command = build_command(cfg, ["-re"], make(vcodec="avc1", height=720, fps=30, live=True),
                            "720p30", True, 500, 0)
    assert "-ss" not in command and "-re" not in command


def test_hls_input_disables_persistent_connections(cfg):
    command = build_command(cfg, ["-re"], make(vcodec="avc1", height=720, fps=30,
                                               video_url="https://x/y.m3u8"), "720p30", True, 0, 0)
    assert "-http_persistent" in command
    assert "-reconnect" not in command


def test_recording_uses_tee_with_onfail_ignore(cfg):
    command = build_command(cfg, ["-re"], make(vcodec="avc1", height=720, fps=30),
                            "720p30", True, 0, 0, record_path="/tmp/out put.ts")
    assert command[command.index("-f") + 1] == "tee"
    spec = command[-1]
    assert spec.startswith("[f=mpegts:mpegts_flags=+resend_headers]pipe\\:1|")
    assert "onfail=ignore" in spec and "/tmp/out put.ts" in spec
    assert "pipe:1" not in command[:-1]


def test_recording_to_mkv_switches_container(cfg):
    command = build_command(cfg, ["-re"], make(vcodec="avc1", height=720, fps=30),
                            "720p30", True, 0, 0, record_path="/tmp/out.mkv")
    assert "[f=matroska:onfail=ignore]/tmp/out.mkv" in command[-1]


def test_media_server_headers_are_forwarded_without_injection(cfg):
    resolved = make(vcodec="avc1", height=480, fps=30, video_url="https://cdn/v.mp4",
                    headers={"Referer": "https://site/\r\nX-Evil: 1"})
    command = build_command(cfg, [], resolved, "480p", True, 0, 0)
    assert command[command.index("-headers") + 1] == "Referer: https://site/X-Evil: 1\r\n"
    rtmp = build_command(cfg, [], make(vcodec="avc1", height=480, fps=30, video_url="rtmp://h/live"),
                         "480p", True, 0, 0)
    assert "-reconnect" not in rtmp


def test_subtitles_forbid_copying():
    resolved = make(vcodec="avc1", height=360, fps=30)
    assert can_copy(resolved, "480p", "auto") and not can_copy(resolved, "480p", "auto", "/tmp/a.srt")
