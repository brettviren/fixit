# Extending fixit with new fixes and targets

Fixes and target kinds are Python classes registered with decorators.
Built-in ones live in `src/fixit/fixes/`.  Put your own either there (import
the module in `fixes/__init__.py`) or in any importable module that you list
under `plugins = [...]` in the config.  A package can also expose one through
the `fixit.plugins` entry point group.

## A target kind

```python
from pathlib import Path
from fixit import Target, TargetKind, register_kind

@register_kind
class GitRepo(TargetKind):
    name = "git-repo"
    help = "A git checkout under ~/dev"

    def discover(self, ctx):
        settings = ctx.config.kind_settings(self.name)   # [kinds.git-repo]
        base = Path(settings.get("base", "~/dev")).expanduser()
        for d in sorted(base.glob("*/.git")):
            yield Target(f"git:{d.parent.name}", self.name,
                         {"path": str(d.parent)}, description=str(d.parent))
```

Target names must be unique, so prefix them with something kind-like.  Put
whatever your fixes need into `attrs`.  It must be JSON-serializable, because
fixit stores it so the fix can be removed even after the target disappears.
Override `from_config()` if targets of this kind may be declared under
`[targets.<name>]`.

## A fix

```python
import subprocess
from fixit import Check, Fix, Param, register_fix

@register_fix
class GitAutoFetch(Fix):
    name = "git-prune"
    help = "Make fetch prune deleted remote branches"
    kinds = ("git-repo",)                 # target kinds it applies to
    tags = ("dev",)                       # optional tags
    params = {"value": Param(True, "fetch.prune value", bool)}

    def _git(self, t, *args):
        return subprocess.run(["git", "-C", t["path"], *args],
                              capture_output=True, text=True)

    def check(self, target, p, ctx):
        cur = self._git(target, "config", "--local", "fetch.prune").stdout.strip()
        want = str(p["value"]).lower()
        return Check.ok(cur) if cur == want else Check.need(f"is {cur or 'unset'}")

    def apply(self, target, p, ctx):
        old = self._git(target, "config", "--local", "fetch.prune").stdout.strip()
        self._git(target, "config", "--local", "fetch.prune", str(p["value"]).lower())
        return {"old": old or None}       # undo data, stored by fixit

    def remove(self, target, p, undo, ctx):
        if undo["old"] is None:
            self._git(target, "config", "--local", "--unset", "fetch.prune")
        else:
            self._git(target, "config", "--local", "fetch.prune", undo["old"])
```

The contract:

- `check(target, params, ctx) -> Check`: must not change anything.  Return
  `Check.ok()`, `Check.need()` or `Check.unknown()`, each with a short detail.
- `apply(target, params, ctx) -> dict`: make the change and return
  JSON-serializable undo data describing what was there before.  If the fix
  is re-applied after drift, fixit keeps the *first* undo data.
- `remove(target, params, undo, ctx)`: restore using `undo`.  `params` are the
  ones used at apply time.
- Raise `fixit.FixError` for an expected failure.  It is reported, and the
  other fixes still run.
- If `apply` runs again on a target where the fix is already applied (after
  drift, or with new parameters), `merge_undo(old, new)` combines the undo
  data.  By default `old` values win, new keys are added and lists are
  united.  Override it if that is wrong for your fix.
- Set `group = "<name>"` on fixes that are alternatives to each other; a
  target gets at most one fix from a group.
- Use `ctx.echo()` for notes and `ctx.log(msg)` for verbose output.
  `ctx.config` gives access to the configuration.

## Fixes that need root

```python
class MyRootFix(Fix):
    needs_root = True
    root_paths = ("/etc/udev/rules.d/",)   # prefixes the helper may touch
    root_commands = ("udevadm",)           # command basenames it may run

    def apply(self, target, p, ctx):
        old = ctx.root.read_text("/etc/udev/rules.d/x.rules")
        ctx.root.write_text("/etc/udev/rules.d/x.rules", "...", mode=0o644)
        ctx.root.run(["udevadm", "control", "--reload"])
        ...
```

Always go through `ctx.root` for privileged operations, and never call
`sudo` yourself.  That keeps the single prompt per run, the `--no-root` and
`--root-only` options, and the path and command restrictions working.  See
`fixes/thinkpad.py` for a complete example.

## Browser pref fixes

For a Firefox-family pref, subclass `PrefsFix` from `fixit.fixes.firefox`:

```python
from fixit import register_fix
from fixit.fixes.firefox import PrefsFix

@register_fix
class NoPocket(PrefsFix):
    name = "ff-no-pocket"
    help = "Disable Pocket"
    prefs = {"extensions.pocket.enabled": False}
```

It inherits the `firefox` tag, the user.js block handling and the `prefs.js`
restore on removal.  For one-off prefs, the `ff-prefs` fix with a `prefs`
table in the config needs no code at all.

## Default search engine fixes

Making another built-in engine the default takes three lines:

```python
from fixit import register_fix
from fixit.fixes.search import SearchDefault

@register_fix
class SearchStartpage(SearchDefault):
    name = "ff-search-startpage"
    help = "Make Startpage the default search engine"
    engine = "Startpage"          # the engine's display name
```

It joins the `search-default` group and tag automatically.

## Other helpers

- `fixit.textblock` adds, replaces and removes fixit-owned marked blocks in
  shell-style files such as `~/.xsessionrc`.  `fixes/x11.py` uses it for
  persistence.
- `fixit.mozlz4` reads and writes the browser's compressed `.mozlz4` JSON
  files.
- `fixes/places.py` shows how to edit the browser's `places.sqlite` safely:
  only while the browser is closed, with reads that also work while it runs.

## Testing

`tests/conftest.py` builds a fake browser tree and a fake sysfs.  Copy that
pattern, and run `uv run pytest`.
