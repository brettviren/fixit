"""Privileged helper for fixit.

This file is deliberately self-contained (standard library only) because it is
executed as root, in isolated mode (``python -I``), by ``sudo`` or a similar
command.  It speaks a tiny JSON-lines protocol on stdin/stdout and performs
only primitive operations (read, write, remove, exists, run) restricted to the
path prefixes and command names given on its command line.  It never runs a
shell and never evaluates code sent to it.

When fixit itself already runs as root, the same :class:`Executor` is used
in-process so that the same restrictions apply either way.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


class Denied(Exception):
    pass


class Executor:
    def __init__(self, paths=(), commands=()):
        self.paths = [os.path.realpath(p) for p in paths]
        self.commands = set(commands)

    def allow(self, paths=(), commands=()):
        self.paths.extend(os.path.realpath(p) for p in paths)
        self.commands.update(commands)

    def _path(self, path):
        if not isinstance(path, str) or not os.path.isabs(path):
            raise Denied(f"path must be absolute: {path!r}")
        real = os.path.realpath(path)
        for pre in self.paths:
            if real == pre or real.startswith(pre.rstrip("/") + "/"):
                return real
        raise Denied(f"path not allowed: {path} ({real})")

    def handle(self, req):
        op = req.get("op")
        if op == "read":
            with open(self._path(req["path"])) as fp:
                return {"data": fp.read()}
        if op == "exists":
            return {"exists": os.path.exists(self._path(req["path"]))}
        if op == "write":
            path = self._path(req["path"])
            with open(path, "w") as fp:
                fp.write(req["data"])
            if req.get("mode") is not None:
                os.chmod(path, int(req["mode"]))
            return {}
        if op == "remove":
            path = self._path(req["path"])
            if os.path.lexists(path):
                os.remove(path)
            return {}
        if op == "run":
            argv = req["argv"]
            if not argv or not isinstance(argv, list):
                raise Denied("run needs an argv list")
            name = argv[0]
            if "/" in name or name not in self.commands:
                raise Denied(f"command not allowed: {name!r}")
            exe = shutil.which(name, path=SAFE_PATH)
            if exe is None:
                raise Denied(f"command not found: {name!r}")
            env = {"PATH": SAFE_PATH, "LANG": "C"}
            cp = subprocess.run([exe, *map(str, argv[1:])], capture_output=True,
                                text=True, env=env, stdin=subprocess.DEVNULL)
            return {"rc": cp.returncode, "stdout": cp.stdout, "stderr": cp.stderr}
        raise Denied(f"unknown op: {op!r}")

    def safe_handle(self, req):
        try:
            return {"ok": True, **self.handle(req)}
        except Denied as err:
            return {"ok": False, "error": f"denied: {err}"}
        except OSError as err:
            return {"ok": False, "error": f"{type(err).__name__}: {err}"}
        except Exception as err:  # noqa: BLE001 - report everything to caller
            return {"ok": False, "error": f"{type(err).__name__}: {err}"}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    paths, commands = [], []
    while argv:
        opt = argv.pop(0)
        if opt == "--allow-path":
            paths.append(argv.pop(0))
        elif opt == "--allow-command":
            commands.append(argv.pop(0))
        else:
            sys.stderr.write(f"fixit privhelper: unknown option {opt}\n")
            return 2
    os.umask(0o022)
    ex = Executor(paths, commands)
    out = sys.stdout
    out.write(json.dumps({"ok": True, "ready": True, "euid": os.geteuid()}) + "\n")
    out.flush()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            resp = {"ok": False, "error": "bad request"}
        else:
            if req.get("op") == "quit":
                break
            resp = ex.safe_handle(req)
        out.write(json.dumps(resp) + "\n")
        out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
