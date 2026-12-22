"""Keeping the moving parts fresh.

YouTube breaks extraction regularly and yt-dlp fixes it within days, so the single most useful
maintenance action is "update yt-dlp". Distribution packages are usually weeks behind, which is
why StreamHub can install its own copy into a private virtualenv — no sudo, nothing system-wide.
"""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

from .resolve import BotCheckError, forget, reset_state, resolve, sticky_args
from .util import VENV_DIR, run_capture, tool_version

# The bare package cannot solve YouTube's JavaScript challenges: the solver (yt-dlp-ejs) is in
# "default". The "deno" extra brings the JavaScript runtime itself, no sudo needed.
YTDLP_SPEC = "yt-dlp[default]"
YTDLP_OWN_SPEC = "yt-dlp[default,deno]"
TEXTUAL_SPEC = "textual>=8.0,<9.0"
# Older runtimes are ignored by yt-dlp; Ubuntu 24.04 still ships node 18.
MIN_RUNTIME = {"deno": (2, 3, 0), "node": (22, 0, 0), "bun": (1, 2, 11)}


def own_deno() -> str | None:
    path = VENV_DIR / "bin" / "deno"
    return str(path) if path.exists() else None


def runtime_too_old(name: str, version: str) -> bool:
    numbers = re.search(r"(\d+)\.(\d+)\.(\d+)", version or "")
    return bool(numbers and name in MIN_RUNTIME
                and tuple(int(n) for n in numbers.groups()) < MIN_RUNTIME[name])


async def js_runtime() -> tuple[str, str, bool] | None:
    """The JavaScript runtime yt-dlp will use: ``(name, version, new enough)``."""
    old = None
    for name in ("deno", "node", "bun"):
        command = own_deno() if name == "deno" and own_deno() else name
        if not shutil.which(command):
            continue
        version = (await tool_version(command)).strip()
        if not runtime_too_old(name, version):
            return name, version, True
        old = old or (name, version, False)
    return old


def _script_python(executable: str) -> str:
    """The interpreter a pip-installed script belongs to; ours may live inside a pipx virtualenv."""
    try:
        with open(tool_path(executable), "rb") as handle:
            first = handle.readline(300).decode("utf-8", "replace").strip()
    except OSError:
        return sys.executable
    interpreter = first[2:].strip()
    return interpreter if first.startswith("#!/") and Path(interpreter).exists() else sys.executable


def venv_python(venv: Path = VENV_DIR) -> Path | None:
    for relative in ("bin/python", "bin/python3", "Scripts/python.exe"):
        candidate = venv / relative
        if candidate.exists():
            return candidate
    return None


def tool_path(name: str) -> str:
    return shutil.which(name) or name


def ytdlp_install_kind(cfg) -> str:
    """Where yt-dlp came from — that decides how it can be updated."""
    try:
        resolved = str(Path(tool_path(cfg["ytdlp"])).resolve())
    except OSError:
        resolved = tool_path(cfg["ytdlp"])
    if str(VENV_DIR) in resolved:
        return "venv"
    if "pipx" in resolved:
        return "pipx"
    if "/.local/bin" in resolved:
        return "pip-user"
    if resolved.startswith(("/usr/bin", "/usr/lib", "/bin", "/snap")):
        return "system"
    return "binary"


KIND_LABEL = {
    "venv": "StreamHub's own copy",
    "pipx": "pipx",
    "pip-user": "pip --user",
    "system": "distribution package (usually weeks behind)",
    "binary": "standalone binary",
}


async def _pip(python, args: list[str], timeout: float = 900) -> tuple[int, str]:
    rc, out, err = await run_capture([str(python), "-m", "pip", *args], timeout)
    return rc, (out.decode("utf-8", "replace") + err).strip()


async def install_own_ytdlp(log) -> str | None:
    """Install a fresh yt-dlp into StreamHub's virtualenv and return its path."""
    python = venv_python()
    if python is None:
        log(f"creating {VENV_DIR} …")
        rc, _, err = await run_capture([sys.executable, "-m", "venv", str(VENV_DIR)], 300)
        if rc:
            log(f"could not create the virtualenv: {err[:160]}", "error")
            return None
        python = venv_python()
    if python is None:
        return None
    log("installing the latest yt-dlp into StreamHub's own virtualenv (a minute or two) …")
    rc, text = await _pip(python, ["install", "-q", "-U", YTDLP_OWN_SPEC])
    if rc:  # there is no deno build for some machines (32-bit ARM, for example)
        rc, text = await _pip(python, ["install", "-q", "-U", YTDLP_SPEC])
    for line in text.splitlines()[-3:]:
        if line.strip():
            log("pip: " + line.strip()[:160])
    executable = python.parent / "yt-dlp"
    if rc or not executable.exists():
        log("pip could not install yt-dlp (no internet?)", "error")
        return None
    reset_state()
    return str(executable)


async def update_ytdlp(cfg, log) -> bool:
    """Update yt-dlp using whatever mechanism installed it."""
    executable, kind = cfg["ytdlp"], ytdlp_install_kind(cfg)
    before = await tool_version(executable)
    log(f"updating yt-dlp ({KIND_LABEL.get(kind, kind)}), currently {before} …")
    if kind == "venv":
        python = venv_python()
        spec = YTDLP_OWN_SPEC if own_deno() else YTDLP_SPEC
        rc, text = await _pip(python, ["install", "-q", "-U", spec]) if python else (1, "no venv")
    elif kind == "pipx":
        rc, out, err = await run_capture(["pipx", "upgrade", "yt-dlp"], 900)
        text = (out.decode("utf-8", "replace") + err).strip()
    elif kind == "pip-user":
        rc, text = await _pip(_script_python(executable),
                              ["install", "-q", "-U", "--user", YTDLP_SPEC])
    elif kind == "binary":
        rc, out, err = await run_capture([executable, "-U"], 900)
        text = (out.decode("utf-8", "replace") + err).strip()
    else:
        log("yt-dlp came from a distribution package, so it cannot be updated from here without "
            "sudo. Use 'Own copy': StreamHub installs a fresh yt-dlp for itself and uses that.",
            "warn")
        return False
    for line in text.splitlines()[-4:]:
        if line.strip():
            log("yt-dlp: " + line.strip()[:160])
    after = await tool_version(executable)
    reset_state()
    if after != before:
        log(f"yt-dlp updated: {before} → {after}")
        return True
    if rc:
        log(f"the update failed, still on {after}", "error")
        return False
    log(f"version unchanged ({after}) — it was already current")
    return True


async def update_textual(log) -> bool:
    inside_venv = str(Path(sys.prefix).resolve()).startswith(str(VENV_DIR.resolve()))
    if not inside_venv:
        log("textual was not installed by StreamHub — update it the same way you installed it "
            "(for example: pipx upgrade streamhub-tv, or pip install -U textual)", "warn")
        return False
    log("updating textual …")
    rc, text = await _pip(sys.executable, ["install", "-q", "-U", TEXTUAL_SPEC])
    for line in text.splitlines()[-3:]:
        if line.strip():
            log("pip: " + line.strip()[:160])
    if rc == 0:
        log("textual updated; restart StreamHub to use it")
    return rc == 0


async def check_youtube(cfg, url: str, log) -> bool:
    """One real request, so you can see whether cookies and workarounds actually help."""
    log(f"checking YouTube access with '{url[:60]}' …")
    try:
        forget(url)
        result = await resolve(url, "480p", cfg, log=log)
    except BotCheckError as error:
        log(f"bot check not defeated: {error}", "error")
        return False
    except Exception as error:  # noqa: BLE001
        log(f"failed: {error}", "error")
        return False
    workaround = sticky_args()
    log(f"got links: '{result.title[:60]}', {result.vcodec} {result.height or '?'}p"
        + (" · workaround: yt-dlp " + " ".join(workaround) if workaround else ""))
    return True
