"""Shared fixtures.

The XDG variables are set *before* anything imports StreamHub, so the tests never touch the
real ~/.config/streamhub of the person running them.
"""
from __future__ import annotations

import os
import socket
import stat
import tempfile

_SANDBOX = tempfile.mkdtemp(prefix="streamhub-tests-")
os.environ["XDG_CONFIG_HOME"] = os.path.join(_SANDBOX, "config")
os.environ["XDG_STATE_HOME"] = os.path.join(_SANDBOX, "state")
os.environ["XDG_DATA_HOME"] = os.path.join(_SANDBOX, "data")
os.environ["XDG_CACHE_HOME"] = os.path.join(_SANDBOX, "cache")
os.environ.setdefault("STREAMHUB_LANG", "en")

import pytest  # noqa: E402

from streamhub import config as config_module  # noqa: E402
from streamhub import resolve as resolve_module  # noqa: E402


@pytest.fixture
def sandbox() -> str:
    return _SANDBOX


@pytest.fixture
def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def cfg(free_port) -> dict:
    """A validated configuration pointing at a free port, with throttling disabled."""
    base, _ = config_module.validate({})
    base.update(base_port=free_port, ytdlp_min_interval=0, botcheck_cooldown=0,
                record_dir=os.path.join(_SANDBOX, "recordings"))
    return base


@pytest.fixture(autouse=True)
def clean_state():
    """Each test starts with an empty streams.json: otherwise one test restores another's hub."""
    from streamhub.util import STATE_FILE
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.unlink(missing_ok=True)
    yield
    STATE_FILE.unlink(missing_ok=True)


@pytest.fixture(autouse=True)
def clean_resolver():
    """Every test starts without cached URLs, learned workarounds or cooldowns."""
    resolve_module.reset_state()
    yield
    resolve_module.reset_state()


@pytest.fixture
def script(tmp_path):
    """Write an executable Python script and return its path (used to fake yt-dlp)."""
    counter = {"n": 0}

    def make(body: str, name: str | None = None) -> str:
        counter["n"] += 1
        path = tmp_path / (name or f"fake-{counter['n']}")
        path.write_text("#!/usr/bin/env python3\n" + body)
        path.chmod(path.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
        return str(path)

    return make


class FakeWriter:
    """Minimal stand-in for an asyncio StreamWriter."""

    class _Transport:
        @staticmethod
        def abort() -> None:
            pass

    transport = _Transport()

    def write(self, data) -> None:
        pass

    async def drain(self) -> None:
        pass

    def close(self) -> None:
        pass

    def get_extra_info(self, name, default=None):
        return default


@pytest.fixture
def writer() -> FakeWriter:
    return FakeWriter()
