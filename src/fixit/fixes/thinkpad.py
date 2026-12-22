"""ThinkPad TrackPoint fixes.

The TrackPoint is a serio device driven by psmouse whose tunables appear as
sysfs attributes, e.g. on "hokum"::

    /sys/devices/pci0000:00/0000:00:1f.4/i2c-0/0-002c/rmi4-00/rmi4-00.fn03/serio2/sensitivity

Each such device is also reachable as ``/sys/bus/serio/devices/serioN``, which
is how targets are discovered.  Writing the attributes needs root.  The driver
keeps the values across suspend/resume but not across a reboot; the
``persist`` parameter also installs a udev rule.

Drift (the cursor creeping after the stick is released) is corrected by the
TrackPoint firmware itself: once the stick has been "hands off" for
``drift_time`` x 107 ms (default 5, about half a second) it takes the current
reading as the new zero.  ``sensitivity`` scales the force reading, so a high
value magnifies any zero offset into visible drift.  The Linux driver exposes
``drift_time`` (and most other tunables) only for IBM-variant TrackPoints;
Elan, ALPS and NXP ones only have ``sensitivity`` and ``press_to_select``.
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


def _udev_rule(fix: str, settings: dict[str, int]) -> str:
    """Set attributes when the TrackPoint's input device appears.

    The attributes live on the serio device but only exist once psmouse has
    bound to it, which is before it registers the input device, so match the
    input device and write through its ``device`` link.  Each line is guarded
    so that a TrackPoint lacking an attribute is left alone.
    """
    lines = [f"# Installed by fixit ({fix}). Remove with fixit."]
    for attr, value in settings.items():
        lines.append(f'ACTION=="add", SUBSYSTEM=="input", ATTR{{device/{attr}}}=="?*", '
                     f'ATTR{{device/{attr}}}="{int(value)}"')
    return "\n".join(lines) + "\n"


class TrackpointSettings(Fix):
    """Base: write some TrackPoint sysfs attributes, optionally via udev too."""

    kinds = ("trackpoint",)
    needs_root = True
    root_paths = ("/sys/devices/", "/etc/udev/rules.d/")
    root_commands = ("udevadm",)
    # Attributes that some TrackPoints lack; missing ones are skipped.
    optional: tuple[str, ...] = ()

    def settings(self, p: dict[str, Any]) -> dict[str, int]:
        raise NotImplementedError

    def rule_path(self, p: dict[str, Any]) -> str:
        return f"/etc/udev/rules.d/90-fixit-{self.name}.rules"

    def _paths(self, target: Target, p) -> dict[str, tuple[Path, int]]:
        out = {}
        for attr, value in self.settings(p).items():
            if "/" in attr or attr.startswith("."):
                raise FixError(f"bad attribute name {attr!r}")
            out[attr] = (Path(target["device"]) / attr, int(value))
        return out

    def check(self, target, p, ctx) -> Check:
        need, have, skipped = [], [], []
        for attr, (path, value) in self._paths(target, p).items():
            try:
                cur = path.read_text().strip()
            except PermissionError:
                return Check.unknown(f"can not read {path} without root")
            except FileNotFoundError:
                if attr in self.optional:
                    skipped.append(attr)
                    continue
                return Check.unknown(f"no such attribute: {path}")
            if cur != str(value):
                need.append(f"{attr}={cur}, want {value}")
            else:
                have.append(f"{attr}={cur}")
        note = f" ({', '.join(skipped)} not supported by this TrackPoint)" if skipped else ""
        if need:
            return Check.need("; ".join(need) + note)
        if p.get("persist"):
            rule = Path(self.rule_path(p))
            if not rule.exists() or rule.read_text() != _udev_rule(self.name, self.settings(p)):
                return Check.need("udev rule not installed" + note)
        return Check.ok(" ".join(have) + note)

    def apply(self, target, p, ctx) -> dict[str, Any]:
        olds: dict[str, str] = {}
        for attr, (path, value) in self._paths(target, p).items():
            if attr in self.optional and not path.exists():
                continue
            olds[str(path)] = path.read_text().strip()
            ctx.root.write_text(path, str(value))
        undo: dict[str, Any] = {"attrs": olds}
        if p.get("persist"):
            rule = self.rule_path(p)
            undo["rule"] = rule
            undo["rule_old"] = Path(rule).read_text() if Path(rule).exists() else None
            ctx.root.write_text(rule, _udev_rule(self.name, self.settings(p)), mode=0o644)
            ctx.root.run(["udevadm", "control", "--reload"], check=False)
        return undo

    def remove(self, target, p, undo, ctx) -> None:
        if undo.get("rule"):
            if undo.get("rule_old") is None:
                ctx.root.remove(undo["rule"])
            else:
                ctx.root.write_text(undo["rule"], undo["rule_old"], mode=0o644)
            ctx.root.run(["udevadm", "control", "--reload"], check=False)
        olds = dict(undo.get("attrs", {}))
        if undo.get("path") and undo.get("old") is not None:  # older undo format
            olds[undo["path"]] = undo["old"]
        for path, old in olds.items():
            if Path(path).exists():
                ctx.root.write_text(path, old)


@register_fix
class TrackpointDrift(TrackpointSettings):
    name = "trackpoint-drift"
    help = "Stop TrackPoint cursor drift: quicker firmware drift correction, unamplified sensitivity"
    tags = ("thinkpad",)
    optional = ("drift_time",)
    params = {
        "drift_time": Param(1, "hands-off time before drift correction, x 107 ms "
                               "(firmware default 5; IBM-variant TrackPoints only)", int),
        "sensitivity": Param(128, "force sensitivity (firmware default 128); "
                                  "higher values magnify drift", int),
        "persist": Param(True, "also install a udev rule to set them at each boot", bool),
    }

    def settings(self, p):
        return {"drift_time": p["drift_time"], "sensitivity": p["sensitivity"]}


@register_fix
class TrackpointAttr(TrackpointSettings):
    name = "trackpoint-sensitivity"
    help = ("Set one TrackPoint sysfs attribute (default sensitivity=255); "
            "high sensitivity magnifies drift, see trackpoint-drift")
    params = {
        "value": Param(255, "value to write", int),
        "attr": Param("sensitivity", "sysfs attribute name", str),
        "persist": Param(False, "also install a udev rule to set it at each boot", bool),
    }

    def settings(self, p):
        return {p["attr"]: p["value"]}

    def rule_path(self, p) -> str:
        return UDEV_RULE.format(attr=p["attr"])
