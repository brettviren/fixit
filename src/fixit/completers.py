"""What the shell can complete: targets, fixes, tags and parameters.

Each completer is the ``shell_complete`` of a parameter in fixit.cli.  They run
while a command line is being typed, so whatever goes wrong they say nothing.
Targets are discovered but no fix is checked, let alone applied.
"""

from __future__ import annotations

import fnmatch
import io
from collections.abc import Callable, Iterable
from contextlib import redirect_stderr, redirect_stdout
from functools import wraps
from pathlib import Path

import click
from click.shell_completion import CompletionItem

from .config import Config
from .core import FIXES, Context, Target
from .engine import EVERYTHING, Engine
from .root import RootAccess
from .state import State

Found = Iterable[tuple[str, str | None]]


def engine(ctx: click.Context) -> Engine:
    from .cli import load_plugins

    given = ctx.find_root().params  # click does not run the group itself to complete
    config_path, state_path = (p and Path(p).expanduser()
                               for p in (given.get("config_path"), given.get("state_path")))
    config = Config.load(config_path)
    load_plugins(config)
    quiet = Context(config=config, root=RootAccess(config.root_command), echo=lambda m: None)
    return Engine(quiet, State(state_path))


def completer(find: Callable[[Engine, click.Context, str], Found]):
    """Make a ``shell_complete`` of a function that finds values, each with a help text."""

    @wraps(find)
    def shell_complete(ctx: click.Context, param: click.Parameter, incomplete: str) -> list[CompletionItem]:
        try:
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):  # plugins may print
                found = dict(find(engine(ctx), ctx, incomplete))
        except (Exception, SystemExit):  # a traceback would garble the command line being typed
            return []
        given = ctx.params.get(param.name) or () if param.nargs == -1 else ()
        # bash splits a value at whitespace
        return [CompletionItem(v, help=h and " ".join(h.split())) for v, h in found.items()
                if v.startswith(incomplete) and v not in given and v.split() == [v]]

    return shell_complete


def _last(find: Callable[[Engine, click.Context], Found]):
    """Complete the last term of a comma list."""

    @wraps(find)
    def listed(eng: Engine, ctx: click.Context, incomplete: str) -> Found:
        before, comma, _ = incomplete.rpartition(",")
        given = before.split(",")
        return [(before + comma + v, h) for v, h in find(eng, ctx) if v not in given]

    return listed


def _names(args: Iterable[str] | None) -> list[str]:
    return [a for a in args or () if "=" not in a]


def _specs(ctx: click.Context) -> list[str]:
    return [s for s in (ctx.params.get("fix") or "").split(",") if s]


def _targets(targets: Iterable[Target]) -> Found:
    return [*((t.name, t.description) for t in targets), (EVERYTHING, "every known target")]


def _fixes(eng: Engine, among: Iterable[str]) -> Found:
    """The fixes ``among`` those known, and the tags that hold any of them."""
    names = [n for n in FIXES if n in set(among)]
    tags = [(tag, f"tag: {' '.join(members)}") for tag, members in eng.ctx.config.tags().items()
            if set(eng.ctx.config.expand(tag)) & set(names)]
    return [*((n, FIXES[n].help) for n in names), *tags, *([("all", "every fix")] if names else [])]


def _params(fixes: Iterable[str], given: Iterable[str] | None, incomplete: str) -> Found:
    """KEY= of the fixes, or FIX.KEY= once a dot is typed."""
    have = {a.partition("=")[0] for a in given or ()}
    found = {}
    for name in fixes:
        for key, prm in FIXES[name].params.items():
            key = f"{name}.{key}" if "." in incomplete else key
            if key not in have:
                found.setdefault(f"{key}=", prm.help)
    return found.items()


def _appliable(eng: Engine, spec: str) -> list[str]:
    """Fixes that ``fixit fix SPEC`` may apply."""
    targets, explicit = eng.select_targets([spec])
    return [n for t in targets for n in (eng.compatible(t) if explicit else eng.assigned(t))]


def _applied(eng: Engine, spec: str) -> list[str]:
    """Fixes recorded as applied to the targets matching ``spec``."""
    return [n for t in eng.state.targets() if spec == EVERYTHING or fnmatch.fnmatchcase(t, spec)
            for n in eng.state.applied(t)]


@completer
def complete_target(eng, ctx, incomplete):
    """Targets of this account and host."""
    return _targets(eng.targets().values())


@completer
@_last
def complete_fix(eng, ctx):
    """Any fix or tag."""
    return _fixes(eng, FIXES)


@completer
def complete_apply_args(eng, ctx, incomplete):
    """Targets that the fixes suit, and parameters of the fixes."""
    fixes = eng.ctx.config.expand(_specs(ctx))
    suited = [t for t in eng.targets().values() if set(eng.compatible(t)) & set(fixes)]
    return [*_targets(suited), *_params(fixes, ctx.params.get("args"), incomplete)]


@completer
def complete_fix_args(eng, ctx, incomplete):
    """Fixes that suit the target, and parameters of those given, else of those assigned."""
    spec, args = ctx.params["target"], ctx.params.get("args")
    fixes = eng.ctx.config.expand(_names(args))
    if not fixes:
        fixes = [n for t in eng.select_targets([spec])[0] for n in eng.assigned(t)]
    return [*_fixes(eng, _appliable(eng, spec)), *_params(fixes, args, incomplete)]


@completer
def complete_applied_target(eng, ctx, incomplete):
    """Targets with fixes to remove: any, or those of ``fixit remove FIX``."""
    wanted = set(eng.ctx.config.expand(_specs(ctx) or ["all"]))
    found = {t: [n for n in eng.state.applied(t) if n in wanted] for t in eng.state.targets()}
    found = [(t, f"applied: {' '.join(names)}") for t, names in found.items() if names]
    return [*found, (EVERYTHING, "every known target")] if found else []


@completer
@_last
def complete_applied_fix(eng, ctx):
    """Fixes that were applied to some target."""
    return _fixes(eng, _applied(eng, EVERYTHING))


@completer
def complete_unfix_args(eng, ctx, incomplete):
    """Fixes that were applied to the target."""
    return _fixes(eng, _applied(eng, ctx.params["target"]))
