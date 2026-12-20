"""Bookmark fixes: put bookmarks (e.g. bookmarklets) in the bookmarks toolbar.

Bookmarks live in ``<profile>/places.sqlite``.  The browser holds that
database exclusively while running, so these fixes only change it while the
browser is closed.  Rows are written the way the browser itself writes them:
``url_hash`` uses the browser's hash function, the URL's origin is recorded
and the new bookmark is marked for sync.
"""

from __future__ import annotations

import base64
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from .. import mozilla
from ..core import Check, Fix, FixError, Param, Target, register_fix

FOLDERS = {"toolbar": "toolbar_____", "menu": "menu________", "unfiled": "unfiled_____"}

KS2 = (
    "javascript:(function()%7Bdocument.querySelectorAll(%22body%20*%22).forEach("
    "function(node)%7Bif(%5B%22fixed%22%2C%22sticky%22%5D.includes(getComputedStyle"
    "(node).position))%7Bnode.parentNode.removeChild(node)%7D%7D)%3Bdocument."
    "querySelectorAll(%22html%20*%22).forEach(function(node)%7Bvar%20s%3D"
    "getComputedStyle(node)%3Bif(%22hidden%22%3D%3D%3Ds%5B%22overflow%22%5D)%7Bnode."
    "style%5B%22overflow%22%5D%3D%22visible%22%7Dif(%22hidden%22%3D%3D%3Ds%5B%22"
    "overflow-x%22%5D)%7Bnode.style%5B%22overflow-x%22%5D%3D%22visible%22%7Dif(%22"
    "hidden%22%3D%3D%3Ds%5B%22overflow-y%22%5D)%7Bnode.style%5B%22overflow-y%22%5D"
    "%3D%22visible%22%7D%7D)%3Bvar%20htmlNode%3Ddocument.querySelector(%22html%22)"
    "%3BhtmlNode.style%5B%22overflow%22%5D%3D%22visible%22%3BhtmlNode.style%5B%22"
    "overflow-x%22%5D%3D%22visible%22%3BhtmlNode.style%5B%22overflow-y%22%5D%3D%22"
    "visible%22%7D)()%3B%0A"
)

# Firefox's places hash (mozilla::HashString over at most 1500 bytes).
_GOLDEN = 0x9E3779B9
_MAX_HASH = 1500


def _hash(s: str) -> int:
    v = 0
    for b in s.encode()[:_MAX_HASH]:
        v = (_GOLDEN * ((((v << 5) | (v >> 27)) & 0xFFFFFFFF) ^ b)) & 0xFFFFFFFF
    return v


def url_hash(url: str) -> int:
    prefix = url[:url.find(":")] if ":" in url else ""
    return ((_hash(prefix) & 0xFFFF) << 32) + _hash(url)


def make_guid() -> str:
    return base64.urlsafe_b64encode(os.urandom(9)).decode()


def origin_of(url: str) -> tuple[str, str]:
    """(prefix, host) as places records them in moz_origins."""
    scheme, _, rest = url.partition(":")
    if rest.startswith("//"):
        host = rest[2:].split("/", 1)[0].rsplit("@", 1)[-1]
        return f"{scheme}://", host
    return f"{scheme}:", rest.split("/", 1)[0]


def rev_host(url: str) -> str:
    scheme, _, rest = url.partition(":")
    if not rest.startswith("//"):
        return "."
    host = rest[2:].split("/", 1)[0].rsplit("@", 1)[-1].split(":")[0].lower()
    return host[::-1] + "."


def now_us() -> int:
    return int(time.time() * 1_000_000)


def connect(target: Target, readonly: bool = False) -> sqlite3.Connection:
    prof = Path(target["profile"])
    path = prof / "places.sqlite"
    if not path.exists():
        raise FixError(f"no places.sqlite yet; start {target['browser']} once with this profile")
    if not readonly:
        return sqlite3.connect(path, timeout=2)
    try:
        db = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=1)
        db.execute("SELECT 1 FROM moz_bookmarks LIMIT 1")
        return db
    except sqlite3.Error:
        # In use by the browser (or not writable): read the last saved state.
        return sqlite3.connect(f"{path.as_uri()}?immutable=1", uri=True)


def find_bookmark(db: sqlite3.Connection, folder: str, url: str) -> tuple | None:
    return db.execute(
        "SELECT b.id, b.guid, b.title FROM moz_bookmarks b "
        "JOIN moz_places p ON p.id = b.fk "
        "JOIN moz_bookmarks f ON f.id = b.parent "
        "WHERE f.guid = ? AND p.url_hash = ? AND p.url = ?",
        (FOLDERS[folder], url_hash(url), url)).fetchone()


def add_bookmark(db: sqlite3.Connection, folder: str, title: str, url: str) -> dict[str, Any]:
    """Insert a bookmark at the end of ``folder``; return undo info."""
    now = now_us()
    parent = db.execute("SELECT id FROM moz_bookmarks WHERE guid = ?",
                        (FOLDERS[folder],)).fetchone()
    if parent is None:
        raise FixError(f"no {folder} folder in places.sqlite")
    parent_id = parent[0]
    place = db.execute("SELECT id FROM moz_places WHERE url_hash = ? AND url = ?",
                       (url_hash(url), url)).fetchone()
    new_place = place is None
    if new_place:
        prefix, host = origin_of(url)
        origin = db.execute("SELECT id FROM moz_origins WHERE prefix = ? AND host = ?",
                            (prefix, host)).fetchone()
        if origin is None:
            cur = db.execute(
                "INSERT INTO moz_origins (prefix, host, frecency, recalc_frecency, "
                "recalc_alt_frecency) VALUES (?, ?, 1, 0, 1)", (prefix, host))
            origin_id = cur.lastrowid
        else:
            origin_id = origin[0]
        cur = db.execute(
            "INSERT INTO moz_places (url, title, rev_host, hidden, frecency, guid, "
            "foreign_count, url_hash, origin_id, recalc_frecency, recalc_alt_frecency) "
            "VALUES (?, ?, ?, 0, 1, ?, 1, ?, ?, 1, 1)",
            (url, title, rev_host(url), make_guid(), url_hash(url), origin_id))
        place_id = cur.lastrowid
    else:
        place_id = place[0]
        db.execute("UPDATE moz_places SET foreign_count = foreign_count + 1 WHERE id = ?",
                   (place_id,))
    pos = db.execute("SELECT COALESCE(MAX(position) + 1, 0) FROM moz_bookmarks "
                     "WHERE parent = ?", (parent_id,)).fetchone()[0]
    guid = make_guid()
    db.execute(
        "INSERT INTO moz_bookmarks (type, fk, parent, position, title, dateAdded, "
        "lastModified, guid, syncStatus, syncChangeCounter) "
        "VALUES (1, ?, ?, ?, ?, ?, ?, ?, 1, 1)",
        (place_id, parent_id, pos, title, now, now, guid))
    db.execute("UPDATE moz_bookmarks SET lastModified = ?, "
               "syncChangeCounter = syncChangeCounter + 1 WHERE id = ?", (now, parent_id))
    return {"guid": guid, "new_place": new_place}


def remove_bookmark(db: sqlite3.Connection, guid: str, new_place: bool) -> None:
    row = db.execute("SELECT id, fk, parent, position FROM moz_bookmarks WHERE guid = ?",
                     (guid,)).fetchone()
    if row is None:
        return
    bid, fk, parent, pos = row
    db.execute("DELETE FROM moz_bookmarks WHERE id = ?", (bid,))
    db.execute("UPDATE moz_bookmarks SET position = position - 1 "
               "WHERE parent = ? AND position > ?", (parent, pos))
    db.execute("UPDATE moz_bookmarks SET lastModified = ?, "
               "syncChangeCounter = syncChangeCounter + 1 WHERE id = ?", (now_us(), parent))
    db.execute("UPDATE moz_places SET foreign_count = MAX(foreign_count - 1, 0) WHERE id = ?",
               (fk,))
    if new_place:
        db.execute("DELETE FROM moz_places WHERE id = ? AND foreign_count = 0 "
                   "AND visit_count = 0", (fk,))


@register_fix
class Bookmarks(Fix):
    name = "ff-bookmarks"
    help = "Put bookmarks/bookmarklets (default: KS2 kill-sticky) in the toolbar"
    kinds = ("firefox-profile",)
    tags = ("firefox",)
    params = {
        "bookmarks": Param(
            [{"title": "KS2", "url": KS2}],
            "list of tables with title, url and optional folder (toolbar, menu, unfiled)"),
    }

    def _specs(self, p) -> list[tuple[str, str, str]]:
        out = []
        for b in p["bookmarks"]:
            folder = b.get("folder", "toolbar")
            if folder not in FOLDERS or not b.get("url") or not b.get("title"):
                raise FixError(f"bad bookmark spec: {b}")
            out.append((folder, b["title"], b["url"]))
        return out

    def check(self, target, p, ctx) -> Check:
        with closing(connect(target, readonly=True)) as db:
            missing = [t for f, t, u in self._specs(p) if find_bookmark(db, f, u) is None]
        if missing:
            return Check.need("missing: " + ", ".join(missing))
        return Check.ok(f"{len(p['bookmarks'])} bookmark(s) present")

    def _writable(self, target) -> None:
        prof = Path(target["profile"])
        if mozilla.is_running(prof):
            raise FixError(f"{target['browser']} is running with {prof}; quit it first")

    def apply(self, target, p, ctx) -> dict[str, Any]:
        self._writable(target)
        added = []
        with closing(connect(target)) as db, db:
            for folder, title, url in self._specs(p):
                if find_bookmark(db, folder, url) is None:
                    added.append(add_bookmark(db, folder, title, url))
        return {"added": added}

    def remove(self, target, p, undo, ctx) -> None:
        self._writable(target)
        with closing(connect(target)) as db, db:
            for a in undo.get("added", []):
                remove_bookmark(db, a["guid"], a.get("new_place", False))
