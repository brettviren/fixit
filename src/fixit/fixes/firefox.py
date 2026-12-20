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
class NoContextMenuHijack(PrefsFix):
    name = "ff-no-contextmenu-hijack"
    help = "Sites can not replace or block the right-click context menu"
    prefs = {"dom.event.contextmenu.enabled": False}


@register_fix
class PdfExternal(Fix):
    name = "ff-pdf-external"
    help = "Open PDFs with the desktop's viewer (via xdg-open), not in the browser"
    kinds = ("firefox-profile",)
    tags = ("firefox",)
    params = {
        "app": Param("xdg-open", "program to open PDFs with (name or path)", str),
        "disable_pdfjs": Param(True, "also disable the built-in PDF viewer", bool),
    }
    MIME = "application/pdf"
    PREF_TAG = "ff-pdf-external"

    def _entry(self, p) -> dict[str, Any]:
        app = p["app"]
        path = app if "/" in app else shutil.which(app)
        if not path:
            raise FixError(f"{app!r} not found")
        # action 2 = "use helper app" (as the browser's Settings > Applications writes it)
        return {"action": 2, "extensions": ["pdf"],
                "handlers": [{"name": Path(path).name, "path": path}]}

    def _prefs(self, p) -> dict[str, Any]:
        return {"pdfjs.disabled": True} if p.get("disable_pdfjs") else {}

    def _handlers(self, target) -> tuple[Path, dict[str, Any]]:
        path = Path(target["profile"]) / "handlers.json"
        if not path.exists():
            raise FixError(f"no handlers.json yet; start {target['browser']} once with this profile")
        return path, json.loads(path.read_text())

    def check(self, target, p, ctx) -> Check:
        _, data = self._handlers(target)
        cur = data.get("mimeTypes", {}).get(self.MIME)
        want = self._entry(p)
        details = []
        if not cur or cur.get("action") != 2 or cur.get("ask") or \
                (cur.get("handlers") or [{}])[0].get("path") != want["handlers"][0]["path"]:
            if not cur or cur.get("action") == 3:
                how = "the browser"
            elif cur.get("ask"):
                how = "asking"
            elif cur.get("action") == 2 and cur.get("handlers"):
                how = cur["handlers"][0].get("name") or cur["handlers"][0].get("path")
            else:
                how = {0: "saving", 1: "asking", 4: "the system default"}.get(
                    cur.get("action"), f"action {cur.get('action')}")
            details.append(f"PDFs handled by {how}")
        prefs = self._prefs(p)
        if prefs:
            needed, d = mozilla.prefs_status(Path(target["profile"]), self.PREF_TAG, prefs)
            if needed:
                details.append(d)
        if details:
            return Check.need("; ".join(details))
        return Check.ok(f"PDFs open with {want['handlers'][0]['path']}")

    def apply(self, target, p, ctx) -> dict[str, Any]:
        prof = Path(target["profile"])
        if mozilla.is_running(prof):
            raise FixError(f"{target['browser']} is running with {prof}; quit it first")
        path, data = self._handlers(target)
        mimes = data.setdefault("mimeTypes", {})
        undo: dict[str, Any] = {"entry": mimes.get(self.MIME)}
        mimes[self.MIME] = self._entry(p)
        path.write_text(json.dumps(data))
        prefs = self._prefs(p)
        if prefs:
            undo["prefs"] = mozilla.prefs_apply(prof, self.PREF_TAG, prefs)
        return undo

    def remove(self, target, p, undo, ctx) -> None:
        prof = Path(target["profile"])
        if mozilla.is_running(prof):
            raise FixError(f"{target['browser']} is running with {prof}; quit it first")
        path, data = self._handlers(target)
        mimes = data.setdefault("mimeTypes", {})
        if undo.get("entry") is None:
            mimes.pop(self.MIME, None)
        else:
            mimes[self.MIME] = undo["entry"]
        path.write_text(json.dumps(data))
        if "prefs" in undo:
            mozilla.prefs_remove(prof, self.PREF_TAG, undo["prefs"], target["browser"])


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
    "browserpass@maximbaz.com": "browserpass-ce",
    "refinedhackernews@mihir.ch": "refined-hacker-news",
    "recoll-we@recoll-org": "recoll-we",
    "{531906d3-e22f-4a6c-a102-8057b88a1a63}": "single-file",
    "{4c421bb7-c1de-4dc6-80c7-ce8625e34d24}": "load-reddit-images-directly",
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
    STARTUP_CACHE = "addonStartup.json.lz4"

    def _registered(self, prof: Path) -> dict[str, dict[str, Any]]:
        """Add-ons the browser knows about, from extensions.json."""
        ext = prof / "extensions.json"
        try:
            return {a.get("id"): a for a in json.loads(ext.read_text()).get("addons", [])}
        except (OSError, ValueError):
            return {}

    def _states(self, prof: Path, ids) -> dict[str, str]:
        """Map add-on ID to "registered", "disabled", "pending" or "missing"."""
        reg = self._registered(prof)
        out = {}
        for aid in ids:
            if aid in reg:
                out[aid] = "disabled" if reg[aid].get("userDisabled") else "registered"
            elif (prof / "extensions" / f"{aid}.xpi").exists():
                out[aid] = "pending"
            else:
                out[aid] = "missing"
        return out

    def _missed(self, prof: Path, aid: str) -> bool:
        """True if the browser started after the xpi was placed but ignored it."""
        cache = prof / self.STARTUP_CACHE
        xpi = prof / "extensions" / f"{aid}.xpi"
        return cache.exists() and cache.stat().st_mtime > xpi.stat().st_mtime

    def _prefs(self, p) -> dict[str, Any]:
        # Bit 1 is the profile scope.  The browser only scans
        # <profile>/extensions at startup for scopes in startupScanScopes
        # (default 0: only after an application update), and auto-disables
        # new add-ons found in autoDisableScopes (default 15).
        prefs: dict[str, Any] = {"extensions.startupScanScopes": 1}
        if p.get("auto_enable"):
            prefs["extensions.autoDisableScopes"] = 14
        return prefs

    def check(self, target, p, ctx) -> Check:
        prof = Path(target["profile"])
        states = self._states(prof, p["addons"])
        by: dict[str, list[str]] = {}
        for aid, st in states.items():
            by.setdefault(st, []).append(aid)
        prefs_needed, _ = mozilla.prefs_status(prof, self.PREF_TAG, self._prefs(p))
        needed = bool(by.get("missing"))
        pending = by.get("pending", [])
        if pending and (prefs_needed or any(self._missed(prof, a) for a in pending)):
            needed = True
        details = [f"{st}: {', '.join(ids)}" for st, ids in by.items() if st != "registered"]
        if pending and not needed:
            details.append(f"restart {target['browser']} to install")
        if not details:
            details.append(f"{len(states)} add-ons installed")
        return Check(needed, "; ".join(details))

    def apply(self, target, p, ctx) -> dict[str, Any]:
        prof = Path(target["profile"])
        states = self._states(prof, p["addons"])
        undo: dict[str, Any] = {"installed": []}
        undo["prefs"] = mozilla.prefs_apply(prof, self.PREF_TAG, self._prefs(p))
        extdir = prof / "extensions"
        extdir.mkdir(exist_ok=True)
        for aid, slug in p["addons"].items():
            if states[aid] != "missing":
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
            ctx.echo(f"note: restart {target['browser']} ({target.name}) to install add-ons")
        else:
            # A missing startup cache makes the browser rescan all add-on
            # locations on its next start.  It is rebuilt automatically.
            (prof / self.STARTUP_CACHE).unlink(missing_ok=True)
        return undo

    def remove(self, target, p, undo, ctx) -> None:
        prof = Path(target["profile"])
        if mozilla.is_running(prof):
            raise FixError(f"{target['browser']} is running with {prof}; quit it first")
        for aid in undo.get("installed", []):
            (prof / "extensions" / f"{aid}.xpi").unlink(missing_ok=True)
        if "prefs" in undo:
            mozilla.prefs_remove(prof, self.PREF_TAG, undo["prefs"], target["browser"])
        if undo.get("installed"):
            (prof / self.STARTUP_CACHE).unlink(missing_ok=True)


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
