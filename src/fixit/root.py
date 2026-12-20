"""Gaining and using root privileges.

All root actions go through one :class:`RootAccess` object per run.  If fixit
already runs as root an in-process executor is used.  Otherwise a single
privileged helper process (``_privhelper.py``) is started via the configured
elevation command (``sudo`` by default) the first time root is needed, so
authentication is requested at most once per run.  The helper only performs
primitive file/command operations restricted to the paths and commands that
the selected fixes declare.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from ._privhelper import Executor
from .core import FixError

HELPER = Path(__file__).with_name("_privhelper.py")

DEFAULT_COMMAND = ("sudo", "--")


class RootAccess:
    def __init__(self, command: Sequence[str] = DEFAULT_COMMAND, echo=print):
        self.command = list(command)
        self.echo = echo
        self._paths: list[str] = []
        self._commands: list[str] = []
        self._proc: subprocess.Popen | None = None
        self._local: Executor | None = None
        self._failed: str | None = None

    @property
    def is_root(self) -> bool:
        return os.geteuid() == 0

    @property
    def started(self) -> bool:
        return self._proc is not None or self._local is not None

    def allow(self, paths: Iterable[str] = (), commands: Iterable[str] = ()) -> None:
        """Declare paths/commands that root operations may touch.

        Must be called before :meth:`start` for a helper process; with an
        in-process executor it may be called any time.
        """
        paths, commands = list(paths), list(commands)
        self._paths.extend(p for p in paths if p not in self._paths)
        self._commands.extend(c for c in commands if c not in self._commands)
        if self._local is not None:
            self._local.allow(paths, commands)

    def start(self) -> None:
        """Gain root, at most once.  Raises FixError on failure."""
        if self.started:
            return
        if self._failed:
            raise FixError(self._failed)
        if self.is_root:
            self._local = Executor(self._paths, self._commands)
            return
        argv = [*self.command, sys.executable, "-I", str(HELPER)]
        for p in self._paths:
            argv += ["--allow-path", p]
        for c in self._commands:
            argv += ["--allow-command", c]
        self.echo(f"fixit: requesting root via: {' '.join(self.command)}")
        try:
            proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    text=True, bufsize=1)
        except OSError as err:
            self._failed = f"can not run {self.command[0]!r}: {err}"
            raise FixError(self._failed) from err
        line = proc.stdout.readline() if proc.stdout else ""
        try:
            hello = json.loads(line)
        except ValueError:
            hello = {}
        if not hello.get("ready") or hello.get("euid") != 0:
            proc.kill()
            proc.wait()
            self._failed = "failed to gain root (authentication refused or helper error)"
            raise FixError(self._failed)
        self._proc = proc

    def close(self) -> None:
        if self._proc is not None:
            try:
                assert self._proc.stdin is not None
                self._proc.stdin.write(json.dumps({"op": "quit"}) + "\n")
                self._proc.stdin.close()
                self._proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired, AssertionError):
                self._proc.kill()
            self._proc = None
        self._local = None

    def request(self, **req: Any) -> dict[str, Any]:
        self.start()
        if self._local is not None:
            resp = self._local.safe_handle(req)
        else:
            assert self._proc is not None and self._proc.stdin and self._proc.stdout
            self._proc.stdin.write(json.dumps(req) + "\n")
            self._proc.stdin.flush()
            line = self._proc.stdout.readline()
            if not line:
                raise FixError("root helper exited unexpectedly")
            resp = json.loads(line)
        if not resp.get("ok"):
            raise FixError(f"root {req.get('op')} failed: {resp.get('error')}")
        return resp

    # Convenience wrappers used by fixes.

    def read_text(self, path: str | Path) -> str:
        return self.request(op="read", path=str(path))["data"]

    def write_text(self, path: str | Path, data: str, mode: int | None = None) -> None:
        self.request(op="write", path=str(path), data=data, mode=mode)

    def exists(self, path: str | Path) -> bool:
        return self.request(op="exists", path=str(path))["exists"]

    def remove(self, path: str | Path) -> None:
        self.request(op="remove", path=str(path))

    def run(self, argv: Sequence[str], check: bool = True) -> dict[str, Any]:
        resp = self.request(op="run", argv=list(map(str, argv)))
        if check and resp["rc"] != 0:
            raise FixError(f"{argv[0]} failed ({resp['rc']}): {resp['stderr'].strip()}")
        return resp
