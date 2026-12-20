"""Resolve targets and fixes and run check/apply/remove actions."""

from __future__ import annotations

import fnmatch
import tomllib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from .core import FIXES, KINDS, Check, Context, Fix, FixError, Target
from .state import State

EVERYTHING = "everything"
ROOT_POLICIES = ("mixed", "none", "only")


@dataclass
class Row:
    """One (target, fix) result reported to the user."""

    target: str
    fix: str
    status: str
    detail: str = ""
    root: bool = False


@dataclass
class Pair:
    target: Target
    fix: Fix
    params: dict[str, Any] = field(default_factory=dict)
    check: Check | None = None


def parse_cli_params(items: Iterable[str]) -> dict[str, Any]:
    """Parse ``key=value`` or ``fix.key=value`` strings.

    Values are parsed as TOML literals when possible (``255``, ``true``,
    ``["a","b"]``) else kept as plain strings.
    """
    out: dict[str, Any] = {}
    for item in items:
        key, sep, val = item.partition("=")
        if not sep or not key:
            raise FixError(f"bad parameter (want key=value): {item!r}")
        try:
            out[key] = tomllib.loads(f"v = {val}")["v"]
        except tomllib.TOMLDecodeError:
            out[key] = val
    return out


def split_args(args: Iterable[str]) -> tuple[list[str], dict[str, Any]]:
    """Split positional CLI args into names and ``key=value`` params."""
    names = [a for a in args if "=" not in a]
    params = parse_cli_params(a for a in args if "=" in a)
    return names, params


class Engine:
    def __init__(self, ctx: Context, state: State, root_policy: str = "mixed",
                 report: Callable[[Row], None] | None = None):
        if root_policy not in ROOT_POLICIES:
            raise FixError(f"bad root policy {root_policy!r}")
        self.ctx = ctx
        self.state = state
        self.root_policy = root_policy
        self.report = report or (lambda row: None)
        self._targets: dict[str, Target] | None = None

    # Targets

    def targets(self) -> dict[str, Target]:
        """All targets: discovered by kinds plus declared in config."""
        if self._targets is None:
            found: dict[str, Target] = {}
            for kind in KINDS.values():
                try:
                    for t in kind.discover(self.ctx):
                        found[t.name] = t
                except (OSError, FixError) as err:
                    self.ctx.echo(f"fixit: discovery of {kind.name} failed: {err}")
            for name, attrs in self.ctx.config.declared_targets(self.ctx.hostname).items():
                kname = attrs.get("kind")
                if kname not in KINDS:
                    raise FixError(f"config: target {name!r} has unknown kind {kname!r}")
                found[name] = KINDS[kname].from_config(name, attrs, self.ctx)
            self._targets = dict(sorted(found.items()))
        return self._targets

    def select_targets(self, specs: list[str]) -> tuple[list[Target], bool]:
        """Return (targets, explicit).  ``explicit`` is False for ``everything``."""
        alltg = self.targets()
        if not specs or EVERYTHING in specs:
            return list(alltg.values()), False
        out: list[Target] = []
        for spec in specs:
            hits = [t for n, t in alltg.items() if fnmatch.fnmatchcase(n, spec)]
            if not hits:
                raise FixError(f"no such target: {spec!r} (see: fixit list targets)")
            out.extend(t for t in hits if t not in out)
        return out, True

    def target_from_record(self, name: str) -> Target | None:
        """Rebuild a target that is no longer discovered from its state record."""
        for rec in self.state.applied(name).values():
            info = rec.get("target")
            if info:
                return Target(name=name, kind=info["kind"], attrs=info.get("attrs", {}),
                              description="(from state record)")
        return None

    # Fixes

    def compatible(self, target: Target) -> list[str]:
        return [n for n, f in FIXES.items() if target.kind in f.kinds]

    def assigned(self, target: Target) -> list[str]:
        """Fixes the config assigns to ``target`` on this host (compatible ones only)."""
        names: list[str] = []
        for a in self.ctx.config.assignments:
            if a.matches(target.name, self.ctx.hostname):
                names.extend(n for n in self.ctx.config.expand(a.fixes) if n not in names)
        compat = set(self.compatible(target))
        return [n for n in names if n in compat]

    def params(self, fix: Fix, target: Target, cli: dict[str, Any]) -> dict[str, Any]:
        p = fix.defaults()
        layers = [self.ctx.config.fix_params(fix.name)]
        for a in self.ctx.config.assignments:
            if a.matches(target.name, self.ctx.hostname):
                layers.append(dict(a.params.get(fix.name, {})))
        for layer in layers:
            for k, v in layer.items():
                if k not in fix.params:
                    raise FixError(f"config: fix {fix.name!r} has no parameter {k!r}")
                p[k] = v
        for key, val in cli.items():
            fname, _, k = key.rpartition(".")
            if fname and fname != fix.name:
                continue
            if k not in fix.params:
                if fname:
                    raise FixError(f"fix {fix.name!r} has no parameter {k!r}")
                continue
            p[k] = fix.params[k].coerce(val) if isinstance(val, str) else val
        return p

    def _root_ok(self, fix: Fix) -> bool:
        if self.root_policy == "none":
            return not fix.needs_root
        if self.root_policy == "only":
            return fix.needs_root
        return True

    def _check_cli_params(self, pairs: list[Pair], cli: dict[str, Any]) -> None:
        for key in cli:
            fname, _, k = key.rpartition(".")
            fixes = [p.fix for p in pairs if not fname or p.fix.name == fname]
            if fname and fname not in FIXES:
                raise FixError(f"parameter {key!r}: unknown fix {fname!r}")
            if fixes and not any(k in f.params for f in fixes):
                raise FixError(f"parameter {key!r} is not used by any selected fix")

    def pairs(self, fix_specs: list[str], target_specs: list[str],
              cli: dict[str, Any] | None = None, removing: bool = False) -> list[Pair]:
        """Resolve fix and target specs to (target, fix) pairs.

        Rules:
        - target ``everything`` (the default): only fixes the config assigns
          to each target are considered;
        - explicitly named targets (names or globs): any compatible fix;
        - fix specs may be fix names, tags or ``all``; no fix specs means
          ``all``;
        - when removing, only fixes recorded as applied are considered.
        """
        cli = cli or {}
        if removing:
            targets: list[Target] = []
            explicit = bool(target_specs) and EVERYTHING not in target_specs
            known = self.targets()
            names = set(known) | set(self.state.targets())
            for name in sorted(names):
                if explicit and not any(fnmatch.fnmatchcase(name, s) for s in target_specs):
                    continue
                t = known.get(name) or self.target_from_record(name)
                if t is not None:
                    targets.append(t)
            if explicit and not targets:
                raise FixError(f"no such target: {' '.join(target_specs)}")
        else:
            targets, explicit = self.select_targets(target_specs)
        wanted = self.ctx.config.expand(fix_specs or ["all"])
        out: list[Pair] = []
        for t in targets:
            if removing:
                base = list(self.state.applied(t.name))
            elif explicit:
                base = self.compatible(t)
            else:
                base = self.assigned(t)
            for name in wanted:
                if name not in base:
                    continue
                fix = FIXES[name]
                if not self._root_ok(fix):
                    self.ctx.log(f"skip {t.name} {name}: excluded by root policy")
                    continue
                out.append(Pair(t, fix))
        if not removing:
            out = self._resolve_groups(out)
        self._check_cli_params(out, cli)
        for pr in out:
            if removing:
                rec = self.state.get(pr.target.name, pr.fix.name) or {}
                pr.params = dict(rec.get("params", {}))
            else:
                pr.params = self.params(pr.fix, pr.target, cli)
        return out

    def _resolve_groups(self, pairs: list[Pair]) -> list[Pair]:
        """At most one fix per ``group`` per target.

        When several fixes of one group are selected for a target, keep the
        one(s) the config assigns to it; more than one left is an error.
        """
        out: list[Pair] = []
        by_group: dict[tuple[str, str], list[Pair]] = {}
        for pr in pairs:
            if pr.fix.group:
                by_group.setdefault((pr.target.name, pr.fix.group), []).append(pr)
        drop: set[int] = set()
        for (tname, group), prs in by_group.items():
            if len(prs) < 2:
                continue
            assigned = set(self.assigned(prs[0].target))
            keep = [p for p in prs if p.fix.name in assigned]
            if len(keep) != 1:
                names = ", ".join(p.fix.name for p in (keep or prs))
                raise FixError(f"{tname}: choose one of the {group!r} fixes: {names}")
            drop.update(id(p) for p in prs if p is not keep[0])
        out = [p for p in pairs if id(p) not in drop]
        return out

    # Actions

    def do_check(self, pair: Pair) -> Check:
        try:
            pair.check = pair.fix.check(pair.target, pair.params, self.ctx)
        except Exception as err:  # noqa: BLE001 - report, carry on
            pair.check = Check.unknown(f"check failed: {err}")
        return pair.check

    def status_of(self, pair: Pair) -> Row:
        chk = self.do_check(pair)
        rec = self.state.get(pair.target.name, pair.fix.name)
        if rec:
            status = {False: "applied", True: "drifted", None: "applied?"}[chk.needed]
        else:
            status = {False: "ok", True: "needed", None: "unknown"}[chk.needed]
        return Row(pair.target.name, pair.fix.name, status, chk.detail, pair.fix.needs_root)

    def status(self, pairs: list[Pair]) -> list[Row]:
        rows = []
        for pr in pairs:
            row = self.status_of(pr)
            self.report(row)
            rows.append(row)
        return rows

    def _gain_root(self, pairs: list[Pair]) -> None:
        rooty = [p.fix for p in pairs if p.fix.needs_root]
        if not rooty or self.ctx.dry_run:
            return
        for f in rooty:
            self.ctx.root.allow(f.root_paths, f.root_commands)
        self.ctx.root.start()

    def apply(self, pairs: list[Pair], force: bool = False) -> list[Row]:
        # Check everything first so root is requested once, up front, and
        # only if some root action is really needed.
        todo = [pr for pr in pairs if force or self.do_check(pr).needed is not False]
        root_error = None
        try:
            self._gain_root(todo)
        except FixError as err:
            root_error = str(err)
        todo_ids = {id(pr) for pr in todo}
        rows: list[Row] = []
        for pr in pairs:
            if id(pr) not in todo_ids:
                row = Row(pr.target.name, pr.fix.name, "ok",
                          (pr.check.detail if pr.check else "") or "nothing to do",
                          pr.fix.needs_root)
            elif pr.fix.needs_root and root_error:
                row = Row(pr.target.name, pr.fix.name, "failed", root_error, True)
            else:
                rows.append(self._apply_one(pr))
                continue
            self.report(row)
            rows.append(row)
        return rows

    def _remove_alternatives(self, pr: Pair) -> None:
        """Before applying a grouped fix, revert other applied fixes of its group.

        So that the new fix's undo data describes the original state.
        """
        if not pr.fix.group:
            return
        t = pr.target
        for name, rec in self.state.applied(t.name).items():
            other = FIXES.get(name)
            if other is None or other is pr.fix or other.group != pr.fix.group:
                continue
            other.remove(t, rec.get("params", {}), rec.get("undo", {}), self.ctx)
            self.state.forget(t.name, name)
            self.report(Row(t.name, name, "removed", f"replaced by {pr.fix.name}",
                            other.needs_root))

    def _apply_one(self, pr: Pair) -> Row:
        t, f = pr.target, pr.fix
        if self.ctx.dry_run:
            row = Row(t.name, f.name, "would apply", pr.check.detail if pr.check else "",
                      f.needs_root)
            self.report(row)
            return row
        try:
            self._remove_alternatives(pr)
            undo = f.apply(t, pr.params, self.ctx)
        except Exception as err:  # noqa: BLE001 - report, carry on
            row = Row(t.name, f.name, "failed", str(err), f.needs_root)
        else:
            prev = self.state.get(t.name, f.name)
            if prev is not None:
                # Keep the undo data describing the state before fixit first
                # touched this target, not the drifted state seen now.
                undo = f.merge_undo(prev.get("undo") or {}, undo or {})
            self.state.record(t.name, f.name, pr.params, undo or {},
                              {"kind": t.kind, "attrs": t.attrs})
            row = Row(t.name, f.name, "applied", "", f.needs_root)
        self.report(row)
        return row

    def remove(self, pairs: list[Pair]) -> list[Row]:
        rows: list[Row] = []
        root_error = None
        try:
            self._gain_root(pairs)
        except FixError as err:
            root_error = str(err)
        for pr in reversed(pairs):
            t, f = pr.target, pr.fix
            rec = self.state.get(t.name, f.name)
            if rec is None:
                continue
            if f.needs_root and root_error:
                row = Row(t.name, f.name, "failed", root_error, True)
                self.report(row)
                rows.append(row)
                continue
            if self.ctx.dry_run:
                row = Row(t.name, f.name, "would remove", "", f.needs_root)
            else:
                try:
                    f.remove(t, rec.get("params", {}), rec.get("undo", {}), self.ctx)
                except Exception as err:  # noqa: BLE001 - report, carry on
                    row = Row(t.name, f.name, "failed", str(err), f.needs_root)
                else:
                    self.state.forget(t.name, f.name)
                    row = Row(t.name, f.name, "removed", "", f.needs_root)
            self.report(row)
            rows.append(row)
        return rows
