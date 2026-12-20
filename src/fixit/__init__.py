"""fixit: apply, check and revert personal fixes to targets.

A *target* is something that can be fixed (a browser profile, a device, ...).
A *fix* is a reversible change that can be applied to targets of certain kinds.
Both are defined by Python classes registered with :func:`register_fix` and
:func:`register_kind`.  See ``docs/howtos/extend.md``.
"""

from .core import (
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

__all__ = [
    "Check",
    "Context",
    "Fix",
    "FixError",
    "Param",
    "Target",
    "TargetKind",
    "register_fix",
    "register_kind",
]


def main() -> None:
    from .cli import main as _main

    _main()
