"""The fixit command line interface."""

from __future__ import annotations

import os
import sys
from importlib.metadata import entry_points
from pathlib import Path

import click
from click.shell_completion import get_completion_class

from .completers import (
    complete_applied_fix,
    complete_applied_target,
    complete_apply_args,
    complete_fix,
    complete_fix_args,
    complete_target,
    complete_unfix_args,
)
from .config import Config, default_config_path, default_config_text
from .core import FIXES, KINDS, Context, FixError
from .engine import EVERYTHING, Engine, Row, split_args
from .root import RootAccess
from .state import State

STATUS_COLORS = {
    "ok": "green", "applied": "green", "removed": "green", "applied?": "yellow",
    "needed": "yellow", "drifted": "yellow", "unknown": "magenta",
    "would apply": "cyan", "would remove": "cyan", "failed": "red",
}


def load_plugins(config: Config) -> None:
    from . import fixes  # noqa: F401  (registers built-ins)

    for ep in entry_points(group="fixit.plugins"):
        ep.load()
    config.load_plugins()


def print_row(row: Row) -> None:
    status = click.style(f"{row.status:<12}", fg=STATUS_COLORS.get(row.status))
    root = "#" if row.root else " "
    click.echo(f"{root} {row.target:<28} {row.fix:<24} {status} {row.detail}")


class App:
    def __init__(self, config: Config, ctx: Context, state: State, root_policy: str):
        self.config = config
        self.ctx = ctx
        self.state = state
        self.engine = Engine(ctx, state, root_policy, report=print_row)


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.option("-c", "--config", "config_path", type=click.Path(path_type=Path),
              help="Configuration file (default ~/.config/fixit/config.toml).")
@click.option("--state", "state_path", type=click.Path(path_type=Path),
              help="State file (default ~/.local/state/fixit/state.json).")
@click.option("--no-root", "root_policy", flag_value="none",
              help="Skip every action that needs root.")
@click.option("--root-only", "root_policy", flag_value="only",
              help="Only run actions that need root.")
@click.option("--mixed-root", "root_policy", flag_value="mixed", default=True,
              help="Run root and non-root actions (default).")
@click.option("-n", "--dry-run", is_flag=True, help="Show what would be done, change nothing.")
@click.option("-v", "--verbose", count=True, help="More output.")
@click.pass_context
def cli(cctx, config_path, state_path, root_policy, dry_run, verbose):
    """Fix up accounts, computers and applications, reversibly.

    Fixes are applied to targets.  A tag names a group of fixes (or tags).
    The fix name "all" means every fix and the target "everything" means
    every known target.  Root actions are marked with "#".
    """
    if cctx.invoked_subcommand == "completions":
        return  # needs no config, so works even when the config is broken
    try:
        config = Config.load(config_path)
        load_plugins(config)
    except FixError as err:
        raise click.ClickException(str(err)) from err
    root = RootAccess(config.root_command, echo=lambda m: click.echo(m, err=True))
    ctx = Context(config=config, root=root, dry_run=dry_run, verbose=verbose, echo=click.echo)
    cctx.obj = App(config, ctx, State(state_path), root_policy)
    cctx.call_on_close(root.close)


def run(fn):
    """Turn FixError into a clean CLI error."""
    try:
        return fn()
    except FixError as err:
        raise click.ClickException(str(err)) from err


def _fail_exit(rows: list[Row]) -> None:
    if any(r.status == "failed" for r in rows):
        sys.exit(1)


@cli.command()
@click.argument("targets", nargs=-1, shell_complete=complete_target)
@click.pass_obj
def check(app: App, targets):
    """Report targets that need fixing (exit 1 if any do).

    Checks the fixes assigned by the config to each target of this account
    and host.  Only problems are shown; use "status" to see everything.
    """
    eng = app.engine
    eng.report = lambda row: None
    rows = run(lambda: eng.status(eng.pairs([], list(targets))))
    bad = [r for r in rows if r.status not in ("ok", "applied")]
    for r in bad:
        print_row(r)
    if not bad:
        click.echo(f"all good: {len(rows)} fix(es) checked")
    sys.exit(1 if any(r.status in ("needed", "drifted") for r in bad) else 0)


@cli.command()
@click.argument("targets", nargs=-1, shell_complete=complete_target)
@click.pass_obj
def status(app: App, targets):
    """Show, per target, which fixes are needed and which are applied.

    Statuses: ok (no change needed), needed, applied (by fixit), drifted
    (applied but since undone), unknown (could not check).
    """
    eng = app.engine

    def go():
        pairs = eng.pairs([], list(targets))
        seen = {(p.target.name, p.fix.name) for p in pairs}
        for p in eng.pairs([], list(targets), removing=True):
            if (p.target.name, p.fix.name) not in seen:
                pairs.append(p)
        pairs.sort(key=lambda p: p.target.name)
        return eng.status(pairs)

    rows = run(go)
    if not rows:
        click.echo("no fixes assigned to any target (see: fixit list targets)")


def _do(app: App, fix_specs, target_specs, params, removing, force=False):
    eng = app.engine

    def go():
        pairs = eng.pairs(fix_specs, target_specs, params, removing=removing)
        if not pairs:
            click.echo("nothing selected")
            return []
        return eng.remove(pairs) if removing else eng.apply(pairs, force=force)

    _fail_exit(run(go))


def _fix_specs(spec: str) -> list[str]:
    return [s for s in spec.split(",") if s]


@cli.command()
@click.option("-f", "--force", is_flag=True, help="Apply even if the check says it is not needed.")
@click.argument("fix", shell_complete=complete_fix)
@click.argument("args", nargs=-1, shell_complete=complete_apply_args)
@click.pass_obj
def apply(app: App, fix, args, force):
    """Apply FIX (a fix, tag, "all" or a comma list) to targets.

    ARGS are target names/globs (default "everything") and KEY=VALUE or
    FIX.KEY=VALUE parameters overriding the configuration.

    \b
      fixit apply firefox
      fixit apply ff-addons waterfox:bv
      fixit apply trackpoint-sensitivity value=200
    """
    targets, params = run(lambda: split_args(args))
    _do(app, _fix_specs(fix), targets or [EVERYTHING], params, removing=False, force=force)


@cli.command()
@click.option("-f", "--force", is_flag=True, help="Apply even if the check says it is not needed.")
@click.argument("target", shell_complete=complete_target)
@click.argument("args", nargs=-1, shell_complete=complete_fix_args)
@click.pass_obj
def fix(app: App, target, args, force):
    """Apply fixes to TARGET (a name, glob or "everything").

    ARGS are fix names, tags or "all" (default: the fixes the config assigns)
    and KEY=VALUE parameters.

    \b
      fixit fix waterfox:bv
      fixit fix waterfox:bv ff-urlbar-click ff-newtab-search
      fixit fix trackpoint:serio2 trackpoint-sensitivity value=200
    """
    fixes, params = run(lambda: split_args(args))
    if not fixes and target != EVERYTHING:
        # Default to what the config assigns, even for a named target.
        tgts, _ = run(lambda: app.engine.select_targets([target]))
        fixes = sorted({f for t in tgts for f in app.engine.assigned(t)})
        if not fixes:
            click.echo(f"no fixes assigned to {target}; name some (see: fixit list fixes)")
            return
    _do(app, fixes or ["all"], [target], params, removing=False, force=force)


@cli.command()
@click.argument("fix", shell_complete=complete_applied_fix)
@click.argument("targets", nargs=-1, shell_complete=complete_applied_target)
@click.pass_obj
def remove(app: App, fix, targets):
    """Remove (revert) FIX (a fix, tag, "all" or a comma list) from targets.

    Only fixes that fixit recorded as applied are removed.
    """
    _do(app, _fix_specs(fix), list(targets) or [EVERYTHING], {}, removing=True)


@cli.command()
@click.argument("target", shell_complete=complete_applied_target)
@click.argument("fixes", nargs=-1, shell_complete=complete_unfix_args)
@click.pass_obj
def unfix(app: App, target, fixes):
    """Remove fixes (default: all applied) from TARGET."""
    _do(app, list(fixes) or ["all"], [target], {}, removing=True)


@cli.group(name="list")
def list_():
    """List fixes, targets or tags."""


@list_.command(name="fixes")
@click.option("-p", "--params", is_flag=True, help="Show parameters and their defaults.")
@click.pass_obj
def list_fixes(app: App, params):
    """List all available fixes ("#" marks fixes needing root)."""
    tags = app.config.tags()
    for name, f in FIXES.items():
        root = "#" if f.needs_root else " "
        ftags = [t for t, m in tags.items() if name in m]
        click.echo(f"{root} {name:<24} {f.help}")
        click.echo(f"  {'':<24} kinds: {', '.join(f.kinds)}"
                   + (f"  tags: {', '.join(ftags)}" if ftags else ""))
        if params:
            merged = {**f.defaults(), **app.config.fix_params(name)}
            for k, prm in f.params.items():
                click.echo(f"  {'':<24}   {k} = {merged.get(k)!r}  {prm.help}")


@list_.command(name="targets")
@click.option("-a", "--all", "show_all", is_flag=True,
              help="Also show compatible fixes not assigned by the config.")
@click.pass_obj
def list_targets(app: App, show_all):
    """List all targets discovered for this account and host."""
    eng = app.engine
    targets = run(eng.targets)
    for name, t in sorted(targets.items()):
        assigned = run(lambda: eng.assigned(t))
        click.echo(f"{name:<28} {t.kind:<18} {t.description}")
        click.echo(f"  {'':<26} fixes: {', '.join(assigned) or '-'}")
        if show_all:
            other = [f for f in eng.compatible(t) if f not in assigned]
            if other:
                click.echo(f"  {'':<26} also: {', '.join(other)}")


@list_.command(name="tags")
@click.pass_obj
def list_tags(app: App):
    """List tags, their members and what they expand to."""
    for tag, members in sorted(run(app.config.tags).items()):
        expanded = run(lambda: app.config.expand(tag))
        click.echo(f"{tag:<16} = {', '.join(members)}")
        if expanded != members:
            click.echo(f"{'':<16} → {', '.join(expanded)}")


@list_.command(name="kinds")
def list_kinds():
    """List target kinds."""
    for name, k in KINDS.items():
        click.echo(f"{name:<18} {k.help}")


@cli.group()
def config():
    """Inspect or initialize the configuration."""


@config.command(name="path")
@click.pass_obj
def config_path_cmd(app: App):
    """Print the configuration file in use."""
    click.echo(app.config.source)


@config.command(name="show")
@click.pass_obj
def config_show(app: App):
    """Print the configuration in use."""
    if app.config.path:
        click.echo(app.config.path.read_text(), nl=False)
    else:
        click.echo(default_config_text(), nl=False)


@config.command(name="init")
@click.option("--force", is_flag=True, help="Overwrite an existing file.")
@click.argument("path", required=False, type=click.Path(path_type=Path))
def config_init(path, force):
    """Write the default configuration to PATH (default ~/.config/fixit/config.toml)."""
    path = path or default_config_path()
    if path.exists() and not force:
        raise click.ClickException(f"{path} exists (use --force to overwrite)")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(default_config_text())
    click.echo(f"wrote {path}")


PROG = "fixit"
SHELLS = [s for s in ("bash", "zsh", "fish", "powershell") if get_completion_class(s)]


def current_shell() -> str | None:
    """Guess the shell running fixit: the parent process, else $SHELL."""
    names = []
    try:
        names.append(Path(f"/proc/{os.getppid()}/comm").read_text().strip())
    except OSError:
        pass
    names.append(Path(os.environ.get("SHELL", "")).name)
    for name in names:
        name = name.lstrip("-")  # login shells show as "-bash"
        if name in ("pwsh", "powershell"):
            name = "powershell"
        if name in SHELLS:
            return name
    return None


def completion_install_path(shell: str) -> Path | None:
    """The per-user file a shell loads completions from, if a convention is known."""
    home = Path.home()
    data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share")
    conf = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    if shell == "bash":  # bash-completion >= 2.0 loads these on demand
        return data / "bash-completion" / "completions" / PROG
    if shell == "fish":
        return conf / "fish" / "completions" / f"{PROG}.fish"
    return None


def completion_source(shell: str) -> str:
    cls = get_completion_class(shell)
    complete_var = f"_{PROG.upper().replace('-', '_')}_COMPLETE"
    return cls(cli, {}, PROG, complete_var).source()


@cli.command()
@click.option("-s", "--shell", type=click.Choice(SHELLS),
              help="Target shell (default: the current shell).")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path),
              help="Write to this file instead of stdout.")
@click.option("-i", "--install", is_flag=True,
              help="Write to the shell's per-user completion directory.")
@click.option("-f", "--force", is_flag=True, help="Overwrite an existing file.")
def completions(shell, output, install, force):
    """Generate shell completion code for fixit.

    \b
      fixit completions -i              # bash: ~/.local/share/bash-completion/completions/fixit
                                        # fish: ~/.config/fish/completions/fixit.fish
      fixit completions -s zsh -o ~/.zfunc/_fixit   # then: fpath+=~/.zfunc in .zshrc
      eval "$(fixit completions -s bash)"
    """
    if output and install:
        raise click.UsageError("use only one of --output and --install")
    if not shell:
        shell = current_shell()
        if not shell:
            raise click.UsageError(f"cannot tell the current shell; give --shell ({', '.join(SHELLS)})")
    if install:
        output = completion_install_path(shell)
        if output is None:
            raise click.ClickException(
                f"no known default completion location for {shell}; use --output")
    source = completion_source(shell)
    if not source.endswith("\n"):
        source += "\n"
    if output is None:
        click.echo(source, nl=False)
        return
    if output.exists() and not force:
        raise click.ClickException(f"{output} exists (use --force to overwrite)")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(source)
    if install:
        click.echo(output)


def main() -> None:
    cli(prog_name="fixit")


if __name__ == "__main__":
    main()
