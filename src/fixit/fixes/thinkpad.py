"""ThinkPad TrackPoint fixes.

The TrackPoint is a serio device driven by psmouse whose tunables appear as
sysfs attributes, e.g. on "hokum"::

    /sys/devices/pci0000:00/0000:00:1f.4/i2c-0/0-002c/rmi4-00/rmi4-00.fn03/serio2/sensitivity

Each such device is also reachable as ``/sys/bus/serio/devices/serioN``, which
is how targets are discovered.  Writing the attribute needs root.  Values in
sysfs do not survive a reboot or resume of the device; the ``persist``
parameter also installs a udev rule.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ..core import (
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

SERIO = Path("/sys/bus/serio/devices")
UDEV_RULE = "/etc/udev/rules.d/90-fixit-trackpoint-{attr}.rules"


def _input_name(dev: Path) -> str:
    for name in dev.glob("input/input*/name"):
        try:
            return name.read_text().strip()
        except OSError:
            pass
    return ""


@register_kind
class Trackpoint(TargetKind):
    name = "trackpoint"
    help = "A TrackPoint pointing stick exposing sysfs tunables (e.g. trackpoint:serio2)"

    def discover(self, ctx: Context):
        settings = ctx.config.kind_settings(self.name)
        base = Path(settings.get("serio_dir", SERIO))
        if not base.is_dir():
            return
        for dev in sorted(base.iterdir()):
            if not (dev / "sensitivity").exists():
                continue
            real = os.path.realpath(dev)
            yield Target(f"trackpoint:{dev.name}", self.name,
                         {"device": real, "input_name": _input_name(dev)},
                         description=f"{_input_name(dev) or 'trackpoint'} at {real}")

    def from_config(self, name, attrs, ctx):
        # Allow declaring a device by its sysfs path in config, e.g.
        # [targets."trackpoint:hokum"] kind="trackpoint" device="/sys/devices/..."
        if "device" not in attrs:
            raise FixError(f"config: trackpoint target {name!r} needs 'device'")
        return Target(name, self.name, dict(attrs), description=f"declared: {attrs['device']}")


@register_fix
class TrackpointAttr(Fix):
    name = "trackpoint-sensitivity"
    help = "Set a TrackPoint sysfs attribute (default sensitivity=255) to stop cursor drift"
    kinds = ("trackpoint",)
    tags = ("thinkpad",)
    params = {
        "value": Param(255, "value to write", int),
        "attr": Param("sensitivity", "sysfs attribute name", str),
        "persist": Param(False, "also install a udev rule to set it at each boot", bool),
    }
    needs_root = True
    root_paths = ("/sys/devices/", "/etc/udev/rules.d/")
    root_commands = ("udevadm",)

    def _path(self, target: Target, p: dict[str, Any]) -> Path:
        attr = p["attr"]
        if "/" in attr or attr.startswith("."):
            raise FixError(f"bad attribute name {attr!r}")
        return Path(target["device"]) / attr

    def _rule_path(self, p) -> str:
        return UDEV_RULE.format(attr=p["attr"])

    def _rule(self, target: Target, p) -> str:
        # Match by the serio device's sysfs attribute so this works regardless
        # of the parent bus (PS/2, RMI4 pass-through, ...).
        return (
            "# Installed by fixit (trackpoint-sensitivity). Remove with fixit.\n"
            f'ACTION=="add|change", SUBSYSTEM=="serio", ATTR{{{p["attr"]}}}=="?*", '
            f'ATTR{{{p["attr"]}}}="{int(p["value"])}"\n'
        )

    def check(self, target, p, ctx) -> Check:
        path = self._path(target, p)
        try:
            cur = path.read_text().strip()
        except PermissionError:
            return Check.unknown(f"can not read {path} without root")
        except FileNotFoundError:
            return Check.unknown(f"no such attribute: {path}")
        if cur != str(int(p["value"])):
            return Check.need(f"{p['attr']}={cur}, want {p['value']}")
        if p.get("persist"):
            rule = Path(self._rule_path(p))
            if not rule.exists() or rule.read_text() != self._rule(target, p):
                return Check.need("udev rule not installed")
        return Check.ok(f"{p['attr']}={cur}")

    def apply(self, target, p, ctx) -> dict[str, Any]:
        path = self._path(target, p)
        old = path.read_text().strip()
        ctx.root.write_text(path, str(int(p["value"])))
        undo: dict[str, Any] = {"path": str(path), "old": old}
        if p.get("persist"):
            rule = self._rule_path(p)
            undo["rule"] = rule
            undo["rule_old"] = Path(rule).read_text() if Path(rule).exists() else None
            ctx.root.write_text(rule, self._rule(target, p), mode=0o644)
            ctx.root.run(["udevadm", "control", "--reload"], check=False)
        return undo

    def remove(self, target, p, undo, ctx) -> None:
        if undo.get("rule"):
            if undo.get("rule_old") is None:
                ctx.root.remove(undo["rule"])
            else:
                ctx.root.write_text(undo["rule"], undo["rule_old"], mode=0o644)
            ctx.root.run(["udevadm", "control", "--reload"], check=False)
        path = undo.get("path")
        if path and Path(path).exists() and undo.get("old") is not None:
            ctx.root.write_text(path, undo["old"])
