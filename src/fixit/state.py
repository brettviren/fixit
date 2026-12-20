"""Persistent record of which fixes fixit applied to which targets, with undo data."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any


def state_path() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(base) / "fixit" / "state.json"


class State:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else state_path()
        self.data: dict[str, Any] = {"version": 1, "applied": {}}
        if self.path.exists():
            self.data = json.loads(self.path.read_text())
            self.data.setdefault("applied", {})

    def get(self, target: str, fix: str) -> dict[str, Any] | None:
        return self.data["applied"].get(target, {}).get(fix)

    def applied(self, target: str) -> dict[str, dict[str, Any]]:
        return dict(self.data["applied"].get(target, {}))

    def targets(self) -> list[str]:
        return list(self.data["applied"])

    def record(self, target: str, fix: str, params: dict[str, Any], undo: dict[str, Any],
               target_info: dict[str, Any] | None = None) -> None:
        """Record that ``fix`` was applied to ``target``.

        ``target_info`` ({"kind":..., "attrs":...}) lets the fix be removed
        later even if the target is no longer discovered.
        """
        self.data["applied"].setdefault(target, {})[fix] = {
            "params": params, "undo": undo, "target": target_info or {},
            "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        self.save()

    def forget(self, target: str, fix: str) -> None:
        tgt = self.data["applied"].get(target, {})
        tgt.pop(fix, None)
        if not tgt:
            self.data["applied"].pop(target, None)
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, sort_keys=True) + "\n")
        tmp.replace(self.path)
