"""X11 keyboard fixes for the ``account`` target.

Each fix changes the running X session (when ``DISPLAY`` is set) and, with
``persist`` (default true), writes an idempotent snippet to
``~/.xsessionrc``.  Debian's Xsession sources that file at the start of every
X session, whether started by a display manager or by ``startx``.

Caveat: X resets settings for keyboards plugged in later, and some desktops
(GNOME, KDE) apply their own keyboard settings over these.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any, ClassVar

from .. import textblock
from ..core import Check, Fix, FixError, Param, Target, register_fix


def run(argv: list[str]) -> str:
    try:
        cp = subprocess.run(argv, capture_output=True, text=True, timeout=30)
    except FileNotFoundError as err:
        raise FixError(f"{argv[0]} not found") from err
    if cp.returncode != 0:
        raise FixError(f"{' '.join(argv)} failed: {cp.stderr.strip()}")
    return cp.stdout


def have_display() -> bool:
    return bool(os.environ.get("DISPLAY"))


class X11Fix(Fix):
    """Base: a live X11 setting plus an optional ~/.xsessionrc snippet."""

    kinds = ("account",)
    tags: ClassVar[tuple[str, ...]] = ("keyboard",)
    base_params: ClassVar[dict[str, Param]] = {
        "persist": Param(True, "also set it at each X session start", bool),
        "session_file": Param("~/.xsessionrc", "shell file sourced at X session start", str),
    }

    # Subclasses implement these.
    def live_check(self, p) -> Check:
        raise NotImplementedError

    def live_apply(self, p) -> dict[str, Any]:
        raise NotImplementedError

    def live_remove(self, p, undo: dict[str, Any]) -> None:
        raise NotImplementedError

    def shell(self, p) -> list[str]:
        raise NotImplementedError

    def _file(self, target: Target, p) -> Path:
        f = str(p["session_file"])
        if f.startswith("~/"):
            return Path(target["home"]) / f[2:]
        return Path(f).expanduser()

    def check(self, target, p, ctx) -> Check:
        details = []
        live = self.live_check(p) if have_display() else Check.unknown("no X display")
        details.append(live.detail)
        persist_needed = False
        if p.get("persist"):
            block = textblock.get_block(self._file(target, p), self.name)
            persist_needed = block != self.shell(p)
            details.append(f"{'not ' if persist_needed else ''}in {p['session_file']}")
        needed = True if (live.needed or persist_needed) else live.needed
        return Check(needed, "; ".join(d for d in details if d))

    def apply(self, target, p, ctx) -> dict[str, Any]:
        undo: dict[str, Any] = {}
        if have_display():
            undo["live"] = self.live_apply(p)
        else:
            ctx.echo(f"note: {self.name}: no X display, only persisting the setting")
        if p.get("persist"):
            path = self._file(target, p)
            undo["persist"] = {"file": str(path), "existed": path.exists()}
            textblock.set_block(path, self.name, self.shell(p))
        return undo

    def remove(self, target, p, undo, ctx) -> None:
        if undo.get("live") is not None:
            if have_display():
                self.live_remove(p, undo["live"])
            else:
                ctx.echo(f"note: {self.name}: no X display, live setting left as is")
        if undo.get("persist"):
            textblock.remove_block(Path(undo["persist"]["file"]), self.name,
                                   delete_if_empty=not undo["persist"]["existed"])


SAFE_OPTION = re.compile(r"^[A-Za-z0-9_+-]+:[A-Za-z0-9_+-]+$")


def xkb_options() -> list[str]:
    for line in run(["setxkbmap", "-query"]).splitlines():
        if line.startswith("options:"):
            return [o for o in line.split(":", 1)[1].strip().split(",") if o]
    return []


def set_xkb_options(opts: list[str]) -> None:
    argv = ["setxkbmap", "-option", ""]
    if opts:
        argv += ["-option", ",".join(opts)]
    run(argv)


@register_fix
class CtrlCaps(X11Fix):
    name = "x11-ctrl-caps"
    help = "Make the key left of A a Control key (idempotent XKB option)"
    params = {
        "option": Param("ctrl:swapcaps", "XKB option, e.g. ctrl:swapcaps or ctrl:nocaps", str),
        **X11Fix.base_params,
    }

    def _option(self, p) -> tuple[str, str]:
        opt = p["option"]
        if not SAFE_OPTION.match(opt):
            raise FixError(f"bad XKB option {opt!r}")
        return opt, opt.split(":")[0] + ":"

    def live_check(self, p) -> Check:
        opt, _ = self._option(p)
        opts = xkb_options()
        if opt in opts:
            return Check.ok(f"{opt} set")
        return Check.need(f"options: {','.join(opts) or 'none'}")

    def live_apply(self, p) -> dict[str, Any]:
        opt, prefix = self._option(p)
        opts = xkb_options()
        if opt in opts:
            return {"added": False, "removed": []}
        # Replace options of the same group (e.g. other ctrl:*) rather than
        # adding to them: re-setting the full list is idempotent.
        removed = [o for o in opts if o.startswith(prefix)]
        set_xkb_options([o for o in opts if o not in removed] + [opt])
        return {"added": True, "removed": removed}

    def live_remove(self, p, undo) -> None:
        if not undo.get("added"):
            return
        opt, _ = self._option(p)
        opts = [o for o in xkb_options() if o != opt]
        set_xkb_options(opts + [o for o in undo.get("removed", []) if o not in opts])

    def shell(self, p) -> list[str]:
        opt, prefix = self._option(p)
        return [
            f"# {self.help}",
            "if command -v setxkbmap >/dev/null 2>&1; then",
            "  _fixit_o=$(setxkbmap -query | sed -n 's/^options: *//p')",
            '  case ",$_fixit_o," in',
            f"    *,{opt},*) ;;",
            f"    *) _fixit_o=$(printf '%s' \"$_fixit_o\" | tr ',' '\\n' | grep -v '^{prefix}' | paste -sd, -)",
            f"       setxkbmap -option '' -option \"${{_fixit_o:+$_fixit_o,}}{opt}\" ;;",
            "  esac",
            "  unset _fixit_o",
            "fi",
        ]


REPEAT_RE = re.compile(r"auto repeat delay:\s*(\d+)\s+repeat rate:\s*(\d+)")


def key_repeat() -> tuple[int, int]:
    m = REPEAT_RE.search(run(["xset", "q"]))
    if not m:
        raise FixError("can not parse 'xset q' output")
    return int(m.group(1)), int(m.group(2))


@register_fix
class KeyRepeat(X11Fix):
    name = "x11-key-repeat"
    help = "Faster keyboard auto-repeat (xset r rate DELAY RATE)"
    params = {
        "delay": Param(250, "milliseconds before repeating", int),
        "rate": Param(30, "repeats per second", int),
        **X11Fix.base_params,
    }

    def live_check(self, p) -> Check:
        d, r = key_repeat()
        if (d, r) == (int(p["delay"]), int(p["rate"])):
            return Check.ok(f"rate {d} {r}")
        return Check.need(f"rate {d} {r}, want {p['delay']} {p['rate']}")

    def live_apply(self, p) -> dict[str, Any]:
        d, r = key_repeat()
        run(["xset", "r", "rate", str(int(p["delay"])), str(int(p["rate"]))])
        return {"delay": d, "rate": r}

    def live_remove(self, p, undo) -> None:
        run(["xset", "r", "rate", str(undo["delay"]), str(undo["rate"])])

    def shell(self, p) -> list[str]:
        return [
            f"# {self.help}",
            "command -v xset >/dev/null 2>&1 && "
            f"xset r rate {int(p['delay'])} {int(p['rate'])}",
        ]
