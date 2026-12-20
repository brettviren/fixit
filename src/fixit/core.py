"""Core abstractions: parameters, targets, target kinds, fixes and registries."""

from __future__ import annotations

import socket
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar

if TYPE_CHECKING:  # pragma: no cover
    from .config import Config
    from .root import RootAccess


class FixError(Exception):
    """Raised by a fix (or fixit itself) for an expected, reportable failure."""


@dataclass
class Param:
    """Declaration of one fix parameter.

    ``default`` is used when neither configuration nor command line give a
    value.  ``type`` is used to coerce command line strings; ``None`` means
    "parse as a TOML literal, else keep as string".
    """

    default: Any = None
    help: str = ""
    type: Callable[[Any], Any] | None = None

    def coerce(self, value: Any) -> Any:
        if self.type is None or value is None:
            return value
        if self.type is bool and isinstance(value, str):
            low = value.lower()
            if low in ("1", "true", "yes", "on"):
                return True
            if low in ("0", "false", "no", "off"):
                return False
            raise FixError(f"not a boolean: {value!r}")
        return self.type(value)


@dataclass
class Target:
    """Something to which fixes may be applied.

    ``name`` is unique across all kinds, conventionally ``<kind-ish>:<id>``.
    ``attrs`` carries whatever the kind's fixes need (paths, etc.).
    """

    name: str
    kind: str
    attrs: dict[str, Any] = field(default_factory=dict)
    description: str = ""

    def __getitem__(self, key: str) -> Any:
        return self.attrs[key]


@dataclass
class Check:
    """Result of checking one fix against one target.

    ``needed`` is True if the fix would change something, False if the target
    is already in the desired state and None if it could not be determined.
    """

    needed: bool | None
    detail: str = ""

    @classmethod
    def ok(cls, detail: str = "") -> Check:
        return cls(False, detail)

    @classmethod
    def need(cls, detail: str = "") -> Check:
        return cls(True, detail)

    @classmethod
    def unknown(cls, detail: str = "") -> Check:
        return cls(None, detail)


class TargetKind:
    """Base class for a kind of target.  Subclass and :func:`register_kind`."""

    name: ClassVar[str] = ""
    help: ClassVar[str] = ""

    def discover(self, ctx: Context) -> Iterable[Target]:
        """Yield targets of this kind found for the current account/host."""
        return ()

    def from_config(self, name: str, attrs: dict[str, Any], ctx: Context) -> Target:
        """Make a target explicitly declared in the configuration."""
        return Target(name=name, kind=self.name, attrs=dict(attrs),
                      description=attrs.get("description", "declared in config"))


class Fix:
    """Base class for a fix.  Subclass and :func:`register_fix`.

    Subclasses set the class attributes and implement :meth:`check`,
    :meth:`apply` and :meth:`remove`.  ``apply`` returns JSON-serializable
    "undo" data which fixit stores and later hands to ``remove``.
    """

    name: ClassVar[str] = ""
    help: ClassVar[str] = ""
    kinds: ClassVar[tuple[str, ...]] = ()
    tags: ClassVar[tuple[str, ...]] = ()
    params: ClassVar[dict[str, Param]] = {}
    # Fixes sharing a non-empty group are alternatives (e.g. which search
    # engine is the default): at most one is applied to a target.
    group: ClassVar[str] = ""

    # Root handling.  A fix needing root declares which path prefixes and
    # which commands (by basename) it may touch via ctx.root.  The privileged
    # helper refuses anything else.
    needs_root: ClassVar[bool] = False
    root_paths: ClassVar[tuple[str, ...]] = ()
    root_commands: ClassVar[tuple[str, ...]] = ()

    def check(self, target: Target, p: dict[str, Any], ctx: Context) -> Check:
        raise NotImplementedError

    def apply(self, target: Target, p: dict[str, Any], ctx: Context) -> dict[str, Any]:
        raise NotImplementedError

    def remove(self, target: Target, p: dict[str, Any], undo: dict[str, Any],
               ctx: Context) -> None:
        raise NotImplementedError

    def merge_undo(self, old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
        """Combine undo data when re-applying an already applied fix.

        The default keeps every value from ``old`` (the state before fixit
        first touched the target) and adds only what ``new`` covers beyond
        it.  Lists are united.
        """
        return merge_old_wins(old, new)

    def defaults(self) -> dict[str, Any]:
        return {k: v.default for k, v in self.params.items()}


@dataclass
class Context:
    """Run-wide state handed to fixes and target kinds."""

    config: Config
    root: RootAccess
    dry_run: bool = False
    verbose: int = 0
    hostname: str = field(default_factory=lambda: socket.gethostname().split(".")[0])
    echo: Callable[[str], None] = print

    def log(self, msg: str, level: int = 1) -> None:
        if self.verbose >= level:
            self.echo(msg)


def merge_old_wins(old: Any, new: Any) -> Any:
    if isinstance(old, dict) and isinstance(new, dict):
        out = dict(new)
        for k, v in old.items():
            out[k] = merge_old_wins(v, new[k]) if k in new else v
        return out
    if isinstance(old, list) and isinstance(new, list):
        return old + [x for x in new if x not in old]
    return old


FIXES: dict[str, Fix] = {}
KINDS: dict[str, TargetKind] = {}

RESERVED = ("all", "everything")


def register_fix(cls: type[Fix]) -> type[Fix]:
    """Class decorator registering a fix by its ``name``."""
    if not cls.name or cls.name in RESERVED:
        raise ValueError(f"bad fix name: {cls.name!r}")
    FIXES[cls.name] = cls()
    return cls


def register_kind(cls: type[TargetKind]) -> type[TargetKind]:
    """Class decorator registering a target kind by its ``name``."""
    if not cls.name:
        raise ValueError("target kind needs a name")
    KINDS[cls.name] = cls()
    return cls
