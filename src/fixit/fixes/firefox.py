"""Fixes for Firefox-family browsers (Firefox, Waterfox, ...).

Target kinds:

- ``firefox-browser``: one per installed browser family for this account,
  named e.g. ``waterfox``.  Holds per-user, cross-profile things such as
  extension managed storage.
- ``firefox-profile``: one per profile, named ``<browser>:<profile name>``,
  e.g. ``waterfox:bv``.

Pref fixes write a fixit-owned block in the profile's ``user.js`` so they are
re-applied on each browser start and are easy to remove.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import urllib.request
from pathlib import Path
from typing import Any, ClassVar

from .. import mozilla
from ..core import (
    Check,
    Context,
    Fix,
    FixError,
    Param,
    Target,
    TargetKind,
    register_fix,
    register_kind,
)


@register_kind
class FirefoxBrowser(TargetKind):
    name = "firefox-browser"
    help = "A Firefox-family browser for this account (e.g. waterfox)"

    def discover(self, ctx: Context):
        for bname, info in mozilla.browsers(ctx.config.kind_settings(self.name)).items():
            root = Path(info["profiles"]).expanduser()
            if not root.is_dir():
                continue
            yield Target(bname, self.name, {
                "browser": bname, "root": str(root),
                "managed_storage": str(Path(info["managed_storage"]).expanduser()),
            }, description=f"{bname} at {root}")


@register_kind
class FirefoxProfile(TargetKind):
    name = "firefox-profile"
    help = "A Firefox-family browser profile (e.g. waterfox:bv)"

    def discover(self, ctx: Context):
        for bname, info in mozilla.browsers(
                ctx.config.kind_settings(FirefoxBrowser.name)).items():
            root = Path(info["profiles"]).expanduser()
            for pname, path in mozilla.profiles(root):
                yield Target(f"{bname}:{pname}", self.name,
                             {"browser": bname, "profile": str(path)},
                             description=str(path))


class PrefsFix(Fix):
    """Base for fixes that set browser prefs via a user.js block.

    Subclasses set ``prefs`` or override :meth:`wanted`.
    """

    kinds = ("firefox-profile",)
    tags = ("firefox",)
    prefs: ClassVar[dict[str, Any]] = {}

    def wanted(self, p: dict[str, Any]) -> dict[str, Any]:
        return dict(self.prefs)

    def check(self, target: Target, p, ctx) -> Check:
        wanted = self.wanted(p)
        if not wanted:
            return Check.ok("no prefs requested")
        needed, detail = mozilla.prefs_status(Path(target["profile"]), self.name, wanted)
        return Check(needed, detail)

    def apply(self, target: Target, p, ctx) -> dict[str, Any]:
        prof = Path(target["profile"])
        undo = mozilla.prefs_apply(prof, self.name, self.wanted(p))
        if mozilla.is_running(prof):
            ctx.echo(f"note: restart {target['browser']} for {self.name} to take effect")
        return undo

    def remove(self, target: Target, p, undo, ctx) -> None:
        mozilla.prefs_remove(Path(target["profile"]), self.name, undo, target["browser"])


@register_fix
class UrlbarClick(PrefsFix):
    name = "ff-urlbar-click"
    help = "Clicking in the URL bar places the cursor instead of selecting the URL"
    prefs = {"browser.urlbar.clickSelectsAll": False}


@register_fix
class NewtabSearch(PrefsFix):
    name = "ff-newtab-search"
    help = "Typing in the new-tab page search box stays there (no jump to the URL bar)"
    prefs = {"browser.newtabpage.activity-stream.improvesearch.handoffToAwesomebar": False}


@register_fix
class ExternalBackgroundTab(PrefsFix):
    name = "ff-external-bg-tab"
    help = "URLs sent from other programs open in a new tab, in the background"
    prefs = {
        "browser.link.open_newwindow": 3,
        "browser.link.open_newwindow.override.external": 3,
        "browser.tabs.loadDivertedInBackground": True,
    }


@register_fix
class ArbitraryPrefs(PrefsFix):
    name = "ff-prefs"
    help = "Set arbitrary prefs given by the 'prefs' parameter"
    params = {"prefs": Param({}, "table of pref name to value")}

    def wanted(self, p):
        return dict(p.get("prefs") or {})


DEFAULT_ADDONS = {
    "uBlock0@raymondhill.net": "ublock-origin",
    "ghosttext@bfred.it": "ghosttext",
}


@register_fix
class Addons(Fix):
    name = "ff-addons"
    help = "Install add-ons (from addons.mozilla.org) into the profile"
    kinds = ("firefox-profile",)
    tags = ("firefox",)
    params = {
        "addons": Param(DEFAULT_ADDONS, "table of add-on ID to its addons.mozilla.org slug"),
        "url": Param("https://addons.mozilla.org/firefox/downloads/latest/{slug}/latest.xpi",
                     "download URL template"),
        "auto_enable": Param(True, "enable sideloaded add-ons without asking", bool),
    }
    PREF_TAG = "ff-addons"

    def _installed(self, prof: Path) -> set[str]:
        ids = set()
        ext = prof / "extensions.json"
        if ext.exists():
            try:
                for a in json.loads(ext.read_text()).get("addons", []):
                    ids.add(a.get("id"))
            except ValueError:
                pass
        ids.update(x.stem for x in (prof / "extensions").glob("*.xpi"))
        return ids

    def _prefs(self, p) -> dict[str, Any]:
        # Scope bit 1 is the profile scope; clearing it auto-enables add-ons
        # dropped in <profile>/extensions.
        return {"extensions.autoDisableScopes": 14} if p.get("auto_enable") else {}

    def check(self, target, p, ctx) -> Check:
        prof = Path(target["profile"])
        missing = [a for a in p["addons"] if a not in self._installed(prof)]
        details = []
        if missing:
            details.append("missing: " + ", ".join(missing))
        prefs = self._prefs(p)
        if prefs:
            needed, d = mozilla.prefs_status(prof, self.PREF_TAG, prefs)
            if needed and missing:
                details.append(d)
        if details:
            return Check.need("; ".join(details))
        return Check.ok(f"{len(p['addons'])} add-ons present")

    def apply(self, target, p, ctx) -> dict[str, Any]:
        prof = Path(target["profile"])
        have = self._installed(prof)
        undo: dict[str, Any] = {"installed": []}
        prefs = self._prefs(p)
        if prefs:
            undo["prefs"] = mozilla.prefs_apply(prof, self.PREF_TAG, prefs)
        extdir = prof / "extensions"
        extdir.mkdir(exist_ok=True)
        for aid, slug in p["addons"].items():
            if aid in have:
                continue
            url = p["url"].format(slug=slug, id=aid)
            ctx.log(f"downloading {url}")
            req = urllib.request.Request(url, headers={"User-Agent": "fixit"})
            with urllib.request.urlopen(req, timeout=60) as resp, \
                    tempfile.NamedTemporaryFile(dir=extdir, suffix=".part", delete=False) as tmp:
                shutil.copyfileobj(resp, tmp)
            Path(tmp.name).replace(extdir / f"{aid}.xpi")
            undo["installed"].append(aid)
        if mozilla.is_running(prof):
            ctx.echo(f"note: restart {target['browser']} to activate new add-ons")
        return undo

    def remove(self, target, p, undo, ctx) -> None:
        prof = Path(target["profile"])
        if undo.get("installed") and mozilla.is_running(prof):
            raise FixError(f"{target['browser']} is running with {prof}; quit it first")
        for aid in undo.get("installed", []):
            (prof / "extensions" / f"{aid}.xpi").unlink(missing_ok=True)
        if "prefs" in undo:
            mozilla.prefs_remove(prof, self.PREF_TAG, undo["prefs"], target["browser"])


@register_fix
class AddonConfig(Fix):
    name = "ff-addon-config"
    help = "Configure add-ons via managed storage (e.g. uBlock Origin settings)"
    kinds = ("firefox-browser",)
    tags = ("firefox",)
    params = {
        "managed": Param({}, "table of add-on ID to its managed storage data"),
    }

    def _path(self, target, aid) -> Path:
        return Path(target["managed_storage"]) / f"{aid}.json"

    def _text(self, aid, data) -> str:
        return json.dumps({"name": aid, "description": "managed by fixit",
                           "type": "storage", "data": data}, indent=2) + "\n"

    def check(self, target, p, ctx) -> Check:
        managed = p.get("managed") or {}
        if not managed:
            return Check.ok("nothing configured")
        bad = []
        for aid, data in managed.items():
            path = self._path(target, aid)
            if not path.exists() or path.read_text() != self._text(aid, data):
                bad.append(aid)
        if bad:
            return Check.need("not configured: " + ", ".join(bad))
        return Check.ok(f"{len(managed)} add-on(s) configured")

    def apply(self, target, p, ctx) -> dict[str, Any]:
        undo: dict[str, str | None] = {}
        for aid, data in (p.get("managed") or {}).items():
            path = self._path(target, aid)
            undo[aid] = path.read_text() if path.exists() else None
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(self._text(aid, data))
        return {"files": undo}

    def remove(self, target, p, undo, ctx) -> None:
        for aid, old in undo.get("files", {}).items():
            path = self._path(target, aid)
            if old is None:
                path.unlink(missing_ok=True)
            else:
                path.write_text(old)
