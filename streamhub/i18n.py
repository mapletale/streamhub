"""Tiny translation layer.

English strings are the keys, so a missing or incomplete catalogue simply shows English —
there is no way for a translation to break the program.

Adding a language: drop ``locales/<code>.json`` next to this file with ``{"English": "Translated"}``
pairs and run StreamHub with ``--lang <code>`` (or ``STREAMHUB_LANG=<code>``).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

LOCALES_DIR = Path(__file__).with_name("locales")

_catalogue: dict[str, str] = {}
_language = "en"


def available_languages() -> list[str]:
    out = ["en"]
    try:
        out += sorted(p.stem for p in LOCALES_DIR.glob("*.json"))
    except OSError:
        pass
    return out


def detect_language(explicit: str | None = None) -> str:
    """``--lang`` wins, then ``STREAMHUB_LANG``, then the usual locale variables."""
    for value in (explicit, os.environ.get("STREAMHUB_LANG")):
        if value and value.strip() and value.strip().lower() != "auto":
            return value.strip().lower()[:5]
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(var, "")
        if value and value.lower() not in ("c", "posix"):
            return value.split(".")[0].split("_")[0].lower()
    return "en"


def set_language(code: str | None) -> str:
    """Load a catalogue. Unknown or missing languages quietly fall back to English."""
    global _catalogue, _language
    code = (code or "en").lower()
    _catalogue, _language = {}, "en"
    if code in ("en", "c", "posix"):
        return _language
    path = LOCALES_DIR / f"{code}.json"
    if not path.exists() and "-" in code:
        path = LOCALES_DIR / f"{code.split('-')[0]}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            _catalogue = {str(k): str(v) for k, v in data.items() if v}
            _language = path.stem
    except (OSError, ValueError):
        pass
    return _language


def language() -> str:
    return _language


def t(text: str, **kwargs) -> str:
    """Translate ``text`` and apply ``str.format`` placeholders."""
    out = _catalogue.get(text, text)
    if kwargs:
        try:
            return out.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            return text.format(**kwargs)
    return out
