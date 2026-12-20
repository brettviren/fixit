"""Configuration loading, tags and fix-to-target assignments."""

from __future__ import annotations

import fnmatch
import importlib
import os
import tomllib
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

from .core import FIXES, RESERVED, FixError


def config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "fixit"


def default_config_path() -> Path:
    return config_home() / "config.toml"


def default_config_text() -> str:
    return resources.files("fixit").joinpath("default-config.toml").read_text()


@dataclass
class Assign:
    """One ``[[assign]]`` entry: which fixes go with which targets (on which hosts)."""

    targets: list[str]
    fixes: list[str]
    hosts: list[str] = field(default_factory=list)
    params: dict[str, dict[str, Any]] = field(default_factory=dict)
    exclude: list[str] = field(default_factory=list)

    def matches(self, target: str, host: str) -> bool:
        if self.hosts and not any(fnmatch.fnmatchcase(host, h) for h in self.hosts):
            return False
        if any(fnmatch.fnmatchcase(target, x) for x in self.exclude):
            return False
        return any(fnmatch.fnmatchcase(target, t) for t in self.targets)


def _strlist(val: Any, what: str) -> list[str]:
    if isinstance(val, str):
        return [val]
    if isinstance(val, list) and all(isinstance(v, str) for v in val):
        return list(val)
    raise FixError(f"config: {what} must be a string or list of strings")


class Config:
    def __init__(self, data: dict[str, Any], path: Path | None = None):
        self.data = data
        self.path = path
        self.assignments = [
            Assign(targets=_strlist(a.get("targets", []), "assign.targets"),
                   fixes=_strlist(a.get("fixes", []), "assign.fixes"),
                   hosts=_strlist(a.get("hosts", []), "assign.hosts"),
                   exclude=_strlist(a.get("exclude", []), "assign.exclude"),
                   params=dict(a.get("params", {})))
            for a in data.get("assign", [])
        ]

    @classmethod
    def load(cls, path: Path | None = None) -> Config:
        """Load ``path``, else the user config file, else the built-in default."""
        if path is None:
            path = default_config_path()
            if not path.exists():
                return cls(tomllib.loads(default_config_text()), None)
        try:
            return cls(tomllib.loads(Path(path).read_text()), Path(path))
        except tomllib.TOMLDecodeError as err:
            raise FixError(f"{path}: {err}") from err

    @property
    def source(self) -> str:
        return str(self.path) if self.path else "(built-in default)"

    def load_plugins(self) -> None:
        for mod in self.data.get("plugins", []):
            try:
                importlib.import_module(mod)
            except ImportError as err:
                raise FixError(f"config: can not import plugin {mod!r}: {err}") from err

    @property
    def root_command(self) -> list[str]:
        return list(self.data.get("root", {}).get("command", ["sudo", "--"]))

    def fix_params(self, fix: str) -> dict[str, Any]:
        """Params for ``fix`` from the ``[fixes.<fix>]`` table."""
        return dict(self.data.get("fixes", {}).get(fix, {}))

    def kind_settings(self, kind: str) -> dict[str, Any]:
        """Discovery settings for a target kind from ``[kinds.<kind>]``."""
        return dict(self.data.get("kinds", {}).get(kind, {}))

    def declared_targets(self, host: str) -> dict[str, dict[str, Any]]:
        """Targets explicitly declared in ``[targets.<name>]`` that apply to ``host``."""
        out = {}
        for name, attrs in self.data.get("targets", {}).items():
            hosts = _strlist(attrs.get("hosts", []), f"targets.{name}.hosts")
            if hosts and not any(fnmatch.fnmatchcase(host, h) for h in hosts):
                continue
            out[name] = {k: v for k, v in attrs.items() if k != "hosts"}
        return out

    # Tags

    def tags(self) -> dict[str, list[str]]:
        """All tags: those declared by fixes plus those in ``[tags]``."""
        tags: dict[str, list[str]] = {}
        for fix in FIXES.values():
            for tag in fix.tags:
                tags.setdefault(tag, []).append(fix.name)
        for tag, members in self.data.get("tags", {}).items():
            if tag in RESERVED or tag in FIXES:
                raise FixError(f"config: tag name {tag!r} collides with a fix or reserved name")
            lst = tags.setdefault(tag, [])
            lst.extend(m for m in _strlist(members, f"tags.{tag}") if m not in lst)
        return tags

    def expand(self, names: list[str] | str) -> list[str]:
        """Expand fix names and (possibly nested) tags to an ordered list of fix names.

        ``all`` expands to every known fix.
        """
        tags = self.tags()
        out: list[str] = []

        def visit(name: str, stack: tuple[str, ...]) -> None:
            if name == "all":
                out.extend(f for f in FIXES if f not in out)
            elif name in FIXES:
                if name not in out:
                    out.append(name)
            elif name in tags:
                if name in stack:
                    raise FixError(f"tag cycle: {' -> '.join(stack + (name,))}")
                for m in tags[name]:
                    visit(m, stack + (name,))
            else:
                raise FixError(f"unknown fix or tag: {name!r}")

        for n in ([names] if isinstance(names, str) else names):
            visit(n, ())
        return out
