"""The ``account`` target kind: the user account fixit runs as, on this host."""

from __future__ import annotations

import getpass
from pathlib import Path

from ..core import Context, Target, TargetKind, register_kind


@register_kind
class Account(TargetKind):
    name = "account"
    help = "The current user account on this host (e.g. account:bv)"

    def discover(self, ctx: Context):
        user = getpass.getuser()
        home = Path.home()
        yield Target(f"account:{user}", self.name,
                     {"user": user, "home": str(home)},
                     description=f"{user} on {ctx.hostname} ({home})")
