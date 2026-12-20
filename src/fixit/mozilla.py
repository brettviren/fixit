"""Helpers for Firefox-family browsers (Firefox, Waterfox, LibreWolf, ...).

Covers profile discovery, ``prefs.js``/``user.js`` handling with fixit-owned
marked blocks, and detecting whether a profile is in use.
"""

from __future__ import annotations

import configparser
import json
import os
import re
from pathlib import Path
from typing import Any

from .core import FixError

# Built-in browser definitions.  ``profiles`` holds profiles.ini; the
# ``managed_storage`` directory holds per-user managed storage manifests for
# extensions.  Override or extend in config under
# [kinds.firefox-browser.browsers.<name>].
BROWSERS: dict[str, dict[str, str]] = {
    "firefox": {"profiles": "~/.mozilla/firefox", "managed_storage": "~/.mozilla/managed-storage"},
    "waterfox": {"profiles": "~/.waterfox", "managed_storage": "~/.waterfox/managed-storage"},
    "librewolf": {"profiles": "~/.librewolf", "managed_storage": "~/.librewolf/managed-storage"},
    "floorp": {"profiles": "~/.floorp", "managed_storage": "~/.floorp/managed-storage"},
}

PREF_RE = re.compile(r'^\s*user_pref\(\s*"((?:[^"\\]|\\.)*)"\s*,\s*(.*?)\s*\)\s*;\s*$')


def browsers(settings: dict[str, Any]) -> dict[str, dict[str, str]]:
    out = {k: dict(v) for k, v in BROWSERS.items()}
    for name, over in settings.get("browsers", {}).items():
        out.setdefault(name, {}).update(over)
    return out


def profiles(root: Path) -> list[tuple[str, Path]]:
    """Return (name, path) of existing profiles listed in ``root/profiles.ini``."""
    ini = root / "profiles.ini"
    if not ini.exists():
        return []
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(ini)
    out = []
    for sec in cp.sections():
        if not sec.startswith("Profile"):
            continue
        name = cp[sec].get("Name")
        path = cp[sec].get("Path")
        if not name or not path:
            continue
        p = root / path if cp[sec].get("IsRelative", "1") == "1" else Path(path)
        if p.is_dir():
            out.append((name, p))
    return out


def is_running(profile: Path) -> bool:
    """True if a browser process appears to hold ``profile``."""
    lock = profile / "lock"
    try:
        dest = os.readlink(lock)
    except OSError:
        return False
    m = re.search(r"\+(\d+)$", dest)
    if not m:
        return True
    try:
        os.kill(int(m.group(1)), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def format_value(value: Any) -> str:
    if isinstance(value, bool) or isinstance(value, (int, str)):
        return json.dumps(value)
    raise FixError(f"unsupported pref value type: {value!r}")


def parse_value(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text


def pref_line(name: str, value: Any) -> str:
    return f'user_pref({json.dumps(name)}, {format_value(value)});'


def read_prefs(path: Path) -> dict[str, Any]:
    """Parse ``user_pref(...)`` lines of a prefs.js or user.js file."""
    out: dict[str, Any] = {}
    if not path.exists():
        return out
    for line in path.read_text(errors="replace").splitlines():
        m = PREF_RE.match(line)
        if m:
            out[json.loads(f'"{m.group(1)}"')] = parse_value(m.group(2))
    return out


def _markers(tag: str) -> tuple[str, str]:
    return f"// fixit:begin {tag}", f"// fixit:end {tag}"


def get_block(path: Path, tag: str) -> list[str] | None:
    """Return the lines of the fixit block ``tag`` in ``path`` or None."""
    if not path.exists():
        return None
    begin, end = _markers(tag)
    lines = path.read_text().splitlines()
    if begin not in lines:
        return None
    i = lines.index(begin)
    j = lines.index(end, i) if end in lines[i:] else len(lines)
    return lines[i + 1:j]


def set_block(path: Path, tag: str, body: list[str]) -> None:
    """Insert or replace the fixit block ``tag`` (appended at the end so it wins)."""
    remove_block(path, tag)
    begin, end = _markers(tag)
    text = path.read_text() if path.exists() else ""
    if text and not text.endswith("\n"):
        text += "\n"
    text += "\n".join([begin, *body, end]) + "\n"
    path.write_text(text)


def remove_block(path: Path, tag: str) -> bool:
    if not path.exists():
        return False
    begin, end = _markers(tag)
    lines = path.read_text().splitlines()
    if begin not in lines:
        return False
    i = lines.index(begin)
    j = lines.index(end, i) + 1 if end in lines[i:] else len(lines)
    del lines[i:j]
    path.write_text("\n".join(lines) + ("\n" if lines else ""))
    return True


def set_prefsjs(profile: Path, values: dict[str, Any]) -> None:
    """Set (or with value None, delete) prefs directly in prefs.js.

    Only safe while the browser is not running; the caller must check.
    """
    path = profile / "prefs.js"
    lines = path.read_text().splitlines() if path.exists() else []
    out = []
    for line in lines:
        m = PREF_RE.match(line)
        if m and json.loads(f'"{m.group(1)}"') in values:
            continue
        out.append(line)
    for name, val in values.items():
        if val is not None:
            out.append(pref_line(name, val))
    path.write_text("\n".join(out) + "\n")


# Pref-block mechanics shared by fixes that set prefs through user.js.

def prefs_status(profile: Path, tag: str, wanted: dict[str, Any]) -> tuple[bool, str]:
    """Return (needed, detail) for wanting ``wanted`` prefs in ``profile``."""
    userjs = profile / "user.js"
    block = get_block(userjs, tag)
    if block is not None:
        have = {}
        for line in block:
            m = PREF_RE.match(line)
            if m:
                have[json.loads(f'"{m.group(1)}"')] = parse_value(m.group(2))
        if have == wanted:
            return False, "set in user.js"
    current = read_prefs(profile / "prefs.js")
    current.update(read_prefs(userjs))
    bad = [k for k, v in wanted.items() if current.get(k, object()) != v]
    if not bad:
        return False, "already set"
    return True, "not set: " + ", ".join(bad)


def prefs_apply(profile: Path, tag: str, wanted: dict[str, Any]) -> dict[str, Any]:
    """Write ``wanted`` to a user.js block; return undo data."""
    userjs = profile / "user.js"
    old = read_prefs(profile / "prefs.js")
    undo = {"prefsjs": {k: old.get(k) for k in wanted}}
    set_block(userjs, tag, [pref_line(k, v) for k, v in wanted.items()])
    return undo


def prefs_remove(profile: Path, tag: str, undo: dict[str, Any], browser: str = "browser") -> None:
    """Remove the user.js block and restore the original prefs.js values."""
    if is_running(profile):
        raise FixError(f"{browser} is running with profile {profile}; quit it first")
    userjs = profile / "user.js"
    remove_block(userjs, tag)
    if userjs.exists() and not userjs.read_text().strip():
        userjs.unlink()
    if undo.get("prefsjs"):
        set_prefsjs(profile, undo["prefsjs"])
