from streamhub import config
from streamhub.util import CONFIG_FILE


def test_quality_normalisation():
    assert config.normalise_quality(720) == "720p60"
    assert config.normalise_quality(480) == "480p"
    assert config.normalise_quality(" 480P ") == "480p"
    assert config.normalise_quality("1080") == "1080p30"
    assert config.normalise_quality("nonsense") == "720p60"
    assert config.parse_quality("720p30") == (720, 30)
    assert config.parse_quality("240p") == (240, 30)
    assert config.parse_quality("1080p30") == (1080, 30)


def test_validate_clamps_and_reports():
    cfg, notes = config.validate({
        "base_port": "99999",
        "idle_timeout": "abc",
        "lan_only": "no",
        "allow_nets": ["192.168.0.0/16", "not a network"],
        "default_mode": "x264",
        "ytdlp_args": "a string",
        "record_container": "avi",
    })
    assert cfg["base_port"] == 65535
    assert cfg["idle_timeout"] == config.DEFAULTS["idle_timeout"]
    assert cfg["lan_only"] is False
    assert cfg["allow_nets"] == ["192.168.0.0/16"]
    assert cfg["default_mode"] == "auto"
    assert cfg["ytdlp_args"] == config.DEFAULTS["ytdlp_args"]
    assert cfg["record_container"] == "ts"
    assert len(notes) >= 6


def test_validate_defaults_are_silent():
    cfg, notes = config.validate(dict(config.DEFAULTS))
    assert notes == []
    assert cfg["presets"]["netbook"]["quality"] == "480p"


def test_retry_args_accept_strings():
    cfg, _ = config.validate({"ytdlp_retry_args": ["--rm-cache-dir", ["--extractor-args", "x"]]})
    assert cfg["ytdlp_retry_args"] == [["--rm-cache-dir"], ["--extractor-args", "x"]]


def test_load_writes_the_file_back():
    cfg, _ = config.load()
    assert CONFIG_FILE.exists()
    assert cfg["base_port"] == config.DEFAULTS["base_port"]
    import json
    stored = json.loads(CONFIG_FILE.read_text())
    assert "ytdlp_retry_args" in stored and "record_dir" in stored


def test_favourites_roundtrip():
    config.save_favourites([])
    added = config.add_favourites([("https://example.com/a", "A"),
                                   ("https://example.com/a", "A again")])
    assert added == 1
    favourites = config.load_favourites()
    assert favourites[0]["title"] == "A again"
    assert config.add_favourites([("https://example.com/b", "")]) == 1
    assert len(config.load_favourites()) == 2


def test_infinity_and_nan_do_not_crash():
    """Python's JSON reader accepts both, int() does not."""
    cfg, notes = config.validate({"idle_timeout": float("inf"), "default_quality": float("nan")})
    assert cfg["idle_timeout"] == config.DEFAULTS["idle_timeout"]
    assert cfg["default_quality"] == "720p60" and notes


def test_unknown_x264_preset_is_replaced():
    cfg, notes = config.validate({"x264_preset": "warp-speed"})
    assert cfg["x264_preset"] == "veryfast" and any("x264_preset" in note for note in notes)


def test_hold_threshold_fits_into_the_player_queue():
    cfg, _ = config.validate({"client_queue_mb": 1, "pause_queue_kb": 4096})
    assert cfg["pause_queue_kb"] < 1024


def test_a_typo_does_not_destroy_the_files():
    from streamhub.util import CONFIG_DIR, CONFIG_FILE, FAVOURITES_FILE
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text('{"api_token": "secret",}')      # a trailing comma
    _, notes = config.load()
    assert "secret" in CONFIG_FILE.with_name("config.json.broken").read_text()
    assert any("config.json.broken" in note for note in notes)

    FAVOURITES_FILE.write_text('[{"url": "https://y/1"},]')
    config.add_favourites([("https://y/2", "Two")])
    assert "https://y/1" in FAVOURITES_FILE.with_name("favorites.json.broken").read_text()
    for path in (CONFIG_FILE, FAVOURITES_FILE):
        path.unlink()
