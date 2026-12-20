"""Search engine fixes for Firefox-family browser profiles.

Search engines live in ``<profile>/search.json.mozlz4``, which the browser
reads at startup and rewrites at exit, so these fixes only change it while the
browser is not running with that profile.

- Hiding an engine sets ``_metaData.hidden``, just as the browser's own
  "Remove" button does for built-in engines.
- Added engines are ordinary user engines (``_loadPath: "[user]"``), like the
  ones from Settings → Search → Add.
- The default may only be one of the browser's built-in ("config") engines.
  For those the browser does not require ``defaultEngineIdHash``, so only
  ``defaultEngineId`` is set and no hash is computed.

A copy of the original file is kept as ``search.json.mozlz4.fixit-orig``.
"""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Any, ClassVar

from .. import mozilla, mozlz4
from ..core import Check, Fix, FixError, Param, Target, register_fix

SEARCH_FILE = "search.json.mozlz4"
SUGGEST_TYPE = "application/x-suggestions+json"


def load(target: Target) -> dict[str, Any]:
    path = Path(target["profile"]) / SEARCH_FILE
    if not path.exists():
        raise FixError(f"no {SEARCH_FILE} yet; start {target['browser']} once with this profile")
    data = mozlz4.read_json(path)
    engines = data.get("engines")
    if not isinstance(engines, list) or "metaData" not in data or \
            any("id" not in e for e in engines):
        raise FixError(f"{path}: unsupported search settings (version {data.get('version')})")
    return data


def save(target: Target, data: dict[str, Any]) -> None:
    prof = Path(target["profile"])
    if mozilla.is_running(prof):
        raise FixError(f"{target['browser']} is running with {prof}; quit it first")
    path = prof / SEARCH_FILE
    orig = path.with_name(SEARCH_FILE + ".fixit-orig")
    if not orig.exists():
        shutil.copy2(path, orig)
    mozlz4.write_json(path, data)


def find(data: dict[str, Any], name: str) -> dict[str, Any] | None:
    """Find an engine by display name (case-insensitive) or ID."""
    low = name.casefold()
    for e in data["engines"]:
        if e.get("_name", "").casefold() == low or e.get("id") == name:
            return e
    return None


def is_builtin(engine: dict[str, Any]) -> bool:
    return bool(engine.get("_isConfigEngine") or engine.get("_isAppProvided"))


def hidden(engine: dict[str, Any]) -> bool:
    return bool(engine.get("_metaData", {}).get("hidden"))


def set_hidden(engine: dict[str, Any], value: bool | None) -> None:
    meta = engine.setdefault("_metaData", {})
    if value is None:
        meta.pop("hidden", None)
    else:
        meta["hidden"] = value


def engine_name(data: dict[str, Any], eid: str | None) -> str:
    for e in data["engines"]:
        if e.get("id") == eid:
            return e.get("_name", eid)
    return str(eid)


class SearchDefault(Fix):
    """Base for "make ENGINE the default search engine" fixes.

    Subclass, set ``name``, ``help`` and ``engine`` (a built-in engine's
    display name) and register.
    """

    kinds = ("firefox-profile",)
    tags = ("search-default",)
    group = "search-default"
    engine: ClassVar[str] = ""

    def check(self, target, p, ctx) -> Check:
        data = load(target)
        e = find(data, self.engine)
        if e is None:
            return Check.unknown(f"{self.engine} is not available in this browser")
        cur = data["metaData"].get("defaultEngineId")
        if cur == e["id"] and not hidden(e):
            return Check.ok(f"default is {self.engine}")
        return Check.need(f"default is {engine_name(data, cur)}")

    def apply(self, target, p, ctx) -> dict[str, Any]:
        data = load(target)
        e = find(data, self.engine)
        if e is None:
            raise FixError(f"{self.engine} is not available in this browser")
        if not is_builtin(e):
            raise FixError(f"{self.engine} is not a built-in engine; choose it in the browser")
        meta = data["metaData"]
        undo = {"defaultEngineId": meta.get("defaultEngineId"),
                "defaultEngineIdHash": meta.get("defaultEngineIdHash"),
                "hidden": e.get("_metaData", {}).get("hidden")}
        meta["defaultEngineId"] = e["id"]
        set_hidden(e, None if undo["hidden"] is None else False)
        save(target, data)
        return undo

    def remove(self, target, p, undo, ctx) -> None:
        data = load(target)
        e = find(data, self.engine)
        meta = data["metaData"]
        if e is not None:
            if meta.get("defaultEngineId") == e["id"]:
                for key in ("defaultEngineId", "defaultEngineIdHash"):
                    if undo.get(key) is None:
                        meta.pop(key, None)
                    else:
                        meta[key] = undo[key]
            set_hidden(e, undo.get("hidden"))
        save(target, data)


@register_fix
class SearchGoogle(SearchDefault):
    name = "ff-search-google"
    help = "Make Google the default search engine"
    engine = "Google"


@register_fix
class SearchDuckDuckGo(SearchDefault):
    name = "ff-search-ddg"
    help = "Make DuckDuckGo the default search engine"
    engine = "DuckDuckGo"


@register_fix
class SearchRemove(Fix):
    name = "ff-search-remove"
    help = "Remove (hide) unwanted search engines"
    kinds = ("firefox-profile",)
    tags = ("firefox", "search")
    params = {
        "engines": Param(["Qwant", "Bing", "Ecosia", "Mojeek"], "engine names to remove"),
    }

    def check(self, target, p, ctx) -> Check:
        data = load(target)
        shown = [n for n in p["engines"] if (e := find(data, n)) and not hidden(e)]
        if shown:
            return Check.need("present: " + ", ".join(shown))
        return Check.ok(f"{len(p['engines'])} engine(s) absent")

    def apply(self, target, p, ctx) -> dict[str, Any]:
        data = load(target)
        undo: dict[str, Any] = {}
        default = data["metaData"].get("defaultEngineId")
        for n in p["engines"]:
            e = find(data, n)
            if e is None or hidden(e):
                continue
            if e["id"] == default:
                ctx.echo(f"note: {target.name}: removing the default engine {n}; "
                         "the browser will choose another")
            undo[e["id"]] = e.get("_metaData", {}).get("hidden")
            set_hidden(e, True)
        save(target, data)
        return {"hidden": undo}

    def remove(self, target, p, undo, ctx) -> None:
        data = load(target)
        for eid, old in undo.get("hidden", {}).items():
            e = find(data, eid)
            if e is not None:
                set_hidden(e, old)
        save(target, data)


DEFAULT_ADD = [
    {"name": "Marginalia", "url": "https://marginalia-search.com/search?query={searchTerms}",
     "alias": "@marginalia"},
    {"name": "Kagi", "url": "https://kagi.com/search?q={searchTerms}",
     "suggest_url": "https://kagi.com/api/autosuggest?q={searchTerms}", "alias": "@kagi"},
    {"name": "Wikipedia", "url": "https://en.wikipedia.org/wiki/Special:Search?search={searchTerms}",
     "suggest_url": "https://en.wikipedia.org/w/api.php?action=opensearch&search={searchTerms}",
     "alias": "@wp"},
]


def user_engine(spec: dict[str, Any]) -> dict[str, Any]:
    for key in ("name", "url"):
        if not spec.get(key):
            raise FixError(f"search engine spec needs {key!r}: {spec}")
    urls = [{"params": [], "rels": [], "template": spec["url"]}]
    if spec.get("suggest_url"):
        urls.append({"params": [], "rels": [], "template": spec["suggest_url"],
                     "type": SUGGEST_TYPE})
    meta = {"alias": spec["alias"]} if spec.get("alias") else {}
    return {"id": str(uuid.uuid4()), "_name": spec["name"], "_loadPath": "[user]",
            "_metaData": meta, "_urls": urls}


@register_fix
class SearchAdd(Fix):
    name = "ff-search-add"
    help = "Add search engines (default: Marginalia, Kagi, Wikipedia)"
    kinds = ("firefox-profile",)
    tags = ("firefox", "search")
    params = {
        "engines": Param(DEFAULT_ADD,
                         "list of tables with name, url and optional suggest_url, alias"),
    }

    def check(self, target, p, ctx) -> Check:
        data = load(target)
        want = [s["name"] for s in p["engines"]
                if (e := find(data, s["name"])) is None or hidden(e)]
        if want:
            return Check.need("absent: " + ", ".join(want))
        return Check.ok(f"{len(p['engines'])} engine(s) present")

    def apply(self, target, p, ctx) -> dict[str, Any]:
        data = load(target)
        added, unhidden = [], {}
        for spec in p["engines"]:
            e = find(data, spec["name"])
            if e is None:
                e = user_engine(spec)
                data["engines"].append(e)
                added.append(e["id"])
            elif hidden(e):
                unhidden[e["id"]] = e["_metaData"]["hidden"]
                set_hidden(e, False)
        save(target, data)
        return {"added": added, "unhidden": unhidden}

    def remove(self, target, p, undo, ctx) -> None:
        data = load(target)
        added = set(undo.get("added", []))
        data["engines"] = [e for e in data["engines"] if e.get("id") not in added]
        for eid, old in undo.get("unhidden", {}).items():
            e = find(data, eid)
            if e is not None:
                set_hidden(e, old)
        save(target, data)
